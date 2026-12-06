"""
BIS ASCII output (new Medtronic model, the format Masimo reads): parse lines and
build them from the binary processed values.

One line every 5 s at 9600 8N1, 329 bytes:
  "MM/DD/YYYY HH:MM:SS|" (monitor clock), then 34 fields of 8 characters, each
  followed by "|", then CR LF NUL. Numbers are right-aligned, words left-aligned.

  fields 1-7    DSC, PIC, filters, alarm, low limit, high limit, silenced
                (names are hypotheses; on our monitor always 10, 27, On, None,
                Off, Off, No)
  fields 8-16   block for channel 1
  fields 17-25  block for channel 2
  fields 26-34  block for both channels combined (what the screen shows)

  each block: SR, SEF, BISBIT, BIS, TOTPOW, EMG, SQI, impedance, artifact flags

Each ASCII block is the binary block in the same position of a type 0x34 frame
(bis_binary.PROCESSED_FIELDS), without the binary's two unknown fields:
  - values in tenths (SR, BIS, SQI) printed with one decimal;
  - values in hundredths (SEF, TOTPOW, EMG) rounded to one decimal (half away
    from zero; the monitor's rounding is not confirmed);
  - 0x8000 (no data) printed as 0.0, as channel 2 shows;
  - BISBIT as 4 hex digits, artifact flags as 8 hex digits, impedance as an integer.
Screen-confirmed: SEF, BIS and EMG positions. SR, BISBIT, impedance and flags
come from the field order and are not confirmed against the binary.

The CLI summarises an ASCII capture (a serial_tap .bin or _timeline.csv): line
length and ending, period, header values, the range of every field, and whether
every line is rebuilt byte for byte by this module's formatter. Use it on a real
BIS capture and on a capture of the bridge's port 2 to compare them.

Usage:
  python -m src.protocols.bis_ascii dumps/ascii2_BIS.bin
  python -m src.protocols.bis_ascii dumps/ascii2_timeline.csv
"""
import argparse
import bisect
import csv
import datetime
import os
import statistics
import sys
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from src.protocols.bis_binary import NO_DATA

LINE_END = b"\r\n\x00"
WIDTH = 8
TIME_FORMAT = "%m/%d/%Y %H:%M:%S"
HEADER_NAMES = ("dsc", "pic", "filters", "alarm", "low_limit", "high_limit", "silenced")
HEADER_DEFAULTS = ("10", "27", "On", "None", "Off", "Off", "No")       # as our monitor sends them
BLOCK_NAMES = ("ch1", "ch2", "comb")
# ASCII field, binary field (bis_binary.PROCESSED_FIELDS), how it is printed
BLOCK_FIELDS = (
    ("sr", "sr?", "tenths"),
    ("sef", "sef", "hundredths"),
    ("bisbit", "bisbit?", "hex4"),
    ("bis", "bis", "tenths"),
    ("totpow", "totpow", "hundredths"),
    ("emg", "emg", "hundredths"),
    ("sqi", "sqi", "tenths"),
    ("imped", "imped?", "int"),
    ("artf", "artf?", "hex8"),
)
FIELDS_PER_LINE = len(HEADER_NAMES) + 3 * len(BLOCK_FIELDS)        # 34


def _tenths(tenths: int) -> str:
    sign = "-" if tenths < 0 else ""
    a = abs(tenths)
    return f"{sign}{a // 10}.{a % 10}"


def format_value(value: int, kind: str) -> str:
    if kind in ("tenths", "hundredths") and value == NO_DATA:
        return "0.0"
    if kind == "tenths":
        return _tenths(value)
    if kind == "hundredths":
        tenths = (abs(value) + 5) // 10
        return _tenths(-tenths if value < 0 else tenths)
    if kind == "hex4":
        return f"{value & 0xFFFF:04x}"
    if kind == "hex8":
        return f"{value & 0xFFFFFFFF:08x}"
    return str(value)


def _cell(text: str, right: bool) -> str:
    return (text.rjust(WIDTH) if right else text.ljust(WIDTH))[:WIDTH] + "|"


def build_line(blocks: Sequence[Dict[str, int]], when: datetime.datetime,
               header: Sequence[str] = HEADER_DEFAULTS) -> bytes:
    """The ASCII line for the three raw binary blocks (bis_binary.processed_raw)."""
    out = when.strftime(TIME_FORMAT) + "|"
    for value in header:
        out += _cell(value, value.lstrip("-").isdigit())
    for block in blocks:
        for _, binary, kind in BLOCK_FIELDS:
            out += _cell(format_value(block[binary], kind), True)
    return out.encode("ascii") + LINE_END


# ---------------------------------------------------------------- parsing real lines

def parse_line(line: bytes) -> Optional[Dict]:
    """Time, header and the three blocks of one line, as text; None if it is not one."""
    text = line.rstrip(b"\r\n\x00").lstrip(b"\x00").decode("ascii", "replace")
    parts = text.split("|")
    if len(parts) != FIELDS_PER_LINE + 2 or parts[-1] != "":
        return None
    try:
        datetime.datetime.strptime(parts[0], TIME_FORMAT)
    except ValueError:
        return None
    fields = [p.strip() for p in parts[1:-1]]
    header = dict(zip(HEADER_NAMES, fields[:len(HEADER_NAMES)]))
    blocks = []
    for k in range(3):
        start = len(HEADER_NAMES) + k * len(BLOCK_FIELDS)
        blocks.append(dict(zip((a for a, _, _ in BLOCK_FIELDS), fields[start:start + len(BLOCK_FIELDS)])))
    return {"time": parts[0], "header": header, "blocks": blocks}


