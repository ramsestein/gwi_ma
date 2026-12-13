"""
Set up and start the BIS bridge from a terminal (over SSH on the Pi, or on Windows).

  setup   Assign each USB-serial adapter to its role, plugging them in one at a
          time when asked (or typing the number of one already connected):
            bis       port 1, the BIS in binary mode
            masimo    port 2, the ASCII output towards Masimo
            research  port 3, the binary output towards VitalRecorder
          Checks that the BIS is heard on its adapter, saves the assignment to
          bridge_ports.json and offers to start the bridge.
          `setup masimo` reassigns only that role and keeps the others.
  start   Starts the bridge with the saved assignment. Each adapter is found
          by its serial number, or else by the USB socket it is plugged into,
          so /dev/ttyUSB0, 1, 2 may swap between reboots without harm. An
          adapter that is missing or unplugged is looked for again every 2 s.
  show    The saved assignment and where each adapter is now.
  check   Listens to the BIS adapter, or to the port given, and says whether
          the BIS sends binary, ASCII or nothing. If it is silent, sends it the
          start request (as VitalRecorder does) and listens again.

The BIS gets nothing but the start request, and only while it is silent;
--listen-only on any command: not even that.

Usage:
  python -m src.bridge.cli setup [bis|masimo|research ...] [--config FILE] [--no-check]
  python -m src.bridge.cli start [--config FILE] [--record [PREFIX]] [--status 5] [--seconds N]
  python -m src.bridge.cli show [--config FILE]
  python -m src.bridge.cli check [PORT] [--config FILE]
"""
import argparse
import datetime
import json
import os
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

import serial

from src.acquisition.serial_tap import PortSpec, open_port
from src.bridge.bis_bridge import (ASCII_BAUD, BIS_BAUD, START_REQUEST, FrameReader, load_start_request,
                                   run_bridge)
from src.protocols.bis_binary import TYPE_PROCESSED, is_ack, processed_values
from src.utils.serial_ports import describe, list_adapters

CONFIG = "bridge_ports.json"
ROLES = (
    ("bis", "Port 1: the BIS (binary in)"),
    ("masimo", "Port 2: Masimo (ASCII out)"),
    ("research", "Port 3: research PC with VitalRecorder (binary out)"),
)
LABELS = dict(ROLES)
PLUG_WAIT_S = 5.0            # how long to wait for a just-plugged adapter to show up


# ---------------------------------------------------------------- adapter identity

def identity(port) -> dict:
    return {"device": port.device, "vid": getattr(port, "vid", None), "pid": getattr(port, "pid", None),
            "serial_number": getattr(port, "serial_number", None) or None,
            "location": getattr(port, "location", None) or None,
            "description": getattr(port, "product", None) or getattr(port, "description", None)}


def find_port(saved: dict, ports) -> Tuple[Optional[object], str]:
    """The connected port that is the saved adapter, and how it was recognised:
    by its serial number if no other adapter shares it, else by the USB socket.
    The port name is used only for ports without USB details."""
    ports = list(ports)
    same_model = [p for p in ports if (getattr(p, "vid", None), getattr(p, "pid", None))
                  == (saved.get("vid"), saved.get("pid"))]
    serial_number = saved.get("serial_number")
    if serial_number:
        hits = [p for p in same_model if getattr(p, "serial_number", None) == serial_number]
        if len(hits) == 1:
            return hits[0], "serial number"
    location = saved.get("location")
    if location:
        hits = [p for p in same_model if getattr(p, "location", None) == location]
        if len(hits) == 1:
            return hits[0], "USB socket"
    if not serial_number and not location:
        hits = [p for p in ports if p.device == saved.get("device")]
        if hits:
            return hits[0], "port name"
    return None, "not connected"


def assigned_devices(roles: Dict[str, dict], ports) -> set:
    found = (find_port(saved, ports)[0] for saved in roles.values())
    return {p.device for p in found if p is not None}


