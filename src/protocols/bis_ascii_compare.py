"""
Compare the BIS ASCII output of the real monitor with what the bridge sends on
port 2, or describe one capture. Made for the case "Masimo reads the real BIS
but not the bridge".

For each capture it prints: how many lines, their length and ending, bytes
outside the lines, how often they come, the line's clock against the PC's,
the handshake lines (CTS, DSR, DCD, RI) the receiving adapter saw, how the PC
opened the port, the header and the first line. Then every difference in form
between the two, which is what can make Masimo take one and not the other. The
values (BIS, SQI...) are expected to differ and are listed apart.

A capture can be:
  - a Wireshark/USBPcap capture (.pcapng or .pcap) of the PC's USB-serial
    adapter receiving the line;
  - a serial_tap _timeline.csv (its _summary.json next to it gives the clock,
    and it logs the handshake lines) or .bin;
  - usbpcap_conversation's _D2H.bin or _timeline.csv.
The handshake lines come from serial_tap, or from the FTDI status bytes in a
USBPcap capture; other adapters do not show them in a capture.

Capture both the same way, with the same receiving adapter: the real BIS
plugged into it, and the bridge's port 2 through the null-modem that goes to
Masimo. Then the handshake lines are the ones Masimo would see.

Usage:
  python -m src.protocols.bis_ascii_compare dumps/bis_real.pcapng dumps/pi_port2.pcapng
  python -m src.protocols.bis_ascii_compare dumps/bis_real.pcapng
"""
import argparse
import bisect
import csv
import datetime
import json
import os
import re
import statistics
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from src.acquisition import usbpcap_conversation as uc
from src.protocols import bis_ascii as ba

PCAP_MAGICS = (b"\x0a\x0d\x0d\x0a", b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1",
               b"\xa1\xb2\x3c\x4d")
LINE_NAMES = ("CTS", "DSR", "DCD", "RI")
FIELD_NAMES = (["time"] + list(ba.HEADER_NAMES)
               + [f"{b}.{f}" for b in ba.BLOCK_NAMES for f, _, _ in ba.BLOCK_FIELDS])
HEX_FIELDS = {f"{b}.{f}" for b in ba.BLOCK_NAMES for f, _, kind in ba.BLOCK_FIELDS if kind.startswith("hex")}
DATE_RE = re.compile(r"\d\d/\d\d/\d{4} \d\d:\d\d:\d\d")
PERIOD_TOLERANCE_S = 0.5
CLOCK_TOLERANCE_S = 60


@dataclass
class Capture:
    path: str
    data: bytes
    times: Optional[List[Tuple[int, float]]] = None    # (offset in data, seconds from the start)
    start: Optional[datetime.datetime] = None           # PC local time at second 0
    settings: str = ""                                   # how the PC opened the port
    lines_seen: Dict[str, Set[int]] = field(default_factory=dict)
    lines_source: str = ""


# ---------------------------------------------------------------- loading

def settings_text(d: dict) -> str:
    parts = [str(d[k]) for k in ("baudrate", "format") if d.get(k) is not None]
    parts += [f"{k.upper()}={d[k]}" for k in ("dtr", "rts") if d.get(k) is not None]
    return " ".join(parts)


def _naive_local(text: str) -> Optional[datetime.datetime]:
    try:
        when = datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


def _parse_lines_note(text: str) -> Dict[str, int]:
    return {k: int(v) for k, v in re.findall(r"(CTS|DSR|DCD|RI)=([01])", text)}


def _load_pcap(path: str, raw: bytes) -> Capture:
    conv = uc.extract_conversation(raw)
    t0 = conv.summary["t0"]
    stream, times = bytearray(), []
    for m in conv.messages:
        if m.direction == "D2H" and m.data:
            times.append((len(stream), m.ts - t0))
            stream += m.data
    modem = conv.summary.get("modem_lines") or {}
    return Capture(path, bytes(stream), times, datetime.datetime.fromtimestamp(t0),
                   settings_text(conv.summary.get("line_settings") or {}),
                   {k: set(v) for k, v in modem.items()}, "FTDI status bytes" if modem else "")


