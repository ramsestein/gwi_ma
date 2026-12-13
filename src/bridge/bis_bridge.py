"""
BIS bridge: reads the BIS binary stream on port 1 and serves the other ports.

  port 1 (--bis)       the BIS in binary mode, 57600 8N1, DTR and RTS off as
                       VitalRecorder opens it. Once started, the monitor
                       streams on its own. After power-on or a change of
                       mode it stays silent until a host sends the start
                       request: like VitalRecorder, the bridge sends it when
                       nothing has arrived for 1 s, and again every 5 s while
                       the BIS stays silent. Nothing else is ever sent to it
                       (--listen-only: not even that).
  port 2 (--masimo)    the BIS ASCII output, 9600 8N1: one line every 5 s built
                       from the latest processed values (bis_ascii). Nothing
                       while the BIS is silent, like a disconnected monitor.
  port 3 (--research)  every data frame with a right checksum, forwarded as it
                       arrives, so VitalRecorder on the research PC sees a BIS.
                       If VitalRecorder sends its start request (it does when
                       nothing arrives for 1 s), each frame is acknowledged as
                       the BIS does; it never reaches the BIS.

All three ports open with DTR and RTS off: the real BIS drives no handshake
line, and Masimo took the ASCII only after the Pi stopped driving them.

Each port reopens on its own after an error or an unplug. Ports 2 and 3 are
written from their own threads, so a problem on either never stops port 1.
Only complete frames are forwarded, so after a reconnection VitalRecorder never
gets half a frame. Bytes that arrive on ports 2 or 3 are counted and reported,
never forwarded to the BIS. The BIS's acknowledgements of the bridge's start
request are not forwarded to port 3.

Every --status seconds it prints the latest values (BIS, SQI, EMG, SEF, SR),
frame rates and counters. With --record it also writes, in the format of
bis_binary, so that vital_correlator and bis_binary can read it:
  <prefix>_frames.csv     one row per frame from the BIS: time, seq, type, hex
  <prefix>_summary.json   start time (t0), ports, counters

Runs on Windows (COM3) and on the Pi (/dev/ttyUSB0); needs only pyserial.

Usage:
  python -m src.bridge.bis_bridge --bis COM3 [--masimo COM4] [--research COM5]
      [--record [PREFIX]] [--status 5] [--seconds N] [--ascii-period 5]
      [--baud 57600] [--masimo-baud 9600] [--listen-only] [--start-request FILE]
"""
import argparse
import csv
import datetime
import json
import os
import queue
import struct
import sys
import threading
import time
from collections import Counter
from typing import Callable, Dict, List, Optional

import serial

from src.acquisition.serial_tap import PortSpec, open_port
from src.protocols.bis_ascii import build_line
from src.protocols.bis_binary import (HEADER, ROUTING_DATA, SYNC, TRAILER, TYPE_EEG, TYPE_PROCESSED,
                                      Frame, ack_frame, is_ack, processed_raw, processed_values)

BIS_BAUD = 57600
ASCII_BAUD = 9600
MAX_LENGTH = 1024        # longest payload accepted; the BIS sends 80 and 134 bytes
STALE_S = 3.0            # without frames for longer than this, the BIS counts as silent
SILENCE_HINT_S = 10.0    # with not a single byte from the BIS after this long, say what to check
SILENCE_HINT = ("port 1: not a single byte from the BIS in {:.0f} s. Check that it is on, that its serial "
                "output is set to binary and the cable (see docs/development/bridge_prototype.md).")
START_AFTER_S = 1.0      # VitalRecorder sends the start request after 1 s without data
START_RETRY_S = 5.0      # and the bridge repeats it this often while the BIS stays silent
# What VitalRecorder sends to a silent BIS (captured with USBPcap): two host frames,
# each acknowledged by the BIS with an empty frame of routing 2 and the same seq.
# None until the second frame is copied from the capture; --start-request FILE meanwhile.
START_REQUEST: Optional[bytes] = None
WRITE_TIMEOUT_S = 0.5