def identity_warning(port, ports) -> Optional[str]:
    serial_number = getattr(port, "serial_number", None)
    twins = [p for p in ports if (p.vid, p.pid, getattr(p, "serial_number", None))
             == (port.vid, port.pid, serial_number)]
    if serial_number and len(twins) == 1:
        return None
    if getattr(port, "location", None):
        return ("this adapter has no serial number of its own: it is recognised by its USB socket, "
                "so always plug it into the same one")
    return "this adapter has no serial number and no USB socket: it is recognised by its port name only"


def load_config(path: str) -> Optional[dict]:
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_config(path: str, roles: Dict[str, dict]) -> None:
    config = {"saved": datetime.datetime.now().isoformat(timespec="seconds"), "roles": roles}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


# ---------------------------------------------------------------- checking the BIS

def check_bis(device: str, opener: Callable = open_port, listen_s: float = 3.0,
              ascii_s: float = 6.0, start_request: Optional[bytes] = START_REQUEST) -> str:
    """Says whether the BIS binary stream is there. Only listens, unless the BIS
    is silent and a start request is given: then it sends it, as the bridge and
    VitalRecorder do, and listens again."""
    def listen(ser, seconds: float) -> bytes:
        data = bytearray()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            data += ser.read(ser.in_waiting or 1)
        return bytes(data)

    def opened(baud: int):
        return opener(PortSpec("BIS", device, baud, dtr=False, rts=False))

    def data_frames(data: bytes):
        return [f for f in FrameReader().feed(data) if not is_ack(f)]

    try:
        woke = False
        ser = opened(BIS_BAUD)
        try:
            data = listen(ser, listen_s)
            frames = data_frames(data)
            if not data and start_request:
                ser.write(start_request)
                woke = True
                data = listen(ser, listen_s)
                frames = data_frames(data)
        finally:
            ser.close()
        if len(frames) >= 3:
            values = [processed_values(f.data)[2] for f in frames
                      if f.msg_type == TYPE_PROCESSED and len(f.data) >= 120]
            bis = values[-1]["bis"] if values else None
            shown = f", BIS {bis:.1f}" if bis is not None else ""
            before = "the BIS was silent; after the start request, " if woke else ""
            return f"OK: {before}BIS binary heard, {len(frames)} frames in {listen_s:g} s{shown}"
        ser = opened(ASCII_BAUD)
        try:
            text = listen(ser, ascii_s)
        finally:
            ser.close()
        if b"|" in text and b"\r\n" in text:
            return "the BIS is sending ASCII (9600): set its serial output to binary"
        if data:
            return f"bytes but no BIS frames at {BIS_BAUD} ({len(data)} bytes): is it the BIS, in binary mode?"
        if woke:
            return ("nothing heard, not even after the start request: is the BIS on, its serial output set "
                    "to binary and the cable in?")
        return ("nothing heard at 57600 or 9600. After power-on or a change of mode the BIS stays silent "
                "until a host sends the start request: run check with --start-request FILE "
                "(see docs/desarrollo/prototipo_traductor.md)")
    except (serial.SerialException, OSError, ValueError) as e:
        return f"cannot open {device}: {e}"


# ---------------------------------------------------------------- setup