def _load_csv(path: str) -> Capture:
    data, times = ba.load_capture(path)
    cap = Capture(path, data, times)
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    busy = Counter(r["dir"] for r in rows if r["dir"] not in ("CTRL", "EVENT") and r["hex"]).most_common(1)
    name = busy[0][0] if busy else None
    for r in rows:
        note = r.get("note") or ""
        if r["dir"] == "EVENT" and note.startswith(f"lines {name}:"):
            for line, state in _parse_lines_note(note).items():
                cap.lines_seen.setdefault(line, set()).add(state)
    if cap.lines_seen:
        cap.lines_source = "serial_tap"
    summary_path = path[:-len("_timeline.csv")] + "_summary.json" if path.endswith("_timeline.csv") else None
    if summary_path and os.path.isfile(summary_path):
        with open(summary_path, encoding="utf-8") as f:
            summary = json.load(f)
        if summary.get("start_time"):                       # serial_tap
            cap.start = _naive_local(summary["start_time"])
            port = next((p for p in summary.get("ports", []) if p.get("name") == name), None)
            if port:
                cap.settings = settings_text(port)
        elif summary.get("t0") is not None:                  # usbpcap_conversation
            cap.start = datetime.datetime.fromtimestamp(summary["t0"])
            cap.settings = settings_text(summary.get("line_settings") or {})
            if summary.get("modem_lines"):
                cap.lines_seen = {k: set(v) for k, v in summary["modem_lines"].items()}
                cap.lines_source = "FTDI status bytes"
    return cap


def load(path: str) -> Capture:
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:4] in PCAP_MAGICS:
        return _load_pcap(path, raw)
    if path.lower().endswith(".csv"):
        return _load_csv(path)
    return Capture(path, raw)


# ---------------------------------------------------------------- analysis

def cell_shape(name: str, text: str) -> str:
    """How a field is printed, without its value: width, alignment and kind."""
    if name == "time":
        return "MM/DD/YYYY hh:mm:ss" if DATE_RE.fullmatch(text) else f"other ({len(text)} characters)"
    s = text.strip(" ")
    if not s:
        return f"{len(text)} spaces"
    left, right = text.startswith(" "), text.endswith(" ")
    align = ("right-aligned" if left and not right else "left-aligned" if right and not left
             else "no spaces" if not left else "centered")
    if name in HEX_FIELDS and re.fullmatch(r"[0-9a-fA-F]+", s):
        kind = "hex" + (" in upper case" if re.search(r"[A-F]", s) else "")
    elif re.fullmatch(r"-?\d+\.\d+", s):
        kind = f"number with {len(s.split('.')[1])} decimal(s)"
    elif re.fullmatch(r"-?\d+", s):
        kind = "integer"
    else:
        kind = "text"
    return f"{len(text)} characters, {align}, {kind}"


@dataclass
class Analysis:
    cap: Capture
    lines: List[Tuple[int, bytes]]                   # complete lines: (offset, bytes)
    others: List[bytes]                              # lines that do not parse (a cut first line excluded)
    outside: bytes                                   # bytes of the lines that do not parse
    shapes: Dict[str, Set[str]]
    header: Dict[str, Set[str]]
    period: Optional[Tuple[float, float, float]] = None     # median, min, max
    clock_offset_s: Optional[float] = None                  # line clock - PC clock, median
    summary: dict = field(default_factory=dict)

    @property
    def lengths(self) -> Counter:
        return Counter(len(line) for _, line in self.lines)

    @property
    def endings(self) -> Counter:
        return Counter(line[line.rfind(b"|") + 1:].hex(" ") for _, line in self.lines)


