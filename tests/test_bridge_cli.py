import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from pty_link import PtyPort
from test_bis_bridge import Clock, FakeSerial, stream
from src.acquisition.serial_tap import PortSpec
from src.bridge import bis_bridge as bb
from src.bridge import cli
from src.protocols import bis_ascii


def adapter(device, serial_number=None, location=None, vid=0x067B, pid=0x23A3, product="USB-Serial Controller"):
    return SimpleNamespace(device=device, vid=vid, pid=pid, serial_number=serial_number, location=location,
                           product=product, description=product, manufacturer="Prolific")


FTDI_A = dict(serial_number="FT1A2B3C", vid=0x0403, pid=0x6001, product="FT232R USB UART")
PL_1 = dict(location="1-1.2:1.0")
PL_2 = dict(location="1-1.3:1.0")


class Desk:
    """The adapters connected now, and a script of answers; an answer can plug
    an adapter in just before it is given, as a person would."""

    def __init__(self, connected=(), script=()):
        self.connected = list(connected)
        self.script = list(script)
        self.prompts = []

    def ports(self):
        return list(self.connected)

    def ask(self, prompt):
        self.prompts.append(prompt)
        step = self.script.pop(0)
        if isinstance(step, tuple):
            plug, answer = step
            self.connected += plug if isinstance(plug, list) else [plug]
            return answer
        return step


def run_setup(desk, config, *roles, check=False):
    with redirect_stdout(io.StringIO()) as out:
        roles_saved = cli.setup(config, list(roles), check=check, ask=desk.ask, out=print,
                                ports_fn=desk.ports, sleep=lambda s: None)
    return roles_saved, out.getvalue()


class TestFindPort(unittest.TestCase):

    def test_serial_number_then_usb_socket(self):
        saved_ftdi = cli.identity(adapter("/dev/ttyUSB0", **FTDI_A))
        saved_pl = cli.identity(adapter("/dev/ttyUSB1", **PL_1))
        after_reboot = [adapter("/dev/ttyUSB0", **PL_2), adapter("/dev/ttyUSB1", **FTDI_A),
                        adapter("/dev/ttyUSB2", **PL_1)]
        port, how = cli.find_port(saved_ftdi, after_reboot)
        self.assertEqual((port.device, how), ("/dev/ttyUSB1", "serial number"))
        port, how = cli.find_port(saved_pl, after_reboot)
        self.assertEqual((port.device, how), ("/dev/ttyUSB2", "USB socket"))

    def test_adapter_without_serial_in_another_socket_is_not_guessed(self):
        saved = cli.identity(adapter("/dev/ttyUSB0", **PL_1))
        port, how = cli.find_port(saved, [adapter("/dev/ttyUSB0", location="1-1.4:1.0")])
        self.assertEqual((port, how), (None, "not connected"))

    def test_port_without_usb_details_by_name(self):
        saved = {"device": "COM1", "vid": None, "pid": None, "serial_number": None, "location": None}
        port, how = cli.find_port(saved, [SimpleNamespace(device="COM1", vid=None, pid=None)])
        self.assertEqual((port.device, how), ("COM1", "port name"))


