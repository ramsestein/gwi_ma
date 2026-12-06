"""
Decoder for the BIS binary stream (first version, from captures of the new
Medtronic model talking to VitalRecorder).

Frame layout as observed (field names are working hypotheses):

  offset size  field
  0      2     sync, BA AB
  2      2     sequence number, u16 little-endian (one counter per message type)
  4      2     length L: bytes between the 8-byte header and the checksum
  6      2     routing, u16 (1 so far)
  8      L     payload
  8+L    2     checksum (identified by this tool, see find_checksum)

  payload:
  0      4     reserved, u32 (0 so far)
  4      4     message type, u32 (0x32 = 8 per second, 0x34 = 1 per second so far)
  8      2     sequence number again
  10     2     data length, L - 12
  12     ...   data

Waveform data (detected, not assumed): u16 channels, u16 sample rate, then
int16 samples interleaved by channel.

Input: the raw device-to-host bytes (`<prefix>_D2H.bin` from usbpcap_conversation,
`<prefix>_<NAME>.bin` from serial_tap), a `_timeline.csv` from either tool, the
USBPcap `.pcapng` itself, or a `_frames.csv` (this tool's or bis_bridge's
recording); all but the .bin also give each frame its time.

Outputs, for a given prefix:
  <prefix>_frames.csv            one row per frame: time, seq, type, checksum ok, hex
  <prefix>_wave_<type>.csv       waveform samples per channel (raw counts)
  <prefix>_processed.csv         type 0x34 by field name, one column per field and block
  <prefix>_fields_<type>.csv     other types: every int16 of the data, one row per frame
  <prefix>_decoded.json          summary

Usage:
  python -m src.protocols.bis_binary dumps/vr_binario_timeline.csv [prefix] [--show 2]
  python -m src.protocols.bis_binary dumps/vr_binario3.pcapng
  python -m src.protocols.bis_binary dumps/bridge1_frames.csv       (a bis_bridge recording)
"""
import argparse
import bisect
import csv
import json
import os
import statistics
import struct
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

SYNC = b"\xba\xab"
HEADER = 8
TRAILER = 2


# ---------------------------------------------------------------- frames

@dataclass
class Frame:
    offset: int
    raw: bytes
    t: Optional[float] = None

    @property
    def seq(self) -> int:
        return struct.unpack_from("<H", self.raw, 2)[0]

    @property
    def length(self) -> int:
        return struct.unpack_from("<H", self.raw, 4)[0]

    @property
    def routing(self) -> int:
        return struct.unpack_from("<H", self.raw, 6)[0]

    @property
    def payload(self) -> bytes:
        return self.raw[HEADER:-TRAILER]

    @property
    def msg_type(self) -> Optional[int]:
        p = self.payload
        if len(p) >= 12 and struct.unpack_from("<H", p, 10)[0] == len(p) - 12:
            return struct.unpack_from("<I", p, 4)[0]
        return None

    @property
    def data(self) -> bytes:
        return self.payload[12:] if self.msg_type is not None else self.payload


def find_frames(stream: bytes, times: Optional[List[Tuple[int, float]]] = None) -> Tuple[List[Frame], int]:
    """Split the stream into frames. A frame is accepted when the next one starts
    right after it (or the stream ends). Returns (frames, bytes skipped)."""
    frames: List[Frame] = []
    starts = [o for o, _ in times] if times else []
    i = last_end = skipped = 0
    n = len(stream)
    while True:
        j = stream.find(SYNC, i)
        if j < 0 or j + HEADER > n:
            break
        end = j + HEADER + struct.unpack_from("<H", stream, j + 4)[0] + TRAILER
        if end > n:
            break
        if end == n or stream[end:end + 2] == SYNC:
            skipped += j - last_end
            t = times[bisect.bisect_right(starts, j) - 1][1] if times else None
            frames.append(Frame(j, stream[j:end], t))
            i = last_end = end
        else:
            i = j + 1
    return frames, skipped + n - last_end


