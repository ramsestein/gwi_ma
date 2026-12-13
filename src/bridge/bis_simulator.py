"""
BIS simulator: talks like the BIS in binary mode, with synthetic EEG and
values, so VitalRecorder (or the bridge) can be tested without the monitor.

As the monitor does (docs/protocols/bis_binary.md):
  - 57600 8N1;
  - silent until a host sends the start request (VitalRecorder sends it 1 s
    after connecting, if nothing arrives);
  - acknowledges every host frame with an empty frame of routing 2 and the same
    seq, and prints the request in hex;
  - then streams on its own, with one sequence counter per type starting at 1:
      type 0x32  8 per second: EEG, 2 channels at 128 Hz, 16 samples each
      type 0x34  1 per second: processed values (blocks ch1, ch2, combined)
--started streams from the beginning, like a monitor that was already started.

Synthetic signals, in VitalRecorder's units (uV = 0.05 * counts + 161.7):
  EEG1  a 10 Hz sine of 50 uV
  EEG2  a 2 Hz sine of 50 uV plus 20 Hz of 10 uV
  BIS 30 -> 70 -> 30 every 2 minutes (--bis N: fixed), SQI 95 %, EMG 35 dB,
  SEF 15 Hz, TOTPOW 60 dB; channel 2 carries only its SQI, as in the real
  session. The first 48 bytes of 0x34 (constants, electrode impedances, state)
  are those of a real frame. --no-sensor sends what the monitor sends without a
  sensor: every value 0x8000.

Set-up: two USB-RS232 adapters joined by a null-modem cable, on the same PC.
The simulator on one, VitalRecorder (device BIS) on the other. Without a port,
it lists the ports connected now and asks which one sends (the simulator's)
and which one receives (VitalRecorder's), typing its number or plugging its USB
in when asked; then it checks the cable both ways and starts.

Usage:
  python -m src.bridge.bis_simulator                 (asks for the ports)
  python -m src.bridge.bis_simulator COM4 [--vr COM6] [--started] [--bis 50]
      [--no-sensor] [--seconds N] [--status 5]
"""
import argparse
import datetime
import math
import struct
import sys
import threading
import time
from typing import Callable, Optional

import serial

from src.acquisition.serial_tap import PortSpec, open_port
from src.utils.serial_ports import all_ports, choose_port
from src.protocols.bis_binary import NO_DATA, ROUTING_DATA, SYNC, TYPE_EEG, TYPE_PROCESSED, ack_frame
from src.bridge.bis_bridge import BIS_BAUD, FrameReader

EEG_UV_PER_COUNT = 0.05
EEG_UV_OFFSET = 161.7            # VitalRecorder: uV = 0.05 * counts + 161.7
EEG_RATE = 128
EEG_SAMPLES = 16                 # per channel and frame: 8 frames per second
EEG_PERIOD_S = EEG_SAMPLES / EEG_RATE
FIRST_DATA_S = 0.018             # the monitor starts streaming 18 ms after its acknowledgements
WAIT_HINT_S = 10.0

# Data bytes 0-47 of a real 0x34 frame: constants (269, 263, 4, 500000, 10000000,
# 0xecb94ec0, 100000), two electrode impedances with their state, and state bytes.
VALUES_HEADER = bytes.fromhex(
    "0d 01 07 01 04 00 00 00 20 a1 07 00 80 96 98 00 c0 4e b9 ec a0 86 01 00"
    " 29 05 01 00 2e 05 01 00 02 03 03 00 03 00 00 00 ff ff ff ff ff ff ff ff")
# A block of the real frame without sensor: every value 0x8000, SQI 0, flags 0x86008108.
NO_SENSOR_BLOCK = bytes.fromhex("00 80" * 8 + " 00 00 00 00 08 81 00 86")


def make_frame(seq: int, msg_type: int, data: bytes) -> bytes:
    """A data frame as the monitor sends it (routing 1, seq repeated in the payload)."""
    payload = struct.pack("<IIHH", 0, msg_type, seq & 0xFFFF, len(data)) + data
    body = SYNC + struct.pack("<HHH", seq & 0xFFFF, len(payload), ROUTING_DATA) + payload
    return body + struct.pack("<H", sum(body[2:]) & 0xFFFF)


