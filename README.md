# gwi_ma: reverse engineering the BIS serial protocols

The toolkit and notes behind layer 1 of the **Método Clínic**, which records
operating-room devices with VitalRecorder on a research PC while a Masimo
concentrator keeps receiving them. The method and the software that runs it
are in
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi):
start there.

This repository is how we got there: tools to capture and decode serial
protocols, the description of the two serial protocols of Medtronic's new BIS
model (ASCII and Binary, which VitalDB's guide calls Legacy Binary), and the
prototype of the Raspberry Pi bridge that converts one into the other.

## What is in this repository

| Path | Contents |
| :--- | :--- |
| `docs/protocols/` | The BIS protocols: [the ASCII line](docs/protocols/bis_ascii.md), field by field, and [the binary frames](docs/protocols/bis_binary.md), start request, EEG and values, checked against `.vital` files |
| `docs/development/` | [The tools](docs/development/tools.md), [preparing a Windows PC for captures](docs/development/windows_setup.md), [the bridge prototype](docs/development/bridge_prototype.md) and comparisons with the real BIS, and [the work plan](docs/development/plan.md) |
| `src/` | Tools to reverse engineer serial protocols (capture, framing, analysis), the BIS decoders and comparators, the BIS simulator and the prototype of the bridge |
| `pi/` | Scripts to run the prototype on the Raspberry Pi |
| `tests/` | Tests, with pseudo-terminals and synthetic data |

Index: [docs/README.md](docs/README.md).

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

- Active probing (sending bytes to a device) only on the bench, never with a
  patient connected.
- Anything plugged into the serial port of a device connected to a patient is
  galvanically isolated.

## Data

This repository is public. Captures, `.vital` files, patient data and IP
addresses are never committed. `dumps/`, `recordings/`, `capture_*`, `*.pcapng`
and `*.vital` are in `.gitignore`.
