import csv
import datetime
import io
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.protocols import bis_ascii as ba
from src.protocols import bis_binary as bb

# Two lines as the monitor sent them (monitor clock changed).
REAL = [
    b"01/01/2026 00:30:20|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    21.4|"
    b"    00a1|    96.9|    59.1|    44.3|    71.8|      12|00000000|     0.0|     0.0|    8000|     0.0|"
    b"     0.0|     0.0|   100.0|       8|00000008|     0.0|    21.4|    00a1|    96.9|    59.1|    44.3|"
    b"    71.8|       0|00000000|\r\n\x00",
    b"01/01/2026 00:30:25|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    21.7|"
    b"    00a1|    97.2|    58.7|    43.6|    73.1|      12|00000080|     0.0|     0.0|    8000|     0.0|"
    b"     0.0|     0.0|   100.0|       8|00000000|     0.0|    21.7|    00a1|    97.2|    58.7|    43.6|"
    b"    73.1|       0|00000080|\r\n\x00",
]
NO = -32768


def binary_block(sr, sef, bisbit, bis, totpow, emg, sqi, imped, artf):
    return struct.pack("<hhHhhhhhhHI", sr, sef, bisbit, bis, 0, 0, totpow, emg, sqi, imped, artf)


def processed_data():
    """Type 0x34 data whose blocks carry the values of the first real line."""
    return (bytes(48)
            + binary_block(0, 2140, 0x00a1, 969, 5910, 4430, 718, 12, 0)
            + binary_block(NO, NO, 0x8000, NO, NO, NO, 1000, 8, 8)
            + binary_block(0, 2140, 0x00a1, 969, 5910, 4430, 718, 0, 0))


class TestBisAscii(unittest.TestCase):

    def test_line_from_binary_matches_the_monitor(self):
        blocks = bb.processed_raw(processed_data())
        line = ba.build_line(blocks, datetime.datetime(2026, 1, 1, 0, 30, 20))
        self.assertEqual(line, REAL[0])
        self.assertEqual(len(line), 329)

    def test_rounding_and_no_data(self):
        self.assertEqual(ba.format_value(2135, "hundredths"), "21.4")
        self.assertEqual(ba.format_value(2134, "hundredths"), "21.3")
        self.assertEqual(ba.format_value(-15, "hundredths"), "-0.2")
        self.assertEqual(ba.format_value(NO, "tenths"), "0.0")
        self.assertEqual(ba.format_value(0x208, "hex8"), "00000208")
        self.assertEqual(ba.format_value(0x8000, "hex4"), "8000")

    def test_parse_and_rebuild_real_lines(self):
        for line in REAL:
            self.assertEqual(ba.rebuild(line), line)
        parsed = ba.parse_line(REAL[1])
        self.assertEqual(parsed["header"]["filters"], "On")
        self.assertEqual(parsed["blocks"][2]["bis"], "97.2")
        self.assertEqual(parsed["blocks"][1]["bisbit"], "8000")
        self.assertIsNone(ba.parse_line(b"garbage|\r\n"))

    def test_summary_of_a_capture_that_starts_mid_line(self):
        data = REAL[1][150:] + REAL[0] + REAL[1] + REAL[0][:40]
        with tempfile.TemporaryDirectory() as tmp:
            timeline = os.path.join(tmp, "a_timeline.csv")
            with open(timeline, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["idx", "t_rel_s", "dir", "nbytes", "hex", "ascii", "note"])
                offset, t = 0, 0.0
                for chunk in (REAL[1][150:], REAL[0], REAL[1], REAL[0][:40]):
                    w.writerow([0, f"{t:.3f}", "BIS", len(chunk), chunk.hex(" "), "", ""])
                    t += 5.0
                w.writerow([0, "21.0", "EVENT", 0, "", "", "sensor off"])
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(ba.main([timeline]), 0)
        text = out.getvalue()
        self.assertIn("Lines: 2 (1 other), lengths {329: 2}, endings after the last '|': {'0d 0a 00': 2}", text)
        self.assertIn("One line every 5.0 s", text)
        self.assertIn("bis     96.9..97.2 | 0 | 96.9..97.2", text)
        self.assertIn("artf    00000000 00000080 | 00000000 00000008 | 00000000 00000080", text)
        self.assertIn("Format check: 2/2 lines rebuilt byte for byte", text)
        summary = ba.summarise(data)
        self.assertEqual(summary["lines"], 2)


if __name__ == "__main__":
    unittest.main()
