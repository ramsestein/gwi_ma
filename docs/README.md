# Método Clínic documentation

## The method

| Document | Contents |
| :--- | :--- |
| [method.md](method.md) | The problem, the principles, the three techniques, how to choose one for a new device, validation and safety |
| [layer1_bis.md](layer1_bis.md) | Medtronic BIS: the Raspberry Pi as protocol converter (setup, install, checks, limitations) |
| [layer2_ventilator.md](layer2_ventilator.md) | Maquet/Getinge Servo ventilator: the Y cable with the null-modem built in |
| [layer3_monitor.md](layer3_monitor.md) | Dräger Infinity C700 monitor: the splitter whose PC branch only listens |
| [cables.md](cables.md) | Pins, null-modems, gender changers, Y cables, splitters and isolation |
| [research_pc.md](research_pc.md) | The PC that records everything: adapters, Windows and VitalRecorder |
| [operating_room.md](operating_room.md) | Before, during and after the case, what to do if something fails, and fallback |

## Protocols

| Document | Contents |
| :--- | :--- |
| [protocols/bis_ascii.md](protocols/bis_ascii.md) | The BIS ASCII output (what Masimo reads), field by field |
| [protocols/bis_binary.md](protocols/bis_binary.md) | The BIS Legacy Binary output (what VitalRecorder reads): frames, start request, EEG and values |

## Development

How the protocols were learnt and the converter was built.

| Document | Contents |
| :--- | :--- |
| [development/tools.md](development/tools.md) | The gwi_ma tools and what each is for |
| [development/windows_setup.md](development/windows_setup.md) | Preparing a Windows PC for captures (Python, Wireshark + USBPcap, VitalRecorder, adapter) |
| [development/bridge_prototype.md](development/bridge_prototype.md) | The BIS bridge prototype in this repository, bench tests, comparisons with the real BIS, and the simulator |
| [development/plan.md](development/plan.md) | The work plan of the BIS bridge: phases, decisions and open items |

## External references

- VitalDB, [Hardware Connection Guide](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2FREADME.md)
  and its guides for the
  [BIS VISTA](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fbrain_monitors%2Fmedtronic_bis_vista.md),
  [Servo ventilators](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fmechanical_ventilators%2Fmaquet_servo.md)
  and [Infinity C500 / C700](https://vitaldb.net/docs/?documentId=VitalRecorder%2Fconnection-guide%2Fdevices%2Fpatient_monitors%2Fdrager_infinity_c500.md).
- VitalDB, [Supported Devices](https://vitaldb.net/docs/?documentId=VitalRecorder%2FSupported_Devices.md).
