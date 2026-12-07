import io
import os
import sys
import threading
import time
import unittest
from contextlib import redirect_stdout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from pty_link import LoopbackPlug, NullModem, PtyPort
from test_bis_bridge import START_REQUEST
from src.bridge import bis_simulator as sim
from src.bridge import cli
from src.bridge.bis_bridge import FrameReader
from src.protocols.bis_binary import ack_frame, is_ack, processed_values, waveform_samples

# A real 0x34 frame from the monitor without a sensor.
REAL_NO_SENSOR = bytes.fromhex(
    "ba ab 50 06 84 00 01 00 00 00 00 00 34 00 00 00 50 06 78 00 0d 01 07 01 04 00 00 00 20 a1 07 00"
    " 80 96 98 00 c0 4e b9 ec a0 86 01 00 29 05 01 00 2e 05 01 00 02 03 03 00 03 00 00 00 ff ff ff ff"
    " ff ff ff ff" + " 00 80" * 8 + " 00 00 00 00 08 81 00 86" + " 00 80" * 8 + " 00 00 00 00 08 81 00 86"
    + " 00 80" * 8 + " 00 00 00 00 08 81 00 86 da 1f")


def frames_of(data):
    return FrameReader().feed(data)


class TestFrames(unittest.TestCase):

    def test_no_sensor_frame_is_the_real_one(self):
        self.assertEqual(sim.make_frame(0x0650, 0x34, sim.values_data(None, no_sensor=True)), REAL_NO_SENSOR)

    def test_values_decode_as_bis_binary_reads_them(self):
        ch1, ch2, comb = processed_values(sim.values_data(47.3))
        self.assertEqual((comb["bis"], comb["sqi"], comb["emg"], comb["sef"], comb["totpow"]),
                         (47.3, 95.0, 35.0, 15.0, 60.0))
        self.assertEqual((ch2["bis"], ch2["sqi"]), (None, 100.0))

    def test_eeg_in_vitalrecorder_units(self):
        frame = frames_of(sim.make_frame(1, 0x32, sim.eeg_data(0)))[0]
        self.assertEqual(len(frame.raw), 90)
        samples = waveform_samples(frame.data, 2)
        self.assertEqual(len(samples), 16)
        for k, (a, b) in enumerate(samples):                       # within half a count (0.025 uV)
            want1, want2 = sim.eeg_uv(k)
            self.assertAlmostEqual(0.05 * a + 161.7, want1, delta=0.026)
            self.assertAlmostEqual(0.05 * b + 161.7, want2, delta=0.026)

    def test_bis_sweep(self):
        self.assertEqual([sim.synthetic_bis(t) for t in (0, 30, 60, 90, 120)], [30, 50, 70, 50, 30])


class TestSimulator(unittest.TestCase):

    def test_silent_until_the_request_then_acks_and_streams(self):
        lines = []
        s = sim.BisSimulator(report=lines.append)
        self.assertEqual(s.tick(0.0) + s.tick(5.0), b"")                 # silent
        reply = s.feed(START_REQUEST, 5.0)
        self.assertEqual(reply, ack_frame(0) + ack_frame(1))
        self.assertIn(START_REQUEST.hex(" "), lines[0])
        self.assertEqual(s.tick(5.01), b"")                              # 18 ms after the acks
        out = b"".join(s.tick(5.018 + i * 0.125) for i in range(16))     # two seconds
        frames = frames_of(out)
        eeg = [f for f in frames if f.msg_type == 0x32]
        values = [f for f in frames if f.msg_type == 0x34]
        self.assertEqual((len(eeg), len(values)), (16, 2))
        self.assertEqual([f.seq for f in eeg], list(range(1, 17)))
        self.assertEqual([f.seq for f in values], [1, 2])
        self.assertEqual(processed_values(values[0].data)[2]["bis"], 30.6)          # BIS at 0.875 s

    def test_started_streams_without_a_request(self):
        s = sim.BisSimulator(started=True, bis=55, report=lambda l: None)
        frames = frames_of(s.tick(0.0) + s.tick(0.875))
        self.assertEqual(len(frames), 9)
        self.assertEqual(processed_values(frames[-1].data)[2]["bis"], 55.0)

    def test_own_frames_coming_back_are_not_acknowledged(self):
        lines = []
        s = sim.BisSimulator(started=True, report=lines.append)
        out = s.tick(0.0) + s.tick(1.0)
        self.assertEqual(s.feed(out, 1.0), b"")
        self.assertIn("looped back", lines[0])

    def test_no_burst_after_a_stuck_port(self):
        s = sim.BisSimulator(started=True, report=lambda l: None)
        s.tick(0.0)
        self.assertLessEqual(len(frames_of(s.tick(30.0))), 2)


class TestOnPorts(unittest.TestCase):

    def test_vitalrecorder_side_of_a_pty(self):
        port = PtyPort()
        got = bytearray()

        def vitalrecorder():
            time.sleep(0.5)
            port.write(START_REQUEST)
            end = time.monotonic() + 1.5
            while time.monotonic() < end:
                got.extend(port.read(timeout=0.05))
        t = threading.Thread(target=vitalrecorder, daemon=True)
        t.start()
        with redirect_stdout(io.StringIO()) as out:
            rc = sim.main([port.path, "--seconds", "2.2", "--status", "0", "--bis", "42"])
        t.join(timeout=3)
        port.close()
        self.assertEqual(rc, 0)
        frames = frames_of(bytes(got))
        self.assertEqual([is_ack(f) for f in frames[:2]], [True, True])
        data = [f for f in frames if not is_ack(f)]
        self.assertGreaterEqual(len(data), 9)
        self.assertIn("What the host sent: " + START_REQUEST.hex(" "), out.getvalue())

    def test_the_bridge_check_wakes_the_simulator(self):
        cable = NullModem()
        stop = threading.Event()
        t = threading.Thread(target=lambda: sim.run(cable.a.path, status=0, stop=stop, report=lambda l: None),
                             daemon=True)
        t.start()
        time.sleep(0.3)
        try:
            result = cli.check_bis(cable.b.path, listen_s=1.0, ascii_s=0.2, start_request=START_REQUEST)
        finally:
            stop.set()
            t.join(timeout=3)
            cable.close()
        self.assertIn("OK: the BIS was silent; after the start request, BIS binary heard", result)
        self.assertIn("BIS 30.6", result)

    def test_loopback_plug(self):
        plug = LoopbackPlug()
        lines = []
        try:
            s = sim.run(plug.path, started=True, seconds=0.6, status=0, report=lines.append)
        finally:
            plug.close()
        self.assertEqual(s.acks, 0)
        self.assertTrue(any("looped back" in l for l in lines))


if __name__ == "__main__":
    unittest.main()