class TestSetup(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "bridge_ports.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_plug_one_at_a_time(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""),
                            (adapter("/dev/ttyUSB1", **PL_1), ""),
                            (adapter("/dev/ttyUSB2", **PL_2), "")])
        roles, text = run_setup(desk, self.config)
        self.assertEqual({r: v["device"] for r, v in roles.items()},
                         {"bis": "/dev/ttyUSB0", "masimo": "/dev/ttyUSB1", "research": "/dev/ttyUSB2"})
        with open(self.config) as f:
            saved = json.load(f)["roles"]
        self.assertEqual(saved["bis"]["serial_number"], "FT1A2B3C")
        self.assertEqual(saved["masimo"]["location"], "1-1.2:1.0")
        self.assertIn("always plug it into the same one", text)            # the Prolific ones
        self.assertIn("Port 3: research PC with VitalRecorder (binary out): USB-Serial Controller", text)

    def test_number_skip_and_nothing_new(self):
        bis = adapter("/dev/ttyUSB0", **FTDI_A)
        desk = Desk(connected=[bis],
                    script=["1",                                        # the BIS was already connected
                            "",                                         # Enter, but nothing was plugged
                            (adapter("/dev/ttyUSB1", **PL_1), ""),      # now it is
                            "s"])                                       # no research PC today
        roles, text = run_setup(desk, self.config)
        self.assertEqual(sorted(roles), ["bis", "masimo"])
        self.assertIn("No new adapter appeared", text)
        self.assertIn("Port 3: research PC with VitalRecorder (binary out): not assigned", text)
        self.assertNotIn("/dev/ttyUSB0", desk.prompts[1])                    # a taken adapter is not offered

    def test_two_at_once_and_quit(self):
        desk = Desk(script=[([adapter("/dev/ttyUSB0", **PL_1), adapter("/dev/ttyUSB1", **PL_2)], ""), "q"])
        roles, text = run_setup(desk, self.config)
        self.assertIsNone(roles)
        self.assertIn("2 adapters appeared at once", text)
        self.assertFalse(os.path.exists(self.config))

    def test_reassign_one_role(self):
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), (adapter("/dev/ttyUSB1", **PL_1), ""), "s"])
        run_setup(desk, self.config)
        desk.connected.pop()                                            # the Masimo adapter is replaced
        desk.script = [(adapter("/dev/ttyUSB1", **PL_2), "")]
        roles, _ = run_setup(desk, self.config, "masimo")
        self.assertEqual(roles["bis"]["serial_number"], "FT1A2B3C")
        self.assertEqual(roles["masimo"]["location"], "1-1.3:1.0")

    def test_checks_the_bis(self):
        frames = b"".join(stream(1))
        desk = Desk(script=[(adapter("/dev/ttyUSB0", **FTDI_A), ""), "s", "s"])
        with redirect_stdout(io.StringIO()) as out:
            cli.setup(self.config, check=True, ask=desk.ask, out=print, ports_fn=desk.ports,
                      opener=lambda spec: FakeSerial([frames]), sleep=lambda s: None)
        self.assertIn("OK: BIS binary heard, 9 frames", out.getvalue())


class TestCheckBis(unittest.TestCase):

    def check(self, chunks_by_baud):
        return cli.check_bis("COM3", opener=lambda spec: FakeSerial(chunks_by_baud.get(spec.baudrate, [])),
                             listen_s=0.05, ascii_s=0.05)

    def test_binary_ascii_and_silence(self):
        self.assertIn("BIS 89.5", self.check({57600: [b"".join(stream(1))]}))
        line = b"01/01/2026 00:30:20|      10|      27|On      |\r\n\x00"
        self.assertIn("sending ASCII", self.check({57600: [b"\xf0\x0f" * 20], 9600: [line]}))
        self.assertIn("nothing heard", self.check({}))


class TestCheckCommand(unittest.TestCase):

    def test_check_saved_bis_and_given_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = os.path.join(tmp, "bridge_ports.json")
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["check", "--config", config], ports_fn=lambda: []), 2)
            self.assertIn("give the port", out.getvalue())
            cli.save_config(config, {"bis": cli.identity(adapter("/dev/ttyUSB0", **FTDI_A))})
            frames = b"".join(stream(1))
            with redirect_stdout(io.StringIO()) as out:
                rc = cli.main(["check", "--config", config], ports_fn=lambda: [adapter("/dev/ttyUSB2", **FTDI_A)],
                              opener=lambda spec: FakeSerial([frames]))
            self.assertEqual(rc, 0, out.getvalue())
            self.assertIn("Listening to /dev/ttyUSB2", out.getvalue())
            self.assertIn("OK: BIS binary heard", out.getvalue())


class TestCheckWakes(unittest.TestCase):

    def test_silent_bis_is_sent_the_start_request(self):
        from test_bis_bridge import START_REQUEST, FakeBis
        fake = FakeBis()
        result = cli.check_bis("COM3", opener=lambda spec: fake, listen_s=0.05, ascii_s=0.05,
                               start_request=START_REQUEST)
        self.assertIn("OK: the BIS was silent; after the start request, BIS binary heard", result)
        self.assertEqual(bytes(fake.written), START_REQUEST)
        quiet = FakeBis()
        result = cli.check_bis("COM3", opener=lambda spec: quiet, listen_s=0.05, ascii_s=0.05, start_request=None)
        self.assertIn("--start-request FILE", result)
        self.assertEqual(quiet.written, b"")


