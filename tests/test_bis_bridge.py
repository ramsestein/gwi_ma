import csv
import datetime
import io
import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

import serial

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from pty_link import PtyPort
from test_bis_binary import eeg_frame, frame
from src.acquisition.serial_tap import PortSpec
from src.analysis import vital_correlator as vc
from src.bridge import bis_bridge as bb
from src.protocols import bis_ascii


def block(sef, bis, totpow, emg, sqi, imped=10):
    return struct.pack("<8hhHI", 0, sef, 0x00db, bis, 0, 0, totpow, emg, sqi, imped, 0)


def values_frame(seq, bis=895):
    empty = struct.pack("<8hhHI", *([-32768] * 8), 0, 0, 0)
    data = bytes(48) + block(1980, bis, 6390, 4640, 214) + empty + block(1980, bis, 6390, 4640, 214, 0)
    return frame(seq, 0x34, data)


def stream(seconds=2):
    """8 EEG frames and 1 values frame per second, as the monitor sends them."""
    frames = []
    for s in range(seconds):
        frames += [eeg_frame(100 + s * 8 + k, (s * 8 + k) * 16) for k in range(8)]
        frames.append(values_frame(10 + s, 895 + s))
    return frames


def corrupt(raw: bytes) -> bytes:
    return raw[:20] + bytes([raw[20] ^ 0xFF]) + raw[21:]


class FakeSerial:
    def __init__(self, chunks=(), fail_reads=0):
        self.chunks = list(chunks)
        self.fail_reads = fail_reads
        self.written = bytearray()
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, n):
        if self.fail_reads:
            self.fail_reads -= 1
            raise serial.SerialException("ClearCommError failed (device unplugged)")
        return self.chunks.pop(0) if self.chunks else b""

    def write(self, data):
        self.written += data

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TestFrameReader(unittest.TestCase):

    def test_any_split_gives_the_same_frames(self):
        frames = stream(2)
        data = b"".join(frames)
        for size in (1, 2, 3, 7, 90, 1000):
            reader = bb.FrameReader()
            got = []
            for i in range(0, len(data), size):
                got += reader.feed(data[i:i + size])
            self.assertEqual([f.raw for f in got], frames, f"chunks of {size}")
            self.assertEqual((reader.bad_checksum, reader.skipped), (0, 0))
            self.assertEqual(got[1].offset, len(frames[0]))

    def test_starts_mid_frame_and_drops_corrupt_frames(self):
        frames = stream(1)
        data = frames[0][37:] + frames[1] + corrupt(frames[2]) + b"".join(frames[3:])
        reader = bb.FrameReader()
        got = reader.feed(data)
        self.assertEqual([f.raw for f in got], [frames[1]] + frames[3:])
        self.assertEqual(reader.bad_checksum, 1)
        self.assertEqual(reader.skipped, len(frames[0]) - 37 + len(frames[2]))

    def test_false_sync_with_a_huge_length_does_not_hold_frames(self):
        frames = stream(1)
        reader = bb.FrameReader()
        got = reader.feed(b"\xba\xab\x00\x00\xff\xff" + frames[0])
        self.assertEqual([f.raw for f in got], [frames[0]])

    def test_sync_split_between_reads(self):
        frames = stream(1)
        reader = bb.FrameReader()
        self.assertEqual(reader.feed(b"\x00\x11" + frames[0][:1]), [])
        self.assertEqual([f.raw for f in reader.feed(frames[0][1:])], [frames[0]])


