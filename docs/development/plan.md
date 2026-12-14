# Plan: BIS VISTA → Masimo bridge with a Raspberry Pi

> Historical work document: the plan, phases and decisions with which the BIS
> converter was built. For the current method see
> [the method](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/method.md), and for the resulting BIS setup
> [layer 1](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/layer1_bis.md), both in interfaz_bis_medtronic_raspi.

## Goal

Today the BIS VISTA sends the **ASCII** protocol through its serial port to the
Masimo concentrator, and the ASCII does not carry the EEG waveform. We want the
waveform without losing what Masimo receives.

Solution: a Raspberry Pi that acts as a bridge, with three USB-RS232 adapters.

```
BIS VISTA ⇄ [1: binary, the Pi is the host] ⇄ Raspberry Pi ⇄ [2: ASCII, the Pi emulates the BIS] ⇄ Masimo
                                                    └──⇄ [3: Legacy Binary, the Pi emulates the BIS] ⇄ PC with VitalRecorder
```

- **Port 1, BIS:** the Pi keeps its own binary session with the monitor, as
  VitalRecorder does, and stores the latest values and the EEG.
- **Port 2, Masimo:** the Pi behaves exactly like a BIS in ASCII mode, with the
  same format, the same timing and the same states (sensor disconnected,
  artefact, low SQI…).
- **Port 3, research:** the Pi behaves like a BIS in binary mode, so
  VitalRecorder connects to it as if it were the monitor and records the
  waveform. It answers VitalRecorder's requests with the data from its own
  session. The plan said "Vista Binary" here; the mode is Legacy Binary (see
  below).
- The three sides are decoupled. **The Pi is the only host of the BIS.** If
  VitalRecorder talked to the BIS through the Pi, Masimo would depend on the
  research PC being switched on.
- If the BIS goes back to ASCII (for example, after a restart), the Pi detects
  it and passes it to Masimo as is.
- **Decided:** port 3 outputs the binary mode the computers already use, to keep
  their drivers and formats. The plan said Vista Binary; per VitalDB's guide it
  is Legacy Binary.

**BIS serial modes.** According to VitalDB's
[BIS VISTA connection guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md),
the BIS serial protocol options are:
- **ASCII:** numerics. VitalRecorder device `VISTA`.
- **Legacy Binary:** numerics plus the EEG at 128 Hz. VitalRecorder device
  `BIS (binary)`.
- **VISTA Binary:** vendor format, not used by VitalRecorder.

So the binary mode the bridge reads (port 1) and forwards (port 3), the one
VitalRecorder reads with the EEG, is Legacy Binary. The guide also warns to use
a direct serial cable only: a crossover cable can put the monitor into an
"Unrecoverable Monitor Exception".

**New model.** The BIS we have now is Medtronic's new model (exact name to be
confirmed, possibly the BIS Advance). Phase 1 starts by auditing it from scratch
(phase 1.0). Results:
- in ASCII it talks on its own at 9600 8N1, one line every 5 s, no EEG;
- in binary it streams on its own at 57600 8N1, and **VitalRecorder reads it
  with the EEG waveform** without sending it anything. So the new model's binary
  is the one the Pi will read on port 1 and forward on port 3;
- compared with the `.vital`, the EEG is decoded exactly (2 channels at 128 Hz,
  0.05 µV per count), and so are BIS, SQI, EMG, SEF and TOTPOW. SR, BISBIT,
  impedances and flags are still missing
  ([bis_binary.md](../protocols/bis_binary.md)).

The protocols are not public. We learn them with only the PC and the BIS:

- the **ASCII**, by logging what the BIS emits;
- the **binary**, by watching VitalRecorder, which already speaks it, and using
  its `.vital` files (values already decoded) as the reference.

**Where it fits.** The research PC, with VitalRecorder and a USB hub, collects
all the devices in the operating room. The Pi is only needed for the BIS,
because Masimo and VitalRecorder read the monitor with different protocols: it
is a protocol converter between the BIS and that PC.

| Device | How it reaches the research PC |
| :--- | :--- |
| BIS | Through the Pi (port 3), in binary |
| Maquet/Getinge Servo ventilator | A Y cable: one branch to Masimo (which sends the commands), the other, without TX and with the null-modem, to the PC's USB adapter: the PC only listens ([layer 2](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/layer2_ventilator.md)) |
| Dräger Infinity C700 monitor | An RS-232 splitter on the monitor ⇄ Masimo link (Masimo is the one that asks the monitor for data). The PC branch has no TX: the PC only listens. On the bench, VitalRecorder records through it ([layer 3](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/layer3_monitor.md)) |

## Working model

- The code lives in `gwi_ma` and is pushed to `main`.
- The Pi (Raspberry Pi 3 Model B, 64-bit, Python 3.13) is driven over SSH from
  the team's PC. It does not run Claude.