def analyse(cap: Capture) -> Analysis:
    split = ba.split_lines(cap.data)
    lines, others, outside = [], [], bytearray()
    for k, (offset, line) in enumerate(split):
        if ba.parse_line(line) is not None:
            lines.append((offset, line))
        elif k > 0:
            others.append(line)
            outside += line
    shapes: Dict[str, Set[str]] = {n: set() for n in FIELD_NAMES}
    header: Dict[str, Set[str]] = {n: set() for n in ba.HEADER_NAMES}
    for _, line in lines:
        parts = line[:line.rfind(b"|")].decode("ascii", "replace").split("|")
        for name, text in zip(FIELD_NAMES, parts):
            shapes[name].add(cell_shape(name, text))
            if name in header:
                header[name].add(text.strip())
    a = Analysis(cap, lines, others, bytes(outside), shapes, header)
    if lines:
        a.summary = ba.summarise(b"".join(line for _, line in lines))
    if cap.times and lines:
        starts = [o for o, _ in cap.times]
        t = [cap.times[max(0, bisect.bisect_right(starts, o) - 1)][1] for o, _ in lines]
        gaps = [b - a_ for a_, b in zip(t, t[1:])]
        if gaps:
            a.period = (statistics.median(gaps), min(gaps), max(gaps))
        if cap.start is not None:
            offsets = []
            for (_, line), secs in zip(lines, t):
                monitor = datetime.datetime.strptime(ba.parse_line(line)["time"], ba.TIME_FORMAT)
                offsets.append((monitor - (cap.start + datetime.timedelta(seconds=secs))).total_seconds())
            a.clock_offset_s = statistics.median(offsets)
    return a


# ---------------------------------------------------------------- report

def visible(data: bytes) -> str:
    names = {13: "\\r", 10: "\\n", 0: "\\0"}
    return "".join(chr(b) if 32 <= b < 127 else names.get(b, f"\\x{b:02x}") for b in data)


def _counter(c: Counter) -> str:
    return ", ".join(f"{k} ({n})" if len(c) > 1 else str(k) for k, n in c.most_common()) or "-"


def _lines_text(a: Analysis) -> str:
    if not a.cap.lines_seen:
        return "not visible in this capture (use serial_tap, or an FTDI adapter with Wireshark)"
    return " ".join(f"{n}={'/'.join(map(str, sorted(a.cap.lines_seen[n])))}" for n in LINE_NAMES
                    if n in a.cap.lines_seen) + f"  (from {a.cap.lines_source})"


def _seconds(x: float) -> str:
    return f"{x:+.0f} s" if abs(x) >= 1 else f"{x:+.1f} s"


def describe(label: str, a: Analysis) -> List[str]:
    cap = a.cap
    out = [f"== {label}: {cap.path}",
           f"  {len(a.lines)} complete lines, {len(a.others)} that are not; {len(cap.data)} bytes"
           + (f"; the PC opened the port at {cap.settings}" if cap.settings else "")]
    if not a.lines:
        out.append(f"  No BIS line. First bytes: {cap.data[:32].hex(' ') or '(none)'}. "
                   "If the bytes make no sense, check the speed (9600 8N1) and the cable.")
        return out
    out.append(f"  length: {_counter(a.lengths)} · ending after the last '|': {_counter(a.endings)} · "
               f"bytes outside the lines: {len(a.outside)}"
               + (f" ({visible(a.outside[:24])})" if a.outside else ""))
    if a.period:
        med, lo, hi = a.period
        out.append(f"  one line every {med:.2f} s ({lo:.2f} to {hi:.2f})")
    if a.clock_offset_s is not None:
        out.append(f"  line clock against the PC's: {_seconds(a.clock_offset_s)}")
    out.append(f"  handshake lines the adapter sees: {_lines_text(a)}")
    out.append("  header: " + ", ".join(f"{k} {'/'.join(sorted(v))}" for k, v in a.header.items()))
    out.append(f"  first line: {visible(a.lines[0][1])}")
    return out