def counts(uv: float) -> int:
    return max(-32768, min(32767, round((uv - EEG_UV_OFFSET) / EEG_UV_PER_COUNT)))


def eeg_uv(k: int):
    """The two synthetic channels at sample k, in uV."""
    t = k / EEG_RATE
    ch1 = 50 * math.sin(2 * math.pi * 10 * t)
    ch2 = 50 * math.sin(2 * math.pi * 2 * t) + 10 * math.sin(2 * math.pi * 20 * t)
    return ch1, ch2


def eeg_data(k0: int) -> bytes:
    samples = []
    for k in range(k0, k0 + EEG_SAMPLES):
        samples += [counts(uv) for uv in eeg_uv(k)]
    return struct.pack("<HH", 2, EEG_RATE) + struct.pack(f"<{len(samples)}h", *samples)


def block(sr=0, sef=NO_DATA, bisbit=0x8000, bis=NO_DATA, unk8=NO_DATA, unk10=NO_DATA, totpow=NO_DATA,
          emg=NO_DATA, sqi=0, imped=0, artf=0) -> bytes:
    """One 24-byte block of 0x34, raw values (bis_binary.PROCESSED_FIELDS)."""
    return struct.pack("<hhHhhhhhhHI", sr, sef, bisbit, bis, unk8, unk10, totpow, emg, sqi, imped, artf)


def synthetic_bis(t: float) -> float:
    """30 -> 70 -> 30 every 120 s."""
    phase = (t % 120.0) / 60.0
    return 30.0 + 40.0 * (phase if phase <= 1 else 2 - phase)


def values_data(bis: Optional[float], no_sensor: bool = False) -> bytes:
    if no_sensor:
        return VALUES_HEADER + NO_SENSOR_BLOCK * 3
    raw_bis = round(bis * 10)
    ch1 = block(sr=0, sef=1500, bisbit=0x00a1, bis=raw_bis, totpow=6000, emg=3500, sqi=950, imped=12)
    ch2 = block(sr=NO_DATA, sqi=1000, imped=8)
    comb = block(sr=0, sef=1500, bisbit=0x00a1, bis=raw_bis, totpow=6000, emg=3500, sqi=950)
    return VALUES_HEADER + ch1 + ch2 + comb


class BisSimulator:
    """The monitor's side of the conversation. feed() takes what the host
    sends and returns what to answer; tick() returns the frames due now."""

    def __init__(self, started: bool = False, bis: Optional[float] = None, no_sensor: bool = False,
                 report: Callable[[str], None] = print):
        self.fixed_bis = bis
        self.no_sensor = no_sensor
        self.report = report
        self.reader = FrameReader()
        self.streaming = False
        self.started_at = None
        self.next_eeg = None
        self.seq = {TYPE_EEG: 1, TYPE_PROCESSED: 1}
        self.k = 0                      # next EEG sample
        self.eeg_sent = 0
        self.values_sent = 0
        self.acks = 0
        self.bytes_in = 0
        self.request = b""
        self.echoed = 0                 # our own frames coming back: a loopback, not a host
        self.bis = None
        self._start_immediately = started
        self._junk_reported = False

    def start(self, now: float, delay: float = 0.0) -> None:
        self.streaming = True
        self.started_at = now
        self.next_eeg = now + delay

    def feed(self, data: bytes, now: float) -> bytes:
        if not data:
            return b""
        self.bytes_in += len(data)
        replies = b""
        for f in self.reader.feed(data):
            if f.routing != ROUTING_DATA:
                continue
            if f.msg_type in (TYPE_EEG, TYPE_PROCESSED):
                if not self.echoed:
                    self.report("our own frames are coming back: the port is looped back (pins 2 and 3 "
                                "joined?), not connected to VitalRecorder")
                self.echoed += 1
                continue
            replies += ack_frame(f.seq)
            self.acks += 1
            self.request += f.raw
        if replies:
            if not self.streaming:
                self.start(now, FIRST_DATA_S)
            self.report(f"VitalRecorder's request answered ({replies.count(SYNC)} frames). Received "
                        f"({len(self.request)} bytes): {self.request.hex(' ')}")
        if self.reader.skipped and not self._junk_reported:
            self._junk_reported = True
            self.report(f"bytes that are not BIS frames are arriving: {data[:16].hex(' ')}")
        return replies

    def tick(self, now: float) -> bytes:
        if not self.streaming:
            if self._start_immediately:
                self.start(now)
            else:
                return b""
        if now - self.next_eeg > 1.0:            # the port was stuck: do not send a burst
            self.next_eeg = now
        out = b""
        while now >= self.next_eeg:
            out += make_frame(self.seq[TYPE_EEG], TYPE_EEG, eeg_data(self.k))
            self.seq[TYPE_EEG] += 1
            self.k += EEG_SAMPLES
            self.eeg_sent += 1
            if self.eeg_sent % 8 == 0:
                t = self.next_eeg - self.started_at
                self.bis = None if self.no_sensor else (self.fixed_bis if self.fixed_bis is not None
                                                        else synthetic_bis(t))
                out += make_frame(self.seq[TYPE_PROCESSED], TYPE_PROCESSED,
                                  values_data(self.bis, self.no_sensor))
                self.seq[TYPE_PROCESSED] += 1
                self.values_sent += 1
            self.next_eeg += EEG_PERIOD_S
        return out

    def status_line(self) -> str:
        clock = datetime.datetime.now().strftime("%H:%M:%S")
        if self.streaming:
            shown = "no sensor" if self.no_sensor else (f"BIS {self.bis:.1f}" if self.bis is not None else "")
            head = f"streaming: {self.eeg_sent} EEG frames, {self.values_sent} values frames, {shown}"
        else:
            head = "silent, waiting for the start request"
        return f"{clock}  {head} | from VitalRecorder: {self.bytes_in} bytes, {self.acks} frames answered"


