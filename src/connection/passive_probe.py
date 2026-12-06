"""
Passive probe: find out whether a device talks on its own, and at which speed
and format, without sending it a single byte.

For each setting (baud rate x data format x DTR/RTS) it opens the port, listens
for a few seconds, closes it and analyses what arrived:
  - how many bytes, and how much of it is printable text and how many lines;
  - bursts (messages separated by silence): how many, their size and period;
  - the most common start of a burst (a sync header candidate);
  - bursts repeated byte for byte (a device that waits for an ACK resends the
    same packet; a fixed "hello" looks the same);
  - bytes typical of reading at the wrong baud rate (long runs of equal bits).
Then it ranks the settings and says what it thinks the device is doing.

It never writes data to the port. Opening the port asserts DTR and RTS, as any
program does; --control all also tries them off.

Outputs, for a given prefix (default dumps/probe_YYYYmmdd_HHMMSS):
  <prefix>_<baud>_<fmt>[_dtrXrtsY].bin   raw bytes of each setting that received data
  <prefix>_summary.json                  port information and the analysis of every setting

Usage:
  python -m src.connection.passive_probe COM3
      [--bauds 1200,2400,4800,9600,19200,38400,57600,115200,230400]
      [--formats 8N1] [--listen 5] [--control on|off|all] [--gap-ms 30]
      [--prefix dumps/probe1] [--show 3]
"""
import argparse
import datetime
import json
import os
import statistics
import sys
import time
from collections import Counter
from typing import Callable, Dict, List, Optional, Tuple

import serial
from serial.tools import list_ports

from src.acquisition.serial_tap import PortSpec, open_port, parse_format
from src.utils.check_setup import KNOWN_CHIPS

DEFAULT_BAUDS = [1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200, 230400]
CONTROL_SETS = {
    "on": [(True, True)],
    "off": [(False, False)],
    "all": [(True, True), (False, False), (True, False), (False, True)],
}
PRINTABLE = frozenset(range(32, 127)) | {9, 10, 13}
# Bytes made of one run of 0s and one run of 1s (0x00 and 0xFF left out: they
# are common in real binary data). Reading faster than the sender produces many
# of them; in random data they are 14/256 = 5.5 %.
RUN_BYTES = frozenset({0x01, 0x03, 0x07, 0x0F, 0x1F, 0x3F, 0x7F,
                       0x80, 0xC0, 0xE0, 0xF0, 0xF8, 0xFC, 0xFE})
RUN_BASELINE = 0.06
# One EEG channel at 128 Hz in 16-bit samples needs 256 B/s; the BIS records two.
EEG_MIN_BPS = 256

Chunk = Tuple[float, bytes]


# ---------------------------------------------------------------- analysis

def group_bursts(chunks: List[Chunk], gap_s: float) -> List[Chunk]:
    """Join reads separated by less than gap_s into bursts: (start_time, bytes)."""
    bursts: List[List] = []
    last_t = None
    for t, data in chunks:
        if not data:
            continue
        if bursts and last_t is not None and t - last_t <= gap_s:
            bursts[-1][1] += data
        else:
            bursts.append([t, bytearray(data)])
        last_t = t
    return [(t, bytes(b)) for t, b in bursts]