- Only what the bridge needs is installed on the Pi: Python, `pyserial` and git.
  Heavy analysis (numpy, scipy, plots) is done on the PC.
- **The repository is public.** No capture, `.vital`, patient data or IP address
  goes into the repo. Bench captures are kept locally or in a private
  repository.

## What we need

### Hardware

| Item | Purpose |
| :--- | :--- |
| Raspberry Pi 3B, SD card, official power supply | The bridge (we already have it) |
| 3 USB-RS232 adapters for the Pi, preferably with an FTDI chip and **galvanic isolation** | Ports 1 (BIS), 2 (Masimo) and 3 (research) |
| 1 USB-RS232 adapter for the capture PC | Connect VitalRecorder to the BIS |
| DB-9 null-modem and gender-changer cables or adapters | Pi ⇄ Masimo and Pi ⇄ research PC. A USB-RS232 adapter plugs straight into the BIS and works: its port is female and transmits on pin 2. So both need a female-female null-modem (Pi ⇄ PC tested) |
| Multimeter | Find which pin each device transmits on |
| PC with VitalRecorder and USB capture (see below) | Reference host that speaks binary with the BIS |
| BIS VISTA with a test sensor or simulator (whatever Clinical Engineering has) | Bench capture sessions |
| Masimo concentrator, when it arrives | Final validation of port 2 |

Whenever the BIS is connected to a person, everything plugged into its serial
port must be isolated.

### Capture on the PC

**Decided: a Windows PC**, with VitalRecorder and Wireshark + USBPcap.
`usbpcap_conversation` already reads these captures. `serial_tap` (with Python
and `pyserial`) can also be used on that PC:

- for the ASCII of phase 1a;
- in bridge mode, with two physical adapters, to put the PC between two devices
  (no virtual ports needed; com0com does not work with Secure Boot).

### Software

**Already available in `gwi_ma`:**

| Tool | Use |
| :--- | :--- |
| `bis_bridge` | The bridge: listens to the BIS binary (port 1), emulates the ASCII towards Masimo (port 2) and forwards the frames to VitalRecorder (port 3); reopens the ports on its own, shows the latest values and records ([bridge_prototype.md](bridge_prototype.md)) |
| `bridge.cli` | Terminal assistant for the bridge (SSH on the Pi): assigns the adapters by plugging them in one at a time, starts, shows the assignment and checks whether the BIS is sending (`pi/bridge.sh`) |
| `bis_ascii` | Builds the BIS ASCII line from the binary and summarises an ASCII capture (format, period, range of each field) to compare the real line with the emulated one |
| `vital_correlator` | Compares the decoded capture with the `.vital`: EEG scale and which field is each value (BIS, SQI, EMG, SR, SEF…) |
| `bis_binary` | Decoder of the BIS binary: frames, checksum, types, EEG waveform and fields ([bis_binary.md](../protocols/bis_binary.md)) |
| `passive_probe` | Listens to a port at every speed and format without sending anything, and says whether the device talks on its own, at what speed, in text or binary, with what bursts and header |
| `serial_tap` | Timestamped capture of one or two ports, on Windows or on the Pi. Listen mode (passive Y, never writes) or bridge mode (forwards between the two ports). Typed event marks. Same `_timeline.csv` format as `usbpcap_conversation` |
| `serial_loopback` | Loopback test between two adapters joined by a null-modem: lost or corrupt frames and delay, at several speeds |
| `serial_ports` | Lists the USB-serial adapters and generates the udev rules for fixed names |
| `pi/setup.sh` | Prepares the Pi: packages, `dialout` group, repo and venv with `pyserial` |
| `data_logger` | Simple logging of a port to a binary file |
| `usbpcap_conversation` | Ordered VitalRecorder ⇄ BIS conversation and port settings, from a USBPcap capture |
| `baud_detector` | Port speed |
| `framing_scanner`, `packet_finder`, `stat_analyzer` | Frame structure |
| `checksum_cracker` | Checksum or CRC |
| `entropy_analyzer`, `semantic_explorer`, `lut_detector`, `bit_analyzer` | Meaning of the fields |
| `waveform_profiler`, `fft_analyzer` | Locate and validate the EEG in the frames |
| `differential_analyzer` | Compare sessions (different states) |
| `handshake_replay` | Replay the protocol start-up from the Pi |

**To be written in `gwi_ma`:**

| Tool | Phase | What it does |
| :--- | :--- | :--- |
| BIS simulator | 3 | Replays recorded sessions to test the Pi without a monitor |
| Bridge service | 4 | systemd, watchdog, "pass through" mode, logging and read-only image |

**External:** VitalRecorder, Wireshark with USBPcap and the `vitaldb` library
(pip, on the analysis PC).

### Information and requests (start now, they take time)

