# Traductor BIS (`bis_bridge`)

Primera versión del traductor: puertos 1 y 3. El puerto 2 (ASCII hacia Masimo)
llega después de la sesión ASCII.

| Puerto | Hacia | Qué hace |
| :--- | :--- | :--- |
| 1 (`--bis`) | El BIS en modo binario | Solo escucha, a 57600 8N1 con DTR y RTS a 0, como VitalRecorder. No le envía nada nunca |
| 3 (`--research`) | VitalRecorder en el PC de investigación | Reenvía cada trama con el checksum bien, tal cual y en cuanto llega |
| 2 | Masimo | Por escribir |

- Si un puerto falla o se desenchufa, lo reabre él solo cada 2 s. Un problema en
  el puerto 3 nunca para el puerto 1.
- Solo reenvía tramas completas, así que tras una reconexión VitalRecorder nunca
  recibe media trama.
- Cada 5 s escribe una línea con los últimos valores y los contadores:

  ```
  23:18:09  BIS 89.7  SQI 21.4  EMG 46.4  SEF 19.8  SR? 0.0 | in 862 B/s, EEG 8.0/s, values 1.0/s, bad 0 | port 3 open: 34 sent, 0 not sent
  ```

  `bad` cuenta las tramas con el checksum mal (descartadas).
- Con `--record` guarda `<prefijo>_frames.csv` y `_summary.json` en el formato de
  `bis_binary`, así que `vital_correlator` puede comparar la grabación del
  traductor con un `.vital`.

El mismo código funciona en Windows y en la Pi; solo necesita `pyserial`.

## Prueba 1: solo el puerto 1

El BIS en modo binario en COM3 y VitalRecorder cerrado (un puerto COM no se puede
abrir desde dos programas a la vez):

```
py -m src.bridge.bis_bridge --bis COM3 --record
```

**Bien si** la línea de estado da unos 862 B/s, EEG 8/s, values 1/s, `bad 0`, y
el BIS, SQI y EMG que se ven en la pantalla del monitor. Ctrl+C para parar.

## Prueba 2: puerto 3 hacia VitalRecorder

Hacen falta dos adaptadores USB-RS232 más (por ejemplo, dos de los de la Pi) y un
cable o adaptador **null-modem** entre ellos. Los dos adaptadores son macho
(como un PC), así que el null-modem tiene que ser hembra-hembra y cruzar las
patillas 2 y 3. Solo se usan las patillas 2, 3 y 5.

```
BIS ── COM3 [traductor] COM4 ══ null-modem ══ COM5 [VitalRecorder]
```

1. Comprobar el cable entre los dos adaptadores nuevos:

   ```
   py -m src.utils.serial_loopback COM4 COM5 --baud 57600
   ```

2. Arrancar el traductor:

   ```
   py -m src.bridge.bis_bridge --bis COM3 --research COM4 --record
   ```

3. En VitalRecorder, el BIS en COM5 en lugar de COM3.

**Bien si** VitalRecorder muestra la curva de EEG y los números igual que
conectado directamente. Para la comprobación exacta, grabar a la vez un `.vital`
y compararlo con la grabación del traductor:

```
py -m src.analysis.vital_correlator dumps\bridge_AAAAMMDD_HHMMSS recordings
```

Tiene que salir r = 1,0000 en los dos canales de EEG, como con la captura de
Wireshark.

Si VitalRecorder no muestra nada, mirar en el resumen final del traductor:
- si VitalRecorder envió bytes por el puerto 3 (`bytes received from the research
  PC`). No se reenvían al BIS;
- si hubo tramas sin enviar (`not sent`).

## En la Pi

Lo mismo, con los nombres de puerto de la Pi. Por ejemplo, con el puerto 3 de la
Pi unido por null-modem al adaptador del PC de VitalRecorder:

```
python -m src.bridge.bis_bridge --bis /dev/ttyUSB0 --research /dev/ttyUSB1 --record
```

## Pendiente

- Puerto 2: emulador ASCII hacia Masimo, a partir de los últimos valores (tipo
  0x34). El orden de los campos de cada bloque de la línea ASCII coincide con el
  de los bloques binarios; falta confirmar la cabecera de la línea (DSC, PIC,
  filtros, alarmas) y el byte final.
- Qué enviar a Masimo cuando el BIS calla o se desconecta.
- Servicio systemd y nombres fijos de los puertos en la Pi (fase 4).
