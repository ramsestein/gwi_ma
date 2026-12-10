import csv
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from src.protocols import bis_ascii as ba
from src.protocols import bis_ascii_compare as cmp
from test_bis_ascii import REAL
from test_usbpcap_conversation import bulk_in, control, pcapng, setup_packet

START = datetime.datetime(2026, 12, 10, 10, 0, 0)        # PC local time
BLOCKS = [[ba.raw_from_text(b) for b in ba.parse_line(line)["blocks"]] for line in REAL]


def lines(n, clock_offset_s=0.0, every_s=5.0):
    """n lines as the BIS prints them, the monitor clock clock_offset_s away from the PC's."""
    return [ba.build_line(BLOCKS[k % 2], START + datetime.timedelta(seconds=k * every_s + clock_offset_s))
            for k in range(n)]


def pi_variant(line):
    """Our line with three differences: no NUL at the end, pic left-aligned, another dsc."""
    return line[:-1].replace(b"|      27|", b"|27      |", 1).replace(b"|      10|", b"|      11|", 1)


class Files:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def binary(self, name, data):
        with open(self.path(name), "wb") as f:
            f.write(data)
        return self.path(name)

    def tap(self, name, port, chunks, lines_note=None, every_s=5.0):
        """A serial_tap capture: _timeline.csv and _summary.json."""
        prefix = self.path(name)
        with open(prefix + "_timeline.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["idx", "t_rel_s", "dir", "nbytes", "hex", "ascii", "note"])
            if lines_note:
                w.writerow([0, "0.000100", "EVENT", 0, "", "", f"lines {port}: {lines_note}"])
            for k, data in enumerate(chunks):
                w.writerow([k + 1, f"{k * every_s:.6f}", port, len(data), data.hex(" "), "", ""])
        with open(prefix + "_summary.json", "w") as f:
            json.dump({"start_time": START.astimezone().isoformat(),
                       "ports": [{"name": port, "baudrate": 9600, "format": "8N1"}]}, f)
        return prefix + "_timeline.csv"


def ftdi_capture(line_list, status):
    """A USBPcap capture of an FTDI adapter receiving the lines, 5 s apart, with
    this modem status byte in every packet."""
    bus, dev = 1, 4
    t0 = START.timestamp()
    descriptor = bytes([18, 1, 0x00, 0x02, 0, 0, 0, 8]) + (0x0403).to_bytes(2, "little") \
        + (0x6001).to_bytes(2, "little") + bytes(6)
    pkts = control(1, bus, dev, t0 - 1, setup_packet(0x80, 0x06, 0x0100, 0, 18), in_data=descriptor)
    pkts += control(2, bus, dev, t0 - 0.9, setup_packet(0x40, 0x03, 0x4138, 0))      # 9600
    pkts += control(3, bus, dev, t0 - 0.8, setup_packet(0x40, 0x04, 0x0008))          # 8N1
    irp = 10
    for k, line in enumerate(line_list):
        t = t0 + 5 * k
        for i in range(0, len(line), 62):
            pkts += bulk_in(irp, bus, dev, t + i / 62 * 0.004, bytes([status, 0x60]) + line[i:i + 62], ep=0x81)
            irp += 1
        pkts += bulk_in(irp, bus, dev, t + 1, bytes([status, 0x60]), ep=0x81)          # idle poll
        irp += 1
    return pcapng(pkts)


def run(*paths):
    with redirect_stdout(io.StringIO()) as out:
        rc = cmp.main(list(paths))
    return rc, out.getvalue()


class TestShapes(unittest.TestCase):

    def test_cell_shape(self):
        self.assertEqual(cmp.cell_shape("fecha", "12/10/2026 10:00:00"), "MM/DD/AAAA hh:mm:ss")
        self.assertEqual(cmp.cell_shape("comb.bis", "    45.2"), "8 caracteres, a la derecha, número con 1 decimal(es)")
        self.assertEqual(cmp.cell_shape("filters", "On      "), "8 caracteres, a la izquierda, texto")
        self.assertEqual(cmp.cell_shape("comb.imped", "      12"), "8 caracteres, a la derecha, entero")
        # a hex field made only of digits is still hex, so 00000000 and 000000a0 have the same shape
        self.assertEqual(cmp.cell_shape("comb.artf", "00000000"), cmp.cell_shape("comb.artf", "000000a0"))
        self.assertIn("mayúsculas", cmp.cell_shape("comb.bisbit", "    00A1"))


class TestCompare(unittest.TestCase):

    def setUp(self):
        self.files = Files()

    def tearDown(self):
        self.files.tmp.cleanup()

    def test_same_form_only_values_differ(self):
        real = self.files.binary("real.bin", b"".join(REAL * 3))
        ours = self.files.binary("pi.bin", b"".join(lines(6)))
        rc, text = run(real, ours)
        self.assertEqual(rc, 0, text)
        self.assertIn("Misma forma", text)
        self.assertIn("Sin comparar: cada cuánto llegan las líneas", text)
        self.assertIn("comb: sr 0 | 0, sef 21.4..21.7 | 21.4..21.7", text)

    def test_differences_in_form_clock_and_handshake_lines(self):
        real = self.files.tap("real", "BIS", lines(6), "CTS=1 DSR=1 DCD=1 RI=0")
        ours = self.files.tap("pi", "PI", [pi_variant(x) for x in lines(6, clock_offset_s=-3600)],
                              "CTS=1 DSR=0 DCD=0 RI=0")
        rc, text = run(real, ours)
        self.assertEqual(rc, 0, text)
        self.assertIn("longitud de las líneas: BIS 329 · Pi 328", text)
        self.assertIn("final de línea: BIS 0d 0a 00 · Pi 0d 0a", text)
        self.assertIn("campo pic: BIS 8 caracteres, a la derecha, entero · Pi 8 caracteres, a la izquierda, entero",
                      text)
        self.assertIn("cabecera dsc: BIS 10 · Pi 11", text)
        self.assertIn("reloj de la línea frente al del PC: BIS +0.0 s · Pi -3600 s", text)
        self.assertIn("línea de control DSR: BIS 1 · Pi 0", text)
        self.assertIn("línea de control DCD: BIS 1 · Pi 0", text)
        self.assertNotIn("línea de control CTS", text)
        self.assertNotIn("una línea cada:", text)                     # both every 5 s
        self.assertNotIn("Sin comparar", text)
        self.assertIn("el PC abrió el puerto a 9600 8N1", text)
        self.assertIn("líneas de control que ve el adaptador: CTS=1 DSR=1 DCD=1 RI=0  (de serial_tap)", text)

    def test_wireshark_captures_of_an_ftdi_adapter(self):
        real = self.files.binary("real.pcapng", ftdi_capture(lines(5), status=0x31))       # CTS and DSR on
        ours = self.files.binary("pi.pcapng", ftdi_capture(lines(5, clock_offset_s=-3600), status=0x01))
        rc, text = run(real, ours)
        self.assertEqual(rc, 0, text)
        self.assertIn("5 líneas completas, 0 que no lo son", text)
        self.assertIn("una línea cada 5.00 s", text)
        self.assertIn("el PC abrió el puerto a 9600 8N1", text)
        self.assertIn("CTS=1 DSR=1 DCD=0 RI=0  (de bytes de estado del FTDI)", text)
        self.assertIn("línea de control CTS: BIS 1 · Pi 0", text)
        self.assertIn("línea de control DSR: BIS 1 · Pi 0", text)
        self.assertIn("reloj de la línea frente al del PC: BIS +0.0 s · Pi -3600 s", text)
        self.assertNotIn("longitud de las líneas", text)

    def test_period_and_extra_bytes(self):
        real = self.files.tap("real", "BIS", lines(4))
        ours = self.files.tap("pi", "PI", [b"\r\n" + x for x in lines(4, every_s=1)], every_s=1)
        rc, text = run(real, ours)
        self.assertIn("una línea cada: BIS 5.00 s · Pi 1.00 s", text)
        self.assertIn("bytes fuera de las líneas: BIS 0 () · Pi 6 (0d 0a 0d 0a 0d 0a)", text)

    def test_one_capture_and_errors(self):
        rc, text = run(self.files.binary("real.bin", b"".join(REAL)))
        self.assertEqual(rc, 0, text)
        self.assertIn("== Captura:", text)
        self.assertIn("primera línea: 01/01/2026 00:30:20|      10|", text)
        self.assertIn("|\\r\\n\\0", text)
        rc, text = run(self.files.binary("noise.bin", bytes(range(200))))
        self.assertEqual(rc, 1)
        self.assertIn("Ninguna línea del BIS", text)
        rc, text = run(self.files.binary("real.bin", b"".join(REAL)), self.files.binary("noise.bin", b"\xff" * 50))
        self.assertEqual(rc, 1)
        self.assertIn("No se pueden comparar", text)
        rc, text = run(self.files.path("missing.pcapng"))
        self.assertEqual(rc, 1)
        self.assertIn("No existe", text)


class TestHandshakeLinesInCaptures(unittest.TestCase):

    def test_ftdi_status_gives_the_lines(self):
        from src.acquisition import usbpcap_conversation as uc
        conv = uc.extract_conversation(ftdi_capture(lines(2), status=0xb1))            # CTS, DSR, DCD
        self.assertEqual(conv.summary["modem_lines"], {"CTS": [1], "DSR": [1], "DCD": [1], "RI": [0]})
        self.assertEqual(conv.d2h, b"".join(lines(2)))

    def test_serial_tap_logs_the_lines(self):
        from src.acquisition import serial_tap as st

        class Port:
            def __init__(self):
                self.cts, self.dsr, self.cd, self.ri = True, False, True, False

            def read(self, n):
                import time
                time.sleep(0.02)
                return b""

            @property
            def in_waiting(self):
                return 0

            def close(self):
                pass

        port = Port()
        with tempfile.TemporaryDirectory() as tmp:
            cap = st.SerialCapture([st.PortSpec("BIS", "fake", 9600)], os.path.join(tmp, "t"),
                                   opener=lambda spec: port)
            cap.start()
            import time
            time.sleep(0.3)
            port.dsr = True
            time.sleep(0.5)
            cap.stop()
            with open(os.path.join(tmp, "t_timeline.csv"), newline="") as f:
                notes = [r["note"] for r in csv.DictReader(f) if r["dir"] == "EVENT"]
        self.assertEqual(notes, ["lines BIS: CTS=1 DSR=0 DCD=1 RI=0", "lines BIS: CTS=1 DSR=1 DCD=1 RI=0"])
        self.assertEqual(cap.events, 0)                      # the counter is for the person's marks
        self.assertIsNone(st.modem_lines(object()))


if __name__ == "__main__":
    unittest.main()