ROUTING_DATA = 1     # data frames, and the host's requests
ROUTING_ACK = 2      # empty frame, same seq: the BIS acknowledging a host frame


def is_ack(frame: Frame) -> bool:
    return frame.routing == ROUTING_ACK and frame.length == 0


def ack_frame(seq: int) -> bytes:
    """The acknowledgement the BIS sends for the host frame with this seq."""
    body = SYNC + struct.pack("<HHH", seq & 0xFFFF, 0, ROUTING_ACK)
    return body + struct.pack("<H", sum(body[2:]) & 0xFFFF)


# ---------------------------------------------------------------- checksum

def _crc16(poly: int, init: int, reflect: bool, xorout: int = 0) -> Callable[[bytes], int]:
    if reflect:
        rpoly = int(f"{poly:016b}"[::-1], 2)
        table = []
        for b in range(256):
            c = b
            for _ in range(8):
                c = (c >> 1) ^ rpoly if c & 1 else c >> 1
            table.append(c)

        def crc(data: bytes) -> int:
            c = init
            for b in data:
                c = (c >> 8) ^ table[(c ^ b) & 0xFF]
            return c ^ xorout
    else:
        table = []
        for b in range(256):
            c = b << 8
            for _ in range(8):
                c = ((c << 1) ^ poly if c & 0x8000 else c << 1) & 0xFFFF
            table.append(c)

        def crc(data: bytes) -> int:
            c = init
            for b in data:
                c = ((c << 8) & 0xFFFF) ^ table[((c >> 8) ^ b) & 0xFF]
            return c ^ xorout
    return crc


def _xor8(data: bytes) -> int:
    x = 0
    for b in data:
        x ^= b
    return x


