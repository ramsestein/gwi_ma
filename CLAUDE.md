# gwi_ma

Documentation of the Método Clínic (getting OR devices to both a Masimo
concentrator and a research PC with VitalRecorder), plus the toolkit used to
reverse engineer the serial protocols. Meant to be shared with the VitalDB team,
so the repo is in English: docs, README, tool output. (The Pi repo,
interfaz_bis_medtronic_raspi, keeps its Spanish interface.) README.md is the
entry point; the method is in `docs/` (index `docs/README.md`):
- layer 1, Medtronic BIS: a Raspberry Pi reads its Legacy Binary, sends ASCII to
  Masimo and forwards the binary to VitalRecorder (device `VISTA`, the user's
  choice; VitalDB's guide gives `BIS (binary)` for Legacy Binary)
  (`docs/layer1_bis.md`). Tested.
- layer 2, Maquet/Getinge Servo-i/s/U ventilator: RS-232 Y cable on the bottom
  RS-232 port, one branch to Masimo (Masimo sends the commands), the other
  without TX (null-modem built in, listen only) to the PC's adapter;
  VitalRecorder device `Servo-i` (9600 E, XON/XOFF) or `Servo-u` (19200)
  (`docs/layer2_ventilator.md`). Tested.
- layer 3, Dräger Infinity C700 monitor: RS-232 splitter on the P2500 export link
  with Masimo (Masimo polls), PC branch without TX (listen only); VitalRecorder
  device `Infinity` (`docs/layer3_monitor.md`). Bench only: VitalRecorder records
  through it; OR test pending. The user does not want the splitter's model or
  wiring documented.
- shared: `docs/method.md`, `docs/cables.md`, `docs/research_pc.md`,
  `docs/operating_room.md`; BIS protocols in `docs/protocols/`; development
  notes in `docs/development/`.
Device ports, cables, serial settings and VitalRecorder device types come from
VitalDB's Hardware Connection Guide
(https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md)
and its per-device pages, linked from the layer docs.
The user reported (Dec 2026) layers 1 and 2 tested and layer 3 bench only.
Earlier notes called the ventilator Dräger and the monitor Philips, which was
wrong.

## BIS VISTA → Masimo bridge (layer 1)

A Raspberry Pi acts as a translator with three USB-RS232 ports: port 1 talks the
BIS binary protocol (which carries the raw EEG) as the BIS host; port 2 emulates
the BIS ASCII output towards a Masimo concentrator; port 3 forwards the BIS
binary so the research PCs keep their current VitalRecorder setup. The binary
mode is Legacy Binary: VitalDB's BIS VISTA guide lists ASCII (VitalRecorder
device `VISTA`), Legacy Binary (numerics + 128 Hz EEG, device `BIS (binary)`)
and VISTA Binary (not used by VitalRecorder), and warns that a crossover cable
on the BIS can cause an "Unrecoverable Monitor Exception". Captures are done on a Windows PC with
VitalRecorder and Wireshark + USBPcap, and the translator is prototyped on that
PC (BIS <-> PC <-> Masimo) before moving to the Pi. Plan, phases and open
decisions: `docs/development/plan.md`. Windows setup: `docs/development/windows_setup.md`.
Read them before working on this project.

The BIS available now is Medtronic's new model (exact name to be confirmed,
possibly BIS Advance). Findings so far (plan phase 1.0):
- ASCII mode: talks on its own, 9600 8N1, one 329-byte line every 5 s, no EEG
  (`docs/protocols/bis_ascii.md`).
- The new model's menu offers only "ASCII" and "Binary" (renamed; the user,
  Dec 2026); its Binary is VitalDB's Legacy Binary.
- Binary mode: 57600 8N1 (any DTR/RTS). After power-on or a mode change the BIS
  is silent until a host sends the start request (VitalRecorder: 1 s after opening
  without data, 47 bytes = two host frames, routing 1, seq 0/1; the BIS acks each
  with an empty routing-2 frame, same seq). Then it streams on its own, even after
  the host closes the port. `BA AB` frames: type 0x32 8/s (EEG, 2 ch at 128 Hz)
  and type 0x34 1/s (processed values). Confirmed against `.vital`: EEG
  µV = 0.05·counts + 161.7 (offset unexplained), ch1 = EEG1, ch2 = EEG2; 0x34 has
  3 blocks of 24 B at data +48/+72/+96 (ch1, ch2, combined) with SEF ×0.01 at b+2,
  BIS ×0.1 at b+6, TOTPOW ×0.01 at b+12, EMG ×0.01 at b+14, SQI ×0.1 at b+16;
  SR, BISBIT, impedances and flags still unconfirmed. Decoder:
  `src/protocols/bis_binary.py`; check against `.vital`:
  `src/analysis/vital_correlator.py`; notes in `docs/protocols/bis_binary.md`.
  The user keeps `.vital` files in `recordings/` (gitignored, on their PC).
- Cabling: a USB-RS232 adapter plugs straight into the BIS and works (ASCII and
  binary), so the BIS port is female and sends on pin 2. Masimo's cable plugs
  into the BIS, so towards Masimo the Pi needs a female-female null-modem, the
  same as towards the research PC (Pi port 3 to a PC adapter: tested, works).
- ASCII line ends in CR LF NUL; each ASCII block is the binary block printed
  (`src/protocols/bis_ascii.py` builds it and rebuilds real lines byte for byte).
