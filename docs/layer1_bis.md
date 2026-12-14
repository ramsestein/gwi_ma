# Layer 1: BIS, with a Raspberry Pi as protocol converter

**Status: tested.** Masimo takes the Pi's ASCII and VitalRecorder records the
EEG through the Pi.

## Why a converter

The BIS (Medtronic's new model; on BIS VISTA the same options apply) has one
serial port and one serial protocol at a time. VitalDB's
[BIS VISTA guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md)
lists them:

| Serial protocol | Who reads it | What it carries |
| :--- | :--- | :--- |
| ASCII | Masimo; VitalRecorder as device `VISTA` | BIS, SQI, EMG, SR, SEF… No EEG. On our model: 9600 8N1, one line every 5 s |
| Legacy Binary | VitalRecorder as device `BIS (binary)` | The same values every second, and 2 EEG channels at 128 Hz. 57600 8N1 |
| VISTA Binary | Not used by VitalRecorder | — |

Our model's menu offers only two protocols, **ASCII** and **Binary**. Its
Binary is the one VitalRecorder reads with the EEG, that is, the guide's Legacy
Binary. We record it with VitalRecorder device **`VISTA`**, not `BIS (binary)`,
and VitalRecorder records the EEG (tracks `VISTA/EEG1_WAV` and
`VISTA/EEG2_WAV`). We have not tried `BIS (binary)` with this model.

A Y cable does not help: Masimo needs ASCII and research needs the EEG, which
only the binary carries. So the BIS is set to binary and a Raspberry Pi
translates: it reads the binary and gives each side its own.

| Pi port | To | What it does |
| :--- | :--- | :--- |
| 1 | The BIS | Reads the binary (EEG and values). If the BIS is silent, sends it the start request, as VitalRecorder does. Sends nothing else |
| 2 | Masimo | One ASCII line every 5 s, in the format of the BIS in ASCII mode, built from the latest values. Nothing while the BIS is silent, like a disconnected monitor |
| 3 | Research PC | Forwards the binary as it arrives: VitalRecorder sees a BIS (device `VISTA`) and records the EEG as usual |

The Pi is the BIS's only host. Masimo does not depend on the research PC: if the
PC goes off, port 2 carries on.

## Setup

```
BIS ── USB-RS232 adapter ── Pi, port 1

Pi, port 2 ── adapter ══ F-F null-modem ══ Masimo's cable ── Masimo concentrator

Pi, port 3 ── adapter ══ F-F null-modem ══ USB-RS232 adapter ── research PC
```

### Parts

| Part | Notes |
| :--- | :--- |
| Raspberry Pi 3B (or later), SD card and official power supply | With 3 or 4 USB adapters a weak supply causes brown-outs (`vcgencmd get_throttled` must print `0x0`) |
| 3 USB-RS232 adapters for the Pi | FTDI preferred: they have a serial number, so the Pi recognises them in any socket. Galvanically isolated when there is a patient |
| 1 USB-RS232 adapter on the research PC | The BIS's adapter on the PC's hub |
| 2 female-female null-modems | Pi ⇄ Masimo and Pi ⇄ PC. A female-male one plus a female-female gender changer also works |
| Masimo's cable that went to the BIS | Unchanged |

**Why null-modems.** A USB-RS232 adapter plugs straight into the BIS and works:
the BIS port is female and transmits on pin 2, where the adapter receives.
VitalDB's guide agrees: direct cable only, as a crossover cable can drive the
monitor into an "Unrecoverable Monitor Exception". When the Pi takes the BIS's
place, its adapter transmits on pin 3, so between the Pi and Masimo, or the Pi
and the PC, pins 2 and 3 must be crossed. Details in [cables.md](cables.md).

### The BIS

Serial protocol set to **Binary** (our model's menu offers only ASCII and
Binary). On BIS VISTA the option is called Legacy Binary, and VitalDB's guide
gives the menu path: MENU → Next → Next → Maintenance → Serial Protocol → Legacy
Binary → Save Setting, then power-cycle the monitor. After power-on or a change
of protocol, the BIS stays silent until a host sends the start request; the Pi
sends it.

## Install and start

The Pi software has its own repository:
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi)
(its interface and README are in Spanish). It needs only Python 3 and
`pyserial`, and also runs on Windows. Over SSH on the Pi:

```bash
git clone https://github.com/ramsestein/interfaz_bis_medtronic_raspi.git
```

```bash
cd interfaz_bis_medtronic_raspi && ./install.sh
```

```bash
./puente configurar
```

`configurar` (set up) asks for the three ports in order: connect the cable, plug
the adapter into the Pi and press Enter. Each adapter is assigned by its serial
number (or by its USB socket if it has none), and its cable is tested:

| Port | Test | Good if |
| :--- | :--- | :--- |
| BIS | Listens 3 s; if the BIS is silent, sends it the start request | Frames arrive and it shows BIS, SQI and EMG |
| Masimo | Sends 3 ASCII lines | They reach the other end (Masimo, a terminal at 9600 8N1, or a loopback plug) |
| PC | Waits for VitalRecorder's start request, then forwards the BIS for 15 s | VitalRecorder shows the EEG |