def _sum_words(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    return sum(struct.unpack(f"<{len(data) // 2}H", data)) & 0xFFFF


ALGORITHMS: Dict[str, Callable[[bytes], int]] = {
    "sum16": lambda d: sum(d) & 0xFFFF,
    "neg_sum16": lambda d: (-sum(d)) & 0xFFFF,
    "not_sum16": lambda d: ~sum(d) & 0xFFFF,
    "sum8": lambda d: sum(d) & 0xFF,
    "neg_sum8": lambda d: (-sum(d)) & 0xFF,
    "xor8": _xor8,
    "sum_words16": _sum_words,
    "crc16_ccitt_false": _crc16(0x1021, 0xFFFF, False),
    "crc16_xmodem": _crc16(0x1021, 0x0000, False),
    "crc16_kermit": _crc16(0x1021, 0x0000, True),
    "crc16_x25": _crc16(0x1021, 0xFFFF, True, 0xFFFF),
    "crc16_arc": _crc16(0x8005, 0x0000, True),
    "crc16_modbus": _crc16(0x8005, 0xFFFF, True),
}
STARTS = (0, 2, 4, 6, 8)


def checksum_ok(frame: Frame, spec: Dict) -> bool:
    fmt = "<H" if spec["endian"] == "little" else ">H"
    stored = struct.unpack_from(fmt, frame.raw, len(frame.raw) - TRAILER)[0]
    return ALGORITHMS[spec["algorithm"]](frame.raw[spec["start"]:-TRAILER]) == stored


def find_checksum(frames: List[Frame], sample: int = 200) -> Optional[Dict]:
    """Try every algorithm, start offset and byte order on a sample of frames;
    return the best one that matches at least 90 % of them, checked on all frames."""
    test = frames[:sample]
    if not test:
        return None
    best = None
    for name in ALGORITHMS:
        for start in STARTS:
            for endian in ("little", "big"):
                spec = {"algorithm": name, "start": start, "endian": endian}
                hits = sum(checksum_ok(f, spec) for f in test)
                if best is None or hits > best[0]:
                    best = (hits, spec)
    hits, spec = best
    if hits < 0.9 * len(test):
        return None
    ok = sum(checksum_ok(f, spec) for f in frames)
    return dict(spec, ok=ok, total=len(frames))


# ---------------------------------------------------------------- content

def waveform_layout(data: bytes) -> Optional[Tuple[int, int, int]]:
    """(channels, sample_rate, samples_per_channel) if data looks like a waveform block."""
    if len(data) < 6:
        return None
    channels, rate = struct.unpack_from("<HH", data, 0)
    body = len(data) - 4
    if 1 <= channels <= 8 and 32 <= rate <= 4096 and body % (2 * channels) == 0 and body:
        return channels, rate, body // (2 * channels)
    return None


def waveform_samples(data: bytes, channels: int) -> List[Tuple[int, ...]]:
    body = data[4:]
    values = struct.unpack(f"<{len(body) // 2}h", body)
    return [tuple(values[k:k + channels]) for k in range(0, len(values), channels)]


def int16_fields(data: bytes) -> List[int]:
    usable = len(data) // 2 * 2
    return list(struct.unpack(f"<{usable // 2}h", data[:usable]))


# ---------------------------------------------------------------- known message types

TYPE_EEG = 0x32
TYPE_PROCESSED = 0x34
EEG_UV_PER_COUNT = 0.05          # VitalRecorder: uV = 0.05 * counts + 161.7 (offset not understood yet)
NO_DATA = -32768                 # 0x8000

# Type 0x34 holds three blocks of 24 bytes at data offsets 48, 72 and 96:
# channel 1, channel 2 and combined, like the three blocks of the ASCII line.
# (offset in block, name, struct format, scale). Confirmed against a .vital:
# sef, bis, totpow, emg, sqi. The rest are guesses from the ASCII field order.
PROCESSED_BLOCKS = (48, 72, 96)
PROCESSED_FIELDS = (
    (0, "sr?", "<h", 0.1),        # SR was always 0 in the reference session
    (2, "sef", "<h", 0.01),
    (4, "bisbit?", "<H", None),
    (6, "bis", "<h", 0.1),
    (8, "unk8", "<h", None),
    (10, "unk10", "<h", None),
    (12, "totpow", "<h", 0.01),
    (14, "emg", "<h", 0.01),
    (16, "sqi", "<h", 0.1),
    (18, "imped?", "<H", None),
    (20, "artf?", "<I", None),
)


HEX_FIELDS = {"bisbit?": 4, "artf?": 8}     # shown in hex, with this many digits


def processed_raw(data: bytes) -> List[Dict[str, int]]:
    """The three blocks of a type 0x34 frame as raw integers (0x8000 = -32768 included)."""
    return [{name: struct.unpack_from(fmt, data, base + offset)[0]
             for offset, name, fmt, _ in PROCESSED_FIELDS} for base in PROCESSED_BLOCKS]


def processed_values(data: bytes) -> List[Dict[str, Optional[float]]]:
    """The three blocks of a type 0x34 frame as dicts; None where the monitor
    sends 0x8000 (no data). Fields without a known scale are raw integers."""
    blocks = []
    for raw in processed_raw(data):
        block: Dict[str, Optional[float]] = {}
        for _, name, fmt, scale in PROCESSED_FIELDS:
            value = raw[name]
            if fmt == "<h" and value == NO_DATA:
                block[name] = None
            else:
                block[name] = round(value * scale, 3) if scale else value
        blocks.append(block)
    return blocks


def processed_ranges(frames: List[Frame]) -> List[Dict[str, str]]:
    """For each block, what every field took over the frames: a range, or the
    distinct values in hex for flag fields; "no data" when always 0x8000."""
    blocks = [processed_values(f.data) for f in frames if len(f.data) >= 120]
    out = []
    for k in range(len(PROCESSED_BLOCKS)):
        ranges = {}
        for _, name, _, _ in PROCESSED_FIELDS:
            values = [b[k][name] for b in blocks if b[k][name] is not None]
            if not values:
                ranges[name] = "no data"
            elif name in HEX_FIELDS:
                distinct = sorted(set(values))
                shown = " ".join(f"{v:0{HEX_FIELDS[name]}x}" for v in distinct[:8])
                ranges[name] = shown + (f" (+{len(distinct) - 8} more)" if len(distinct) > 8 else "")
            else:
                lo, hi = min(values), max(values)
                ranges[name] = f"{lo:g}" if lo == hi else f"{lo:g}..{hi:g}"
        out.append(ranges)
    return out


def seq_gaps(seqs: List[int]) -> int:
    return sum(1 for a, b in zip(seqs, seqs[1:]) if (b - a) & 0xFFFF != 1)


# ---------------------------------------------------------------- input

def load_stream(path: str, direction: Optional[str] = None) -> Tuple[bytes, Optional[List[Tuple[int, float]]]]:
    """Raw bytes, plus (offset, time) of each chunk when the input has times: a
    timeline CSV, a _frames.csv (from this tool or bis_bridge) or a USBPcap capture."""
    lower = path.lower()
    if lower.endswith((".pcapng", ".pcap")):
        from src.acquisition.usbpcap_conversation import extract_conversation
        with open(path, "rb") as f:
            conv = extract_conversation(f.read())
        t0 = conv.summary["t0"]
        stream, times = bytearray(), []
        for m in conv.messages:
            if m.direction == "D2H" and m.data:
                times.append((len(stream), m.ts - t0))
                stream += m.data
        return bytes(stream), times
    if lower.endswith("_frames.csv"):
        stream, times = bytearray(), []
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                times.append((len(stream), float(r["t_rel_s"]) if r["t_rel_s"] else 0.0))
                stream += bytes.fromhex(r["hex"])
        return bytes(stream), times
    if not lower.endswith(".csv"):
        with open(path, "rb") as f:
            return f.read(), None
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["dir"] not in ("CTRL", "EVENT") and r["hex"]]
    if direction is None:
        dirs = Counter(r["dir"] for r in rows)
        direction = "D2H" if "D2H" in dirs else (dirs.most_common(1)[0][0] if dirs else "D2H")
    stream = bytearray()
    times = []
    for r in rows:
        if r["dir"] == direction:
            times.append((len(stream), float(r["t_rel_s"])))
            stream += bytes.fromhex(r["hex"])
    return bytes(stream), times


