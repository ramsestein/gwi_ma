# Layer 2: Maquet/Getinge Servo ventilator, with a Y cable

**Status: tested.**

Ventilators of the Maquet/Getinge Servo family: Servo-i, Servo-s and Servo-U.

## Why a Y cable

Masimo and VitalRecorder read the ventilator with the same protocol, so nothing
needs translating: the ventilator's serial port just has to reach both.

## The ventilator's serial port

From VitalDB's
[Servo guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fmechanical_ventilators%2Fmaquet_servo.md):

| | Servo-i / Servo-s | Servo-U |
| :--- | :--- | :--- |
| Port | The **bottom** of the two RS 232 ports at the rear of the patient unit (the top one is for service) | RS-232 port (not verified by VitalDB) |
| Serial | 9600 baud, even parity, XON/XOFF. 7 or 8 data bits and 1 or 2 stop bits, auto-detected | 19200 baud |
| Direct connection to a PC | Null-modem adapter (M/F) on the port, then a straight cable to the USB-RS232 adapter | Not verified |
| VitalRecorder device | `Servo-i` | `Servo-u` |

- The port is served by the ventilator's Computer Interface Emulator (CIE),
  which answers the commands of its host as soon as the line is up: the host
  asks and the ventilator answers. Nothing has to be enabled on the ventilator.
- The port is opto-isolated on both input and output: use a properly powered
  USB-RS232 adapter, not one that takes its power from the handshake lines.

## Setup

```
Servo (bottom RS-232 port) ── Y cable ──┬───────────────────────── Masimo concentrator
                                        └── null-modem (in the Y) ── USB-RS232 adapter ── research PC
```

- An RS-232 Y cable: one connector on the ventilator's port and two branches.
- One branch goes to Masimo, as the ventilator's cable did before.
- The other branch has the null-modem built in (pins 2 and 3 crossed), the same
  crossing VitalDB's guide puts on a direct connection, so it plugs straight into
  the research PC's USB-RS232 adapter.

In VitalRecorder, add the ventilator as `Servo-i` (Servo-i and Servo-s) or
`Servo-u` (Servo-U) on that adapter's COM port ([research_pc.md](research_pc.md)).

## Checks

1. **Masimo does not notice the Y.** Masimo shows the ventilator as with the
   original cable, with VitalRecorder open, closed, and with the PC's adapter
   unplugged.
2. **VitalRecorder records** the ventilator's values for the whole case.
3. **To see what reaches the PC branch** without sending anything, with
   VitalRecorder closed:

   ```bash
   py -m src.connection.passive_probe COMx
   ```

   with the Y adapter's COM port instead of `COMx` (`py -m src.utils.serial_ports`
   lists the adapters). It reports the speed, the format, and whether the data is
   text or binary.

## Troubleshooting

| Symptom | Check |
| :--- | :--- |
| VitalRecorder gets nothing | The adapter's COM port and device type in VitalRecorder (`Servo-i` at 9600, `Servo-u` at 19200), and that the adapter is on the branch with the null-modem |
| Masimo loses the ventilator | Remove the Y and go back to the original cable (fallback). Then check the Y on the bench |

## To document

- The Y's wiring: what each branch carries, and whether the PC branch has the
  PC's transmit line connected. The CIE answers commands, so this decides
  whether VitalRecorder asks for its own data or reads the answers to Masimo.
- Whether the same Y has been used with Servo-i, Servo-s and Servo-U.
