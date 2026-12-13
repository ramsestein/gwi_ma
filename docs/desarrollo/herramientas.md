# Herramientas de gwi_ma

gwi_ma ("Ghost in the Machine") empezó como una caja de herramientas para sacar
protocolos serie desconocidos de equipos médicos. Con ellas se aprendieron los
dos protocolos del BIS (ASCII y binario) sin la documentación del fabricante: el
ASCII registrando lo que emite el BIS, y el binario observando a VitalRecorder,
que ya lo sabe hablar, y comparando con sus `.vital`.

Todas se lanzan desde la raíz del repositorio como módulos:
`python -m src.<capa>.<herramienta>` (en Windows, `py -m ...`). Funcionan en
Windows y en Linux (también en la Pi) con solo `pyserial`; las de análisis
numérico usan además lo de `requirements.txt`.

## Las que se usan en el método

| Herramienta | Para qué |
| :--- | :--- |
| `src.utils.serial_ports` | Lista los adaptadores USB-serie (VID:PID, número de serie, toma USB) |
| `src.utils.check_setup` | Comprueba que el PC o la Pi están listos (Python, paquetes, Wireshark/USBPcap, VitalRecorder, adaptadores) |
| `src.utils.serial_loopback` | Prueba en bucle de un adaptador (tapón de lazo) o de dos unidos por null-modem: tramas perdidas o corruptas y retardo |
| `src.connection.passive_probe` | Escucha un puerto a todas las velocidades y formatos sin enviar nada: si el equipo habla solo, a qué velocidad, texto o binario, ráfagas y cabecera |
| `src.acquisition.serial_tap` | Graba uno o dos puertos con hora (y las líneas de control). En modo escucha nunca escribe; en modo puente reenvía entre los dos |
| `src.acquisition.usbpcap_conversation` | Conversación ordenada PC ⇄ equipo y configuración del puerto, a partir de una captura de Wireshark + USBPcap |
| `src.protocols.bis_ascii` | Construye la línea ASCII del BIS y resume una captura ASCII (formato, periodo, rango de cada campo) |
| `src.protocols.bis_binary` | Decodifica el binario del BIS: tramas, checksum, tipos, EEG y valores |
| `src.protocols.bis_ascii_compare` | Compara el ASCII del BIS real con el del puerto 2 de la Pi |
| `src.protocols.bis_binary_compare` | Compara el binario del BIS real con el del puerto 3 de la Pi, y saca la petición de arranque de VitalRecorder |
| `src.analysis.vital_correlator` | Compara una captura decodificada con el `.vital`: escala de la EEG y qué campo es cada valor |
| `src.bridge.bis_bridge`, `src.bridge.cli` | Prototipo del traductor del BIS ([prototipo_traductor.md](prototipo_traductor.md)). La versión para la Pi está en [interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi) |
| `src.bridge.bis_simulator` | Simula un BIS en binario, para probar VitalRecorder o el traductor sin el monitor |

## El resto de la caja

| Carpeta | Contenido |
| :--- | :--- |
| `src/connection/` | Capa física: velocidad (`baud_detector`), líneas de control, reproducción del arranque (`handshake_replay`) |
| `src/acquisition/` | Registro de puertos y extracción de capturas |
| `src/framing/` | Tramas: buscadores de cabeceras, SLIP/HDLC, checksums y CRC (`checksum_cracker`) |
| `src/analysis/` | Significado de los campos: entropía, estadística, tablas, diferencias entre sesiones |
| `src/signals/` | Curvas: localizar y validar ondas en las tramas (`waveform_profiler`, `fft_analyzer`) |
| `src/simulation/` | Simuladores y fuzzers, **solo en banco** |
| `src/security/` | Detección de cifrado |
| `src/llm/` | Agente opcional con un LLM (DeepSeek) que lanza estas herramientas: `python run_pipeline.py`, opción 10. Necesita la variable `DEEPSEEK_API_KEY` |
| `src/utils/` | Puertos, bucles, tiempos y ayudas |

`src/llm/available_tools.md` describe los argumentos de cada herramienta.

## Tests

```bash
python -m pytest -q tests
```

Usan pseudoterminales y datos sintéticos en lugar de puertos reales (Linux o
macOS).