def sum16(data: bytes) -> int:
    return sum(data) & 0xFFFF


# ---------------------------------------------------------------- frames as they arrive

class FrameReader:
    """Splits the bytes into frames as they arrive. A frame is kept only if its
    checksum (sum of bytes 2..end-2, u16 little-endian) is right; otherwise the
    search for the next sync starts one byte further on."""

    def __init__(self, max_length: int = MAX_LENGTH):
        self.max_length = max_length
        self.buf = bytearray()
        self.offset = 0              # stream position of buf[0]
        self.frames = 0
        self.bad_checksum = 0
        self.skipped = 0             # bytes that were not part of a good frame

    def _drop(self, n: int) -> None:
        del self.buf[:n]
        self.offset += n
        self.skipped += n

    def feed(self, data: bytes, t: Optional[float] = None) -> List[Frame]:
        self.buf += data
        out: List[Frame] = []
        while True:
            j = self.buf.find(SYNC)
            if j < 0:
                keep = 1 if self.buf[-1:] == SYNC[:1] else 0
                self._drop(len(self.buf) - keep)
                break
            if j:
                self._drop(j)
            if len(self.buf) < HEADER:
                break
            length = struct.unpack_from("<H", self.buf, 4)[0]
            if length > self.max_length:
                self._drop(1)
                continue
            end = HEADER + length + TRAILER
            if len(self.buf) < end:
                break
            raw = bytes(self.buf[:end])
            if sum16(raw[2:-TRAILER]) != struct.unpack_from("<H", raw, end - TRAILER)[0]:
                self.bad_checksum += 1
                self._drop(1)
                continue
            out.append(Frame(self.offset, raw, t))
            del self.buf[:end]
            self.offset += end
            self.frames += 1
        return out


# ---------------------------------------------------------------- ports that reopen

