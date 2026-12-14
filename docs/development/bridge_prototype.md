# BIS bridge (`bis_bridge`)

> The version to install on the Pi is in
> [interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi):
> `git clone`, `./install.sh` and `./bridge setup`, which assigns each adapter
> and tests its cable ([layer 1](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/layer1_bis.md)).
> This page keeps the prototype that was tested on Windows, the bench tests and
> how to compare the Pi with the real BIS.

| Port | Towards | What it does |
| :--- | :--- | :--- |
| 1 (`--bis`) | The BIS in binary mode | Listens at 57600 8N1 with DTR and RTS at 0, like VitalRecorder. If the BIS is silent for 1 s, it sends it the start request that VitalRecorder sends, and repeats it every 5 s while the BIS stays silent. Nothing else (`--listen-only`: not even that) |
| 2 (`--masimo`) | Masimo | One ASCII line every 5 s, at 9600 8N1, with the latest values from the binary. Nothing while the BIS is silent, like a disconnected monitor |
| 3 (`--research`) | VitalRecorder on the research PC | Forwards every data frame with a good checksum, as is and as soon as it arrives. If VitalRecorder sends its start request, it answers with the acks, like the BIS |

- All three ports open with DTR and RTS off, like the real BIS, which drives
  no handshake line.
- If a port fails or is unplugged, it reopens it on its own every 2 s. Ports 2
  and 3 are written from their own threads: a problem on them never stops
  port 1.
- Anything that arrives on ports 2 or 3 (if Masimo or VitalRecorder send
  something) is counted and reported, and never forwarded to the BIS.
- It only forwards whole frames, so after a reconnection VitalRecorder never
  gets half a frame.
- Every 5 s it writes a line with the latest values and the counters:

  ```
  23:18:09  BIS 89.7  SQI 21.4  EMG 46.4  SEF 19.8  SR? 0.0 | in 862 B/s, EEG 8.0/s, values 1.0/s, bad 0 | port 2 open: 3 lines, 0 skipped | port 3 open: 34 sent, 0 not sent
  ```

  `bad` counts the frames with a bad checksum (dropped).
- With `--record` it saves `<prefix>_frames.csv` and `_summary.json` in the
  `bis_binary` format, so `vital_correlator` can compare the bridge's recording
  with a `.vital`, and `bis_binary` can decode it:
  `py -m src.protocols.bis_binary dumps\bridge1_frames.csv`.

The same code runs on Windows and on the Pi; it only needs `pyserial`.

## Assistant: assign the adapters and start

`src/bridge/cli.py` saves you from knowing which `/dev/ttyUSBn` or `COMn` each
adapter is:

| Command | What it does |
| :--- | :--- |
| `setup` | Asks for the three roles in order (BIS, Masimo, research PC). For each one you plug in its adapter and press Enter: the one that has just appeared is assigned. You can also type the number of one already connected, `s` to skip that role or `q` to quit without saving. After assigning the BIS it listens to it and says whether the binary is arriving. It saves the assignment in `bridge_ports.json` and offers to start |
| `setup masimo` | Reassigns only that role (also `bis` or `research`) |
| `start` | Starts the bridge with the saved assignment (`--record` to record) |
| `show` | The assignment and where each adapter is now |
| `check [PORT]` | Listens to the BIS adapter (or the given port) and says whether the BIS sends binary, ASCII or nothing. It sends nothing |

Each adapter is recognised by its serial number (FTDI adapters have one) or, if
it has none of its own (many Prolific adapters), by the USB socket it is plugged
into. So it does not matter if `/dev/ttyUSB0`, `1` and `2` change order after a
reboot, but **an adapter without a serial number must always go in the same
socket**. If an adapter is missing or unplugged, the bridge keeps looking for it
every 2 s.

On the Pi, over SSH from the PC (`-t` because it asks questions):

```
ssh -t bisbridge ~/gwi_ma/pi/bridge.sh setup
```

To keep it running after closing SSH, run it inside tmux. Ctrl+B then D leaves
it running; the same command goes back in:

```
ssh -t bisbridge tmux new -A -s puente ~/gwi_ma/pi/bridge.sh start
```

`pi/bridge.sh` runs `python -m src.bridge.cli` with the Pi's environment.
`pi/setup.sh` installs tmux. On Windows:

```
py -m src.bridge.cli setup
```

## Test 1: port 1 only

The BIS in binary mode on COM3 and VitalRecorder closed (a COM port cannot be
opened by two programs at once):

```
py -m src.bridge.bis_bridge --bis COM3 --record
```

**Passes if** the status line shows about 862 B/s, EEG 8/s, values 1/s, `bad 0`,
and the BIS, SQI and EMG seen on the monitor's screen. Ctrl+C to stop.

To see what values the unconfirmed fields take (impedance, flags, BISBIT) and
compare them with those of the ASCII:

```
py -m src.protocols.bis_binary dumps\bridge_YYYYMMDD_HHMMSS_frames.csv --show 0
```

## Test 2: port 3 towards VitalRecorder

You need two more USB-RS232 adapters (for example, two of the Pi's) and a
**null-modem** cable or adapter between them. Both adapters are male (like a
PC), so the null-modem must be female-female and cross pins 2 and 3. Only pins
2, 3 and 5 are used.

```
BIS ── COM3 [bridge] COM4 ══ null-modem ══ COM5 [VitalRecorder]
```

1. Check the cable between the two new adapters:

   ```
   py -m src.utils.serial_loopback COM4 COM5 --baud 57600
   ```

2. Start the bridge:

   ```
   py -m src.bridge.bis_bridge --bis COM3 --research COM4 --record
   ```

3. In VitalRecorder, put the BIS on COM5 instead of COM3.

**Passes if** VitalRecorder shows the EEG waveform and the numbers as when
connected directly. For the exact check, record a `.vital` at the same time and
compare it with the bridge's recording:

```
py -m src.analysis.vital_correlator dumps\bridge_YYYYMMDD_HHMMSS recordings
```

It must give r = 1.0000 on both EEG channels, as with the Wireshark capture.

If VitalRecorder shows nothing, look at the bridge's final summary:
- whether VitalRecorder sent bytes on port 3 (`bytes received from the research
  PC`). They are not forwarded to the BIS;
- whether there were frames not sent (`not sent`).

## Test 3: port 2, the emulated ASCII

With two adapters and the null-modem between them, as in test 2: the bridge
writes the ASCII on COM4 and `serial_tap` records it on COM5, as if it were
Masimo:

```
py -m src.bridge.bis_bridge --bis COM3 --masimo COM4
```

In another window:

```
py -m src.acquisition.serial_tap COM5 --baud 9600 --names MASIMO --echo --prefix dumps\emulated_ascii
```

Compare with the real ASCII from the monitor:

```
py -m src.protocols.bis_ascii dumps\emulated_ascii_timeline.csv
py -m src.protocols.bis_ascii dumps\ascii2_timeline.csv
```

**Passes if** both give 329 bytes, ending `0d 0a 00`, one line every 5 s, the
same header and similar values. The date is the PC's or the Pi's, not the
monitor's.

### If Masimo reads the real BIS but not the Pi

Masimo did not take the Pi's ASCII at the first try. It takes it with the
current version of the Pi software, which keeps DTR and RTS off on ports 2 and
3 (this prototype does the same). If it fails again, compare the two outputs as follows.

Record both outputs the same way, with the same PC adapter:

1. **The real BIS in ASCII**, plugged straight into the PC's adapter.
2. **The Pi's port 2**, with the bridge running and receiving the BIS in
   binary, through the same null-modem that goes to Masimo.

With Wireshark (USBPcap; some program must have the port open at 9600) or with
`serial_tap`, a couple of minutes each. `serial_tap` also logs the control lines
the adapter sees (CTS, DSR, DCD, RI); in Wireshark they are only visible with an
FTDI adapter. Then:

```
py -m src.protocols.bis_ascii_compare dumps\real_bis.pcapng dumps\pi_port2.pcapng
```

For each capture it gives the length and ending of the lines, the extra bytes,
how often lines arrive, the line's clock against the PC's, the control lines and
the header. Then it lists every difference in form, which is what can make
Masimo accept one and not the other, and the values separately. If Masimo sends
something, the Pi says so in its status: `puerto 2 (Masimo): llegan bytes`
(port 2 (Masimo): bytes arriving).

### Comparing the BIS binary with the Pi's port 3

The same, with Wireshark (USBPcap) and VitalRecorder opening the PC's port in
binary, a couple of minutes each:

1. **The real BIS in binary**, plugged straight into the PC's adapter. Best
   started with the BIS silent (just powered on, or after changing the serial
   output mode and back to binary): that way VitalRecorder sends the start
   request and the whole request, with its two frames, is in the capture.
2. **The Pi's port 3**, through the null-modem to the same adapter.

```
py -m src.protocols.bis_binary_compare dumps\bis_binary.pcapng dumps\pi_port3.pcapng
```

For each capture it gives which frames arrive (type, size, rate, sequence
numbers, gaps, checksum), the bytes outside frames, how regularly the EEG
arrives, what VitalRecorder sent (the start request in hex) and how long the ack
took, how long it was from opening the port to the first frame, the header of
the values and the control lines (with an FTDI adapter). The Pi forwards the
BIS frames as they are, so the content only differs because the captures are
from different moments; the differences it lists are the ones the Pi can cause:
missing or extra frames, rates, sequence gaps, checksums, EEG in bursts,
requests without an ack and control lines. It also accepts the `_frames.csv`
from `--record` or a `.bin`, without the VitalRecorder part.

## On the Pi

The same, with the Pi's port names. For example, with the Pi's port 3 joined by
a null-modem to the adapter of VitalRecorder's PC:

```
python -m src.bridge.bis_bridge --bis /dev/ttyUSB0 --research /dev/ttyUSB1 --record
```

## BIS simulator (without the monitor)

`src/bridge/bis_simulator.py` behaves like the BIS in binary: it stays silent
until it receives the start request, answers each host frame with its ack (and
prints in hex what the host sent) and emits synthetic EEG and values at the
monitor's rate: 8 frames of type 0x32 and 1 frame of type 0x34 per second, about
862 B/s.

- EEG1: 10 Hz sine of 50 µV. EEG2: 2 Hz sine of 50 µV plus 20 Hz of 10 µV.
- BIS from 30 to 70 and back every 2 minutes (`--bis N` fixes it), SQI 95, EMG
  35, SEF 15, TOTPOW 60. The first 48 bytes of the 0x34 frame are those of a
  real frame.
- `--no-sensor`: as without a sensor (everything `0x8000`). `--started`: emits
  from the start, like a monitor that is already running.

Two adapters joined by a null-modem, on the same PC:

```
py -m src.bridge.bis_simulator
```

It shows the connected ports and asks which one emits (the simulator's) and
which one receives (VitalRecorder's): type its number, or plug in its USB when
asked and press Enter. It tests the cable in both directions, says which port to
set for the BIS in VitalRecorder and starts. With the ports already known:
`py -m src.bridge.bis_simulator COM4 --vr COM6`.

**Passes if** VitalRecorder shows both waveforms and the BIS going up and down.

## If the BIS sends nothing

The bridge warns if not a single byte arrives in 10 s. `check` says what is
happening:

```
py -m src.bridge.cli check COM3
```

- `the BIS is sending ASCII`: the BIS serial output is in ASCII. Change it to
  binary in the menu.
- `nothing heard`: after power-on or a change of mode, the BIS stays silent
  until it receives the start request (section on the start request in
  [bis_binary.md](../protocols/bis_binary.md)). `check`, `setup` and `start`
  send it if the BIS is silent. While the request is not in the code, it is given to them with
  `--start-request` and the `_H2D.bin` file from the capture of VitalRecorder
  starting the BIS:

  ```
  py -m src.bridge.cli check COM3 --start-request dumps\vr_arranque_H2D.bin
  ```

- `nothing heard, not even after the start request`: the BIS is off, in another
  mode, or the cable.

## Pending

- Port 2: the line's header (DSC, PIC, filters, alarms) is fixed with our
  monitor's values; we do not know where to get it from in the binary.
- What the monitor sends in ASCII without a sensor or during the impedance
  check. The bridge sends whatever the binary says (`0x8000` → `0.0`).
- Fixed port names on the Pi (phase 4). The Pi repo already has an optional
  systemd service.

Resolved: Masimo accepts the emulated ASCII (checked with a Masimo unit) with
the current version of the Pi software, which keeps DTR and RTS off on ports 2
and 3. It did not at the first try.