The PC test learns the start request from VitalRecorder and saves it.

To keep it running without the SSH session:

```bash
tmux new -A -s puente ./puente arrancar
```

Or as a service that starts at boot and restarts if it stops:

```bash
./install.sh --servicio
```

On the research PC, VitalRecorder reads the BIS as device `VISTA` on the
COM port of the adapter connected to the Pi, as if it were the monitor
([research_pc.md](research_pc.md)).

## Checks

### Status line

Every 5 s the Pi prints (in Spanish):

```
10:15:02  BIS 45.2  SQI 98.0  EMG 30.1  SEF 15.3 | entra 862 B/s, EEG 8.0/s, valores 1.0/s, malas 0 | puerto 2 abierto: 12 líneas, 0 sin datos | puerto 3 abierto: 540 enviadas, 0 sin enviar
```

- Normal: about 862 B/s in, EEG 8/s, values 1/s and `malas 0` (no bad frames);
  port 2 lines sent and port 3 frames sent keep growing.
- `BIS -` with `SQI 0.0` is what the monitor sends when it is not computing the
  BIS (poor sensor signal). The Pi passes it on: Masimo shows dashes, as with the
  BIS connected directly.
- If an adapter is unplugged, the Pi looks for it every 2 s and reopens it when
  it comes back. Ports 2 and 3 never stop the reading of the BIS.

### Compare with the real BIS

Two tools in this repository compare a capture of the BIS connected directly to
the PC with one of the Pi's port. Captures are taken with Wireshark + USBPcap
(or `serial_tap`), with the same PC adapter both times.

**Port 2 against the BIS in ASCII:**

```bash
py -m src.protocols.bis_ascii_compare dumps\bis_real.pcapng dumps\pi_port2.pcapng
```

Line length and ending, extra bytes, period, the line's clock, header and
handshake lines.

**Port 3 against the BIS in Legacy Binary** (with VitalRecorder opening the port):

```bash
py -m src.protocols.bis_binary_compare dumps\bis_binary.pcapng dumps\pi_port3.pcapng
```

Frame kinds, sizes and rates, sequence gaps, checksums, extra bytes, EEG
regularity, unacknowledged requests and handshake lines. If the BIS capture
starts with the BIS silent, it also prints VitalRecorder's start request in hex.

Results so far:

| Comparison | Result |
| :--- | :--- |
| Port 2 against the real ASCII | Same form: 329 bytes, ending `0d 0a 00`, one line every 5 s, same fields and header. The real BIS drives no handshake line, so the Pi's ports 2 and 3 keep DTR and RTS off |
| Port 3 against the real binary | No differences: same frame kinds and sizes, 8 EEG and 1 values frame per second, same regularity, no lost frames or bad checksums |
| Masimo on port 2 | Takes it with the current version. It did not at the first try; the current version turns DTR and RTS off on ports 2 and 3 |

Step-by-step capture procedure:
[development/bridge_prototype.md](development/bridge_prototype.md).

## Troubleshooting

| Symptom | Check |
| :--- | :--- |
| `el BIS está enviando ASCII` (the BIS is sending ASCII) | Set the BIS serial protocol to Binary (Legacy Binary on BIS VISTA) |
| Nothing from the BIS | Power, protocol and cable. If no start request is saved yet, `./puente probar pc` learns it from VitalRecorder |
| Masimo gets nothing | The female-female null-modem between the adapter and Masimo's cable. A loopback plug (pins 2 and 3 joined) tests the adapter alone |
| VitalRecorder does not show the BIS | The null-modem between the two adapters, and the PC adapter's COM port in VitalRecorder, device `VISTA` |
| `está abierto por otro programa` (open by another program) | The service is running: `sudo systemctl stop bis-puente` before `configurar` or `probar` |
| The SSH session drops | With `tmux` or the service the bridge keeps running. If the Pi rebooted (`uptime`), check the power supply (`vcgencmd get_throttled`) |

## Known limitations

- **Impedance is 0 in the ASCII.** The real BIS prints 3 to 8. In the binary it
  is probably in the header of the values message (bytes 24 and 28), not yet
  confirmed ([protocols/bis_binary.md](protocols/bis_binary.md)).
- **Unconfirmed fields.** SR, BISBIT and artifact flags are taken from the
  binary by position, not yet confirmed against the monitor. The ASCII line's
  header is fixed, with our monitor's values.
- **The ASCII line's time is the Pi's.** The Pi 3B has no real-time clock:
  without a network it does not know the exact time. The real BIS keeps its own
  clock too (ours was 10 minutes fast).
- **The start request** is learnt from VitalRecorder in the PC cable test; it is
  not yet built into the code.

## Protocols

- [protocols/bis_ascii.md](protocols/bis_ascii.md): the ASCII line, field by
  field.
- [protocols/bis_binary.md](protocols/bis_binary.md): the binary frames, the
  start request, the EEG and the values.
