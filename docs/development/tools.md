# The gwi_ma tools

gwi_ma ("Ghost in the Machine") started as a toolkit for working out unknown
serial protocols of medical devices. With it, the two BIS protocols (ASCII and
binary) were learnt without the manufacturer's documentation: the ASCII by
logging what the BIS emits, and the binary by watching VitalRecorder, which
already speaks it, and comparing with its `.vital` files.

All tools are run from the repository root as modules:
`python -m src.<layer>.<tool>` (on Windows, `py -m ...`). They work on Windows
and Linux (the Pi too) with only `pyserial`; the numerical analysis tools also
use what is in `requirements.txt`.

## Tools used in the method

| Tool | Purpose |
| :--- | :--- |
| `src.utils.serial_ports` | Lists the USB-serial adapters (VID:PID, serial number, USB socket) |
| `src.utils.check_setup` | Checks that the PC or the Pi is ready (Python, packages, Wireshark/USBPcap, VitalRecorder, adapters) |
| `src.utils.serial_loopback` | Loopback test of one adapter (loopback plug) or of two joined by a null-modem: lost or corrupt frames and delay |
| `src.connection.passive_probe` | Listens to a port at every speed and format without sending anything: whether the device talks on its own, at what speed, text or binary, bursts and header |
| `src.acquisition.serial_tap` | Records one or two ports with timestamps (and the control lines). In listen mode it never writes; in bridge mode it forwards between the two |
| `src.acquisition.usbpcap_conversation` | Ordered PC ⇄ device conversation and port settings, from a Wireshark + USBPcap capture |
| `src.protocols.bis_ascii` | Builds the BIS ASCII line and summarises an ASCII capture (format, period, range of each field) |
| `src.protocols.bis_binary` | Decodes the BIS binary: frames, checksum, types, EEG and values |
| `src.protocols.bis_ascii_compare` | Compares the ASCII of the real BIS with that of the Pi's port 2 |
| `src.protocols.bis_binary_compare` | Compares the binary of the real BIS with that of the Pi's port 3, and extracts VitalRecorder's start request |
| `src.analysis.vital_correlator` | Compares a decoded capture with the `.vital`: EEG scale and which field is each value |
| `src.bridge.bis_bridge`, `src.bridge.cli` | Prototype of the BIS bridge ([bridge_prototype.md](bridge_prototype.md)). The version for the Pi is in [interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi) |
| `src.bridge.bis_simulator` | Simulates a BIS in binary, to test VitalRecorder or the bridge without the monitor |

## The rest of the toolkit

| Folder | Contents |
| :--- | :--- |
| `src/connection/` | Physical layer: speed (`baud_detector`), control lines, replay of the start-up (`handshake_replay`) |
| `src/acquisition/` | Port logging and capture extraction |
| `src/framing/` | Frames: header finders, SLIP/HDLC, checksums and CRC (`checksum_cracker`) |
| `src/analysis/` | Meaning of the fields: entropy, statistics, tables, differences between sessions |
| `src/signals/` | Waveforms: locate and validate waves in the frames (`waveform_profiler`, `fft_analyzer`) |
| `src/simulation/` | Simulators and fuzzers, **bench only** |
| `src/security/` | Encryption detection |
| `src/llm/` | Optional agent with an LLM (DeepSeek) that runs these tools: `python run_pipeline.py`, option 10. Needs the `DEEPSEEK_API_KEY` variable |
| `src/utils/` | Ports, loops, timing and helpers |

`src/llm/available_tools.md` describes the arguments of each tool.

## Tests

```bash
python -m pytest -q tests
```

They use pseudo-terminals and synthetic data instead of real ports (Linux or
macOS).