- BIS VISTA manual: the sections on the serial protocol and the service menu.
- New model: operator and service manuals (data outputs, connectors, serial port
  modes), whether it is compatible with the BIS VISTA protocols, and whether its
  case export software (BIS Advance Connect, if it is that model) can serve as a
  reference for values and EEG.
- Medtronic: specification of the ASCII, Vista Binary and Legacy Binary
  protocols, and what comes out of the USB type B port.
- Masimo: what its BIS driver expects in ASCII (speed, format, whether it sends
  requests).
- Clinical Engineering: loan of a BIS and a test sensor for the bench, and
  approval of the setup.
- Regulatory: in-house manufacturing under article 5.5 of the MDR, risk
  analysis and, if it is research, the research ethics committee (CEIm).

## Phases

The bridge is written in Python with `pyserial`, so the same code runs on
Windows (prototype, phase 3) and on the Pi (phase 4).

### Phase 0: preparation

**Windows PC** (step-by-step guide in [windows_setup.md](windows_setup.md)):
- [ ] Python, git and the repo, with the dependencies.
- [ ] Wireshark with USBPcap.
- [ ] VitalRecorder.
- [ ] USB-RS232 adapter recognised as a COM port, without USB suspend, and if it
      is FTDI, with 1 ms latency.
- [ ] `check_setup` without failures.
- [ ] Dry run without the BIS: loopback test with a USBPcap capture, and
      `usbpcap_conversation` rebuilds both directions.

**Pi:**
- [x] Reachable over SSH with a key (`ssh bisbridge`).
- [ ] `pi/setup.sh` (git, venv, `pyserial`, `dialout` group, repo).
- [ ] udev rules with `serial_ports` (`/dev/ttyBIS`, `/dev/ttyMASIMO`, `/dev/ttyRESEARCH`).
- [ ] `serial_loopback` between two adapters, at several speeds.

**Material and requests:** buy what is missing and send the questions to
Medtronic, Masimo and Clinical Engineering.

### Phase 1.0: get to know the new model (audit from scratch)

Without VitalRecorder there is no reference `.vital`, so first we need to know
how the device talks. Everything in this phase only listens, except item 4.

1. **Monitor menu:** what serial or data output options it offers (modes,
   speed) and what connectors it has (DB-9, USB type B, network). Photos of the
   menu and of the back panel.
2. **Does it talk on its own?** `passive_probe` on the port, once for each
   output mode in the menu. It gives speed, text or binary, bursts, period and
   header: `py -m src.connection.passive_probe COM3`. If it says `SILENT`,
   repeat with `--listen 15 --control all`.
3. **VitalRecorder with its BIS driver** on that port, with Wireshark capturing.
   Even if it receives nothing, the capture shows what VitalRecorder asks for
   (the BIS VISTA protocol) and whether the new device answers.
4. **If it is silent and VitalRecorder does not wake it up:** active probing,
   **only on the bench and with no patient**, sending known requests (the ones
   VitalRecorder sends in item 3) and seeing whether it answers. Tool to be
   written when needed.
5. **If it talks:** long sessions with `serial_tap` and event marks, going
   through the states of phase 1. As a reference for values: photos or video of
   the screen with the time, and the device's own export if it has one.

**Done when** we know, for each output mode: whether it talks on its own or has
to be asked, the speed and format, and whether it is text or binary.

### Phase 1: the BIS connected to the PC, in each mode

