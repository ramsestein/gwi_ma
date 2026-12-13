# Salida binaria del BIS (modelo nuevo de Medtronic)

Lo observado capturando con Wireshark + USBPcap mientras VitalRecorder lee el
monitor en su modo binario (sesión de 226 s). VitalRecorder muestra la curva de
EEG con este modo.

## Lo confirmado

- **57600 baudios, 8N1.** VitalRecorder abre el puerto con **DTR y RTS a 0**.
- **Arranque:** tras encenderlo o cambiar el modo del puerto, el monitor calla
  hasta que un host le envía la petición de arranque (ver "Arranque" más abajo).
  Desde entonces emite solo y sigue emitiendo aunque el host cierre el puerto:
  por eso en las primeras capturas VitalRecorder no enviaba nada (el monitor ya
  estaba arrancado) y por eso el primer `passive_probe` en binario, y el
  traductor después de la sesión ASCII, no oyeron nada.
- Ya arrancado, `passive_probe` también lo recibe, sin enviar nada y con
  cualquier combinación de DTR y RTS: 862 B/s.
- Todo llega en tramas que empiezan por `BA AB`:
  - 8 por segundo, de 90 bytes, tipo `0x32`;
  - 1 por segundo, de 142 bytes, tipo `0x34`.

## Arranque

Capturado con Wireshark desde antes de abrir VitalRecorder, con el monitor
callado (`vr_arranque`):

1. VitalRecorder abre el puerto: 57600 8N1, DTR y RTS a 0.
2. Espera **1,0 s**. Como no llega nada, envía **47 bytes**: dos tramas del host
   (encaminamiento 1, secuencias 0 y 1). La primera:
   `ba ab 00 00 0d 00 01 00 04 00 00 00 01 04 00 00 00 00 01 00 00 18 00`
   (carga: u32 4, tipo `0x401`, secuencia 0, 1 byte de datos `00`). La segunda
   está por copiar de la captura.
3. El monitor contesta a cada una, en 14 ms, con una trama vacía de
   encaminamiento **2** y la misma secuencia (acuse de recibo):
   `ba ab 00 00 00 00 02 00 02 00` y `ba ab 01 00 00 00 02 00 03 00`.
4. 18 ms después empieza a emitir 0x32 y 0x34, con las secuencias desde 1.

El traductor hace lo mismo: si en 1 s no llega nada, envía la petición, y la
repite cada 5 s mientras el monitor siga callado. Si VitalRecorder le envía su
petición por el puerto 3, le contesta con los acuses, como el monitor.

## Trama (hipótesis de trabajo)

| Byte | Tamaño | Campo | Ejemplo |
| :--- | :--- | :--- | :--- |
| 0 | 2 | Sincronía `BA AB` | `ba ab` |
| 2 | 2 | Número de secuencia, u16 LE, un contador por tipo | `c3 09` = 2499 |
| 4 | 2 | Longitud L entre la cabecera y el checksum | `50 00` = 80 |
| 6 | 2 | Encaminamiento: 1 en datos y peticiones del host, 2 en los acuses (sin carga) | `01 00` |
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

## Tipo 0x32: EEG (confirmado)

68 bytes de datos: `02 00` (2 canales), `80 00` (128 Hz) y 32 muestras int16
intercaladas, es decir, 16 por canal. 8 tramas por segundo × 16 = 128 Hz. En la
primera captura, un canal ronda −2720 casi fijo y el otro varía.

Confirmado en la segunda captura: 128,0 Hz medidos y ninguna trama perdida en
161 s. Los valores llegan hasta ±32 700 (el límite de int16): saturación,
probablemente con el sensor quitado o mal pegado.

Confirmado contra el `.vital` de VitalRecorder (tercera captura, 115 s con
sensor puesto):

- canal 1 = `VISTA/EEG1_WAV`, canal 2 = `VISTA/EEG2_WAV`, correlación 1,0000;
- **µV = 0,05 × cuentas + 161,7**. El desplazamiento de 161,7 µV no se entiende
  todavía (¿lo añade VitalRecorder?);
- VitalRecorder pone a las muestras una hora 0,873 s anterior a la llegada de la
  trama: su propio retardo, no afecta al traductor.

## Tipo 0x34: valores procesados (parcialmente confirmado)

120 bytes de datos, una vez por segundo, como la línea ASCII pero cada segundo
en vez de cada 5. Los campos se identifican comparando con el `.vital`.

