# gwi_ma documentation

The Método Clínic itself (the three layers, cables, the research PC and the
operating room) and the Raspberry Pi software are in
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi).
This repository keeps how the BIS protocols were learnt.

## Protocols

| Document | Contents |
| :--- | :--- |
| [protocols/bis_ascii.md](protocols/bis_ascii.md) | The BIS ASCII output (what Masimo reads), field by field |
| [protocols/bis_binary.md](protocols/bis_binary.md) | The BIS binary output (Legacy Binary, what VitalRecorder reads): frames, start request, EEG and values |

## Development

How the protocols were learnt and the converter was built.

| Document | Contents |
| :--- | :--- |
| [development/tools.md](development/tools.md) | The gwi_ma tools and what each is for |
| [development/windows_setup.md](development/windows_setup.md) | Preparing a Windows PC for captures (Python, Wireshark + USBPcap, VitalRecorder, adapter) |
| [development/bridge_prototype.md](development/bridge_prototype.md) | The BIS bridge prototype in this repository, bench tests, comparisons with the real BIS, and the simulator |
| [development/plan.md](development/plan.md) | The work plan of the BIS bridge: phases, decisions and open items |

## External references

- VitalDB, [BIS VISTA connection guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md),
  part of its [Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md).
