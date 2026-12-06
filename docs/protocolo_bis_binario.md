# Salida binaria del BIS (modelo nuevo de Medtronic)

Lo observado capturando con Wireshark + USBPcap mientras VitalRecorder lee el
monitor en su modo binario (sesión de 226 s). VitalRecorder muestra la curva de
EEG con este modo.

## Lo confirmado

- **57600 baudios, 8N1.** VitalRecorder abre el puerto con **DTR y RTS a 0**.
- **VitalRecorder no envía nada**: 0 bytes del PC al monitor en toda la sesión. El
  monitor empieza a mandar en cuanto se abre el puerto.
- `passive_probe` también lo recibe, sin enviar nada y con cualquier combinación
  de DTR y RTS: 862 B/s. El monitor emite por sí solo; no hace falta pedirle
  nada. Un primer intento en binario no recibió nada, por causa desconocida.
- Todo llega en tramas que empiezan por `BA AB`:
  - 8 por segundo, de 90 bytes, tipo `0x32`;
  - 1 por segundo, de 142 bytes, tipo `0x34`.

## Trama (hipótesis de trabajo)

| Byte | Tamaño | Campo | Ejemplo |
| :--- | :--- | :--- | :--- |
| 0 | 2 | Sincronía `BA AB` | `ba ab` |
| 2 | 2 | Número de secuencia, u16 LE, un contador por tipo | `c3 09` = 2499 |
| 4 | 2 | Longitud L entre la cabecera y el checksum | `50 00` = 80 |
| 6 | 2 | Encaminamiento (siempre 1 hasta ahora) | `01 00` |
| 8 | L | Carga útil | |
| 8+L | 2 | Checksum: suma de los bytes 2 a 8+L−1, u16 LE (confirmado en 1453/1453 tramas) | |

Carga útil:

| Byte | Tamaño | Campo | Ejemplo |
| :--- | :--- | :--- | :--- |
| 0 | 4 | Reservado | `00 00 00 00` |
| 4 | 4 | Tipo de mensaje, u32 | `32 00 00 00` |
| 8 | 2 | Secuencia, repetida | `c3 09` |
| 10 | 2 | Longitud de los datos, L − 12 | `44 00` = 68 |
| 12 | ... | Datos | |

## Tipo 0x32: EEG (hipótesis)

68 bytes de datos: `02 00` (2 canales), `80 00` (128 Hz) y 32 muestras int16
intercaladas, es decir, 16 por canal. 8 tramas por segundo × 16 = 128 Hz. En la
primera captura, un canal ronda −2720 casi fijo y el otro varía.

Confirmado en la segunda captura: 128,0 Hz medidos y ninguna trama perdida en
161 s. Los valores llegan hasta ±32 700 (el límite de int16): saturación,
probablemente con el sensor quitado o mal pegado.

## Tipo 0x34: valores procesados (hipótesis)

120 bytes de datos, una vez por segundo, como la línea ASCII pero cada segundo
en vez de cada 5. Los campos se identifican comparando con el `.vital`.

| Bytes de datos | Contenido observado | Hipótesis |
| :--- | :--- | :--- |
| 0-23 | `269`, `263`, `4`, `500000`, `10000000`, `0xecb94ec0`, `100000`, fijos | Versiones y constantes de configuración |
| 24-27 | u16 entre 58 y 1324, y u16 1 o 2 | Impedancia de un electrodo y su estado |
| 28-31 | u16 entre 423 y 1338, y u16 1 o 2 | Impedancia de otro electrodo y su estado |
| 32-47 | `02 03 03 00 03 00 00 00`, `ff` × 8, fijos | Estado |
| 48-71 | bloque 1: 8 × int16, 4 bytes a 0, 4 bytes de banderas | Como cada bloque del ASCII |
| 72-95 | bloque 2, igual | |
| 96-119 | bloque 3, igual | |

En la segunda captura, los 8 valores de los tres bloques valen siempre `0x8000`:
"sin dato". El monitor no estaba calculando el BIS. Para identificar BIS, SQI,
EMG… hace falta una sesión con números en pantalla.

## Herramienta

```
py -m src.protocols.bis_binary dumps\vr_binario_timeline.csv
```

Separa las tramas, identifica el checksum, cuenta los tipos y sus ritmos, extrae
la onda a `_wave_32.csv` y vuelca los campos de los demás tipos a `_fields_<tipo>.csv`.

Para comparar con el `.vital` grabado a la vez:

```
py -m src.analysis.vital_correlator dumps\vr_binario3.pcapng recordings
```

Con el `.pcapng` decodifica la captura directamente, sin pasar por los ficheros
intermedios, que pueden haberse quedado viejos si se vuelve a guardar la captura
con el mismo nombre.

Alinea cada canal de la onda con las pistas de EEG del `.vital` y saca la escala
en µV por cuenta; para cada pista numérica (BIS, SQI, EMG…) busca qué campo del
tipo 0x34, con qué lectura y escala, coincide con ella.

## Por verificar

- [x] Checksum.
- [ ] Escala de la EEG (µV por cuenta) contra el `.vital`.
- [ ] Qué es cada campo del tipo 0x34, contra el `.vital` y la pantalla.
- [ ] Por qué el primer `passive_probe` en binario no recibió nada (¿el monitor
      tarda en empezar tras cambiar de modo?).
- [ ] Otros tipos de mensaje: sin sensor, chequeo de impedancias, errores.
