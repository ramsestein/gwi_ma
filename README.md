# Método Clínic: VitalRecorder alongside a Masimo concentrator

How to record operating-room devices with **VitalRecorder** on a research PC
while a **Masimo concentrator** keeps receiving them for clinical use, without
changing what Masimo receives and without Masimo depending on the research PC.

Each device's serial port is already taken by Masimo. The method solves it with
one technique per device, from the simplest to the most complex:

| Layer | Device | Technique | Masimo receives | VitalRecorder receives (device type) | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Medtronic BIS | **Raspberry Pi as protocol converter**: reads the BIS's Legacy Binary and emulates its ASCII output | The usual ASCII | Legacy Binary with the EEG (`BIS (binary)`) | Tested |
| 2 | Maquet/Getinge Servo-i, Servo-s, Servo-U ventilator | **RS-232 Y cable** with the null-modem built in | As usual | The same, on the other branch (`Servo-i` / `Servo-u`) | Tested |
| 3 | Dräger Infinity C700 monitor | **RS-232 splitter** whose PC branch **only listens** (no TX) | As usual: Masimo polls the monitor | The monitor's answers to Masimo (`Infinity`) | Bench |

```
 BIS (Legacy Binary) ──► Raspberry Pi ──┬── ASCII ─────────────► Masimo concentrator
                                        └── binary with EEG ───► research PC

 Servo ventilator ──► Y cable ──┬──────────────────────────────► Masimo concentrator
                                └── null-modem ────────────────► research PC

 Dräger Infinity C700 ◄──► splitter ──┬── both ways ───────────► Masimo concentrator (polls)
                                      └── no TX ───────────────► research PC (listens only)

 Research PC: USB hub, one USB-RS232 adapter per device, and VitalRecorder.
```

Each device's port, cable and serial settings come from VitalDB's
[Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md);
the method adds how to share that port with Masimo.

## Where to start

1. [The method](docs/method.md): principles, the three techniques, how to choose
   one for a new device, validation and safety.
2. Each layer: [BIS](docs/layer1_bis.md), [Servo ventilator](docs/layer2_ventilator.md)
   and [Infinity C700 monitor](docs/layer3_monitor.md).
3. [Cables](docs/cables.md) and the [research PC](docs/research_pc.md).
4. [In the operating room](docs/operating_room.md): checks, what to do if
   something fails, and fallback.

Full index: [docs/README.md](docs/README.md).

## Findings that may help other VitalRecorder users

- **Medtronic's new BIS model** (exact name to be confirmed, possibly BIS
  Advance) works with VitalRecorder like a BIS VISTA: ASCII as `VISTA` (here at
  9600 8N1, one 329-byte line every 5 s) and Legacy Binary as `BIS (binary)`
  (57600 8N1, 2 EEG channels at 128 Hz). Its menu offers only ASCII and
  Binary; Binary is the Legacy Binary. After power-on or a change of protocol
  it stays silent until a host sends the start request, then keeps streaming
  even after the host closes the port. The protocols, reverse engineered from
  VitalRecorder's traffic and checked against `.vital` files, are in
  [docs/protocols/](docs/protocols/).
- **A BIS can feed Masimo and VitalRecorder at once** through a Raspberry Pi that
  reads Legacy Binary and serves ASCII to Masimo and the binary to VitalRecorder
  ([layer 1](docs/layer1_bis.md)).
- **VitalRecorder's `Infinity` driver records through a listen-only branch**
  while Masimo polls the monitor (bench, [layer 3](docs/layer3_monitor.md)).
- **A Servo shares its port** with Masimo through a Y cable
  ([layer 2](docs/layer2_ventilator.md)).

## What is in this repository

| Path | Contents |
| :--- | :--- |
| `docs/` | The method, the BIS protocols and the development notes |
| `src/` | Tools to reverse engineer serial protocols (capture, framing, analysis), the BIS decoders and comparators, the BIS simulator and the prototype of the converter ([tools](docs/development/tools.md)) |
| `pi/` | Scripts to run the prototype on the Raspberry Pi |
| `tests/` | Tests, with pseudo-terminals and synthetic data |

The software installed on the Raspberry Pi lives in its own repository:
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi)
(`git clone`, `./install.sh`, `./puente configurar`, `./puente arrancar`; its
interface is in Spanish).

The tools need only Python 3 and `pyserial`, and run on Windows and Linux. Run
them from the repository root as modules:

```bash
python -m pip install -r requirements.txt
```

```bash
python -m src.utils.serial_ports
```

```bash
python -m pytest -q tests
```

## Safety

- Everything is tested first on the bench, without a patient. A device connected
  to a patient is never sent anything its usual host does not already send.
- Anything plugged into the serial port of a device connected to a patient is
  galvanically isolated. Clinical engineering reviews the setup as a medical
  electrical system (IEC 60601-1).
- The Pi and the cables are an in-house device (article 5.5 of the EU MDR); their
  use in research, with the ethics committee's approval.
- Every layer has a fallback: go back to the original cable.
- Follow each manufacturer's instructions; where this documentation and a
  manufacturer's manual disagree, the manual wins.

## Data

This repository is public. Captures, `.vital` files, patient data and IP
addresses are never committed. `dumps/`, `recordings/`, `capture_*`, `*.pcapng`
and `*.vital` are in `.gitignore`.
