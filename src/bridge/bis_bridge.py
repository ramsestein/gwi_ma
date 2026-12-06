"""
BIS bridge: reads the BIS binary stream on port 1 and serves it on the others.

  port 1 (--bis)       the BIS in binary mode, 57600 8N1, DTR and RTS off as
                       VitalRecorder opens it. Only listened to: the monitor
                       streams on its own. Nothing is ever sent to it.
  port 3 (--research)  every frame with a right checksum, forwarded as it
                       arrives, so VitalRecorder on the research PC sees a BIS.
  port 2 (Masimo)      the ASCII emulator, still to write.

Each port reopens on its own after an error or an unplug, and a problem on
port 3 never stops port 1. Only complete frames are forwarded, so after a
reconnection VitalRecorder never gets half a frame.

Every --status seconds it prints the latest values (BIS, SQI, EMG, SEF, SR),
frame rates and errors. With --record it also writes, in the format of
bis_binary, so that vital_correlator can compare it with a .vital:
  <prefix>_frames.csv     one row per frame from the BIS: time, seq, type, hex
  <prefix>_summary.json   start time (t0), ports, counters

Runs on Windows (COM3) and on the Pi (/dev/ttyUSB0); needs only pyserial.

Usage:
  python -m src.bridge.bis_bridge --bis COM3 [--research COM4]
      [--record [PREFIX]] [--status 5] [--seconds N] [--baud 57600]
"""
import argparse
import csv
import datetime
import json
import os
import struct
import sys
import threading
import time
from collections import Counter
from typing import Callable, List, Optional

import serial

from src.acquisition.serial_tap import PortSpec, open_port
from src.protocols.bis_binary import (HEADER, SYNC, TRAILER, TYPE_EEG, TYPE_PROCESSED,
                                      Frame, processed_values)