def setup(config_path: str, only: Optional[List[str]] = None, check: bool = True,
          ask: Callable[[str], str] = input, out: Callable[[str], None] = print,
          ports_fn: Callable[[], list] = list_adapters, opener: Callable = open_port,
          sleep: Callable[[float], None] = time.sleep,
          start_request: Optional[bytes] = START_REQUEST) -> Optional[Dict[str, dict]]:
    """Asks for each role in turn. Returns the saved roles, or None if cancelled."""
    previous = (load_config(config_path) or {}).get("roles", {})
    todo = [r for r, _ in ROLES if not only or r in only]
    roles = {r: v for r, v in previous.items() if r not in todo}
    out("Assign each adapter to its role. When asked, plug its adapter in and press Enter "
        "(or type the number of one already connected). s = skip this role, q = quit without saving.")

    for role in todo:
        out(f"\n{LABELS[role]}")
        while True:
            before = ports_fn()
            taken = assigned_devices(roles, before)
            free = [p for p in before if p.device not in taken]
            if free:
                out("  Connected and free:")
                for k, p in enumerate(free, 1):
                    out(f"    {k}. {describe(p)}")
            else:
                out("  No free adapter connected.")
            answer = ask("  Plug it in and press Enter, or type a number (s skip, q quit): ").strip().lower()
            if answer == "q":
                out("Nothing saved.")
                return None
            if answer == "s":
                out("  Skipped.")
                break
            chosen = None
            if answer.isdigit():
                n = int(answer)
                if 1 <= n <= len(free):
                    chosen = free[n - 1]
                else:
                    out(f"  There is no {n} in the list.")
                    continue
            elif answer == "":
                known = {p.device for p in before}
                waited, new = 0.0, []
                while True:
                    now = ports_fn()
                    new = [p for p in now if p.device not in known]
                    if new or waited >= PLUG_WAIT_S:
                        break
                    sleep(0.5)
                    waited += 0.5
                if len(new) == 1:
                    chosen = new[0]
                elif not new:
                    out("  No new adapter appeared. Plug it in (or type its number if it was already connected).")
                    continue
                else:
                    out(f"  {len(new)} adapters appeared at once: plug them in one at a time, "
                        f"or type the number of the right one.")
                    continue
            else:
                out("  Press Enter, or type a number, s or q.")
                continue
            out(f"  {LABELS[role].split(':')[0]} = {describe(chosen)}")
            warning = identity_warning(chosen, ports_fn())
            if warning:
                out(f"  Note: {warning}.")
            if role == "bis" and check:
                out("  Listening to the BIS...")
                out(f"  {check_bis(chosen.device, opener, start_request=start_request)}")
            roles[role] = identity(chosen)
            break

    if not roles:
        out("\nNo adapter assigned. Nothing saved.")
        return None
    save_config(config_path, roles)
    out(f"\nSaved to {config_path}:")
    out(format_roles(roles, ports_fn()))
    if "bis" not in roles:
        out("Port 1 (BIS) is not assigned: the bridge cannot start until it is (setup bis).")
    return roles


def format_roles(roles: Dict[str, dict], ports) -> str:
    lines = []
    for role, label in ROLES:
        saved = roles.get(role)
        if saved is None:
            lines.append(f"  {label}: not assigned")
            continue
        port, how = find_port(saved, ports)
        where = f"now {port.device} (by {how})" if port else "not connected now"
        serial_number = saved.get("serial_number") or "-"
        lines.append(f"  {label}: {saved.get('description') or '?'}, serial {serial_number}, "
                     f"USB socket {saved.get('location') or '-'}; {where}")
    return "\n".join(lines)


# ---------------------------------------------------------------- start

def start(config_path: str, record: Optional[str] = None, status: float = 5.0,
          seconds: Optional[float] = None, ports_fn: Callable[[], list] = list_adapters,
          opener: Callable = open_port, stop=None, out: Callable[[str], None] = print,
          start_request: Optional[bytes] = START_REQUEST) -> int:
    config = load_config(config_path)
    if not config or "bis" not in config.get("roles", {}):
        out(f"No port 1 (BIS) in {config_path}. Run first: python -m src.bridge.cli setup")
        return 2
    roles = config["roles"]
    ports = ports_fn()
    devices, used = {}, set()
    for role, label in ROLES:
        if role not in roles:
            continue
        port, how = find_port(roles[role], ports)
        if port is not None and port.device in used:
            out(f"{label}: {port.device} is already used by another role. Run setup again.")
            return 2
        if port is not None:
            used.add(port.device)
            out(f"{label}: {port.device} (found by {how})")
            devices[role] = port.device
        else:
            out(f"{label}: adapter not connected now; looking for it every 2 s")
            devices[role] = roles[role].get("device") or role
    for role, label in ROLES:
        if role not in roles:
            out(f"{label}: not assigned")

    def resolver(saved: dict) -> Callable[[], Optional[str]]:
        def resolve() -> Optional[str]:
            port, _ = find_port(saved, ports_fn())
            return port.device if port is not None else None
        return resolve

    resolvers = {role: resolver(saved) for role, saved in roles.items()}
    run_bridge(devices["bis"], devices.get("masimo"), devices.get("research"), record=record,
               status=status, seconds=seconds, resolvers=resolvers, opener=opener, stop=stop,
               report=lambda line: out(line), start_request=start_request)
    return 0


# ---------------------------------------------------------------- main

