import csv
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.protocols import bis_binary as bb


def frame(seq, mtype, data, checksum="sum16", start=2):
    payload = struct.pack("<IIHH", 0, mtype, seq, len(data)) + data
    body = bb.SYNC + struct.pack("<HHH", seq, len(payload), 1) + payload
    value = bb.ALGORITHMS[checksum](body[start:])
    return body + struct.pack("<H", value)


def eeg_frame(seq, k0, checksum="sum16"):
    samples = []
    for k in range(k0, k0 + 16):
        samples += [-2720 + (k % 3), int(500 * math.sin(2 * math.pi * 10 * k / 128))]
    return frame(seq, 0x32, struct.pack("<HH", 2, 128) + struct.pack("<32h", *samples), checksum)


def processed_frame(seq, bis, checksum="sum16"):
    data = struct.pack("<60h", 269, 263, bis, *([0] * 57))
    return frame(seq, 0x34, data, checksum)


def session(seconds=3, checksum="sum16"):
    """8 EEG frames per second and 1 processed frame per second, as in the capture."""
    chunks = []
    for s in range(seconds):
        for k in range(8):
            chunks.append((s + k * 0.125, eeg_frame(2499 + s * 8 + k, (s * 8 + k) * 16, checksum)))
        chunks.append((s + 0.9, processed_frame(314 + s, 900 + s, checksum)))
    return sorted(chunks)


class TestBisBinary(unittest.TestCase):

    def test_frames_checksum_types_and_waveform(self):
        stream = b"\x01\x00\x5f\xf5" + b"".join(c for _, c in session())   # partial frame at the start
        result = bb.decode(stream)
        self.assertEqual(len(result["frames"]), 27)
        self.assertEqual(result["skipped"], 4)
        self.assertEqual(result["checksum"]["algorithm"], "sum16")
        self.assertEqual((result["checksum"]["start"], result["checksum"]["ok"]), (2, 27))
        eeg = result["types"]["0x32"]
        self.assertEqual(eeg["frames"], 24)
        self.assertEqual(eeg["sizes"], {90: 24})
        self.assertEqual(eeg["seq_gaps"], 0)
        self.assertEqual(eeg["waveform"]["channels"], 2)
        self.assertEqual(eeg["waveform"]["rate_hz"], 128)
        self.assertEqual(eeg["waveform"]["samples_per_frame"], 16)
        processed = result["types"]["0x34"]
        self.assertEqual(processed["sizes"], {142: 3})
        changing = [f["offset"] for f in processed["fields"] if f["distinct"] > 1]
        self.assertEqual(changing, [4])

    def test_crc_is_found_too(self):
        stream = b"".join(c for _, c in session(2, checksum="crc16_ccitt_false"))
        cs = bb.decode(stream)["checksum"]
        self.assertEqual(cs["algorithm"], "crc16_ccitt_false")
        self.assertEqual(cs["ok"], cs["total"])

    def test_sync_bytes_inside_data_do_not_split_frames(self):
        data = struct.pack("<HH", 1, 128) + bb.SYNC * 8
        stream = frame(1, 0x32, data) + frame(2, 0x32, data)
        frames, skipped = bb.find_frames(stream)
        self.assertEqual((len(frames), skipped), (2, 0))

    def test_corrupt_frame_is_skipped(self):
        good = [c for _, c in session(1)]
        broken = good[1][:30]                      # cut short: the next sync is not where it should be
        frames, skipped = bb.find_frames(good[0] + broken + good[2])
        self.assertEqual(len(frames), 2)
        self.assertEqual(skipped, 30)

    def test_cli_from_timeline_with_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            timeline = os.path.join(tmp, "vr_timeline.csv")
            with open(timeline, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["idx", "t_rel_s", "dir", "nbytes", "hex", "ascii", "note"])
                w.writerow([0, "27.368", "CTRL", 0, "", "", "SET_LINE_CODING 57600 8N1"])
                for i, (t, data) in enumerate(session(4)):
                    w.writerow([i + 1, f"{27.4 + t:.6f}", "D2H", len(data), data.hex(" "), "", ""])
            with redirect_stdout(io.StringIO()) as out:
                rc = bb.main([timeline, "--show", "1"])
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("type 0x32: 32 frames of 90 bytes, 8.0", text)
            self.assertIn("waveform: 2 channels at 128 Hz", text)
            self.assertIn("checksum".capitalize(), text)
            prefix = os.path.join(tmp, "vr")
            with open(prefix + "_wave_32.csv", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 4 * 8 * 16)
            self.assertEqual(rows[0]["ch1"], "-2720")
            self.assertAlmostEqual(float(rows[1]["t_rel_s"]) - float(rows[0]["t_rel_s"]), 1 / 128, places=5)
            with open(prefix + "_fields_34.csv", newline="") as f:
                self.assertEqual(next(csv.reader(f))[:4], ["t_rel_s", "seq", "o0", "o2"])
            with open(prefix + "_decoded.json") as f:
                self.assertEqual(json.load(f)["frames"], 36)

    def test_missing_input(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(bb.main(["nope_timeline.csv"]), 1)
        self.assertIn("does not exist", out.getvalue())


if __name__ == "__main__":
    unittest.main()