# ---------------------------------------------------------------- report

def decode(stream: bytes, times=None) -> Dict:
    frames, skipped = find_frames(stream, times)
    checksum = find_checksum(frames)
    by_type: Dict[Optional[int], List[Frame]] = defaultdict(list)
    for f in frames:
        by_type[f.msg_type].append(f)

    duration = (frames[-1].t - frames[0].t) if frames and frames[0].t is not None else None
    types = {}
    for mtype, group in sorted(by_type.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
        sizes = Counter(len(f.raw) for f in group)
        entry = {
            "frames": len(group),
            "sizes": dict(sizes),
            "routing": dict(Counter(f.routing for f in group)),
            "seq_first": group[0].seq, "seq_last": group[-1].seq,
            "seq_gaps": seq_gaps([f.seq for f in group]),
        }
        span = (group[-1].t - group[0].t) if group[0].t is not None and len(group) > 1 else None
        if span:
            entry["per_second"] = round((len(group) - 1) / span, 2)
        layouts = Counter(waveform_layout(f.data) for f in group)
        layout, count = layouts.most_common(1)[0]
        if layout and count == len(group):
            channels, rate, per_frame = layout
            entry["waveform"] = {"channels": channels, "rate_hz": rate, "samples_per_frame": per_frame}
            samples = [s for f in group for s in waveform_samples(f.data, channels)]
            entry["waveform"]["channel_stats"] = [
                {"min": min(c), "max": max(c), "mean": round(statistics.fmean(c), 1),
                 "std": round(statistics.pstdev(c), 1)} for c in zip(*samples)]
            if span:
                entry["waveform"]["measured_rate_hz"] = round(per_frame * (len(group) - 1) / span, 1)
        else:
            rows = [int16_fields(f.data) for f in group]
            width = min(len(r) for r in rows)
            entry["fields"] = [
                {"offset": 2 * k, "min": min(r[k] for r in rows), "max": max(r[k] for r in rows),
                 "distinct": len({r[k] for r in rows})} for k in range(width)]
        types["none" if mtype is None else f"0x{mtype:02x}"] = entry
    return {"frames": frames, "skipped": skipped, "checksum": checksum, "types": types,
            "duration_s": duration, "bytes": len(stream)}


def format_report(result: Dict, show: int = 2) -> str:
    out = []
    dur = f", {result['duration_s']:.1f} s" if result["duration_s"] else ""
    out.append(f"Frames: {len(result['frames'])} in {result['bytes']} bytes, "
               f"{result['skipped']} bytes outside frames{dur}")
    cs = result["checksum"]
    if cs:
        out.append(f"Checksum: {cs['algorithm']} of bytes {cs['start']}..end-2, {cs['endian']}-endian u16: "
                   f"{cs['ok']}/{cs['total']} frames OK")
    else:
        out.append("Checksum: not identified (none of the common sums or CRC16s matches)")
    out.append("\nMessage types:")
    for name, e in result["types"].items():
        rate = f", {e['per_second']}/s" if e.get("per_second") else ""
        sizes = "/".join(str(s) for s in e["sizes"])
        out.append(f"  type {name}: {e['frames']} frames of {sizes} bytes{rate}, routing {e['routing']}, "
                   f"seq {e['seq_first']}..{e['seq_last']} ({e['seq_gaps']} gaps)")
        if "waveform" in e:
            w = e["waveform"]
            measured = f", measured {w['measured_rate_hz']} Hz" if "measured_rate_hz" in w else ""
            out.append(f"    waveform: {w['channels']} channels at {w['rate_hz']} Hz, "
                       f"{w['samples_per_frame']} samples per channel per frame{measured}")
            for k, s in enumerate(w["channel_stats"], 1):
                out.append(f"    ch{k}: min {s['min']}, max {s['max']}, mean {s['mean']}, std {s['std']}")
        else:
            changing = [f for f in e["fields"] if f["distinct"] > 1]
            constant = len(e["fields"]) - len(changing)
            out.append(f"    {len(e['fields'])} int16 fields: {constant} constant, {len(changing)} changing:")
            for f in changing:
                out.append(f"      +{f['offset']:<4} {f['min']:>7} .. {f['max']:<7} ({f['distinct']} values)")
    by_type = defaultdict(list)
    for f in result["frames"]:
        by_type[f.msg_type].append(f)
    processed = [f for f in by_type.get(TYPE_PROCESSED, []) if len(f.data) >= 120]
    if processed:
        out.append("\nProcessed values (type 0x34, combined block), first and last:")
        for f in (processed[0], processed[-1]):
            comb = processed_values(f.data)[2]
            shown = ", ".join(f"{k} {'-' if comb[k] is None else comb[k]}"
                              for k in ("bis", "sqi", "emg", "sef", "totpow", "sr?"))
            out.append(f"  seq {f.seq}: {shown}")
        out.append("\nProcessed fields over the capture (ch1 | ch2 | combined):")
        for name, (a, b, c) in zip([n for _, n, _, _ in PROCESSED_FIELDS],
                                   zip(*[[r[n] for _, n, _, _ in PROCESSED_FIELDS]
                                         for r in processed_ranges(processed)])):
            out.append(f"  {name:<8} {a} | {b} | {c}")
    if show:
        out.append("")
        for mtype, group in by_type.items():
            name = "none" if mtype is None else f"0x{mtype:02x}"
            for f in group[:show]:
                out.append(f"type {name} seq {f.seq}: {f.raw.hex(' ')}")
    return "\n".join(out)


def write_outputs(result: Dict, prefix: str, frames_csv: bool = True) -> List[str]:
    directory = os.path.dirname(prefix)
    if directory:
        os.makedirs(directory, exist_ok=True)
    paths = []
    cs = result["checksum"]
    if frames_csv:
        path = f"{prefix}_frames.csv"
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["idx", "t_rel_s", "offset", "seq", "type", "length", "checksum_ok", "hex"])
            for i, fr in enumerate(result["frames"]):
                w.writerow([i, "" if fr.t is None else f"{fr.t:.6f}", fr.offset, fr.seq,
                            "" if fr.msg_type is None else f"0x{fr.msg_type:02x}", len(fr.raw),
                            "" if not cs else int(checksum_ok(fr, cs)), fr.raw.hex(" ")])
        paths.append(path)

    by_type = defaultdict(list)
    for fr in result["frames"]:
        by_type[fr.msg_type].append(fr)
    for mtype, group in by_type.items():
        name = "none" if mtype is None else f"{mtype:02x}"
        info = result["types"]["none" if mtype is None else f"0x{mtype:02x}"]
        if "waveform" in info:
            channels, rate = info["waveform"]["channels"], info["waveform"]["rate_hz"]
            path = f"{prefix}_wave_{name}.csv"
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["sample", "t_rel_s", "seq"] + [f"ch{k}" for k in range(1, channels + 1)])
                n = 0
                for fr in group:
                    for k, s in enumerate(waveform_samples(fr.data, channels)):
                        t = "" if fr.t is None else f"{fr.t + k / rate:.6f}"
                        w.writerow([n, t, fr.seq] + list(s))
                        n += 1
        else:
            if mtype == TYPE_PROCESSED and all(len(fr.data) >= 120 for fr in group):
                ppath = f"{prefix}_processed.csv"
                with open(ppath, "w", newline="") as f:
                    w = csv.writer(f)
                    names = [n for _, n, _, _ in PROCESSED_FIELDS]
                    w.writerow(["t_rel_s", "seq"] + [f"{n}_{b}" for b in ("ch1", "ch2", "comb") for n in names])
                    for fr in group:
                        row = ["" if fr.t is None else f"{fr.t:.6f}", fr.seq]
                        for block in processed_values(fr.data):
                            row += ["" if block[n] is None else block[n] for n in names]
                        w.writerow(row)
                paths.append(ppath)
            path = f"{prefix}_fields_{name}.csv"
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                width = min(len(fr.data) // 2 for fr in group)
                w.writerow(["t_rel_s", "seq"] + [f"o{2 * k}" for k in range(width)])
                for fr in group:
                    w.writerow(["" if fr.t is None else f"{fr.t:.6f}", fr.seq] + int16_fields(fr.data)[:width])
        paths.append(path)

    path = f"{prefix}_decoded.json"
    with open(path, "w") as f:
        json.dump({k: v for k, v in result.items() if k != "frames"} | {"frames": len(result["frames"])},
                  f, indent=2)
    paths.append(path)
    return paths


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Decode the BIS binary stream (frames, checksum, waveform).")
    parser.add_argument("input", help="_timeline.csv, _frames.csv (also from bis_bridge), .pcapng, "
                                      "or raw .bin of device-to-host bytes")
    parser.add_argument("prefix", nargs="?", help="output prefix (default: input name without extension)")
    parser.add_argument("--dir", help="timeline direction to decode (default: D2H, or the busiest)")
    parser.add_argument("--show", type=int, default=2, help="frames of each type to print in hex")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.input):
        print(f"Error: {args.input} does not exist.")
        return 1
    stream, times = load_stream(args.input, args.dir)
    result = decode(stream, times)
    if not result["frames"]:
        print(f"No BA AB frames found in {len(stream)} bytes.")
        return 1
    print(format_report(result, args.show))
    base = os.path.splitext(args.input)[0]
    prefix = args.prefix or base
    for suffix in ("_timeline", "_frames"):
        if not args.prefix and base.endswith(suffix):
            prefix = base[:-len(suffix)]
    # a _frames.csv given as input is never rewritten (it may be the bridge's recording)
    rewrite = os.path.abspath(f"{prefix}_frames.csv") != os.path.abspath(args.input)
    paths = write_outputs(result, prefix, frames_csv=rewrite)
    print("\nWritten:")
    for p in paths:
        print(f"  {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
