import io
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

import serial

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from pty_link import PtyPort
from src.connection import passive_probe as pp

RATE = 16 * 19200          # line samples per second for the UART simulation


def uart_samples(data: bytes, baud: int, idle_bits: int = 20):
    """Line levels of `data` sent 8N1 at `baud`, followed by idle."""
    bits = []
    for b in data:
        bits += [0] + [(b >> i) & 1 for i in range(8)] + [1]
    bits += [1] * idle_bits
    per_bit = RATE / baud
    return [bits[int(i / per_bit)] for i in range(int(len(bits) * per_bit))]


def uart_decode(samples, baud: int) -> bytes:
    """What a UART set to `baud` reads from those line levels (framing errors included)."""
    per_bit = RATE / baud
    out, i, n = bytearray(), 0, len(samples)
    while i < n:
        if samples[i]:
            i += 1
            continue
        middle = i + per_bit / 2
        value = 0
        for k in range(8):
            pos = int(middle + (k + 1) * per_bit)
            value |= (samples[pos] if pos < n else 1) << k
        out.append(value)
        i = int(middle + 9 * per_bit)
    return bytes(out)


def received(messages, tx_baud, rx_baud, period=1.0):
    """Chunks a receiver at rx_baud gets from messages sent at tx_baud, one per period."""
    return [(k * period, uart_decode(uart_samples(m, tx_baud), rx_baud)) for k, m in enumerate(messages)]


def binary_packets(count=5, seed=1):
    rng = random.Random(seed)
    packets = []
    for k in range(count):
        body = bytes([0xAA, 0x55, k]) + bytes(rng.randrange(256) for _ in range(30))
        packets.append(body + bytes([sum(body) & 0xFF]))
    return packets


def text_lines(count=5):
    return [f"12/06/2026 10:00:{k:02d}|BIS {40 + k}.{k}|SQI 9{k}|EMG 3{k}.1\r\n".encode() for k in range(count)]


class TestAnalysis(unittest.TestCase):

    def test_binary_right_baud_is_the_fastest_consistent_one(self):
        packets = binary_packets()
        right = pp.analyse(received(packets, 9600, 9600), 5.0)
        self.assertEqual((right["kind"], right["size_mode"], right["size_share"]), ("binary", 34, 1.0))
        self.assertEqual(right["header"], "aa55")
        self.assertAlmostEqual(right["period_s"], 1.0)
        self.assertGreaterEqual(right["score"], 80)
        for rx in (19200, 38400):
            self.assertLess(pp.analyse(received(packets, 9600, rx), 5.0)["score"], 80)
        for tx in (9600, 57600):
            results = [dict(setting=f"{rx} 8N1", baud=rx, **pp.analyse(received(packets, tx, rx), 5.0))
                       for rx in pp.DEFAULT_BAUDS if rx <= 115200]
            self.assertEqual(pp.pick_best(results)["baud"], tx)

    def test_text_right_baud_is_picked(self):
        lines = text_lines()
        for tx in (2400, 9600, 19200):
            results = [dict(setting=f"{rx} 8N1", baud=rx, **pp.analyse(received(lines, tx, rx), 5.0))
                       for rx in pp.DEFAULT_BAUDS if rx <= 115200]
            best = pp.pick_best(results)
            self.assertEqual((best["baud"], best["kind"]), (tx, "text"))

    def test_text_scores_best_at_the_right_baud(self):
        lines = text_lines()
        right = pp.analyse(received(lines, 9600, 9600), 5.0)
        self.assertEqual((right["kind"], right["lines"], right["score"]), ("text", 5, 100))
        for rx in (2400, 4800):                     # reading too slow: consistent, but not text
            self.assertEqual(pp.analyse(received(lines, 9600, rx), 5.0)["kind"], "binary")
        for rx in (19200, 38400):                   # reading too fast: runs of equal bits
            self.assertLess(pp.analyse(received(lines, 9600, rx), 5.0)["score"], 80)

    def test_bursts_join_reads_closer_than_the_gap(self):
        chunks = [(0.000, b"AB"), (0.010, b"CD"), (0.500, b"EF")]
        self.assertEqual(pp.group_bursts(chunks, 0.03), [(0.0, b"ABCD"), (0.5, b"EF")])

    def test_silence(self):
        self.assertEqual(pp.analyse([], 5.0)["kind"], "silence")
        silent = [{"setting": "9600 8N1", "baud": 9600, "bytes": 0, "score": 0}]
        self.assertTrue(pp.verdict(silent)[0].startswith("SILENT"))