def run(device: str, started: bool = False, bis: Optional[float] = None, no_sensor: bool = False,
        seconds: Optional[float] = None, status: float = 5.0, baud: int = BIS_BAUD,
        opener: Callable = open_port, stop: Optional[threading.Event] = None,
        report: Optional[Callable[[str], None]] = None) -> BisSimulator:
    if report is None:
        def report(line: str) -> None:
            print(line, flush=True)
    stop = stop or threading.Event()
    sim = BisSimulator(started, bis, no_sensor, report)
    ser = opener(PortSpec("BIS", device, baud), timeout=0.01)
    report(f"Simulated BIS on {device} at {baud} 8N1. "
           + ("Streaming now, like a monitor already started." if started else
              "Silent until the start request: connect the BIS in VitalRecorder on the other port.")
           + " Ctrl+C to stop.")
    begin = time.monotonic()
    next_status = begin + status if status else None
    hinted = False
    try:
        while not stop.is_set():
            data = ser.read(ser.in_waiting or 1)
            now = time.monotonic()
            reply = sim.feed(data, now)
            out = reply + sim.tick(now)
            if out:
                ser.write(out)
            if not hinted and not sim.streaming and sim.bytes_in == 0 and now - begin >= WAIT_HINT_S:
                hinted = True
                report(f"Nothing from VitalRecorder in {WAIT_HINT_S:.0f} s. Does it have the BIS on the other port? "
                       f"(if it already had it, remove it and add it again, so that it sends the request). Is the "
                       f"cable a null-modem? With --started it streams without waiting for the request.")
            if next_status is not None and now >= next_status:
                report(sim.status_line())
                next_status = now + status
            if seconds is not None and now - begin >= seconds:
                break
    except KeyboardInterrupt:
        pass
    except (serial.SerialException, OSError) as e:
        report(f"Port error: {e}")
    finally:
        ser.close()
    report(f"\nStopped: {sim.eeg_sent} EEG frames and {sim.values_sent} values frames sent; "
           f"{sim.bytes_in} bytes from VitalRecorder, {sim.acks} frames answered.")
    if sim.request:
        report(f"VitalRecorder's start request: {sim.request.hex(' ')}")
    return sim


CABLE_PATTERN = bytes(range(32, 96))


