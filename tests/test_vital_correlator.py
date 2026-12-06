import importlib.util
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from test_bis_binary import frame
from src.protocols import bis_binary as bb

HAS_VITALDB = importlib.util.find_spec("vitaldb") is not None
T0 = 1765062000.0            # absolute start of the synthetic capture
SCALE = 0.05                 # microvolts per count in the synthetic recording


NOISE = np.random.default_rng(5).normal(scale=150, size=(128 * 120, 2))


def eeg_value(n):
    """Two channels in counts: a slow and a faster wave plus noise, so no shift but
    the right one lines them up (pure sines would repeat every second)."""
    return (int(800 * math.sin(2 * math.pi * 3 * n / 128) + NOISE[n, 0]),
            int(400 * math.sin(2 * math.pi * 11 * n / 128 + 1) + NOISE[n, 1]))


def bis_at(s):
    return 95.0 - 0.7 * s - (s % 3) * 0.1


def sqi_at(s):
    return float(20 + 3 * s)


def build(tmp, seconds=30, vital_range=None):
    """A decoded capture (frames.csv + summary.json) and the matching .vital,
    recorded over the seconds in `vital_range` (default: the whole capture)."""
    import vitaldb
    chunks, n = [], 0
    for s in range(seconds):
        for k in range(8):
            samples = [v for i in range(16) for v in eeg_value(n + i)]
            data = struct.pack("<HH", 2, 128) + struct.pack("<32h", *samples)
            chunks.append((s + k * 0.125, frame((s * 8 + k) & 0xFFFF, 0x32, data)))
            n += 16
        data = struct.pack("<hhhh", 269, 263, round(bis_at(s) * 10), int(sqi_at(s))) + bytes(112)
        chunks.append((s + 0.9, frame(314 + s, 0x34, data)))
    chunks.sort()
    stream, times = bytearray(), []
    for t, data in chunks:
        times.append((len(stream), t))
        stream += data
    prefix = os.path.join(tmp, "cap")
    bb.write_outputs(bb.decode(bytes(stream), times), prefix)
    with open(prefix + "_summary.json", "w") as f:
        json.dump({"t0": T0}, f)

    vf = vitaldb.VitalFile()
    secs = range(*(vital_range or (0, seconds)))
    eeg = np.array([eeg_value(i) for i in range(seconds * 128)], dtype=float) * SCALE
    vf.add_track("BIS/EEG1_WAV", [{"dt": T0 + s, "val": eeg[s * 128:(s + 1) * 128, 1].astype(np.float32)}
                                  for s in secs], srate=128, unit="uV")
    vf.add_track("BIS/EEG2_WAV", [{"dt": T0 + s, "val": eeg[s * 128:(s + 1) * 128, 0].astype(np.float32)}
                                  for s in secs], srate=128, unit="uV")
    vf.add_track("BIS/BIS", [{"dt": T0 + s + 0.9, "val": bis_at(s)} for s in secs])
    vf.add_track("BIS/SQI", [{"dt": T0 + s + 0.9, "val": sqi_at(s)} for s in secs])
    for name in ("BIS/BIS", "BIS/SQI"):
        vf.trks[name].srate = 1.0           # as in real VitalRecorder files: numeric tracks with a rate
    os.makedirs(os.path.join(tmp, "recordings"))
    vf.to_vital(os.path.join(tmp, "recordings", "session.vital"))
    other = vitaldb.VitalFile()
    other.add_track("BIS/BIS", [{"dt": T0 - 9000 + s, "val": 50.0} for s in range(5)])
    other.to_vital(os.path.join(tmp, "recordings", "earlier.vital"))
    return prefix