def raw_from_text(block: Dict[str, str]) -> Dict[str, int]:
    """Binary raw values that print as this ASCII block (0.0 is taken as 0, not 0x8000)."""
    raw = {}
    for ascii_name, binary, kind in BLOCK_FIELDS:
        text = block[ascii_name]
        if kind == "tenths":
            raw[binary] = round(float(text) * 10)
        elif kind == "hundredths":
            raw[binary] = round(float(text) * 100)
        elif kind in ("hex4", "hex8"):
            raw[binary] = int(text, 16)
        else:
            raw[binary] = int(text)
    return raw


def rebuild(line: bytes) -> Optional[bytes]:
    """The line as this module would build it from the values it carries."""
    parsed = parse_line(line)
    if parsed is None:
        return None
    when = datetime.datetime.strptime(parsed["time"], TIME_FORMAT)
    blocks = [raw_from_text(b) for b in parsed["blocks"]]
    return build_line(blocks, when, tuple(parsed["header"].values()))


def split_lines(data: bytes) -> List[Tuple[int, bytes]]:
    """(offset, line) for every complete line, ending included. A NUL that
    follows CR LF belongs to the line before it."""
    out, start = [], 0
    while True:
        i = data.find(b"\r\n", start)
        if i < 0:
            break
        end = i + 2
        while end < len(data) and data[end] == 0:
            end += 1
        out.append((start, data[start:end]))
        start = end
    return out


def load_capture(path: str) -> Tuple[bytes, Optional[List[Tuple[int, float]]]]:
    """Bytes of a serial_tap .bin, or of the busiest port of a _timeline.csv with times."""
    if not path.lower().endswith(".csv"):
        with open(path, "rb") as f:
            return f.read(), None
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["dir"] not in ("CTRL", "EVENT") and r["hex"]]
    busiest = Counter(r["dir"] for r in rows).most_common(1)
    stream, times = bytearray(), []
    for r in rows:
        if busiest and r["dir"] == busiest[0][0]:
            times.append((len(stream), float(r["t_rel_s"])))
            stream += bytes.fromhex(r["hex"])
    return bytes(stream), times


def summarise(data: bytes, times: Optional[List[Tuple[int, float]]] = None) -> Dict:
    lines = split_lines(data)
    complete = [(o, l) for o, l in lines if parse_line(l) is not None]   # drops a cut first line
    parsed = [parse_line(l) for _, l in complete]
    result = {"lines": len(complete), "other_lines": len(lines) - len(complete),
              "lengths": dict(Counter(len(l) for _, l in complete)),
              "endings": dict(Counter(l[l.rfind(b"|") + 1:].hex(" ") for _, l in complete)),
              "rebuilt": sum(rebuild(l) == l for _, l in complete)}
    if times and len(complete) > 1:
        starts = [o for o, _ in times]
        t = [times[bisect.bisect_right(starts, o) - 1][1] for o, _ in complete]
        gaps = [b - a for a, b in zip(t, t[1:])]
        result["period_s"] = round(statistics.median(gaps), 3)
    if parsed:
        result["header"] = {name: sorted({p["header"][name] for p in parsed}) for name in HEADER_NAMES}
        ranges = []
        for k in range(3):
            block = {}
            for name, _, kind in BLOCK_FIELDS:
                values = [p["blocks"][k][name] for p in parsed]
                if kind in ("hex4", "hex8"):
                    block[name] = " ".join(sorted(set(values)))
                else:
                    nums = [float(v) for v in values]
                    lo, hi = min(nums), max(nums)
                    block[name] = f"{lo:g}" if lo == hi else f"{lo:g}..{hi:g}"
            ranges.append(block)
        result["blocks"] = ranges
        result["first_time"], result["last_time"] = parsed[0]["time"], parsed[-1]["time"]
    return result


def format_summary(s: Dict) -> str:
    out = [f"Lines: {s['lines']} ({s['other_lines']} other), lengths {s['lengths']}, "
           f"endings after the last '|': {s['endings']}"]
    if "period_s" in s:
        out.append(f"One line every {s['period_s']} s")
    if s["lines"]:
        out.append(f"Monitor clock: {s['first_time']} .. {s['last_time']}")
        out.append("Header: " + ", ".join(f"{k} {'/'.join(v)}" for k, v in s["header"].items()))
        out.append("Fields (ch1 | ch2 | combined):")
        for name, _, _ in BLOCK_FIELDS:
            out.append(f"  {name:<7} " + " | ".join(b[name] for b in s["blocks"]))
        out.append(f"Format check: {s['rebuilt']}/{s['lines']} lines rebuilt byte for byte by bis_ascii")
    return "\n".join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Summarise a BIS ASCII capture and check its format.")
    parser.add_argument("input", help="serial_tap .bin or _timeline.csv of the ASCII output")
    args = parser.parse_args(argv)
    if not os.path.isfile(args.input):
        print(f"Error: {args.input} does not exist.")
        return 1
    data, times = load_capture(args.input)
    summary = summarise(data, times)
    print(format_summary(summary))
    return 0 if summary["lines"] else 1


if __name__ == "__main__":
    sys.exit(main())