def analyse(chunks: List[Chunk], seconds: float, gap_s: float = 0.03) -> Dict:
    """Describe what was received during one listening window."""
    data = b"".join(c for _, c in chunks)
    n = len(data)
    result: Dict = {"bytes": n, "rate_Bps": round(n / seconds, 1) if seconds else 0.0}
    if not n:
        result.update(kind="silence", score=0, bursts=0)
        return result

    printable = sum(b in PRINTABLE for b in data) / n
    lines = max(data.count(b"\n"), data.count(b"\r"))
    run_ratio = sum(b in RUN_BYTES for b in data) / n
    bursts = group_bursts(chunks, gap_s)
    sizes = [len(b) for _, b in bursts]
    modal_size, modal_count = Counter(sizes).most_common(1)[0]
    size_share = modal_count / len(bursts)
    starts = [t for t, _ in bursts]
    period = statistics.median(b - a for a, b in zip(starts, starts[1:])) if len(starts) > 1 else None
    heads = Counter(b[:2] for _, b in bursts if len(b) >= 2)
    header, header_count = heads.most_common(1)[0] if heads else (b"", 0)
    repeats = len(bursts) - len({b for _, b in bursts})

    text = printable * (1.0 if lines else 0.8)
    # Fixed-size bursts, or bursts that always start with the same sync bytes
    # (frames of several sizes, sometimes glued together) both show framing.
    header_share = header_count / len(bursts)
    sync = header_share if header not in (b"\x00\x00", b"\xff\xff") and header_share >= 0.9 else 0.0
    framing = max(size_share, sync) if len(bursts) >= 3 else 0.0
    penalty = min(1.0, max(0.0, run_ratio - RUN_BASELINE) * 5)
    score = round(100 * max(text, framing) * (1 - penalty))

    result.update(
        kind="text" if printable >= 0.9 else "binary",
        printable=round(printable, 3),
        lines=lines,
        run_ratio=round(run_ratio, 3),
        distinct=len(set(data)),
        bursts=len(bursts),
        size_mode=modal_size,
        size_share=round(size_share, 3),
        size_min=min(sizes),
        size_max=max(sizes),
        period_s=round(period, 3) if period is not None else None,
        header=header.hex(),
        header_share=round(header_share, 3),
        repeats=repeats,
        score=score,
        first_burst=bursts[0][1][:64].hex(),
    )
    return result


def setting_label(baud: int, fmt: str, dtr: bool, rts: bool) -> str:
    label = f"{baud} {fmt}"
    if not (dtr and rts):
        label += f" dtr{int(dtr)}rts{int(rts)}"
    return label


def pick_best(results: List[Dict]) -> Optional[Dict]:
    """The most likely setting.

    Reading faster than the device sends gives runs of equal bits, which the
    score penalises. Reading slower gives fewer bytes that can still look
    consistent, so among the consistent settings (score >= 80) the right one is
    the fastest; text beats binary when there is text.
    """
    with_data = [r for r in results if r.get("bytes")]
    if not with_data:
        return None
    good = [r for r in with_data if r["score"] >= 80]
    if not good:
        return max(with_data, key=lambda r: r["score"])
    text = [r for r in good if r["kind"] == "text"]
    return max(text or good, key=lambda r: (r["baud"], r["score"]))


def verdict(results: List[Dict]) -> List[str]:
    """Plain-language conclusion from the analysed settings."""
    with_data = [r for r in results if r.get("bytes")]
    if not with_data:
        return [
            "SILENT: nothing arrived at any setting.",
            "  Either the monitor's serial output is off or set to another mode, or the device",
            "  only speaks when a host asks (binary protocols with requests and ACK/NAK).",
            "  Next: check the serial/data output options in the monitor's menu, try --listen 15",
            "  and --control all, then let VitalRecorder try it while Wireshark captures.",
        ]

    best = pick_best(results)
    out = []
    same = {(r.get("size_mode"), r.get("header")) for r in with_data}
    if len(with_data) >= 3 and len(same) == 1 and all(r["score"] >= 80 for r in with_data):
        out.append("NOTE: the same data arrives at every baud rate, so the port ignores it: it is")
        out.append("  probably the device's own USB virtual port rather than an RS-232 adapter.")

    period = f"every {best['period_s']} s" if best.get("period_s") else "once"
    if best["score"] >= 80 and best["kind"] == "text":
        out.append(f"TALKS TEXT on its own at {best['setting']}: {best['lines']} lines in the window, "
                   f"bursts {period}.")
    elif best["score"] >= 80:
        out.append(f"TALKS BINARY on its own at {best['setting']}: bursts of {best['size_mode']} bytes "
                   f"{period}, most start with {best['header'] or '-'}.")
    else:
        out.append(f"DATA BUT NO CLEAR SETTING: best is {best['setting']} (score {best['score']}).")
        out.append("  Try other formats (--formats 8N1,8E1,8O1,7E1,7O1) or a non-standard baud rate,")
        out.append("  and check the adapter and cable (null-modem or straight).")

    if best["score"] >= 80:
        if best["rate_Bps"] < EEG_MIN_BPS:
            out.append(f"  {best['rate_Bps']} B/s: too little to carry raw EEG in this mode (one channel at "
                       f"128 Hz needs {EEG_MIN_BPS} B/s).")
        else:
            out.append(f"  {best['rate_Bps']} B/s: enough to carry raw EEG; look for it in the data.")
    slower = [r for r in with_data if r["score"] >= 80 and r["baud"] < best["baud"] and r is not best]
    if best["score"] >= 80 and slower:
        out.append(f"  Slower rates ({', '.join(str(r['baud']) for r in slower)}) also look consistent: that "
                   f"happens when reading slower than the device sends.")
    if best.get("bursts", 0) >= 3 and best.get("repeats", 0) >= best["bursts"] // 2:
        out.append(f"  {best['repeats']} of {best['bursts']} bursts repeat byte for byte: the device may be")
        out.append("  waiting for an answer (ACK) or sending a fixed greeting until a host replies.")
    return out