class TestVerdict(unittest.TestCase):

    def entry(self, baud, chunks):
        return dict(setting=f"{baud} 8N1", baud=baud, **pp.analyse(chunks, 5.0))

    def test_binary_verdict_names_baud_size_and_header(self):
        packets = binary_packets()
        results = [self.entry(rx, received(packets, 9600, rx)) for rx in (4800, 9600, 19200)]
        text = "\n".join(pp.verdict(results))
        self.assertIn("TALKS BINARY on its own at 9600 8N1: bursts of 34 bytes every 1.0 s", text)
        self.assertIn("aa55", text)
        self.assertIn("too little to carry raw EEG", text)          # 34 bytes per second

    def test_enough_throughput_for_eeg(self):
        packets = binary_packets(40)
        chunks = [(k * 0.125, p) for k, p in enumerate(packets)]   # 8 packets/s, 272 B/s
        text = "\n".join(pp.verdict([self.entry(57600, chunks)]))
        self.assertIn("enough to carry raw EEG", text)

    def test_frames_of_two_sizes_with_a_common_sync(self):
        # As the BIS binary mode: 90-byte frames 8/s and a 142-byte one 1/s, often glued to the next.
        rng = random.Random(3)
        chunks = []
        for s in range(5):
            for k in range(8):
                body = b"\xba\xab" + bytes(rng.randrange(256) for _ in range(88))
                if k == 7:
                    body += b"\xba\xab" + bytes(rng.randrange(256) for _ in range(140))
                chunks.append((s + k * 0.125, body))
        text = "\n".join(pp.verdict([self.entry(57600, chunks)]))
        self.assertIn("TALKS BINARY on its own at 57600 8N1", text)
        self.assertIn("most start with baab", text)
        self.assertIn("enough to carry raw EEG", text)

    def test_repeated_packets_suggest_waiting_for_an_ack(self):
        same = [binary_packets(1)[0]] * 6
        text = "\n".join(pp.verdict([self.entry(57600, received(same, 57600, 57600))]))
        self.assertIn("5 of 6 bursts repeat byte for byte", text)

    def test_port_that_ignores_baud(self):
        chunks = received(text_lines(), 9600, 9600)
        text = "\n".join(pp.verdict([self.entry(b, chunks) for b in (9600, 57600, 115200)]))
        self.assertIn("ignores it", text)


class TestPortInfo(unittest.TestCase):

    def test_adapter_and_unknown_device(self):
        ftdi = SimpleNamespace(device="COM3", vid=0x0403, pid=0x6001, serial_number="A1", manufacturer="FTDI",
                               product="FT232R USB UART", description="USB Serial Port (COM3)")
        other = SimpleNamespace(device="COM5", vid=0x1234, pid=0x0001, serial_number=None, manufacturer="ACME",
                                product="Monitor", description="USB Serial Device (COM5)")
        self.assertIn("FTDI USB-serial adapter", pp.describe_port(pp.port_info("com3", [ftdi, other])))
        self.assertIn("baud rate may not matter", pp.describe_port(pp.port_info("COM5", [ftdi, other])))
        self.assertIn("not listed", pp.describe_port(pp.port_info("COM9", [ftdi])))


class TestProbeOnPty(unittest.TestCase):

    def setUp(self):
        self.port = PtyPort()
        self.stop = threading.Event()
        self.feeder = threading.Thread(target=self.feed, daemon=True)
        self.feeder.start()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.stop.set()
        self.feeder.join(timeout=1)
        self.port.close()
        self.tmp.cleanup()

    def feed(self):
        while not self.stop.is_set():
            self.port.write(b"BIS 45|SQI 98\r\n")
            time.sleep(0.1)

    def test_listens_saves_and_never_writes(self):
        prefix = os.path.join(self.tmp.name, "probe")
        with redirect_stdout(io.StringIO()) as out:
            rc = pp.main([self.port.path, "--bauds", "9600,57600", "--listen", "0.6", "--prefix", prefix])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("Listening only (nothing is sent): 2 settings", text)
        self.assertIn("TALKS TEXT on its own", text)
        with open(prefix + "_summary.json", encoding="utf-8") as f:
            summary = json.load(f)
        self.assertEqual([s["setting"] for s in summary["settings"]], ["9600 8N1", "57600 8N1"])
        self.assertTrue(all(s["bytes"] > 0 for s in summary["settings"]))
        self.assertTrue(os.path.exists(prefix + "_9600_8N1.bin"))
        self.assertEqual(self.port.read(timeout=0.2), b"")      # nothing was sent to the device

    def test_busy_port(self):
        def busy(spec, timeout):
            raise serial.SerialException("could not open port 'COM3': PermissionError(13, 'Access is denied.')")
        with self.assertRaises(serial.SerialException):
            pp.probe("COM3", [9600], ["8N1"], seconds=0.1, opener=busy, report=lambda line: None)

    def test_control_all_tries_four_combinations(self):
        opened = []

        def fake_open(spec, timeout):
            opened.append((spec.baudrate, spec.dtr, spec.rts))
            return SimpleNamespace(in_waiting=0, read=lambda n: b"", reset_input_buffer=lambda: None,
                                   close=lambda: None)
        results = pp.probe("X", [9600], ["8N1"], control="all", seconds=0.05, opener=fake_open,
                           report=lambda line: None)
        self.assertEqual(opened, [(9600, True, True), (9600, False, False), (9600, True, False),
                                  (9600, False, True)])
        self.assertEqual(results[1]["setting"], "9600 8N1 dtr0rts0")


if __name__ == "__main__":
    unittest.main()
