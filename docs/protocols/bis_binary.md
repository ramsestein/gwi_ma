# BIS binary output (Medtronic's new BIS model)

What we observed capturing with Wireshark + USBPcap while VitalRecorder reads
the monitor in its binary mode (226 s session). VitalRecorder shows the EEG
waveform with this mode.

**Which binary mode this is.** VitalDB's
[BIS VISTA connection guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md)
lists three serial protocols in the BIS menu: ASCII (all numerics; VitalRecorder
device `VISTA`), Legacy Binary (numerics plus the 128 Hz EEG waveform;
VitalRecorder device `BIS (binary)`) and VISTA Binary (a vendor format that
VitalRecorder does not use). The mode described here, which VitalRecorder reads
with the EEG, is the one the guide calls **Legacy Binary**, not VISTA Binary.
Our model's menu offers only ASCII and Binary; its Binary is this one. We read
it with VitalRecorder device `VISTA` (hence the `VISTA/...` track names below),
not `BIS (binary)`.
The guide also warns: use a direct serial cable only; a crossover cable can
drive the monitor into an "Unrecoverable Monitor Exception" screen.

## Confirmed

- **57600 baud, 8N1.** VitalRecorder opens the port with **DTR and RTS at 0**.
- **Start:** after power-on or a change of port mode, the monitor stays silent
  until a host sends it the start request (see "Start request" below). From
  then on it streams on its own, and keeps streaming even if the host closes the
  port. That is why VitalRecorder sent nothing in the first captures (the
  monitor was already started), and why the first `passive_probe` in binary, and
  the bridge after the ASCII session, heard nothing.
- Once started, `passive_probe` also receives it, sending nothing and with any
  combination of DTR and RTS: 862 B/s.
- Everything arrives in frames that start with `BA AB`:
  - 8 per second, of 90 bytes, type `0x32`;
  - 1 per second, of 142 bytes, type `0x34`.

## Start request

Captured with Wireshark from before VitalRecorder was opened, with the monitor
silent (`vr_arranque`):

1. VitalRecorder opens the port: 57600 8N1, DTR and RTS at 0.
2. It waits **1.0 s**. As nothing arrives, it sends **47 bytes**: two host
   frames (routing 1, sequences 0 and 1). The first:
   `ba ab 00 00 0d 00 01 00 04 00 00 00 01 04 00 00 00 00 01 00 00 18 00`
   (payload: u32 4, type `0x401`, sequence 0, 1 data byte `00`). The second is
   still to be copied from the capture.
3. The monitor answers each one, within 14 ms, with an empty frame with routing
   **2** and the same sequence (acknowledgement):
   `ba ab 00 00 00 00 02 00 02 00` and `ba ab 01 00 00 00 02 00 03 00`.
4. 18 ms later it starts sending 0x32 and 0x34, with sequences from 1.

The bridge does the same: if nothing arrives within 1 s, it sends the request,
and repeats it every 5 s while the monitor stays silent. If VitalRecorder sends
its request on port 3, the bridge answers with the acks, as the monitor does.

## Frame (working hypothesis)

| Byte | Size | Field | Example |
| :--- | :--- | :--- | :--- |
| 0 | 2 | Sync `BA AB` | `ba ab` |
| 2 | 2 | Sequence number, u16 LE, one counter per type | `c3 09` = 2499 |
| 4 | 2 | Length L between the header and the checksum | `50 00` = 80 |
| 6 | 2 | Routing: 1 in data and host requests, 2 in acks (no payload) | `01 00` |
| 8 | L | Payload | |
| 8+L | 2 | Checksum: sum of bytes 2 to 8+L−1, u16 LE (confirmed on 1453/1453 frames) | |

Payload:

| Byte | Size | Field | Example |
| :--- | :--- | :--- | :--- |
| 0 | 4 | Reserved | `00 00 00 00` |
| 4 | 4 | Message type, u32 | `32 00 00 00` |
| 8 | 2 | Sequence, repeated | `c3 09` |
| 10 | 2 | Data length, L − 12 | `44 00` = 68 |
| 12 | ... | Data | |

## Type 0x32: EEG (confirmed)

68 data bytes: `02 00` (2 channels), `80 00` (128 Hz) and 32 interleaved int16
samples, i.e. 16 per channel. 8 frames per second × 16 = 128 Hz. In the first
capture, one channel stays almost fixed around −2720 and the other varies.

Confirmed in the second capture: 128.0 Hz measured and no frame lost in 161 s.
Values reach ±32,700 (the int16 limit): saturation, probably with the sensor
removed or poorly attached.

Confirmed against VitalRecorder's `.vital` (third capture, 115 s with the sensor
on):

- channel 1 = `VISTA/EEG1_WAV`, channel 2 = `VISTA/EEG2_WAV`, correlation
  1.0000;
- **µV = 0.05 × counts + 161.7**. The 161.7 µV offset is not understood yet
  (does VitalRecorder add it?);
