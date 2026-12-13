"""
BIS simulator: talks like the BIS in binary mode, with synthetic EEG and
values, so VitalRecorder (or the bridge) can be tested without the monitor.

As the monitor does (docs/protocolos/bis_binario.md):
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
                    self.report("vuelven nuestras propias tramas: el puerto está en lazo (¿patillas 2 y 3 "
                                "unidas?), no conectado a VitalRecorder")
                self.echoed += 1
                continue
            replies += ack_frame(f.seq)
            self.acks += 1
            self.request += f.raw
        if replies:
            if not self.streaming:
                self.start(now, FIRST_DATA_S)
            self.report(f"petición de VitalRecorder contestada ({replies.count(SYNC)} tramas). Lo recibido "
                        f"({len(self.request)} bytes): {self.request.hex(' ')}")
        if self.reader.skipped and not self._junk_reported:
            self._junk_reported = True
            self.report(f"llegan bytes que no son tramas del BIS: {data[:16].hex(' ')}")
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
            shown = "sin sensor" if self.no_sensor else (f"BIS {self.bis:.1f}" if self.bis is not None else "")
            head = f"emitiendo: {self.eeg_sent} tramas de EEG, {self.values_sent} de valores, {shown}"
        else:
            head = "callado, esperando la petición de arranque"
        return f"{clock}  {head} | de VitalRecorder: {self.bytes_in} bytes, {self.acks} tramas contestadas"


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
    report(f"BIS simulado en {device} a {baud} 8N1. "
           + ("Emite ya, como un monitor ya arrancado." if started else
              "Callado hasta la petición de arranque: conecta el BIS en VitalRecorder en el otro puerto.")
           + " Ctrl+C para parar.")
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
                report(f"Nada de VitalRecorder en {WAIT_HINT_S:.0f} s. ¿Tiene el BIS en el otro puerto? (si ya lo "
                       f"tenía, quítalo y vuelve a añadirlo, para que envíe la petición). ¿El cable es "
                       f"null-modem? Con --started emite sin esperar la petición.")
            if next_status is not None and now >= next_status:
                report(sim.status_line())
                next_status = now + status
            if seconds is not None and now - begin >= seconds:
                break
    except KeyboardInterrupt:
        pass
    except (serial.SerialException, OSError) as e:
        report(f"Error en el puerto: {e}")
    finally:
        ser.close()
    report(f"\nParado: {sim.eeg_sent} tramas de EEG y {sim.values_sent} de valores enviadas; "
           f"{sim.bytes_in} bytes de VitalRecorder, {sim.acks} tramas contestadas.")
    if sim.request:
        report(f"Petición de arranque de VitalRecorder: {sim.request.hex(' ')}")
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
                lines.append(f"  {name}: bien")
                ok.append(True)
            elif got:
                lines.append(f"  {name}: llegan {len(got)} bytes, pero no los enviados: ¿la misma velocidad?")
                ok.append(False)
            else:
                lines.append(f"  {name}: no llega nada")
                ok.append(False)
    finally:
        sa.close()
        sb.close()
    if not any(ok):
        lines.append("  El cable no lleva datos entre los dos puertos: si es un cable directo, hace falta un "
                     "null-modem (cruza las patillas 2 y 3).")
    elif not ok[1]:
        lines.append("  Solo llega hacia VitalRecorder: no le llegará su petición de arranque al simulador; "
                     "usa --started.")
    return ok[0], ok[1], lines


def yes(answer: str) -> bool:
    return answer.strip().lower() in ("s", "si", "sí", "y", "yes")


def main(argv=None, opener: Callable = open_port, stop: Optional[threading.Event] = None,
         ask: Callable[[str], str] = input, ports_fn: Callable = all_ports,
         sleep: Callable[[float], None] = time.sleep) -> int:
    parser = argparse.ArgumentParser(description="BIS simulado en binario, con EEG y valores sintéticos.")
    parser.add_argument("port", nargs="?",
                        help="puerto que emite, el del simulador (COM4); sin él, pregunta cuál es")
    parser.add_argument("--vr", metavar="PUERTO", help="puerto que recibe, el de VitalRecorder: prueba antes el cable")
    parser.add_argument("--started", action="store_true",
                        help="emitir desde el principio, sin esperar la petición de arranque")
    parser.add_argument("--bis", type=float, help="BIS fijo (por defecto, de 30 a 70 y vuelta cada 2 minutos)")
    parser.add_argument("--no-sensor", action="store_true", help="valores como sin sensor (todo 0x8000)")
    parser.add_argument("--seconds", type=float, help="parar tras estos segundos (por defecto, hasta Ctrl+C)")
    parser.add_argument("--status", type=float, default=5.0, help="segundos entre líneas de estado (0: ninguna)")
    parser.add_argument("--baud", type=int, default=BIS_BAUD, help=f"velocidad (por defecto {BIS_BAUD})")
    args = parser.parse_args(argv)
    if args.bis is not None and not 0 <= args.bis <= 100:
        print("--bis va de 0 a 100.")
        return 2

    def out(line: str) -> None:
        print(line, flush=True)

    port, vr = args.port, args.vr
    try:
        if port is None:
            out("Puerto que EMITE (el del simulador, como si fuera el BIS):")
            port = choose_port("¿Cuál es?", ask, out, ports_fn, sleep)
            out(f"  Emite: {port}\n")
            out("Puerto que RECIBE (el que abrirá VitalRecorder):")
            vr = choose_port("¿Cuál es?", ask, out, ports_fn, sleep, exclude=(port,), allow_skip=True)
            out(f"  Recibe: {vr}\n" if vr else "  Sin probar el cable.\n")
    except (KeyboardInterrupt, EOFError):
        out("\nCancelado.")
        return 1
    if vr:
        if vr == port:
            out("El puerto que emite y el que recibe tienen que ser distintos.")
            return 2
        out(f"Pruebo el cable entre {port} y {vr}...")
        try:
            to_vr, from_vr, lines = check_cable(port, vr, opener, args.baud)
        except (serial.SerialException, OSError, ValueError) as e:
            out(f"  No puedo abrir los puertos: {e}")
            out("  (si VitalRecorder ya tiene abierto el suyo, ciérralo en VitalRecorder durante la prueba)")
            return 1
        for line in lines:
            out(line)
        if not to_vr:
            try:
                if not yes(ask("¿Arrancar el simulador igualmente? [s/N] ")):
                    return 1
            except (KeyboardInterrupt, EOFError):
                return 1
        out(f"\nEn VitalRecorder, pon el BIS en {vr} (si ya estaba, quítalo y vuelve a añadirlo).\n")
    try:
        run(port, args.started, args.bis, args.no_sensor, args.seconds, args.status, args.baud,
            opener=opener, stop=stop)
    except (serial.SerialException, OSError, ValueError) as e:
        out(f"No puedo abrir {port}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
