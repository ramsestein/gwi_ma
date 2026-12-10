import csv
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from src.bridge.bis_simulator import eeg_data, make_frame, values_data
from src.protocols import bis_binary as bb
from src.protocols import bis_binary_compare as cmp
from test_usbpcap_conversation import bulk_in, bulk_out, control, pcapng, setup_packet

BASE = 1_765_000_000.0
FIRST_REQUEST_FRAME = bytes.fromhex("ba ab 00 00 0d 00 01 00 04 00 00 00 01 04 00 00 00 00 01 00 00 18 00")
REQUEST = FIRST_REQUEST_FRAME + make_frame(1, 0x402, b"\x01\x00")          # second frame: synthetic


def stream(start_t, seconds, seq0=1, burst=1, drop=(), corrupt=()):
    """(time, frame) as the BIS sends them: 8 EEG and 1 values frame per second.
    burst > 1 delivers the EEG frames in groups, as a slow forwarder would."""
    out = []
    for k in range(int(seconds * 8)):
        if k in drop:
            continue
        raw = make_frame(seq0 + k, bb.TYPE_EEG, eeg_data(16 * k))
        if k in corrupt:
            raw = raw[:20] + bytes([raw[20] ^ 0xFF]) + raw[21:]
        t = start_t + (k // burst) * burst * 0.125
        out.append((t + 0.001 * (k % burst), raw))
        if k % 8 == 4:
            out.append((t + 0.06, make_frame(seq0 // 8 + k // 8 + 1, bb.TYPE_PROCESSED, values_data(50.0))))
    return sorted(out, key=lambda x: x[0])


def capture(device, host=(), status=0x01):
    """A USBPcap capture of an FTDI adapter that VitalRecorder sets up at second 0:
    host frames it sends and device frames it receives, each (time, bytes)."""
    bus, dev = 1, 4
    descriptor = bytes([18, 1, 0x00, 0x02, 0, 0, 0, 8]) + (0x0403).to_bytes(2, "little") \
        + (0x6001).to_bytes(2, "little") + bytes(6)
    pkts = control(1, bus, dev, BASE - 0.2, setup_packet(0x80, 0x06, 0x0100, 0, 18), in_data=descriptor)
    pkts += control(2, bus, dev, BASE, setup_packet(0x40, 0x03, 0xC034, 0))             # 57600
    pkts += control(3, bus, dev, BASE + 0.001, setup_packet(0x40, 0x04, 0x0008))        # 8N1
    irp = 10
    for t, raw in host:
        pkts += bulk_out(irp, bus, dev, BASE + t, raw)
        irp += 1
    for t, raw in device:
        for i in range(0, len(raw), 62):
            pkts += bulk_in(irp, bus, dev, BASE + t + i * 1e-5, bytes([status, 0x60]) + raw[i:i + 62], ep=0x81)
            irp += 1
    return pcapng(pkts)


def real_bis():
    acks = [(1.010, bb.ack_frame(0)), (1.012, bb.ack_frame(1))]
    return capture(acks + stream(1.03, 6), host=[(1.0, REQUEST)])


def run(*paths):
    with redirect_stdout(io.StringIO()) as out:
        rc = cmp.main(list(paths))
    return rc, out.getvalue()


class TestBinaryCompare(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_transport_differences(self):
        real = self.write("bis.pcapng", real_bis())
        pi = self.write("pi.pcapng", capture(stream(0.05, 6, seq0=1000, burst=4, drop=(10,), corrupt=(20,)),
                                             status=0x31))
        rc, text = run(real, pi)
        self.assertEqual(rc, 0, text)
        # what each capture shows
        self.assertIn("VitalRecorder envió 2 tramas (seq 0, 1); la petición de arranque: " + REQUEST.hex(" "), text)
        self.assertIn("acuses: el más lento a los 12 ms", text)
        self.assertIn("primera trama 1010 ms después de que VitalRecorder abriera el puerto", text)
        self.assertIn("VitalRecorder no envió nada (ya llegaban datos)", text)
        self.assertIn("EEG 0x32: 48 de 90 bytes, 8.00/s, seq 1..48 (0 saltos)", text)
        self.assertIn("EEG: 2 canales a 128 Hz, 16 muestras por trama", text)
        self.assertIn("VitalRecorder abrió el puerto a", text)
        # what the Pi did differently
        self.assertIn("EEG 0x32, saltos de seq (tramas perdidas): BIS 0 · Pi 1", text)
        self.assertIn("tramas con el checksum mal: BIS 0 · Pi 1", text)
        self.assertIn("EEG más a golpes (95 % de los huecos por debajo de): BIS 125 ms · Pi 497 ms", text)
        self.assertIn("línea de control CTS: BIS 0 · Pi 1", text)
        self.assertIn("línea de control DSR: BIS 0 · Pi 1", text)
        self.assertIn("Nota: petición de arranque: al BIS VitalRecorder la envió; a la Pi, no la envió", text)
        self.assertIn("Valores del bloque combinado", text)
        self.assertNotIn("Sin comparar", text)

    def test_same_transport(self):
        real = self.write("bis.pcapng", real_bis())
        pi = self.write("pi.pcapng", capture(stream(0.05, 6, seq0=500)))
        rc, text = run(real, pi)
        self.assertEqual(rc, 0, text)
        self.assertIn("Sin diferencias", text)

    def test_unacknowledged_requests(self):
        real = self.write("bis.pcapng", real_bis())
        pi = self.write("pi.pcapng", capture(stream(2.0, 4), host=[(1.0, REQUEST)]))      # never acked
        rc, text = run(real, pi)
        self.assertIn("peticiones de VitalRecorder sin acuse: BIS ninguna · Pi 0, 1", text)

    def test_bridge_recording_and_errors(self):
        path = os.path.join(self.tmp.name, "pi_frames.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["idx", "t_rel_s", "offset", "seq", "type", "length", "checksum_ok", "hex"])
            for k, (t, raw) in enumerate(stream(0.0, 3)):
                w.writerow([k, f"{t:.6f}", 0, 0, "", len(raw), 1, raw.hex(" ")])
        rc, text = run(path)
        self.assertEqual(rc, 0, text)
        self.assertIn("== Captura:", text)
        self.assertIn("valores 0x34: 3 de 142 bytes", text)
        self.assertNotIn("VitalRecorder envió", text)                 # a recording has only the BIS side
        rc, text = run(self.write("bis.pcapng", real_bis()), path)
        self.assertIn("Sin comparar: las líneas de control", text)
        rc, text = run(self.write("noise.bin", bytes(range(100))))
        self.assertEqual(rc, 1)
        self.assertIn("Ninguna trama BA AB", text)
        rc, text = run(os.path.join(self.tmp.name, "missing.pcapng"))
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