Setup: BIS ⇄ cable ⇄ USB-RS232 adapter ⇄ Windows PC. One session per BIS serial
port mode: **ASCII**, **Vista Binary** and **Legacy Binary**. (In the end our
model's menu offers only ASCII and Binary, and its Binary is the Legacy Binary.)

- **Start Wireshark before opening the port in VitalRecorder**, to get the port
  settings and the protocol start-up.
- If VitalRecorder receives no data in ASCII, capture the ASCII with
  `serial_tap`. A COM port cannot be opened by two programs at once.
- Questions to answer:
  - does the BIS emit ASCII on its own or does it wait for a request?
  - in which binary mode does VitalRecorder receive the EEG waveform?

**States to go through in each mode** (sessions of 30 minutes or more):
- the BIS starts with the PC already connected;
- the PC connects with the BIS already running;
- sensor disconnected, impedance check, good signal and artefacts;
- the PC disconnects and reconnects;
- the BIS restarts (does it keep the port mode?).

**Keep from each session:** the `.pcapng`, the `.vital` and notes with the time
of each event. If the BIS USB export works at the same time as the serial port,
also export the `.spa`/`.r2a` files: they give the processed values in parallel
and help to cross-check the ASCII against the binary.

**Done when** we have complete sessions of the three modes in all states.

### Phase 2: work out the protocols, on the PC

1. `usbpcap_conversation`: the ordered conversation and the port settings of
   each session.
2. ASCII: fields, separators, timing and how it marks each state. If the USB
   export worked in parallel, the `.spa` says what each column is.
3. Binary:
   - `framing_scanner`, `packet_finder` and `checksum_cracker` give the frames
     and the checksum;
   - host commands: what VitalRecorder sends, in what order and how often;
   - BIS frame types: processed values, EEG, states and errors;
   - `vital_correlator`: where each value goes and its scale, using the `.vital`
     as the reference.
4. Definition of the protocols and decoder.

**Done when** the decoder reproduces the EEG samples and the processed values
of the `.vital` in all sessions, and we understand every message from both
sides.

### Phase 3: bridge prototype on the Windows PC (BIS ⇄ PC ⇄ Masimo)

It needs a Masimo. Until one arrives, another port takes its place and logs what
we send it, compared with the real ASCII from phase 1.

1. **First, listen.** `serial_tap` with the Y (two RX-only adapters) on the
   BIS ⇄ Masimo cable, with the BIS in ASCII. Does Masimo send anything? What
   speed and format does it use?
2. **Then, the bridge.** The BIS runs in binary and the PC is the host. Towards
   Masimo, the PC emulates the ASCII. We check what we capture from the BIS and
   what we send back to Masimo.

**Done when** Masimo shows and records the BIS as with a direct connection, in
all states.

### Phase 4: the bridge on the Pi, with the third port

- Same code as in phase 3, on the Pi: port 1 to the BIS and port 2 to Masimo.
- **Port 3 to the PC with VitalRecorder:** the Pi emulates the BIS in binary
  mode and VitalRecorder captures the waveform as if it were connected to the
  monitor.
- systemd service, watchdog, "pass through" mode if ASCII arrives from the BIS.

**Done when** Masimo and VitalRecorder receive, at the same time, the same as
with a direct connection.

### Phase 5: bench tests

- Endurance tests: 72 hours.
- Induced failures:
  - disconnect the BIS, the sensor, Masimo or VitalRecorder's PC;
  - restart the Pi and the BIS;
  - the BIS going back to ASCII.
- Measure the end-to-end delay.
- Pi image with a read-only file system and no internet.
- Rollback procedure: direct cable and the BIS back to ASCII.

### Phase 6: validation and move to clinical use

- Clinical Engineering: medical electrical system under IEC 60601-1 (isolation,
  leakage).
- Risk analysis and network management with IT (IEC 80001-1).
- In-house manufacturing documentation (article 5.5 of the MDR) and, if it
  applies, the research ethics committee (CEIm).
- Data protection of the EEG on the research PC.
- Controlled pilot.

## Decisions taken

- New model: the EEG waveform comes out in its binary mode, which VitalRecorder
  reads. In that mode the monitor is silent until a host asks it for data.

- Port 3 emulates the binary mode the research computers already use with
  VitalRecorder, so nothing changes on them. Per VitalDB's guide, that mode is
  Legacy Binary (VitalRecorder device `BIS (binary)`). We record it with
  device `VISTA`, which also records the EEG.
- Capture and prototype PC with Windows (VitalRecorder + Wireshark with USBPcap).
- The bridge is prototyped on Windows and then moves to the Pi, with the same
  code.

## Open decisions

| Decision | Resolved in |
| :--- | :--- |
| New model: what outputs does it have, does it talk on its own and does VitalRecorder support it? Result: ASCII on its own at 9600 8N1, one 329-byte line every 5 s, no EEG; binary on its own at 57600 8N1 with EEG, and VitalRecorder treats it as a BIS VISTA ([bis_ascii.md](../protocols/bis_ascii.md), [bis_binary.md](../protocols/bis_binary.md)). Still to know: what each field of the ASCII line is with respect to the binary | Phase 1.0 |
| New model: is its ASCII the same as that of the BIS VISTA that Masimo reads? | Phase 1.0 and Masimo |
| Does the BIS emit ASCII on its own or does it wait for a request? New model: on its own | Phase 1 |
| In which binary mode does VitalRecorder receive the waveform? **Resolved:** Legacy Binary, per VitalDB's BIS VISTA connection guide, which gives device `BIS (binary)`; we record it with device `VISTA` | Phase 1 |
| Binary mode of port 1 (BIS) and port 3 (VitalRecorder): Vista Binary or Legacy Binary. **Resolved:** Legacy Binary, per VitalDB's guide (VISTA Binary is not used by VitalRecorder) | Phase 1 |
| Does Masimo's driver accept the emulated ASCII? **Resolved:** yes, with the current version (DTR and RTS off on ports 2 and 3). It did not accept it at the first try | Phase 3 |
| Isolated adapter model | Phase 0 |
| Does the BIS USB type B port give anything useful in parallel? | Medtronic's answer |