class TestPort(unittest.TestCase):

    def test_reopens_after_failures_and_reports_once(self):
        clock, lines, opened = Clock(), [], []
        fake = FakeSerial([b"abc"])

        def opener(spec):
            opened.append(clock.now)
            if len(opened) < 3:
                raise serial.SerialException("could not open port 'COM3': FileNotFoundError")
            return fake
        port = bb.Port("port 1", PortSpec("BIS", "COM3", 57600), opener=opener, retry_s=2, clock=clock,
                       report=lines.append)
        for t in (0, 1, 2, 3, 4):
            clock.now = t
            data = port.read()
        self.assertEqual(opened, [0, 2, 4])
        self.assertEqual(data, b"abc")
        self.assertEqual(sum("cannot open" in line for line in lines), 1)
        self.assertEqual(port.reopens, 1)

    def test_unplugged_while_reading(self):
        clock, lines = Clock(), []
        fakes = [FakeSerial(fail_reads=1), FakeSerial([b"again"])]
        port = bb.Port("port 1", PortSpec("BIS", "COM3", 57600), opener=lambda spec: fakes.pop(0),
                       retry_s=2, clock=clock, report=lines.append)
        self.assertEqual(port.read(), b"")
        self.assertFalse(port.is_open)
        clock.now = 2
        self.assertEqual(port.read(), b"again")
        self.assertIn("read failed", " ".join(lines))

    def test_write_timeout_keeps_the_port(self):
        fake = FakeSerial()

        def timeout(data):
            raise serial.SerialTimeoutException("Write timeout")
        fake.write = timeout
        port = bb.Port("port 3", PortSpec("R", "COM4", 57600), opener=lambda spec: fake, report=lambda l: None)
        self.assertFalse(port.write(b"x"))
        self.assertTrue(port.is_open)


class TestBridge(unittest.TestCase):

    def test_forwards_good_frames_and_keeps_the_latest_values(self):
        clock = Clock()
        frames = stream(2)
        bis_serial = FakeSerial([b"".join(frames[:5]), corrupt(frames[5]), b"".join(frames[6:])])
        out = FakeSerial()
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: bis_serial, report=lambda l: None)
        research = bb.Output(bb.Port("3", PortSpec("R", "COM4", 57600), opener=lambda s: out,
                                     report=lambda l: None))
        bridge = bb.Bridge(bis, research, clock=clock, report=lambda l: None)
        for _ in range(3):
            clock.now += 1
            bridge.step()
        research.pump()
        good = frames[:5] + frames[6:]
        self.assertEqual(bytes(out.written), b"".join(good))
        self.assertEqual(bis_serial.written, b"")                  # nothing is ever sent to the BIS
        self.assertEqual((research.sent, bridge.reader.bad_checksum), (len(good), 1))
        self.assertEqual(bridge.latest["bis"], 89.6)
        self.assertIsNone(bridge.latest_blocks[1]["bis"])
        line = bridge.status_line()
        self.assertIn("BIS 89.6  SQI 21.4  EMG 46.4  SEF 19.8  SR? 0.0", line)
        self.assertIn("in 575 B/s, EEG 5.0/s, values 0.7/s", line)
        self.assertIn("port 3 open: 17 sent", line)
        clock.now += 10
        self.assertIn("no frames from the BIS for", bridge.status_line())

    def test_ascii_line_every_period_and_none_while_silent(self):
        clock = Clock()
        frames = stream(1)
        bis_serial = FakeSerial([b"".join(frames), values_frame(20, 897)])
        out = FakeSerial()
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: bis_serial, report=lambda l: None)
        masimo = bb.Output(bb.Port("2", PortSpec("M", "COM4", 9600), opener=lambda s: out, report=lambda l: None))
        bridge = bb.Bridge(bis, masimo=masimo, clock=clock, report=lambda l: None,
                           wallclock=lambda: datetime.datetime(2026, 1, 1, 0, 30, 20))
        for t in (1, 4.9):                         # values frames at 1 s and 4.9 s
            clock.now = t
            bridge.step()
        masimo.pump()
        self.assertEqual(out.written, b"")         # first line at 5 s
        clock.now = 5.0
        bridge.step()
        masimo.pump()
        line = bytes(out.written)
        self.assertEqual(len(line), 329)
        parsed = bis_ascii.parse_line(line)
        self.assertEqual(parsed["time"], "01/01/2026 00:30:20")
        self.assertEqual([parsed["blocks"][2][k] for k in ("sef", "bisbit", "bis", "totpow", "emg", "sqi")],
                         ["19.8", "00db", "89.7", "63.9", "46.4", "21.4"])
        self.assertEqual((parsed["blocks"][1]["bis"], parsed["blocks"][1]["bisbit"]), ("0.0", "8000"))
        self.assertTrue(line.endswith(b"|\r\n\x00"))
        clock.now = 10.0                           # no frames since 4.9 s: the BIS is silent
        bridge.step()
        masimo.pump()
        self.assertEqual(len(out.written), 329)
        self.assertEqual(bridge.lines_skipped, 1)
        self.assertIn("port 2 open: 1 lines, 1 skipped", bridge.status_line())


