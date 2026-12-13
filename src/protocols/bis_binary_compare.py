"""
Compare the binary stream of the real BIS with what the bridge sends on port 3
(to VitalRecorder), or describe one capture. VitalRecorder reads both; this
checks that the Pi looks like the BIS in everything a capture can show.

Capture each with Wireshark (USBPcap) on the research PC while VitalRecorder
has the port: the real BIS plugged into the PC's adapter, and the Pi's port 3
through its null-modem into the same adapter. A .pcapng has both directions
and the times. A _timeline.csv, a _frames.csv (a bridge recording) or a .bin
only has what came from the device.

For each capture: the frames that came (kind, size, rate, sequence numbers,
gaps, checksum), bytes outside frames, how evenly the EEG arrives, what
VitalRecorder sent (its start request, in hex) and how soon it was
acknowledged, the time from opening the port to the first frame, the header
of the values message, the EEG layout, the handshake lines the adapter saw
(FTDI adapters only) and how VitalRecorder opened the port.

The Pi forwards the BIS's frames byte for byte, so their content can only
differ because the captures are from different moments. The differences
listed are the ones the Pi can cause: kinds, sizes and rates of frames, lost
frames, bad checksums, extra bytes, EEG arriving in bursts, requests without
acknowledgement, and handshake lines. The values are shown apart.

Usage:
  python -m src.protocols.bis_binary_compare dumps/bis_binary.pcapng dumps/pi_port3.pcapng
  python -m src.protocols.bis_binary_compare dumps/bis_binary.pcapng
"""
import argparse
import csv
import os
import statistics
import struct
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from src.acquisition import usbpcap_conversation as uc
from src.protocols import bis_binary as bb
from src.protocols.bis_ascii_compare import LINE_NAMES, PCAP_MAGICS, settings_text

RATE_TOLERANCE = 0.05            # relative
JITTER_FACTOR, JITTER_MIN_S = 2.0, 0.05
HEADER_BYTES = 48                # part of the values message before the three blocks


@dataclass
class Capture:
    path: str
    d2h: bytes
    d2h_times: Optional[List[Tuple[int, float]]] = None
    h2d: bytes = b""
    h2d_times: Optional[List[Tuple[int, float]]] = None
    has_h2d: bool = False               # the capture can show what VitalRecorder sent
    opened_s: Optional[float] = None    # when VitalRecorder set up the port
    settings: str = ""
    lines_seen: Dict[str, Set[int]] = field(default_factory=dict)


def _streams(messages, t0: float, direction: str) -> Tuple[bytes, List[Tuple[int, float]]]:
    stream, times = bytearray(), []
    for m in messages:
        if m.direction == direction and m.data:
            times.append((len(stream), m.ts - t0))
            stream += m.data
    return bytes(stream), times