# ---------------------------------------------------------------- port access

def port_info(device: str, ports=None) -> Dict:
    ports = list(list_ports.comports()) if ports is None else list(ports)
    for p in ports:
        if p.device.lower() == device.lower():
            info = {"device": p.device, "description": getattr(p, "description", None),
                    "manufacturer": getattr(p, "manufacturer", None), "product": getattr(p, "product", None),
                    "serial_number": getattr(p, "serial_number", None)}
            if getattr(p, "vid", None) is not None:
                info.update(vid=f"{p.vid:04X}", pid=f"{p.pid:04X}", chip=KNOWN_CHIPS.get(p.vid))
            return info
    return {"device": device}


def describe_port(info: Dict) -> str:
    dev = info["device"]
    if "vid" not in info:
        if "description" in info:
            return f"{dev}: not a USB device (built-in serial port). {info.get('description') or ''}".rstrip()
        return f"{dev}: not listed by the system (a pty, or a wrong name)"
    names = ", ".join(x for x in (info.get("manufacturer"), info.get("product") or info.get("description")) if x)
    if info.get("chip"):
        return f"{dev}: {info['vid']}:{info['pid']} {info['chip']} USB-serial adapter ({names})"
    return (f"{dev}: {info['vid']}:{info['pid']} unknown USB device ({names}). If this is the monitor's own "
            f"USB port rather than an adapter, the baud rate may not matter.")


def listen(ser, seconds: float, clock: Callable[[], float] = time.monotonic) -> List[Chunk]:
    """Read whatever arrives for `seconds`. Never writes."""
    chunks: List[Chunk] = []
    t0 = clock()
    while True:
        now = clock() - t0
        if now >= seconds:
            return chunks
        data = ser.read(ser.in_waiting or 1)
        if data:
            chunks.append((clock() - t0, data))


def probe(device: str, bauds: List[int], formats: List[str], control: str = "on", seconds: float = 5.0,
          gap_s: float = 0.03, prefix: Optional[str] = None, opener=open_port, report=print,
          results: Optional[List[Dict]] = None) -> List[Dict]:
    """Listen at every setting and return one analysis per setting. Results are
    appended to `results` as they come, so a caller keeps them after Ctrl+C."""
    results = [] if results is None else results
    settings = [(b, f, d, r) for f in formats for b in bauds for d, r in CONTROL_SETS[control]]
    for i, (baud, fmt, dtr, rts) in enumerate(settings, 1):
        label = setting_label(baud, fmt, dtr, rts)
        entry: Dict = {"setting": label, "baud": baud, "format": fmt, "dtr": dtr, "rts": rts}
        try:
            ser = opener(PortSpec("probe", device, baud, fmt, dtr, rts), timeout=0.01)
        except (serial.SerialException, OSError, ValueError) as e:
            if i == 1:
                raise
            entry.update(error=str(e), bytes=0, score=0, kind="error")
            results.append(entry)
            report(f"[{i}/{len(settings)}] {label:<20} could not open: {e}")
            continue
        try:
            ser.reset_input_buffer()
            chunks = listen(ser, seconds)
        finally:
            ser.close()
        entry.update(analyse(chunks, seconds, gap_s))
        if prefix and entry["bytes"]:
            path = f"{prefix}_{label.replace(' ', '_')}.bin"
            with open(path, "wb") as f:
                f.write(b"".join(c for _, c in chunks))
            entry["file"] = path
        results.append(entry)
        report(f"[{i}/{len(settings)}] {label:<20} {entry['bytes']:>7} bytes  score {entry['score']:>3}")
    return results


# ---------------------------------------------------------------- report