def main(argv=None, ask: Callable[[str], str] = input, ports_fn: Callable[[], list] = list_adapters,
         opener: Callable = open_port, stop=None) -> int:
    parser = argparse.ArgumentParser(description="Set up and start the BIS bridge.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_setup = sub.add_parser("setup", help="assign adapters to roles, plugging them in one at a time")
    p_setup.add_argument("roles", nargs="*", metavar="ROLE",
                         help="only these roles: bis, masimo, research (default: all)")
    p_setup.add_argument("--no-check", action="store_true", help="do not listen to the BIS after assigning it")
    p_start = sub.add_parser("start", help="start the bridge with the saved assignment")
    p_start.add_argument("--record", nargs="?", const="auto", help="also record the BIS frames (bis_bridge --record)")
    p_start.add_argument("--status", type=float, default=5.0, help="seconds between status lines (0: none)")
    p_start.add_argument("--seconds", type=float, help="stop after this many seconds (default: until Ctrl+C)")
    sub.add_parser("show", help="the saved assignment and where each adapter is now")
    p_check = sub.add_parser("check", help="listen to the BIS and say whether it sends binary, ASCII or nothing")
    p_check.add_argument("port", nargs="?", help="port to listen to (default: the saved BIS adapter)")
    for p in sub.choices.values():
        p.add_argument("--config", default=CONFIG, help=f"assignment file (default {CONFIG})")
    for p in (p_setup, p_start, p_check):
        p.add_argument("--listen-only", action="store_true", help="never send anything to the BIS")
        p.add_argument("--start-request", metavar="FILE",
                       help="start request for a silent BIS, as raw bytes (e.g. the _H2D.bin of a capture "
                            "of VitalRecorder starting the BIS)")
    args = parser.parse_args(argv)
    start_request = None
    if args.command != "show" and not args.listen_only:
        try:
            start_request = load_start_request(args.start_request)
        except ValueError as e:
            print(e)
            return 2

    def out(line: str) -> None:
        print(line, flush=True)

    if args.command == "setup":
        unknown = [r for r in args.roles if r not in LABELS]
        if unknown:
            out(f"Unknown role {', '.join(unknown)}: use bis, masimo or research.")
            return 2
        try:
            roles = setup(args.config, args.roles, check=not args.no_check, ask=ask, out=out,
                          ports_fn=ports_fn, opener=opener, start_request=start_request)
        except (KeyboardInterrupt, EOFError):
            out("\nNothing saved.")
            return 1
        if roles is None:
            return 1
        if "bis" in roles:
            try:
                answer = ask("\nStart the bridge now? [Y/n] ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                return 0
            if answer in ("", "y", "yes", "s", "si", "sí"):
                return start(args.config, ports_fn=ports_fn, opener=opener, stop=stop, out=out,
                             start_request=start_request)
            out("Start it later with: python -m src.bridge.cli start")
        return 0
    if args.command == "check":
        device = args.port
        if device is None:
            config = load_config(args.config) or {}
            saved = config.get("roles", {}).get("bis")
            if saved is None:
                out(f"No BIS adapter in {args.config}: give the port, e.g. check COM3 or check /dev/ttyUSB0")
                return 2
            port, how = find_port(saved, ports_fn())
            if port is None:
                out("The BIS adapter is not connected.")
                return 1
            device = port.device
        out(f"Listening to {device}...")
        result = check_bis(device, opener, start_request=start_request)
        out(result)
        return 0 if result.startswith("OK") else 1
    if args.command == "start":
        return start(args.config, record=args.record, status=args.status, seconds=args.seconds,
                     ports_fn=ports_fn, opener=opener, stop=stop, out=out, start_request=start_request)
    config = load_config(args.config)
    if not config:
        out(f"No {args.config} yet. Run: python -m src.bridge.cli setup")
        return 1
    ports = ports_fn()
    out(f"{args.config} (saved {config.get('saved', '?')}):")
    out(format_roles(config["roles"], ports))
    assigned = assigned_devices(config["roles"], ports)
    others = [p for p in ports if p.device not in assigned]
    if others:
        out("Other adapters connected:")
        for p in others:
            out(f"  {describe(p)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