class TestSilence(unittest.TestCase):

    def test_hint_once_when_the_bis_sends_nothing(self):
        clock, lines = Clock(), []
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: FakeSerial(), report=lambda l: None)
        bridge = bb.Bridge(bis, clock=clock, report=lines.append)
        for t in (1, 9, 11, 30):
            clock.now = t
            bridge.step()
            bridge.check_silence()
        self.assertEqual(len(lines), 1)
        self.assertIn("not a single byte from the BIS in 11 s", lines[0])


class TestBridgeOnPty(unittest.TestCase):

    def setUp(self):
        self.bis = PtyPort()
        self.research = PtyPort()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.bis.close()
        self.research.close()
        self.tmp.cleanup()

    def run_bridge(self, args, feed):
        def writer():
            time.sleep(0.4)                       # after the bridge has opened the port
            for raw in feed:
                self.bis.write(raw)
                time.sleep(0.005)
        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        with redirect_stdout(io.StringIO()) as out:
            rc = bb.main(args)
        thread.join(timeout=2)
        return rc, out.getvalue()

    def test_end_to_end_with_recording(self):
        frames = stream(2)
        feed = frames[:3] + [corrupt(frames[3])] + frames[4:]
        good = frames[:3] + frames[4:]
        prefix = os.path.join(self.tmp.name, "bridge1")
        before = time.time()
        rc, text = self.run_bridge(["--bis", self.bis.path, "--research", self.research.path,
                                    "--record", prefix, "--seconds", "1.5", "--status", "1"], feed)
        self.assertEqual(rc, 0, text)
        self.assertEqual(self.research.read_until(len(b"".join(good))), b"".join(good))
        self.assertEqual(self.bis.read(timeout=0.2), b"")         # nothing was sent to the BIS
        self.assertIn("BIS 89.6", text)
        self.assertIn("1 with a bad checksum", text)
        self.assertIn(f"Port 3: {len(good)} frames sent", text)

        loaded = vc.load_frames(prefix + "_frames.csv")
        self.assertEqual([f.raw for f in loaded], good)
        self.assertTrue(all(0.3 < f.t < 1.5 for f in loaded))
        t0 = vc.capture_t0(prefix + "_summary.json")
        self.assertAlmostEqual(t0, before, delta=0.5)
        with open(prefix + "_summary.json") as f:
            summary = json.load(f)
        self.assertEqual(summary["types"], {"0x32": 15, "0x34": 2})
        self.assertEqual(summary["latest_values"]["bis"], 89.6)

    def test_missing_research_port_does_not_stop_the_bis(self):
        frames = stream(1)
        prefix = os.path.join(self.tmp.name, "b")
        rc, text = self.run_bridge(["--bis", self.bis.path, "--research", "/nonexistent/ttyUSB9",
                                    "--record", prefix, "--seconds", "1", "--status", "0"], frames)
        self.assertEqual(rc, 0, text)
        self.assertEqual(text.count("cannot open /nonexistent/ttyUSB9"), 1)
        with open(prefix + "_frames.csv", newline="") as f:
            self.assertEqual(len(list(csv.DictReader(f))), len(frames))
        self.assertIn(f"Port 3: 0 frames sent, {len(frames)} not sent", text)

    def test_ascii_on_port_2(self):
        masimo = PtyPort()
        try:
            feed = stream(3)
            rc, text = self.run_bridge(["--bis", self.bis.path, "--masimo", masimo.path, "--seconds", "1.6",
                                        "--ascii-period", "0.5", "--status", "0"], feed)
            self.assertEqual(rc, 0, text)
            data = masimo.read_until(329 * 2)
        finally:
            masimo.close()
        lines = bis_ascii.split_lines(data)
        self.assertGreaterEqual(len(lines), 2, text)
        for _, line in lines:
            self.assertEqual(len(line), 329)
            self.assertEqual(bis_ascii.rebuild(line), line)
        self.assertIn(bis_ascii.parse_line(lines[0][1])["blocks"][0]["bis"], ("89.5", "89.6", "89.7"))
        self.assertIn("ASCII lines sent", text)

    def test_bytes_from_the_research_pc_are_reported_not_forwarded(self):
        threading.Timer(0.5, self.research.write, args=(b"\x05\x06",)).start()
        rc, text = self.run_bridge(["--bis", self.bis.path, "--research", self.research.path,
                                    "--seconds", "1", "--status", "0"], stream(1))
        self.assertEqual(rc, 0, text)
        self.assertIn("port 3 (research): received bytes (not forwarded to the BIS): 05 06", text)
        self.assertEqual(self.bis.read(timeout=0.2), b"")

    def test_same_port_twice(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(bb.main(["--bis", "COM3", "--research", "COM3"]), 2)
            self.assertEqual(bb.main(["--bis", "COM3", "--masimo", "COM4", "--research", "COM4"]), 2)
        self.assertIn("must be different", out.getvalue())


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- start request

FIRST_REQUEST_FRAME = bytes.fromhex("baab00000d0001000400000001040000000001000018 00".replace(" ", ""))
START_REQUEST = FIRST_REQUEST_FRAME + frame(1, 0x402, b"\x01\x00")      # second frame: synthetic


class FakeBis(FakeSerial):
    """Silent until it gets the start request; then acknowledges each host frame
    and streams one second of frames per read."""

    def __init__(self, request=START_REQUEST):
        super().__init__()
        self.request = request
        self.streaming = False

    def write(self, data):
        self.written += data
        if data == self.request:
            self.chunks.append(bb.ack_frame(0) + bb.ack_frame(1))
            self.streaming = True

    def read(self, n):
        if not self.chunks and self.streaming:
            self.chunks.append(b"".join(stream(1)))
        return super().read(n)


class TestStartRequest(unittest.TestCase):

    def test_ack_frames_as_the_bis_sends_them(self):
        self.assertEqual(bb.ack_frame(0).hex(" "), "ba ab 00 00 00 00 02 00 02 00")
        self.assertEqual(bb.ack_frame(1).hex(" "), "ba ab 01 00 00 00 02 00 03 00")
        self.assertEqual(sum(FIRST_REQUEST_FRAME[2:-2]) & 0xFFFF, 0x18)        # the captured frame checks

    def test_silent_bis_gets_the_request_after_1_s_and_then_streams(self):
        clock, lines = Clock(), []
        fake = FakeBis()
        out = FakeSerial()
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: fake, report=lambda l: None)
        research = bb.Output(bb.Port("3", PortSpec("R", "COM4", 57600), opener=lambda s: out,
                                     report=lambda l: None))
        bridge = bb.Bridge(bis, research, clock=clock, report=lines.append, start_request=START_REQUEST)
        clock.now = 0.0
        bridge.step()                                   # opens the port
        clock.now = 0.9
        bridge.step()
        self.assertEqual(fake.written, b"")             # not yet: VitalRecorder waits 1 s too
        clock.now = 1.0
        bridge.step()
        self.assertEqual(bytes(fake.written), START_REQUEST)
        for t in (1.1, 2.1, 3.1):
            clock.now = t
            bridge.step()
        research.pump()
        self.assertEqual(bridge.acks, 2)
        self.assertEqual(bytes(out.written), b"".join(stream(1)) * 2)   # data only, no acknowledgements
        self.assertIn("sent the start request", lines[0])
        self.assertIn("acknowledged the start request (seq 0)", lines[1])
        for t in (7, 12, 20):                           # streaming: never sent again
            clock.now = t
            bridge.step()
        self.assertEqual(bridge.start_requests, 1)

    def test_repeats_every_5_s_while_silent_and_never_with_listen_only(self):
        clock = Clock()
        fake = FakeBis(request=b"never matches")
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: fake, report=lambda l: None)
        bridge = bb.Bridge(bis, clock=clock, report=lambda l: None, start_request=START_REQUEST)
        for t in (0, 1, 2, 5.9, 6, 8, 11):
            clock.now = t
            bridge.step()
        self.assertEqual(bridge.start_requests, 3)       # at 1, 6 and 11 s
        quiet = FakeBis()
        bis = bb.Port("1", PortSpec("BIS", "COM3", 57600), opener=lambda s: quiet, report=lambda l: None)
        bridge = bb.Bridge(bis, clock=clock, report=lambda l: None, start_request=None)
        for t in range(0, 20):
            clock.now = t
            bridge.step()
        self.assertEqual(quiet.written, b"")

    def test_port_3_acknowledges_vitalrecorder(self):
        vr = FakeSerial([START_REQUEST])
        lines = []
        research = bb.Output(bb.Port("port 3 (research)", PortSpec("R", "COM4", 57600), opener=lambda s: vr,
                                     report=lambda l: None), report=lines.append,
                             responder=bb.BisAcknowledger())
        research.pump()
        self.assertEqual(bytes(vr.written), bb.ack_frame(0) + bb.ack_frame(1))
        self.assertIn("acknowledged the start request, as the BIS does", " ".join(lines))

    def test_start_request_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, "vr_arranque_H2D.bin")
            with open(good, "wb") as f:
                f.write(START_REQUEST)
            self.assertEqual(bb.load_start_request(good), START_REQUEST)
            bad = os.path.join(tmp, "bad.bin")
            with open(bad, "wb") as f:
                f.write(START_REQUEST + b"\x00")
            with self.assertRaises(ValueError):
                bb.load_start_request(bad)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(bb.main(["--bis", "COM3", "--start-request", bad]), 2)
            self.assertIn("is not a start request", out.getvalue())