class Port:
    """A serial port that reopens itself, every `retry_s`, after an error or an
    unplug. Failures are reported once, not on every retry.

    With `resolve`, the device name is looked up again before every opening
    (an adapter plugged back in can come back as another /dev/ttyUSBn); it
    returns None while the adapter is not connected."""

    def __init__(self, label: str, spec: PortSpec, opener: Callable = open_port,
                 retry_s: float = 2.0, clock: Callable[[], float] = time.monotonic,
                 report: Callable[[str], None] = print,
                 resolve: Optional[Callable[[], Optional[str]]] = None):
        self.label = label
        self.spec = spec
        self.resolve = resolve
        self.opener = opener
        self.retry_s = retry_s
        self.clock = clock
        self.report = report
        self.ser = None
        self.next_try = 0.0
        self.failing = False
        self.reopens = 0
        self.errors = 0

    @property
    def is_open(self) -> bool:
        return self.ser is not None

    def ensure(self) -> bool:
        if self.ser is not None:
            return True
        if self.clock() < self.next_try:
            return False
        if self.resolve is not None:
            try:
                device = self.resolve()
            except Exception as e:                 # never let a lookup stop the bridge
                device, why = None, f"cannot look up the adapter ({e})"
            else:
                why = "adapter not connected"
            if device is None:
                self._failed(why)
                return False
            self.spec.device = device
        try:
            ser = self.opener(self.spec)
            try:
                ser.write_timeout = WRITE_TIMEOUT_S
            except (AttributeError, ValueError, serial.SerialException):
                pass
            self.ser = ser
        except (serial.SerialException, OSError, ValueError) as e:
            self._failed(f"cannot open {self.spec.device}: {e}")
            return False
        if self.failing:
            self.reopens += 1
        self.failing = False
        self.report(f"{self.label}: {self.spec.device} open at {self.spec.baudrate} {self.spec.fmt}")
        return True

    def _failed(self, why: str) -> None:
        self.errors += 1
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        if not self.failing:
            self.report(f"{self.label}: {why}; retrying every {self.retry_s:g} s")
        self.failing = True
        self.next_try = self.clock() + self.retry_s

    def read(self) -> bytes:
        """What has arrived, waiting at most the port timeout for the first byte."""
        if not self.ensure():
            return b""
        try:
            data = self.ser.read(self.ser.in_waiting or 1)
        except (serial.SerialException, OSError) as e:
            self._failed(f"read failed ({e})")
            return b""
        return data

    def drain(self) -> bytes:
        """What has arrived, without waiting."""
        if not self.ensure():
            return b""
        try:
            n = self.ser.in_waiting
            return self.ser.read(n) if n else b""
        except (serial.SerialException, OSError) as e:
            self._failed(f"read failed ({e})")
            return b""

    def write(self, data: bytes) -> bool:
        if not self.ensure():
            return False
        try:
            self.ser.write(data)
            return True
        except serial.SerialTimeoutException:
            return False                       # nobody reading: drop it, keep the port
        except (serial.SerialException, OSError) as e:
            self._failed(f"write failed ({e})")
            return False

    def close(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None


# ---------------------------------------------------------------- recording

class Recorder:
    """Frames from the BIS in bis_binary's _frames.csv format, plus a summary
    with the absolute start time, for vital_correlator."""

    def __init__(self, prefix: str, t0: float, info: dict):
        directory = os.path.dirname(prefix)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self.prefix = prefix
        self.t0 = t0
        self.info = info
        self.count = 0
        self._file = open(f"{prefix}_frames.csv", "w", newline="")
        self._csv = csv.writer(self._file)
        self._csv.writerow(["idx", "t_rel_s", "offset", "seq", "type", "length", "checksum_ok", "hex"])
        self._last_flush = 0.0
        self.write_summary({})

    def add(self, frame: Frame) -> None:
        mtype = frame.msg_type
        self._csv.writerow([self.count, f"{frame.t:.6f}", frame.offset, frame.seq,
                            "" if mtype is None else f"0x{mtype:02x}", len(frame.raw), 1,
                            frame.raw.hex(" ")])
        self.count += 1
        if frame.t - self._last_flush >= 1.0:
            self._file.flush()
            self._last_flush = frame.t

    def write_summary(self, counters: dict) -> None:
        summary = {"t0": self.t0,
                   "start_time": datetime.datetime.fromtimestamp(self.t0).isoformat(timespec="milliseconds"),
                   "tool": "bis_bridge", **self.info, "frames": self.count, **counters}
        with open(f"{self.prefix}_summary.json", "w") as f:
            json.dump(summary, f, indent=2)

    def close(self, counters: dict) -> None:
        self._file.close()
        self.write_summary(counters)


# ---------------------------------------------------------------- output ports

class BisAcknowledger:
    """For port 3: acknowledges every host frame VitalRecorder sends, as the BIS
    does (empty frame, routing 2, same seq)."""

    def __init__(self):
        self.reader = FrameReader()
        self.frames = 0

    def __call__(self, data: bytes) -> bytes:
        replies = b""
        for frame in self.reader.feed(data):
            if frame.routing == ROUTING_DATA:
                self.frames += 1
                replies += ack_frame(frame.seq)
        return replies


class Output:
    """An output port served from its own thread, so a slow, stuck or missing
    port never holds up the reading of the BIS. What arrives on it is counted and
    reported once, and never forwarded to the BIS. `responder`, if given, gets
    those bytes and returns what to answer on the same port."""

    def __init__(self, port: Port, maxsize: int = 256, report: Callable[[str], None] = print,
                 responder: Optional[Callable[[bytes], bytes]] = None):
        self.port = port
        self.report = report
        self.responder = responder
        self.answered = 0
        self.queue: "queue.Queue[bytes]" = queue.Queue(maxsize)
        self.sent = 0
        self.not_sent = 0
        self.received = 0
        self.received_head = b""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def send(self, data: bytes) -> None:
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            self.not_sent += 1

    def pump(self, wait: float = 0.0) -> None:
        """One pass: write everything queued, then read what has arrived."""
        try:
            data = self.queue.get(timeout=wait) if wait else self.queue.get_nowait()
        except queue.Empty:
            data = None
        while data is not None:
            if self.port.write(data):
                self.sent += 1
            else:
                self.not_sent += 1
            try:
                data = self.queue.get_nowait()
            except queue.Empty:
                data = None
        back = self.port.drain()
        if back:
            if not self.received:
                self.report(f"{self.port.label}: received bytes (not forwarded to the BIS): {back[:16].hex(' ')}")
            self.received += len(back)
            self.received_head = (self.received_head + back)[:64]
            reply = self.responder(back) if self.responder is not None else b""
            if reply and self.port.write(reply):
                if not self.answered:
                    self.report(f"{self.port.label}: acknowledged the start request, as the BIS does")
                self.answered += 1

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.pump(0.05)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name=self.port.label, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self.pump()
        self.port.close()

    def counters(self) -> dict:
        return {"device": self.port.spec.device, "sent": self.sent, "not_sent": self.not_sent,
                "errors": self.port.errors, "reopens": self.port.reopens,
                "bytes_received": self.received, "received_head": self.received_head.hex(" "),
                "answered": self.answered}


# ---------------------------------------------------------------- the bridge

def _value(v, digits: int = 1) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


class Bridge:

    def __init__(self, bis: Port, research: Optional[Output] = None, masimo: Optional[Output] = None,
                 recorder: Optional[Recorder] = None, ascii_period: float = 5.0,
                 clock: Callable[[], float] = time.monotonic, report: Callable[[str], None] = print,
                 wallclock: Callable[[], datetime.datetime] = datetime.datetime.now,
                 start_request: Optional[bytes] = None):
        self.bis = bis
        self.start_request = start_request
        self.research = research
        self.masimo = masimo
        self.recorder = recorder
        self.ascii_period = ascii_period
        self.clock = clock
        self.report = report
        self.wallclock = wallclock
        self.reader = FrameReader()
        self.start = clock()
        self.bytes_in = 0
        self.types: Counter = Counter()
        self.latest: Optional[dict] = None          # combined block of the last processed-values frame
        self.latest_blocks: Optional[list] = None   # the three blocks, scaled
        self.latest_raw: Optional[list] = None      # the three blocks, raw, for the ASCII line
        self.latest_t: Optional[float] = None
        self.last_frame_t: Optional[float] = None
        self.next_line = ascii_period
        self.lines_skipped = 0                      # ASCII lines not sent: no fresh values
        self.silence_hinted = False
        self.start_requests = 0                     # start requests sent to the BIS
        self.acks = 0                               # acknowledgements received from the BIS
        self.quiet_since: Optional[float] = None    # port 1 open and no frame since then
        self.last_request_t: Optional[float] = None
        self._request_reported = False
        self._window = (0.0, 0, Counter())          # for the rates in the status line

    def elapsed(self) -> float:
        return self.clock() - self.start

    def handle(self, frame: Frame) -> None:
        mtype = frame.msg_type
        self.quiet_since = frame.t
        if is_ack(frame):
            self.acks += 1
            if self._request_reported:
                self.report(f"port 1: the BIS acknowledged the start request (seq {frame.seq})")
            if self.recorder is not None:
                self.recorder.add(frame)
            return
        self.types[mtype] += 1
        self.last_frame_t = frame.t
        self._request_reported = False
        if self.research is not None:
            self.research.send(frame.raw)
        if mtype == TYPE_PROCESSED and len(frame.data) >= 120:
            self.latest_raw = processed_raw(frame.data)
            self.latest_blocks = processed_values(frame.data)
            self.latest = self.latest_blocks[2]
            self.latest_t = frame.t
        if self.recorder is not None:
            self.recorder.add(frame)

    def ascii_tick(self) -> None:
        """Port 2: one line every ascii_period from the latest values, as the
        monitor does in ASCII mode. Nothing while the BIS is silent, as a
        disconnected monitor."""
        if self.masimo is None:
            return
        now = self.elapsed()
        if now < self.next_line:
            return
        self.next_line += self.ascii_period
        if self.next_line <= now:
            self.next_line = now + self.ascii_period
        if self.latest_raw is not None and now - self.latest_t <= STALE_S:
            self.masimo.send(build_line(self.latest_raw, self.wallclock()))
        else:
            self.lines_skipped += 1

    def wake_tick(self) -> None:
        """Port 1: the start request, as VitalRecorder sends it, when the open
        port has had no frame for START_AFTER_S; again every START_RETRY_S."""
        if not self.bis.is_open:
            self.quiet_since = None
            return
        now = self.elapsed()
        if self.quiet_since is None:
            self.quiet_since = now                  # just opened
        if self.start_request is None or now - self.quiet_since < START_AFTER_S:
            return
        if self.last_request_t is not None and now - self.last_request_t < START_RETRY_S:
            return
        self.last_request_t = now
        if self.bis.write(self.start_request):
            self.start_requests += 1
            if not self._request_reported:
                self.report("port 1: the BIS is silent; sent the start request, as VitalRecorder does")
                self._request_reported = True

    def step(self) -> None:
        data = self.bis.read()
        if data:
            self.bytes_in += len(data)
            for frame in self.reader.feed(data, self.elapsed()):
                self.handle(frame)
        elif not self.bis.is_open:
            time.sleep(0.05)
        self.wake_tick()
        self.ascii_tick()

    def check_silence(self) -> None:
        if not self.silence_hinted and self.bytes_in == 0 and self.elapsed() >= SILENCE_HINT_S:
            self.silence_hinted = True
            self.report(SILENCE_HINT.format(self.elapsed()))

    def status_line(self) -> str:
        now = self.elapsed()
        t_prev, bytes_prev, types_prev = self._window
        span = max(now - t_prev, 1e-6)
        rate = (self.bytes_in - bytes_prev) / span
        eeg = (self.types[TYPE_EEG] - types_prev[TYPE_EEG]) / span
        values = (self.types[TYPE_PROCESSED] - types_prev[TYPE_PROCESSED]) / span
        self._window = (now, self.bytes_in, Counter(self.types))

        clock = datetime.datetime.now().strftime("%H:%M:%S")
        if not self.bis.is_open:
            head = "BIS port closed"
        elif self.last_frame_t is None:
            head = "no frames from the BIS yet"
        elif now - self.last_frame_t > STALE_S:
            head = f"no frames from the BIS for {now - self.last_frame_t:.0f} s"
        elif self.latest is None:
            head = "EEG only, no values yet"
        else:
            v = self.latest
            head = (f"BIS {_value(v['bis'])}  SQI {_value(v['sqi'])}  EMG {_value(v['emg'])}  "
                    f"SEF {_value(v['sef'])}  SR? {_value(v['sr?'])}")
        line = (f"{clock}  {head} | in {rate:.0f} B/s, EEG {eeg:.1f}/s, values {values:.1f}/s, "
                f"bad {self.reader.bad_checksum}")
        if self.masimo is not None:
            state = "open" if self.masimo.port.is_open else "closed"
            line += f" | port 2 {state}: {self.masimo.sent} lines, {self.lines_skipped} skipped"
        if self.research is not None:
            state = "open" if self.research.port.is_open else "closed"
            line += f" | port 3 {state}: {self.research.sent} sent, {self.research.not_sent} not sent"
        return line

    def counters(self) -> dict:
        out = {"seconds": round(self.elapsed(), 3), "bytes_in": self.bytes_in,
               "frames": self.reader.frames, "bad_checksum": self.reader.bad_checksum,
               "skipped_bytes": self.reader.skipped,
               "types": {("none" if t is None else f"0x{t:02x}"): n for t, n in sorted(self.types.items(),
                                                                                       key=lambda kv: kv[0] or 0)},
               "bis_port": {"device": self.bis.spec.device, "errors": self.bis.errors,
                            "reopens": self.bis.reopens, "start_requests": self.start_requests,
                            "acks": self.acks}}
        if self.masimo is not None:
            out["masimo_port"] = {**self.masimo.counters(), "lines_skipped": self.lines_skipped}
        if self.research is not None:
            out["research_port"] = self.research.counters()
        if self.latest is not None:
            out["latest_values"] = self.latest
        return out

    def run(self, seconds: Optional[float] = None, status_s: float = 5.0,
            stop: Optional[threading.Event] = None) -> dict:
        stop = stop or threading.Event()
        outputs = [o for o in (self.masimo, self.research) if o is not None]
        for o in outputs:
            o.start()
        next_status = self.elapsed() + status_s if status_s else None
        try:
            while not stop.is_set():
                self.step()
                self.check_silence()
                now = self.elapsed()
                if next_status is not None and now >= next_status:
                    self.report(self.status_line())
                    next_status = now + status_s
                if seconds is not None and now >= seconds:
                    break
        except KeyboardInterrupt:
            pass
        finally:
            self.bis.close()
            for o in outputs:
                o.stop()
            if self.recorder is not None:
                self.recorder.close(self.counters())
        return self.counters()


def load_start_request(path: Optional[str]) -> Optional[bytes]:
    """START_REQUEST, or the frames in the file: every byte must belong to a
    host frame with a right checksum."""
    if path is None:
        return START_REQUEST
    if not os.path.isfile(path):
        raise ValueError(f"{path} does not exist.")
    with open(path, "rb") as f:
        data = f.read()
    reader = FrameReader()
    frames = reader.feed(data)
    if not frames or reader.skipped or reader.buf or any(f.routing != ROUTING_DATA for f in frames):
        raise ValueError(f"{path} is not a start request: it should hold only host frames (BA AB, routing 1).")
    return data


def run_bridge(bis: str, masimo: Optional[str] = None, research: Optional[str] = None, *,
               baud: int = BIS_BAUD, masimo_baud: int = ASCII_BAUD, ascii_period: float = 5.0,
               record: Optional[str] = None, status: float = 5.0, seconds: Optional[float] = None,
               retry: float = 2.0, resolvers: Optional[Dict[str, Callable[[], Optional[str]]]] = None,
               opener: Callable = open_port, stop: Optional[threading.Event] = None,
               report: Optional[Callable[[str], None]] = None,
               start_request: Optional[bytes] = START_REQUEST) -> dict:
    """Run the bridge until Ctrl+C, `stop` or `seconds`. `resolvers` (by role:
    bis, masimo, research) look the device up again on every reopening."""
    resolvers = resolvers or {}
    if report is None:
        def report(line: str) -> None:
            print(line, flush=True)

    def port(role: str, label: str, spec: PortSpec) -> Port:
        return Port(label, spec, opener=opener, retry_s=retry, report=report, resolve=resolvers.get(role))

    bis_port = port("bis", "port 1 (BIS)", PortSpec("BIS", bis, baud, dtr=False, rts=False))
    masimo_out = research_out = None
    if masimo:
        masimo_out = Output(port("masimo", "port 2 (Masimo)", PortSpec("MASIMO", masimo, masimo_baud, dtr=False, rts=False)),
                            report=report)
    if research:
        research_out = Output(port("research", "port 3 (research)", PortSpec("RESEARCH", research, baud, dtr=False, rts=False)),
                              report=report, responder=BisAcknowledger())
    bridge = Bridge(bis_port, research_out, masimo_out, ascii_period=ascii_period, report=report,
                    start_request=start_request)
    recorder = None
    if record:
        prefix = record
        if prefix == "auto":
            prefix = os.path.join("dumps", datetime.datetime.now().strftime("bridge_%Y%m%d_%H%M%S"))
        info = {"bis_port": bis, "masimo_port": masimo, "research_port": research, "baud": baud}
        recorder = bridge.recorder = Recorder(prefix, time.time() - bridge.elapsed(), info)
        report(f"Recording to {prefix}_frames.csv")
    if start_request:
        report("Listening to the BIS; if it is silent, it gets the start request as VitalRecorder sends it. "
               "Ctrl+C to stop.")
    else:
        report("Listening to the BIS (nothing is sent to it). Ctrl+C to stop.")
    if masimo_out is not None:
        report(f"Port 2: one ASCII line every {ascii_period:g} s from the latest values; "
               f"none while the BIS is silent.")
    counters = bridge.run(seconds=seconds, status_s=status, stop=stop)

    types = ", ".join(f"{t} {n}" for t, n in counters["types"].items()) or "none"
    report(f"\nStopped after {counters['seconds']:.0f} s: {counters['bytes_in']} bytes, "
           f"{counters['frames']} frames ({types}), {counters['bad_checksum']} with a bad checksum.")
    if masimo_out is not None:
        mp = counters["masimo_port"]
        report(f"Port 2: {mp['sent']} ASCII lines sent, {mp['not_sent']} not sent, "
               f"{mp['lines_skipped']} skipped (no fresh values), {mp['bytes_received']} bytes received.")
    bp = counters["bis_port"]
    if bp["start_requests"]:
        report(f"Port 1: {bp['start_requests']} start requests sent, {bp['acks']} acknowledgements received.")
    if research_out is not None:
        rp = counters["research_port"]
        report(f"Port 3: {rp['sent']} frames sent, {rp['not_sent']} not sent, "
               f"{rp['bytes_received']} bytes received from the research PC.")
    if recorder is not None:
        report(f"Saved {recorder.prefix}_frames.csv and _summary.json")
    return counters


def main(argv=None, opener: Callable = open_port, stop: Optional[threading.Event] = None) -> int:
    parser = argparse.ArgumentParser(description="BIS bridge: BIS binary on port 1, ASCII on port 2, "
                                                 "binary forwarded on port 3.")
    parser.add_argument("--bis", required=True, help="port 1, the BIS in binary mode (COM3, /dev/ttyUSB0)")
    parser.add_argument("--masimo", help="port 2, the BIS ASCII output towards Masimo")
    parser.add_argument("--research", help="port 3, towards VitalRecorder on the research PC")
    parser.add_argument("--baud", type=int, default=BIS_BAUD, help=f"baud rate of ports 1 and 3 (default {BIS_BAUD})")
    parser.add_argument("--masimo-baud", type=int, default=ASCII_BAUD,
                        help=f"baud rate of port 2 (default {ASCII_BAUD})")
    parser.add_argument("--ascii-period", type=float, default=5.0, help="seconds between ASCII lines (default 5)")
    parser.add_argument("--record", nargs="?", const="auto",
                        help="write <prefix>_frames.csv and _summary.json (default prefix dumps/bridge_<date>_<time>)")
    parser.add_argument("--status", type=float, default=5.0, help="seconds between status lines (0: none)")
    parser.add_argument("--seconds", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--retry", type=float, default=2.0, help="seconds between attempts to reopen a port")
    parser.add_argument("--listen-only", action="store_true", help="never send anything to the BIS")
    parser.add_argument("--start-request", metavar="FILE",
                        help="start request to send to a silent BIS, as raw bytes (e.g. the _H2D.bin that "
                             "usbpcap_conversation writes from a capture of VitalRecorder starting the BIS)")
    args = parser.parse_args(argv)

    try:
        start_request = None if args.listen_only else load_start_request(args.start_request)
    except ValueError as e:
        print(e)
        return 2
    given = [p for p in (args.bis, args.masimo, args.research) if p]
    if len({os.path.normcase(p) for p in given}) != len(given):
        print("Ports 1, 2 and 3 must be different ports.")
        return 2
    run_bridge(args.bis, args.masimo, args.research, baud=args.baud, masimo_baud=args.masimo_baud,
               ascii_period=args.ascii_period, record=args.record, status=args.status,
               seconds=args.seconds, retry=args.retry, opener=opener, stop=stop, start_request=start_request)
    return 0


if __name__ == "__main__":
    sys.exit(main())
