# BIS ASCII output (Medtronic's new BIS model)

What we observed with `passive_probe` and `serial_tap` on the serial port of
the new model, in the mode it came configured with (the one Masimo uses).

VitalDB's
[BIS VISTA connection guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md)
calls this mode ASCII (all numerics); VitalRecorder reads it as device
`VISTA`. The guide gives 57600 baud for the monitor's serial port in general;
on our model the ASCII output runs at 9600 8N1 (measured, see below).

## Confirmed

- **It talks on its own**, without host requests: the PC only listened.
- **9600 baud, 8N1.**
- **One line every 5.00 s**, of **329 bytes**: 326 text characters and
  **CR LF NUL** (`0d 0a 00`) at the end.
- **No EEG waveform**: the output is about 66 bytes per second, and a single
  EEG channel at 128 Hz with 16 bits already needs 256 B/s.
- In 2 minutes no line with the column names appeared.

## Format

Date and time (`MM/DD/YYYY HH:MM:SS`, 19 characters) and 34 fields of 8
characters. Each field ends in `|`. Numbers are right-aligned and words (`On`,
`None`, `Off`, `No`) left-aligned.

Example (date changed):

```
01/01/2026 00:00:00|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    19.8|    00db|    89.5|    63.9|    46.4|    21.4|      10|00000000|     0.0|     0.0|    8000|     0.0|     0.0|     0.0|    25.7|       7|00000000|     0.0|    19.8|    00db|    89.5|    63.9|    46.4|    21.4|       0|00000000|
```

## Meaning of the fields

It matches the column layout of the BIS VISTA `.spa` exports, as we remember
it. **Confirmed against the screen** (second session, 93 s): SEF (19-20 on
screen), BIS (97) and EMG (44.5-52.2) are at positions 2, 4 and 6 of the
combined block. In that session the header did not change: `10`, `27`, `On`,
`None`, `Off`, `Off`, `No`.

| Field | Example | Hypothesis |
| :--- | :--- | :--- |
| 0 | `01/01/2026 00:00:00` | Date and time of the monitor's clock |
| 1 | `10` | DSC (digital signal converter) |
| 2 | `27` | PIC |
| 3 | `On` | Filters |
| 4 | `None` | Active alarm |
| 5 | `Off` | Low alarm limit |
| 6 | `Off` | High alarm limit |
| 7 | `No` | Alarm silenced |
| 8-16 | block 1 | Channel 1 |
| 17-25 | block 2 | Channel 2 |
| 26-34 | block 3 | Combined |

Each block has 9 fields:

| Position | Example | Hypothesis | Why it fits |
| :--- | :--- | :--- | :--- |
| 1 | `0.0` | SR, suppression ratio (%) | 0 in an awake person |
| 2 | `19.8` | SEF, spectral edge frequency (Hz) | Between 15 and 20 Hz |
| 3 | `00db` | BISBIT, status flags in hex | Changes with no numeric pattern |
| 4 | `89.5` | BIS | Between 89 and 97: awake |
| 5 | `63.9` | Total power (dB) | Around 62 |
| 6 | `46.4` | EMG (dB) | Around 42: high, awake |
| 7 | `21.4` | SQI (%) | Rises from 21 to 100 as the signal settles |
| 8 | `10` | Impedance | Small integer |
| 9 | `00000000` | Artifact flags in hex | Changes to `00000080`, `00000288`… |

Notes on the blocks:
- block 3 repeats block 1, except the impedance, which is 0;
- block 2 has only SQI and impedance, with BISBIT `8000` and the rest at 0;
- in the second session: impedance 12-13 on channel 1 and 6-9 on channel 2;
  artifact flags `00000000`, `00000008`, `00000080`, `00000088`,
  `00000208`, `00000280`, `00002000`; BISBIT `00a1`, `02a1`, `02b1`, `00b1`.

## Relation to the binary

Each ASCII block is the binary block at the same position in type 0x34
([`bis_binary.md`](bis_binary.md)), without its two unknown fields:

- values in tenths (SR, BIS, SQI) are written with one decimal;
- values in hundredths (SEF, TOTPOW, EMG) are rounded to one decimal. We do not
  know whether the monitor rounds or truncates;
- `0x8000` (no data) is printed as `0.0`, as in channel 2;
- BISBIT as 4 hex digits, flags as 8, impedance as an integer.

SEF, BIS, TOTPOW, EMG and SQI are confirmed from both sides. SR, BISBIT,
impedance and flags come from the field order: the same values still have to be
seen in the binary (`bis_binary` shows the range of each field).

`src/protocols/bis_ascii.py` builds the line from the binary and summarizes an
ASCII capture:

```
py -m src.protocols.bis_ascii dumps\ascii2_timeline.csv
```

It reports the line length and ending, the period, the header values, the
range of each field, and whether the formatter rebuilds each line byte for
byte. Use it to compare the real ASCII with the bridge's port 2 output.

## To verify

- [x] SEF, BIS and EMG match the screen.
- [x] The third byte of the line ending: `00`.
- [ ] Whether the line with the column names is sent when the monitor starts or
      when the port mode changes.
- [ ] What changes with no sensor, during the impedance check and with
      artifacts.
- [ ] Whether the 5 s interval can be set in the menu.
- [ ] Whether it is the same format as the BIS VISTA ASCII, which is the one
      Masimo reads.