| Bytes de datos | Contenido observado | Hipótesis |
| :--- | :--- | :--- |
| 0-23 | `269`, `263`, `4`, `500000`, `10000000`, `0xecb94ec0`, `100000`, fijos | Versiones y constantes de configuración |
| 24-27 | u16 entre 58 y 1324, y u16 1 o 2 | Impedancia de un electrodo y su estado |
| 28-31 | u16 entre 423 y 1338, y u16 1 o 2 | Impedancia de otro electrodo y su estado |
| 32-47 | `02 03 03 00 03 00 00 00`, `ff` × 8, fijos | Estado |

Los bytes 24-31 cambian de una trama a otra (en una captura de 55 tramas, 33
cabeceras distintas). Con el sensor puesto valieron 338 y 360, con estado 1. Si
la unidad es 10 Ω, son 3,4 y 3,6 kΩ, dentro de lo que imprime la línea ASCII en
el campo de impedancia (3 a 8 en el canal 1, 3 a 5 en el canal 2). Por
confirmar grabando ASCII y binario uno detrás de otro, sin tocar el sensor.
| 48-71 | bloque 1: canal 1 | Ver la tabla de abajo |
| 72-95 | bloque 2: canal 2 | Solo el SQI trae dato; el resto, `0x8000` |
| 96-119 | bloque 3: combinado | Lo que muestra la pantalla |

Campos de cada bloque de 24 bytes, enteros little-endian. `0x8000` = sin dato.
Confirmados contra las pistas numéricas del `.vital` (100 % de 115 segundos):

| Byte en el bloque | Lectura | Campo | Estado |
| :--- | :--- | :--- | :--- |
| 0 | int16 | SR (×0,1?) | Sin confirmar: valió 0 toda la sesión |
| 2 | int16 ×0,01 | SEF (Hz) | Confirmado |
| 4 | u16 | ¿BISBIT? | Sin confirmar |
| 6 | int16 ×0,1 | BIS | Confirmado |
| 8 | int16 | ? | Desconocido |
| 10 | int16 | ? | Desconocido |
| 12 | int16 ×0,01 | TOTPOW (dB) | Confirmado |
| 14 | int16 ×0,01 | EMG (dB) | Confirmado |
| 16 | int16 ×0,1 | SQI (%) | Confirmado en los tres bloques (SQI_CH1, SQI_CH2, SQI) |
| 18 | u16 | ¿Impedancia? | Sin confirmar |
| 20 | u32 | ¿Banderas de artefacto? | Sin confirmar |

El orden es el de los 9 campos de cada bloque de la línea ASCII (SR, SEF,
BISBIT, BIS, TOTPOW, EMG, SQI, impedancia, banderas), con dos campos más en 8 y
10 que el ASCII no lleva. La línea de ejemplo de [`bis_ascii.md`](bis_ascii.md) tiene
valores del mismo tipo que los del binario: el emulador del puerto 2 puede
sacar cada bloque ASCII del bloque binario correspondiente.

En esa sesión los bloques 1 y 3 fueron iguales: con un solo canal útil, el
combinado es el canal 1. El correlador también emparejó SR_CH1 con un byte
suelto (+65), pero es casualidad: SR fue 0 todo el rato y ese byte también.

En la segunda captura, los 8 valores de los tres bloques valían siempre `0x8000`:
el monitor no estaba calculando el BIS.

## Herramienta

```
py -m src.protocols.bis_binary dumps\vr_binario_timeline.csv
```

Separa las tramas, identifica el checksum, cuenta los tipos y sus ritmos, extrae
la onda a `_wave_32.csv`, los valores procesados con nombre a `_processed.csv`
(una columna por campo y bloque: `bis_comb`, `sqi_ch1`…) y los campos en crudo de
los demás tipos a `_fields_<tipo>.csv`.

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
- [x] Escala de la EEG (µV por cuenta) contra el `.vital`: 0,05.
- [ ] De dónde sale el desplazamiento de 161,7 µV.
- [x] SEF, BIS, TOTPOW, EMG y SQI del tipo 0x34.
- [ ] SR (hace falta una sesión con supresión, SR > 0), BISBIT, impedancias,
      banderas y los campos 8 y 10 de cada bloque.
- [ ] Correspondencia con los campos de la línea ASCII, para el emulador del
      puerto 2: grabar ASCII y binario con los mismos sucesos (sensor fuera,
      chequeo de impedancias).
- [x] Por qué el primer `passive_probe` en binario no recibió nada: el monitor
      espera la petición de arranque.
- [ ] La segunda trama de la petición de arranque, y qué significa cada una.
- [ ] Otros tipos de mensaje: sin sensor, chequeo de impedancias, errores.