def _ascii(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def format_table(results: List[Dict]) -> str:
    head = (f"{'setting':<20} {'bytes':>7} {'B/s':>7} {'text':>5} {'lines':>5} {'bursts':>6} "
            f"{'size (share)':>13} {'period':>8} {'header':>6} {'same':>4} {'score':>5}")
    rows = [head, "-" * len(head)]
    for r in results:
        if r.get("kind") == "error":
            rows.append(f"{r['setting']:<20} could not open: {r['error']}")
            continue
        if not r["bytes"]:
            rows.append(f"{r['setting']:<20} {0:>7} {'-':>7}")
            continue
        size = f"{r['size_mode']} ({r['size_share']:.0%})"
        period = f"{r['period_s']:.2f} s" if r.get("period_s") else "-"
        rows.append(f"{r['setting']:<20} {r['bytes']:>7} {r['rate_Bps']:>7.1f} {r['printable']:>5.0%} "
                    f"{r['lines']:>5} {r['bursts']:>6} {size:>13} {period:>8} {r['header'] or '-':>6} "
                    f"{r['repeats']:>4} {r['score']:>5}")
    return "\n".join(rows)


def format_previews(results: List[Dict], show: int) -> str:
    best = pick_best(results)
    others = sorted((r for r in results if r.get("bytes") and r is not best), key=lambda r: r["score"], reverse=True)
    ranked = ([best] if best else []) + others[:max(0, show - 1)]
    out = []
    for r in ranked:
        first = bytes.fromhex(r["first_burst"])
        out.append(f"{r['setting']} (score {r['score']}), first burst, {len(first)} of {r['size_min']}-"
                   f"{r['size_max']} bytes:")
        for k in range(0, len(first), 16):
            row = first[k:k + 16]
            out.append(f"  {row.hex(' '):<47}  {_ascii(row)}")
    return "\n".join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Listen to a device at every baud rate and format, "
                                                 "without sending anything, and say how it talks.")
    parser.add_argument("port", help="e.g. COM3 or /dev/ttyUSB0")
    parser.add_argument("--bauds", default=",".join(map(str, DEFAULT_BAUDS)))
    parser.add_argument("--formats", default="8N1", help="comma list, e.g. 8N1,8E1,7E1")
    parser.add_argument("--listen", type=float, default=5.0, help="seconds per setting (default 5)")
    parser.add_argument("--control", choices=sorted(CONTROL_SETS), default="on",
                        help="DTR/RTS: on (default), off, or all four combinations")
    parser.add_argument("--gap-ms", type=float, default=30.0, help="silence that separates bursts")
    parser.add_argument("--prefix", help="output prefix (default dumps/probe_<date>_<time>)")
    parser.add_argument("--show", type=int, default=3, help="hex previews of the best N settings")
    args = parser.parse_args(argv)

    try:
        bauds = [int(b) for b in args.bauds.split(",") if b]
        formats = [f.strip().upper() for f in args.formats.split(",") if f.strip()]
        for f in formats:
            parse_format(f)
    except ValueError as e:
        parser.error(str(e))

    prefix = args.prefix or os.path.join("dumps", "probe_" + datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(os.path.dirname(prefix) or ".", exist_ok=True)

    info = port_info(args.port)
    n = len(bauds) * len(formats) * len(CONTROL_SETS[args.control])
    print(describe_port(info))
    print(f"Listening only (nothing is sent): {n} settings x {args.listen:g} s = about "
          f"{n * args.listen:.0f} s. Ctrl+C stops early.\n")

    results: List[Dict] = []
    try:
        probe(args.port, bauds, formats, args.control, args.listen, args.gap_ms / 1000, prefix, results=results)
    except KeyboardInterrupt:
        print("\nStopped.")
    except (serial.SerialException, OSError) as e:
        print(f"Could not open {args.port}: {e}")
        print("Is another program using it (VitalRecorder, a terminal, Wireshark does not count)? Close it.")
        return 1

    summary = {"port": info, "start_time": datetime.datetime.now().isoformat(timespec="seconds"),
               "listen_s": args.listen, "gap_ms": args.gap_ms, "settings": results}
    with open(prefix + "_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print()
    print(format_table(results))
    previews = format_previews(results, args.show)
    if previews:
        print()
        print(previews)
    print()
    print("\n".join(verdict(results)))
    print(f"\nSaved: {prefix}_summary.json and one .bin per setting with data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