def load(path: str) -> Capture:
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:4] in PCAP_MAGICS:
        conv = uc.extract_conversation(raw, gap_ms=0.0)        # one time per USB packet
        t0 = conv.summary["t0"]
        d2h, d2h_times = _streams(conv.messages, t0, "D2H")
        h2d, h2d_times = _streams(conv.messages, t0, "H2D")
        events = conv.summary.get("line_events") or []
        return Capture(path, d2h, d2h_times, h2d, h2d_times, True,
                       events[0]["t_rel_s"] if events else None,
                       settings_text(conv.summary.get("line_settings") or {}),
                       {k: set(v) for k, v in (conv.summary.get("modem_lines") or {}).items()})
    if path.lower().endswith(".csv"):
        d2h, d2h_times = bb.load_stream(path)
        cap = Capture(path, d2h, d2h_times)
        if not path.lower().endswith("_frames.csv"):
            with open(path, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            if any(r["dir"] == "H2D" for r in rows):
                cap.h2d, cap.h2d_times = bb.load_stream(path, "H2D")
                cap.has_h2d = True
            ctrl = [float(r["t_rel_s"]) for r in rows if r["dir"] == "CTRL"]
            cap.opened_s = ctrl[0] if ctrl else None
        return cap
    return Capture(path, raw)


# ---------------------------------------------------------------- analysis

def checksum_ok(frame: bb.Frame) -> bool:
    return (sum(frame.raw[2:-2]) & 0xFFFF) == struct.unpack_from("<H", frame.raw, len(frame.raw) - 2)[0]


def kind(frame: bb.Frame) -> str:
    if bb.is_ack(frame):
        return "ack"
    if frame.routing == bb.ROUTING_DATA and frame.msg_type in (bb.TYPE_EEG, bb.TYPE_PROCESSED):
        return "EEG 0x32" if frame.msg_type == bb.TYPE_EEG else "values 0x34"
    mtype = "-" if frame.msg_type is None else f"0x{frame.msg_type:x}"
    return f"other (routing {frame.routing}, type {mtype})"


@dataclass
class Analysis:
    cap: Capture
    frames: List[bb.Frame]
    skipped: int
    bad_checksum: int
    kinds: Dict[str, dict]
    eeg_gaps: Optional[Tuple[float, float, float]]          # median, 95th percentile, max
    host_frames: List[bb.Frame]
    ack_delay_s: Optional[float]                              # longest wait for an acknowledgement
    unacked: List[int]                                        # host seqs never acknowledged
    first_frame_s: Optional[float]                            # after the port was set up
    headers: Counter
    layouts: Counter
    values: List[Dict[str, str]]


def analyse(cap: Capture) -> Analysis:
    frames, skipped = bb.find_frames(cap.d2h, cap.d2h_times)
    groups: Dict[str, List[bb.Frame]] = {}
    for f in frames:
        groups.setdefault(kind(f), []).append(f)
    kinds = {}
    for name, group in groups.items():
        entry = {"frames": len(group), "sizes": Counter(len(f.raw) for f in group),
                 "seq_first": group[0].seq, "seq_last": group[-1].seq,
                 "gaps": bb.seq_gaps([f.seq for f in group]) if name != "ack" else 0}
        if group[0].t is not None and len(group) > 1 and group[-1].t > group[0].t:
            entry["per_second"] = (len(group) - 1) / (group[-1].t - group[0].t)
        kinds[name] = entry
    eeg = groups.get("EEG 0x32", [])
    eeg_gaps = None
    if len(eeg) > 2 and eeg[0].t is not None:
        gaps = sorted(b.t - a.t for a, b in zip(eeg, eeg[1:]))
        eeg_gaps = (statistics.median(gaps), gaps[int(0.95 * (len(gaps) - 1))], gaps[-1])
    host_frames, _ = bb.find_frames(cap.h2d, cap.h2d_times) if cap.h2d else ([], 0)
    acks = groups.get("ack", [])
    delays, unacked = [], []
    for h in host_frames:
        later = [a for a in acks if a.seq == h.seq and (a.t is None or h.t is None or a.t >= h.t)]
        if not later:
            unacked.append(h.seq)
        elif later[0].t is not None and h.t is not None:
            delays.append(later[0].t - h.t)
    first = next((f.t for f in frames if f.t is not None), None)
    values_frames = groups.get("values 0x34", [])
    return Analysis(
        cap, frames, skipped, sum(not checksum_ok(f) for f in frames), kinds, eeg_gaps, host_frames,
        max(delays) if delays else None, unacked,
        first - cap.opened_s if first is not None and cap.opened_s is not None else None,
        Counter(f.data[:HEADER_BYTES].hex(" ") for f in values_frames if len(f.data) >= HEADER_BYTES),
        Counter(bb.waveform_layout(f.data) for f in eeg),
        bb.processed_ranges(values_frames) if values_frames else [])


# ---------------------------------------------------------------- report

def _ms(x: float) -> str:
    return f"{x * 1000:.0f} ms"


def _sizes(c: Counter) -> str:
    return "/".join(str(s) for s in sorted(c))


def _lines_text(a: Analysis) -> str:
    if not a.cap.lines_seen:
        return "not visible in this capture (FTDI adapters only)"
    return " ".join(f"{n}={'/'.join(map(str, sorted(a.cap.lines_seen[n])))}" for n in LINE_NAMES
                    if n in a.cap.lines_seen)


def describe(label: str, a: Analysis) -> List[str]:
    cap = a.cap
    out = [f"== {label}: {cap.path}",
           f"  {len(a.frames)} frames in {len(cap.d2h)} bytes, {a.skipped} bytes outside frames, "
           f"{a.bad_checksum} with a bad checksum" + (f"; VitalRecorder opened the port at {cap.settings}"
                                                      if cap.settings else "")]
    if not a.frames:
        out.append(f"  No BA AB frame. First bytes: {cap.d2h[:32].hex(' ') or '(none)'}. "
                   "If the bytes make no sense, check the speed (57600 8N1) and the cable.")
        return out
    for name, e in sorted(a.kinds.items()):
        rate = f", {e['per_second']:.2f}/s" if "per_second" in e else ""
        seq = f", seq {e['seq_first']}..{e['seq_last']} ({e['gaps']} gaps)" if name != "ack" else \
              f", seq {e['seq_first']}..{e['seq_last']}"
        out.append(f"  {name}: {e['frames']} of {_sizes(e['sizes'])} bytes{rate}{seq}")
    if a.eeg_gaps:
        med, p95, mx = a.eeg_gaps
        out.append(f"  between EEG frames: median {_ms(med)}, 95 % below {_ms(p95)}, max {_ms(mx)}")
    if a.first_frame_s is not None:
        out.append(f"  first frame {_ms(a.first_frame_s)} after VitalRecorder opened the port")
    if cap.has_h2d:
        if a.host_frames:
            seqs = ", ".join(str(h.seq) for h in a.host_frames[:6])
            out.append(f"  VitalRecorder sent {len(a.host_frames)} frames (seq {seqs}); the start "
                       f"request: {b''.join(h.raw for h in a.host_frames[:2]).hex(' ')}")
            if a.ack_delay_s is not None:
                out.append(f"  acks: the slowest after {_ms(a.ack_delay_s)}")
            if a.unacked:
                out.append(f"  no ack: seq {', '.join(map(str, a.unacked[:6]))}")
        else:
            out.append("  VitalRecorder sent nothing (data was already coming)")
    if a.headers:
        top, n = a.headers.most_common(1)[0]
        extra = f" (and {len(a.headers) - 1} others)" if len(a.headers) > 1 else ""
        out.append(f"  values header ({HEADER_BYTES} bytes, the most frequent){extra}: {top}")
    if a.layouts:
        layout = a.layouts.most_common(1)[0][0]
        if layout:
            out.append(f"  EEG: {layout[0]} channels at {layout[1]} Hz, {layout[2]} samples per frame")
    out.append(f"  handshake lines the adapter sees: {_lines_text(a)}")
    return out


def differences(real: Analysis, ours: Analysis) -> Tuple[List[str], List[str]]:
    diffs, unknown = [], []

    def both(what: str, x: str, y: str) -> None:
        diffs.append(f"{what}: BIS {x} · Pi {y}")

    data_kinds = lambda a: {k for k in a.kinds if k != "ack"}
    if data_kinds(real) != data_kinds(ours):
        both("frame kinds", ", ".join(sorted(data_kinds(real))), ", ".join(sorted(data_kinds(ours))))
    for name in sorted(data_kinds(real) & data_kinds(ours)):
        r, o = real.kinds[name], ours.kinds[name]
        if set(r["sizes"]) != set(o["sizes"]):
            both(f"{name}, size", _sizes(r["sizes"]), _sizes(o["sizes"]))
        if "per_second" in r and "per_second" in o:
            if abs(o["per_second"] - r["per_second"]) > RATE_TOLERANCE * r["per_second"]:
                both(f"{name}, per second", f"{r['per_second']:.2f}", f"{o['per_second']:.2f}")
        if o["gaps"] > r["gaps"]:
            both(f"{name}, seq gaps (lost frames)", str(r["gaps"]), str(o["gaps"]))
    if ours.bad_checksum > real.bad_checksum:
        both("frames with a bad checksum", str(real.bad_checksum), str(ours.bad_checksum))
    if bool(real.skipped) != bool(ours.skipped):
        both("bytes outside frames", str(real.skipped), str(ours.skipped))
    if real.eeg_gaps and ours.eeg_gaps:
        r95, o95 = real.eeg_gaps[1], ours.eeg_gaps[1]
        if o95 > max(JITTER_FACTOR * r95, r95 + JITTER_MIN_S):
            both("EEG more bursty (95 % of the gaps below)", _ms(r95), _ms(o95))
    else:
        unknown.append("how evenly the EEG arrives (needs the time of each frame)")
    if ours.unacked and not real.unacked:
        both("VitalRecorder requests without ack", "none", ", ".join(map(str, ours.unacked[:6])))
    if real.cap.has_h2d and ours.cap.has_h2d:
        r_req, o_req = b"".join(h.raw for h in real.host_frames[:2]), b"".join(h.raw for h in ours.host_frames[:2])
        if r_req and o_req and r_req != o_req:
            both("VitalRecorder's start request", r_req.hex(" "), o_req.hex(" "))
    if real.cap.lines_seen and ours.cap.lines_seen:
        for n in LINE_NAMES:
            r, o = real.cap.lines_seen.get(n, set()), ours.cap.lines_seen.get(n, set())
            if r and o and r != o:
                both(f"handshake line {n}", "/".join(map(str, sorted(r))), "/".join(map(str, sorted(o))))
    else:
        unknown.append("the handshake lines (Wireshark only sees them with an FTDI adapter)")
    return diffs, unknown


def notes(real: Analysis, ours: Analysis) -> List[str]:
    """Differences that come from when each capture started, not from the Pi."""
    out = []
    if real.cap.has_h2d and ours.cap.has_h2d and bool(real.host_frames) != bool(ours.host_frames):
        sent = lambda a: "sent it" if a.host_frames else "did not send it (data was already coming)"
        out.append(f"start request: to the BIS, VitalRecorder {sent(real)}; to the Pi, {sent(ours)}. "
                   "It sends it only if the port stays silent for 1 s after opening it")
    return out


def values_lines(real: Analysis, ours: Analysis) -> List[str]:
    if not real.values or not ours.values:
        return []
    out = ["Values of the combined block (expected to differ; BIS | Pi):"]
    r, o = real.values[2], ours.values[2]
    out.append("  " + ", ".join(f"{k} {r[k]} | {o[k]}" for k in ("bis", "sqi", "emg", "sef", "totpow")))
    return out


def report(paths: Sequence[str]) -> Tuple[str, int]:
    analyses = [analyse(load(p)) for p in paths]
    labels = ["Real BIS", "Pi (port 3)"] if len(paths) == 2 else ["Capture"]
    out: List[str] = []
    for label, a in zip(labels, analyses):
        out += describe(label, a) + [""]
    if len(analyses) == 1:
        return "\n".join(out).rstrip(), 0 if analyses[0].frames else 1
    real, ours = analyses
    if not real.frames or not ours.frames:
        out.append("Cannot compare: one of the captures has no BIS frames.")
        return "\n".join(out), 1
    diffs, unknown = differences(real, ours)
    if diffs:
        out.append("Differences:")
        out += [f"  - {d}" for d in diffs]
    else:
        out.append("No differences: the same frame kinds and sizes, at the same rate and just as regular, "
                   "with no lost frames or bad checksums.")
    for n in notes(real, ours):
        out.append(f"Note: {n}.")
    if unknown:
        out.append("Not compared: " + "; ".join(unknown) + ".")
    values = values_lines(real, ours)
    if values:
        out += [""] + values
    return "\n".join(out), 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare the real BIS's binary output with the Pi's port 3.")
    parser.add_argument("captures", nargs="+", metavar="CAPTURE",
                        help="real BIS and Pi (Wireshark .pcapng with VitalRecorder connected; also "
                             "_timeline.csv, _frames.csv or .bin); just one, to describe it")
    args = parser.parse_args(argv)
    if len(args.captures) > 2:
        parser.error("one or two captures")
    for path in args.captures:
        if not os.path.isfile(path):
            print(f"{path} does not exist.")
            return 1
    try:
        text, rc = report(args.captures)
    except ValueError as e:
        print(f"Cannot read the capture: {e}")
        return 1
    print(text)
    return rc


if __name__ == "__main__":
    sys.exit(main())