def check_cable(a: str, b: str, opener: Callable = open_port, baud: int = BIS_BAUD,
                timeout: float = 1.0) -> tuple:
    """Sends a pattern from a to b and from b to a. Returns (a_to_b, b_to_a, lines)."""
    lines, ok = [], []
    sa = opener(PortSpec("SIM", a, baud), timeout=0.05)
    try:
        sb = opener(PortSpec("VR", b, baud), timeout=0.05)
    except Exception:
        sa.close()
        raise
    try:
        for src, dst, name in ((sa, sb, f"{a} -> {b}"), (sb, sa, f"{b} -> {a}")):
            dst.read(dst.in_waiting or 0)
            src.write(CABLE_PATTERN)
            got = b""
            end = time.monotonic() + timeout
            while len(got) < len(CABLE_PATTERN) and time.monotonic() < end:
                got += dst.read(len(CABLE_PATTERN) - len(got))
            if got == CABLE_PATTERN:
                lines.append(f"  {name}: OK")
                ok.append(True)
            elif got:
                lines.append(f"  {name}: {len(got)} bytes arrive, but not the ones sent: same speed?")
                ok.append(False)
            else:
                lines.append(f"  {name}: nothing arrives")
                ok.append(False)
    finally:
        sa.close()
        sb.close()
    if not any(ok):
        lines.append("  The cable carries no data between the two ports: if it is a straight cable, a "
                     "null-modem is needed (it crosses pins 2 and 3).")
    elif not ok[1]:
        lines.append("  Data only reaches VitalRecorder: its start request will not reach the simulator; "
                     "use --started.")
    return ok[0], ok[1], lines


def yes(answer: str) -> bool:
    return answer.strip().lower() in ("y", "yes", "s", "si", "sí")       # s/si/sí: Spanish, for earlier users


def main(argv=None, opener: Callable = open_port, stop: Optional[threading.Event] = None,
         ask: Callable[[str], str] = input, ports_fn: Callable = all_ports,
         sleep: Callable[[float], None] = time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Simulated BIS in binary mode, with synthetic EEG and values.")
    parser.add_argument("port", nargs="?",
                        help="port that sends, the simulator's (COM4); without it, asks which one")
    parser.add_argument("--vr", metavar="PORT", help="port that receives, VitalRecorder's: tests the cable first")
    parser.add_argument("--started", action="store_true",
                        help="stream from the beginning, without waiting for the start request")
    parser.add_argument("--bis", type=float, help="fixed BIS (default: 30 to 70 and back every 2 minutes)")
    parser.add_argument("--no-sensor", action="store_true", help="values as without a sensor (all 0x8000)")
    parser.add_argument("--seconds", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--status", type=float, default=5.0, help="seconds between status lines (0: none)")
    parser.add_argument("--baud", type=int, default=BIS_BAUD, help=f"speed (default {BIS_BAUD})")
    args = parser.parse_args(argv)
    if args.bis is not None and not 0 <= args.bis <= 100:
        print("--bis goes from 0 to 100.")
        return 2

    def out(line: str) -> None:
        print(line, flush=True)

    port, vr = args.port, args.vr
    try:
        if port is None:
            out("Port that SENDS (the simulator's, as if it were the BIS):")
            port = choose_port("Which one is it?", ask, out, ports_fn, sleep)
            out(f"  Sends: {port}\n")
            out("Port that RECEIVES (the one VitalRecorder will open):")
            vr = choose_port("Which one is it?", ask, out, ports_fn, sleep, exclude=(port,), allow_skip=True)
            out(f"  Receives: {vr}\n" if vr else "  Cable not tested.\n")
    except (KeyboardInterrupt, EOFError):
        out("\nCancelled.")
        return 1
    if vr:
        if vr == port:
            out("The port that sends and the one that receives must be different.")
            return 2
        out(f"Testing the cable between {port} and {vr}...")
        try:
            to_vr, from_vr, lines = check_cable(port, vr, opener, args.baud)
        except (serial.SerialException, OSError, ValueError) as e:
            out(f"  Cannot open the ports: {e}")
            out("  (if VitalRecorder already has its port open, close it in VitalRecorder during the test)")
            return 1
        for line in lines:
            out(line)
        if not to_vr:
            try:
                if not yes(ask("Start the simulator anyway? [y/N] ")):
                    return 1
            except (KeyboardInterrupt, EOFError):
                return 1
        out(f"\nIn VitalRecorder, set the BIS on {vr} (if it was already there, remove it and add it again).\n")
    try:
        run(port, args.started, args.bis, args.no_sensor, args.seconds, args.status, args.baud,
            opener=opener, stop=stop)
    except (serial.SerialException, OSError, ValueError) as e:
        out(f"Cannot open {port}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