def differences(real: Analysis, ours: Analysis) -> Tuple[List[str], List[str]]:
    """(differences in form, things that could not be compared)."""
    diffs, unknown = [], []

    def both(what: str, x: str, y: str) -> None:
        diffs.append(f"{what}: BIS {x} · Pi {y}")

    if set(real.lengths) != set(ours.lengths):
        both("line length", _counter(real.lengths), _counter(ours.lengths))
    if set(real.endings) != set(ours.endings):
        both("line ending", _counter(real.endings), _counter(ours.endings))
    if bool(real.outside) != bool(ours.outside):
        both("bytes outside the lines", f"{len(real.outside)} ({real.outside[:16].hex(' ')})",
             f"{len(ours.outside)} ({ours.outside[:16].hex(' ')})")
    for name in FIELD_NAMES:
        extra = ours.shapes[name] - real.shapes[name]
        if extra and real.shapes[name]:
            both(f"field {name}", " | ".join(sorted(real.shapes[name])), " | ".join(sorted(ours.shapes[name])))
    for name in ba.HEADER_NAMES:
        if ours.header[name] - real.header[name]:
            both(f"header {name}", "/".join(sorted(real.header[name])), "/".join(sorted(ours.header[name])))
    if real.period and ours.period:
        if abs(real.period[0] - ours.period[0]) > PERIOD_TOLERANCE_S:
            both("one line every", f"{real.period[0]:.2f} s", f"{ours.period[0]:.2f} s")
    else:
        unknown.append("how often the lines come (needs the time of each line: .pcapng or _timeline.csv)")
    if real.clock_offset_s is not None and ours.clock_offset_s is not None:
        if abs(real.clock_offset_s - ours.clock_offset_s) > CLOCK_TOLERANCE_S:
            both("line clock against the PC's", _seconds(real.clock_offset_s), _seconds(ours.clock_offset_s))
    else:
        unknown.append("the line clock (needs a .pcapng, or a _timeline.csv with its _summary.json)")
    if real.cap.lines_seen and ours.cap.lines_seen:
        for n in LINE_NAMES:
            r, o = real.cap.lines_seen.get(n, set()), ours.cap.lines_seen.get(n, set())
            if r and o and r != o:
                both(f"handshake line {n}", "/".join(map(str, sorted(r))), "/".join(map(str, sorted(o))))
    else:
        unknown.append("the handshake lines CTS, DSR and DCD (capture with serial_tap, or Wireshark with an FTDI adapter)")
    return diffs, unknown


def values_table(real: Analysis, ours: Analysis) -> List[str]:
    out = ["Values (expected to differ; BIS | Pi):"]
    for k, block in enumerate(ba.BLOCK_NAMES):
        r, o = real.summary["blocks"][k], ours.summary["blocks"][k]
        out.append(f"  {block}: " + ", ".join(f"{name} {r[name]} | {o[name]}" for name, _, _ in ba.BLOCK_FIELDS))
    return out


def report(paths: Sequence[str]) -> Tuple[str, int]:
    analyses = [analyse(load(p)) for p in paths]
    labels = ["Real BIS", "Pi (port 2)"] if len(paths) == 2 else ["Capture"]
    out: List[str] = []
    for label, a in zip(labels, analyses):
        out += describe(label, a) + [""]
    if len(analyses) == 1:
        return "\n".join(out).rstrip(), 0 if analyses[0].lines else 1
    real, ours = analyses
    if not real.lines or not ours.lines:
        out.append("Cannot compare: one of the captures has no BIS line.")
        return "\n".join(out), 1
    diffs, unknown = differences(real, ours)
    if diffs:
        out.append("Differences in form (what can make Masimo take one and not the other):")
        out += [f"  - {d}" for d in diffs]
    else:
        out.append("Same form: the same length, the same ending, the fields as wide and aligned the same way, "
                   "the same header" + (" and the same rate" if real.period and ours.period else "") + ".")
    if unknown:
        out.append("Not compared: " + "; ".join(unknown) + ".")
    out += [""] + values_table(real, ours)
    return "\n".join(out), 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Compare the real BIS's ASCII output with the Pi's port 2.")
    parser.add_argument("captures", nargs="+", metavar="CAPTURE",
                        help="real BIS and Pi (Wireshark .pcapng, serial_tap _timeline.csv or .bin); just one, "
                             "to describe it")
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