class TestStartRequestOnPty(unittest.TestCase):

    def test_wakes_a_silent_bis(self):
        bis, research = PtyPort(), PtyPort()
        tmp = tempfile.TemporaryDirectory()
        try:
            request = os.path.join(tmp.name, "vr_arranque_H2D.bin")
            with open(request, "wb") as f:
                f.write(START_REQUEST)

            def silent_bis():
                got = bis.read_until(len(START_REQUEST), timeout=3)
                if got == START_REQUEST:
                    bis.write(bb.ack_frame(0) + bb.ack_frame(1))
                    for raw in stream(1):
                        bis.write(raw)
                        time.sleep(0.01)
            threading.Thread(target=silent_bis, daemon=True).start()
            with redirect_stdout(io.StringIO()) as out:
                rc = bb.main(["--bis", bis.path, "--research", research.path, "--start-request", request,
                              "--seconds", "2.5", "--status", "0"])
            text = out.getvalue()
            self.assertEqual(rc, 0, text)
            self.assertIn("sent the start request", text)
            self.assertIn("Port 1: 1 start requests sent, 2 acknowledgements received.", text)
            expected = b"".join(stream(1))
            self.assertEqual(research.read_until(len(expected)), expected)
        finally:
            bis.close()
            research.close()
            tmp.cleanup()