- Masimo did not take the Pi's ASCII at the first try; it takes it with the
  current version (DTR/RTS off on ports 2 and 3; user, Dec 2026).
  `src/protocols/bis_ascii_compare.py` compares a capture of the real BIS ASCII
  with one of port 2 (USBPcap .pcapng or serial_tap): line form, period, line
  clock against the PC's, and the handshake lines the adapter saw (serial_tap
  logs CTS/DSR/DCD/RI; usbpcap_conversation reads them from FTDI status bytes).
  Result: same form (length, ending, fields, header, period). The real BIS
  drives no handshake line (CTS/DSR/DCD/RI off), while the Pi showed them on
  through the null-modem, so the Pi repo's port 2 now keeps DTR/RTS off. The
  ASCII impedance from the Pi is always 0 (binary block +18 is 0) while the real
  BIS prints 3..8 (ch1) and 3..5 (ch2): impedance is elsewhere in 0x34, most
  likely data +24 and +28 (u16, each followed by a u16 state 1/2): 338 and 360
  in a later capture, i.e. 3.4 and 3.6 kΩ if the unit is 10 Ω (to confirm with
  ASCII and binary captured one right after the other). The BIS clock was
  10 min ahead of the PC's.
- `src/protocols/bis_binary_compare.py` does the same for the binary: real BIS
  vs Pi port 3, both captured with USBPcap while VitalRecorder has the port.
  It lists what the Pi can change (frame kinds, sizes, rates, seq gaps,
  checksums, extra bytes, EEG bursts, unacked requests, handshake lines) and
  prints VitalRecorder's start request in hex. First run: no differences in
  frame kinds, sizes, rate, EEG regularity, seq gaps or checksums. Lines not
  compared (the Pi capture used a non-FTDI adapter); the Pi repo's port 3 now
  keeps DTR/RTS off too. VitalRecorder sent nothing in either capture (the BIS
  was already streaming), so the start request is still missing.
- Translator: `src/bridge/bis_bridge.py`. Port 1 listens to the BIS; port 2 sends
  one ASCII line every 5 s from the latest 0x34 values (none while the BIS is
  silent); port 3 forwards checksum-valid frames to VitalRecorder. Ports 2/3 run
  in their own threads and all ports reopen on their own; `--record` writes
  bis_binary's `_frames.csv`. Usage and bench tests: `docs/development/bridge_prototype.md`.
- Setup and start from a terminal (SSH on the Pi): `src/bridge/cli.py`
  (`setup` assigns adapters by plugging them one at a time and saves
  `bridge_ports.json`, gitignored; `start`, `show`, `check`). Adapters are found by
  serial number, else USB socket. Pi wrapper: `pi/bridge.sh`.
- The bridge sends that start request when port 1 has been silent 1 s (repeats
  every 5 s; `--listen-only` disables it) and acks VitalRecorder's request on
  port 3. `START_REQUEST` in bis_bridge.py is None until the second frame is copied
  from the capture; `--start-request FILE` (a `_H2D.bin`) meanwhile.
- BIS simulator: `src/bridge/bis_simulator.py` (silent until the start request,
  acks it and prints it in hex, then synthetic 0x32 8/s + 0x34 1/s; the 0x34
  header is copied from a real frame). For testing VitalRecorder or the bridge
  without the monitor, over a null-modem between two adapters.
- Deployable version for the Pi: github.com/ramsestein/interfaz_bis_medtronic_raspi
  (`git clone`, `./install.sh`, `./puente configurar` assigns each adapter and
  tests its cable, `./puente arrancar`; optional systemd service). Its PC cable
  test learns the start request from VitalRecorder. Port bridge changes there;
  this repo keeps the prototype and the protocol work.

Key decisions so far:
- The research PC (VitalRecorder, USB hub) is where every OR device is
  recorded; the Pi is only the BIS protocol converter in front of it. The
  Servo ventilator reaches Masimo and the PC through a Y cable whose PC branch
  has no TX (null-modem built in): the PC only hears the answers to Masimo. The Dräger C700 monitor reaches the PC through a splitter on its
  link with Masimo; the PC branch has no TX, so the PC only hears the monitor's
  answers to Masimo (nothing while Masimo is not polling).
- The Pi is the only host of the BIS. Ports 2 and 3 are served from the Pi's
  latest data; no request-by-request translation, so Masimo never depends on the
  research PC.
- Protocols are learnt with only a PC and the BIS (no Masimo yet): ASCII by
  logging what the BIS emits, binary by capturing VitalRecorder's USB traffic.
- VitalRecorder `.vital` files are the ground truth for decoding, when VitalRecorder
  supports the device; otherwise screen values and the device's own export.
- Active probing (sending bytes to the BIS) only on the bench, never with a patient.
- Binary mode: Legacy Binary (the one VitalRecorder reads with the EEG).
- Masimo accepts the emulated ASCII (checked with a Masimo unit, Dec 2026).

## Working model

- The Pi (Raspberry Pi 3B, aarch64, Python 3.13, 1 GB RAM) is driven over SSH
  from the user's Ubuntu PC. It does not run Claude.
- Capture and translator code must run on both Windows (COM ports) and the Pi
  (/dev/tty*), with only the standard library and `pyserial`.
- Cloud sessions cannot reach the Pi. Write code here, push to `main`, and the
  user pulls and runs it, pasting the output back.
- Commit straight to `main`.

## Rules

- This repository is public. Never commit captures, `.vital` files, patient data,
  IP addresses or other hospital details. The only exception is the method's
  name, "Método Clínic", which the user chose to publish. `dumps/` and
  `capture_*` are gitignored.
- Run tools from the repo root as modules: `python -m src.<layer>.<tool>`.
- Imports between packages are absolute (`from src.analysis import protocol_manager`).
- Tests: `python -m pytest -q tests`. New tools get unittest-style tests, with
  pty or synthetic data instead of real ports.