class TestResolvePort(unittest.TestCase):

    def test_device_is_looked_up_again_on_reopen(self):
        clock, opened = Clock(), []
        names = iter([None, "/dev/ttyUSB3"])

        def opener(spec):
            opened.append(spec.device)
            return FakeSerial([b"x"])
        lines = []
        port = bb.Port("port 1", PortSpec("BIS", "/dev/ttyUSB0", 57600), opener=opener, retry_s=2,
                       clock=clock, report=lines.append, resolve=lambda: next(names))
        self.assertEqual(port.read(), b"")
        clock.now = 2
        self.assertEqual(port.read(), b"x")
        self.assertEqual(opened, ["/dev/ttyUSB3"])
        self.assertIn("adapter not connected", lines[0])


class TestStart(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "bridge_ports.json")
        self.ptys = {role: PtyPort() for role in ("bis", "masimo", "research")}

    def tearDown(self):
        for p in self.ptys.values():
            p.close()
        self.tmp.cleanup()

    def test_setup_then_start_serves_all_ports(self):
        desk = Desk(script=[(adapter(self.ptys["bis"].path, **FTDI_A), ""),
                            (adapter(self.ptys["masimo"].path, **PL_1), ""),
                            (adapter(self.ptys["research"].path, **PL_2), ""),
                            "y"])
        frames = stream(3)

        def feed():
            time.sleep(0.5)
            for raw in frames:
                self.ptys["bis"].write(raw)
                time.sleep(0.02)
        threading.Thread(target=feed, daemon=True).start()
        stop = threading.Event()
        threading.Timer(2.0, stop.set).start()
        with redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["setup", "--config", self.config, "--no-check"], ask=desk.ask, ports_fn=desk.ports,
                          stop=stop)
        text = out.getvalue()
        self.assertEqual(rc, 0, text)
        self.assertIn("(found by serial number)", text)
        self.assertIn("(found by USB socket)", text)
        expected = b"".join(frames)
        self.assertEqual(self.ptys["research"].read_until(len(expected)), expected)
        self.assertEqual(self.ptys["bis"].read(timeout=0.2), b"")        # nothing sent to the BIS
        self.assertIn("Port 2: 0 ASCII lines sent", text)                 # first line due at 5 s
        self.assertIn("Port 3: 27 frames sent", text)

    def test_start_sends_ascii(self):
        roles = {"bis": cli.identity(adapter(self.ptys["bis"].path, **FTDI_A)),
                 "masimo": cli.identity(adapter(self.ptys["masimo"].path, **PL_1))}
        cli.save_config(self.config, roles)
        ports = [adapter(self.ptys["bis"].path, **FTDI_A), adapter(self.ptys["masimo"].path, **PL_1)]

        done = threading.Event()

        def feed():
            if done.wait(0.5):
                return
            for _ in range(8):
                for raw in stream(1):
                    self.ptys["bis"].write(raw)
                if done.wait(0.8):
                    return
        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        with redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["start", "--config", self.config, "--seconds", "5.6", "--status", "0"],
                          ports_fn=lambda: ports)
        done.set()
        feeder.join()                     # before tearDown closes the ptys it writes to
        self.assertEqual(rc, 0, out.getvalue())
        line = self.ptys["masimo"].read_until(329)
        self.assertEqual(len(line), 329, out.getvalue())
        self.assertEqual(bis_ascii.rebuild(line), line)
        self.assertIn("Port 3: research PC with VitalRecorder (binary out): not assigned", out.getvalue())

    def test_start_without_setup(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["start", "--config", self.config], ports_fn=lambda: []), 2)
        self.assertIn("Run first: python -m src.bridge.cli setup", out.getvalue())

    def test_show(self):
        cli.save_config(self.config, {"bis": cli.identity(adapter("/dev/ttyUSB0", **FTDI_A))})
        ports = [adapter("/dev/ttyUSB1", **FTDI_A), adapter("/dev/ttyUSB0", **PL_1)]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["show", "--config", self.config], ports_fn=lambda: ports), 0)
        text = out.getvalue()
        self.assertIn("now /dev/ttyUSB1 (by serial number)", text)
        self.assertIn("Port 2: Masimo (ASCII out): not assigned", text)
        self.assertIn("Other adapters connected:", text)


if __name__ == "__main__":
    unittest.main()