- VitalRecorder timestamps the samples 0.873 s before the frame arrives: this
  is its own delay and does not affect the bridge.

## Type 0x34: processed values (partly confirmed)

120 data bytes, once per second: like the ASCII line, but every second instead
of every 5. The fields are identified by comparing with the `.vital`.

| Data bytes | Observed content | Hypothesis |
| :--- | :--- | :--- |
| 0-23 | `269`, `263`, `4`, `500000`, `10000000`, `0xecb94ec0`, `100000`, fixed | Versions and configuration constants |
| 24-27 | u16 between 58 and 1324, and u16 1 or 2 | Impedance of one electrode and its state |
| 28-31 | u16 between 423 and 1338, and u16 1 or 2 | Impedance of another electrode and its state |
| 32-47 | `02 03 03 00 03 00 00 00`, `ff` × 8, fixed | Status |
| 48-71 | block 1: channel 1 | See the table below |
| 72-95 | block 2: channel 2 | Only SQI has data; the rest, `0x8000` |
| 96-119 | block 3: combined | What the screen shows |

Bytes 24-31 change from one frame to the next (in a capture of 55 frames, 33
distinct headers). With the sensor on they were 338 and 360, with state 1. If
the unit is 10 Ω, that is 3.4 and 3.6 kΩ, within what the ASCII line prints in
the impedance field (3 to 8 on channel 1, 3 to 5 on channel 2). To be confirmed
by recording ASCII and binary one right after the other, without touching the
sensor.

Fields of each 24-byte block, little-endian integers. `0x8000` = no data.
Confirmed against the numeric tracks of the `.vital` (100 % of 115 seconds):

| Byte in block | Reading | Field | Status |
| :--- | :--- | :--- | :--- |
| 0 | int16 | SR (×0.1?) | Unconfirmed: it was 0 the whole session |
| 2 | int16 ×0.01 | SEF (Hz) | Confirmed |
| 4 | u16 | BISBIT? | Unconfirmed |
| 6 | int16 ×0.1 | BIS | Confirmed |
| 8 | int16 | ? | Unknown |
| 10 | int16 | ? | Unknown |
| 12 | int16 ×0.01 | TOTPOW (dB) | Confirmed |
| 14 | int16 ×0.01 | EMG (dB) | Confirmed |
| 16 | int16 ×0.1 | SQI (%) | Confirmed in all three blocks (SQI_CH1, SQI_CH2, SQI) |
| 18 | u16 | Impedance? | Unconfirmed |
| 20 | u32 | Artifact flags? | Unconfirmed |

The order is that of the 9 fields of each block of the ASCII line (SR, SEF,
BISBIT, BIS, TOTPOW, EMG, SQI, impedance, flags), with two extra fields at 8
and 10 that the ASCII does not carry. The example line in
[`bis_ascii.md`](bis_ascii.md) has values of the same kind as the binary ones:
the port 2 emulator can build each ASCII block from the matching binary block.

In that session blocks 1 and 3 were equal: with only one usable channel, the
combined block is channel 1. The correlator also matched SR_CH1 with a stray
byte (+65), but that is chance: SR was 0 the whole time, and so was that byte.

In the second capture, the 8 values of the three blocks were always `0x8000`:
the monitor was not computing the BIS.

## Tool

```
py -m src.protocols.bis_binary dumps\vr_binario_timeline.csv
```

It splits the frames, identifies the checksum, counts the types and their
rates, and writes the waveform to `_wave_32.csv`, the named processed values to
`_processed.csv` (one column per field and block: `bis_comb`, `sqi_ch1`…) and
the raw fields of the other types to `_fields_<type>.csv`.

To compare with the `.vital` recorded at the same time:

```
py -m src.analysis.vital_correlator dumps\vr_binario3.pcapng recordings
```

Given the `.pcapng`, it decodes the capture directly, without going through the
intermediate files, which may be stale if the capture is saved again under the
same name.

It aligns each waveform channel with the EEG tracks of the `.vital` and works
out the scale in µV per count. For each numeric track (BIS, SQI, EMG…) it looks
for the type 0x34 field, reading and scale that match it.

## To verify

- [x] Checksum.
- [x] EEG scale (µV per count) against the `.vital`: 0.05.
- [ ] Where the 161.7 µV offset comes from.
- [x] SEF, BIS, TOTPOW, EMG and SQI of type 0x34.
- [ ] SR (needs a session with suppression, SR > 0), BISBIT, impedances,
      flags and fields 8 and 10 of each block.
- [ ] Mapping to the fields of the ASCII line, for the port 2 emulator: record
      ASCII and binary with the same events (sensor off, impedance check).
- [x] Why the first `passive_probe` in binary received nothing: the monitor
      waits for the start request.
- [ ] The second frame of the start request, and what each frame means.
- [ ] Other message types: no sensor, impedance check, errors.