@unittest.skipUnless(HAS_VITALDB, "vitaldb not installed")
class TestVitalCorrelator(unittest.TestCase):

    def test_finds_eeg_scale_and_numeric_fields(self):
        from src.analysis import vital_correlator as vc
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp)
            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([prefix, os.path.join(tmp, "recordings")])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertIn("Vital:   session.vital", out.getvalue())
            with open(prefix + "_correlation.json") as f:
                result = json.load(f)

        best = {}
        for e in result["eeg"]:
            if e["track"] not in best or abs(e["r"]) > abs(best[e["track"]]["r"]):
                best[e["track"]] = e
        self.assertEqual(best["BIS/EEG1_WAV"]["channel"], 2)
        self.assertEqual(best["BIS/EEG2_WAV"]["channel"], 1)
        for e in best.values():
            self.assertGreater(e["r"], 0.999)
            self.assertAlmostEqual(e["scale"], SCALE, places=4)

        bis = result["numeric"]["BIS/BIS"][0]
        self.assertEqual((bis["type"], bis["offset"], bis["reading"], bis["scale"], bis["lag"]),
                         ("0x34", 4, "i16", 0.1, 0))
        self.assertEqual(bis["match"], 1.0)
        sqi = result["numeric"]["BIS/SQI"][0]
        self.assertEqual((sqi["offset"], sqi["scale"], sqi["match"]), (6, 1, 1.0))

    def test_no_overlapping_vital(self):
        from src.analysis import vital_correlator as vc
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp, seconds=12)
            os.remove(os.path.join(tmp, "recordings", "session.vital"))
            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([prefix, os.path.join(tmp, "recordings")])
        self.assertEqual(rc, 1)
        self.assertIn("No .vital overlaps the capture", out.getvalue())
        self.assertIn("earlier.vital", out.getvalue())
        self.assertIn("this PC's clock", out.getvalue())

    def test_subfolders_and_unreadable_files(self):
        from src.analysis import vital_correlator as vc
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp, seconds=12)
            rec = os.path.join(tmp, "recordings")
            os.makedirs(os.path.join(rec, "261206"))
            os.replace(os.path.join(rec, "session.vital"), os.path.join(rec, "261206", "session.vital"))
            with open(os.path.join(rec, "broken.vital"), "wb") as f:
                f.write(b"not a vital file")
            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([prefix, rec])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertIn("Could not read", out.getvalue())
            self.assertIn("broken.vital", out.getvalue())

    def test_empty_folder(self):
        from src.analysis import vital_correlator as vc
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp, seconds=12)
            empty = os.path.join(tmp, "empty")
            os.makedirs(empty)
            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([prefix, empty])
        self.assertEqual(rc, 1)
        self.assertIn("No readable .vital file", out.getvalue())

    def test_straight_from_pcapng_and_stale_decodes(self):
        from src.analysis import vital_correlator as vc
        import test_usbpcap_conversation as tu
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp, seconds=20)                    # writes the .vital and a decode
            # The same frames inside a USBPcap capture from a Prolific adapter, with absolute times.
            descriptor = bytes([18, 1, 0x10, 0x01, 0, 0, 0, 64]) + struct.pack("<HH", 0x067B, 0x23A3) + bytes(6)
            pkts = tu.control(1, 3, 5, T0 - 1, tu.setup_packet(0x80, 0x06, 0x0100, 0, 18), in_data=descriptor)
            frames = vc.load_frames(prefix + "_frames.csv")
            for i, fr in enumerate(frames):
                pkts += tu.bulk_in(10 + i, 3, 5, T0 + fr.t, fr.raw)
            pcap = os.path.join(tmp, "cap.pcapng")
            with open(pcap, "wb") as f:
                f.write(tu.pcapng(pkts))

            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([pcap, os.path.join(tmp, "recordings")])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertIn("Decoding", out.getvalue())
            with open(os.path.join(tmp, "cap_correlation.json")) as f:
                bis = json.load(f)["numeric"]["BIS/BIS"][0]
            self.assertEqual((bis["offset"], bis["match"]), (4, 1.0))

            # Given the prefix, a .pcapng saved after the decode wins over the stale decode.
            os.utime(pcap, (os.path.getmtime(prefix + "_frames.csv") + 60,) * 2)
            self.assertEqual(vc.find_newer_capture(prefix), pcap)

    def test_lag_search(self):
        from src.analysis import vital_correlator as vc
        rng = np.random.default_rng(0)
        signal = rng.normal(size=500)
        reference = np.concatenate([rng.normal(size=137), 3 * signal + 2, rng.normal(size=80)])
        fit = vc.fit_channel(reference, signal)
        self.assertEqual(fit["lag_samples"], 137)
        self.assertAlmostEqual(fit["scale"], 3, places=6)
        self.assertAlmostEqual(fit["r"], 1.0, places=4)

    def test_recording_inside_a_longer_capture(self):
        from src.analysis import vital_correlator as vc
        rng = np.random.default_rng(1)
        capture = rng.normal(size=3000)
        recording = 0.05 * capture[700:2200] + 1          # starts 700 samples after the capture
        fit = vc.fit_channel(recording, capture, min_overlap=500)
        self.assertEqual(fit["lag_samples"], -700)
        self.assertEqual(fit["samples"], 1500)
        self.assertAlmostEqual(fit["scale"], 0.05, places=6)
        self.assertAlmostEqual(fit["r"], 1.0, places=4)

    def test_constant_track_gives_no_fit_and_no_warning(self):
        from src.analysis import vital_correlator as vc
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            fit = vc.fit_channel(np.zeros(400), np.random.default_rng(2).normal(size=400))
        self.assertTrue(math.isnan(fit["r"]))

    def test_real_layout_vital_shorter_than_capture(self):
        """Like the real session: the .vital starts 5 s after the capture and ends 10 s before it."""
        from src.analysis import vital_correlator as vc
        with tempfile.TemporaryDirectory() as tmp:
            prefix = build(tmp, seconds=40, vital_range=(5, 30))
            with redirect_stdout(io.StringIO()) as out:
                rc = vc.main([prefix, os.path.join(tmp, "recordings")])
            self.assertEqual(rc, 0, out.getvalue())
            with open(prefix + "_correlation.json") as f:
                result = json.load(f)
        eeg1 = max((e for e in result["eeg"] if e["track"] == "BIS/EEG1_WAV"), key=lambda e: e["r"])
        self.assertEqual(eeg1["channel"], 2)
        self.assertGreater(eeg1["r"], 0.999)
        self.assertAlmostEqual(eeg1["clock_offset_s"], 0.0, places=2)
        self.assertNotIn("BIS/BIS", {e["track"] for e in result["eeg"]})
        bis = result["numeric"]["BIS/BIS"][0]
        self.assertEqual((bis["offset"], bis["match"], bis["n"]), (4, 1.0, 25))


if __name__ == "__main__":
    unittest.main()