BIS_BAUD = 57600
MAX_LENGTH = 1024        # longest payload accepted; the BIS sends 80 and 134 bytes
STALE_S = 3.0            # without frames for longer than this, the BIS counts as silent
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
    unplug. Failures are reported once, not on every retry."""

    def __init__(self, label: str, spec: PortSpec, opener: Callable = open_port,
                 retry_s: float = 2.0, clock: Callable[[], float] = time.monotonic,
                 report: Callable[[str], None] = print):
        self.label = label
        self.spec = spec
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


# ---------------------------------------------------------------- the bridge

def _value(v, digits: int = 1) -> str:
    return "-" if v is None else f"{v:.{digits}f}"


class Bridge:

    def __init__(self, bis: Port, research: Optional[Port] = None, recorder: Optional[Recorder] = None,
                 clock: Callable[[], float] = time.monotonic, report: Callable[[str], None] = print):
        self.bis = bis
        self.research = research
        self.recorder = recorder
        self.clock = clock
        self.report = report
        self.reader = FrameReader()
        self.start = clock()
        self.bytes_in = 0
        self.types: Counter = Counter()
        self.forwarded = 0
        self.not_forwarded = 0
        self.from_research = 0
        self.research_head = b""
        self.latest: Optional[dict] = None     # combined block of the last processed-values frame
        self.latest_blocks: Optional[list] = None
        self.latest_t: Optional[float] = None
        self.last_frame_t: Optional[float] = None
        self._window = (0.0, 0, Counter())          # for the rates in the status line

    def elapsed(self) -> float:
        return self.clock() - self.start

    def handle(self, frame: Frame) -> None:
        mtype = frame.msg_type
        self.types[mtype] += 1
        self.last_frame_t = frame.t
        if self.research is not None:
            if self.research.write(frame.raw):
                self.forwarded += 1
            else:
                self.not_forwarded += 1
        if mtype == TYPE_PROCESSED and len(frame.data) >= 120:
            self.latest_blocks = processed_values(frame.data)
            self.latest = self.latest_blocks[2]
            self.latest_t = frame.t
        if self.recorder is not None:
            self.recorder.add(frame)

    def step(self) -> None:
        data = self.bis.read()
        if data:
            self.bytes_in += len(data)
            for frame in self.reader.feed(data, self.elapsed()):
                self.handle(frame)
        elif not self.bis.is_open:
            time.sleep(0.05)
        if self.research is not None:
            back = self.research.drain()
            if back:
                if not self.from_research:
                    self.report(f"port 3: the research PC sent bytes (not forwarded to the BIS): {back[:16].hex(' ')}")
                self.from_research += len(back)
                self.research_head = (self.research_head + back)[:64]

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
        if self.research is not None:
            state = "open" if self.research.is_open else "closed"
            line += f" | port 3 {state}: {self.forwarded} sent, {self.not_forwarded} not sent"
        return line

    def counters(self) -> dict:
        out = {"seconds": round(self.elapsed(), 3), "bytes_in": self.bytes_in,
               "frames": self.reader.frames, "bad_checksum": self.reader.bad_checksum,
               "skipped_bytes": self.reader.skipped,
               "types": {("none" if t is None else f"0x{t:02x}"): n for t, n in sorted(self.types.items(),
                                                                                       key=lambda kv: kv[0] or 0)},
               "bis_port": {"device": self.bis.spec.device, "errors": self.bis.errors,
                            "reopens": self.bis.reopens}}
        if self.research is not None:
            out["research_port"] = {"device": self.research.spec.device, "forwarded": self.forwarded,
                                    "not_forwarded": self.not_forwarded, "errors": self.research.errors,
                                    "reopens": self.research.reopens, "bytes_received": self.from_research,
                                    "received_head": self.research_head.hex(" ")}
        if self.latest is not None:
            out["latest_values"] = self.latest
        return out

    def run(self, seconds: Optional[float] = None, status_s: float = 5.0,
            stop: Optional[threading.Event] = None) -> dict:
        stop = stop or threading.Event()
        next_status = self.elapsed() + status_s if status_s else None
        try:
            while not stop.is_set():
                self.step()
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
            if self.research is not None:
                self.research.close()
            if self.recorder is not None:
                self.recorder.close(self.counters())
        return self.counters()


def main(argv=None, opener: Callable = open_port, stop: Optional[threading.Event] = None) -> int:
    parser = argparse.ArgumentParser(description="BIS bridge: BIS binary on port 1, forwarded to port 3.")
    parser.add_argument("--bis", required=True, help="port 1, the BIS in binary mode (COM3, /dev/ttyUSB0)")
    parser.add_argument("--research", help="port 3, towards VitalRecorder on the research PC")
    parser.add_argument("--baud", type=int, default=BIS_BAUD, help=f"baud rate of ports 1 and 3 (default {BIS_BAUD})")
    parser.add_argument("--record", nargs="?", const="auto",
                        help="write <prefix>_frames.csv and _summary.json (default prefix dumps/bridge_<date>_<time>)")
    parser.add_argument("--status", type=float, default=5.0, help="seconds between status lines (0: none)")
    parser.add_argument("--seconds", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    parser.add_argument("--retry", type=float, default=2.0, help="seconds between attempts to reopen a port")
    args = parser.parse_args(argv)

    if args.research and os.path.normcase(args.research) == os.path.normcase(args.bis):
        print("Port 1 and port 3 must be different ports.")
        return 2

    def report(line: str) -> None:
        print(line, flush=True)

    bis = Port("port 1 (BIS)", PortSpec("BIS", args.bis, args.baud, dtr=False, rts=False),
               opener=opener, retry_s=args.retry, report=report)
    research = None
    if args.research:
        research = Port("port 3 (research)", PortSpec("RESEARCH", args.research, args.baud),
                        opener=opener, retry_s=args.retry, report=report)
    bridge = Bridge(bis, research, report=report)
    recorder = None
    if args.record:
        prefix = args.record
        if prefix == "auto":
            prefix = os.path.join("dumps", datetime.datetime.now().strftime("bridge_%Y%m%d_%H%M%S"))
        info = {"bis_port": args.bis, "research_port": args.research, "baud": args.baud}
        recorder = bridge.recorder = Recorder(prefix, time.time() - bridge.elapsed(), info)
        report(f"Recording to {prefix}_frames.csv")
    report("Listening to the BIS (nothing is sent to it). Ctrl+C to stop.")
    counters = bridge.run(seconds=args.seconds, status_s=args.status, stop=stop)

    types = ", ".join(f"{t} {n}" for t, n in counters["types"].items()) or "none"
    report(f"\nStopped after {counters['seconds']:.0f} s: {counters['bytes_in']} bytes, "
           f"{counters['frames']} frames ({types}), {counters['bad_checksum']} with a bad checksum.")
    if research is not None:
        rp = counters["research_port"]
        report(f"Port 3: {rp['forwarded']} frames sent, {rp['not_forwarded']} not sent, "
               f"{rp['bytes_received']} bytes received from the research PC.")
    if recorder is not None:
        report(f"Saved {recorder.prefix}_frames.csv and _summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
