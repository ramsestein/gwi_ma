# Traductor BIS (`bis_bridge`)

> La versión para instalar en la Pi está en
> [interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi):
> `git clone`, `./install.sh` y `./puente configurar`, que asigna cada adaptador y
> prueba su cable ([capa1_bis.md](../capa1_bis.md)). Aquí queda el prototipo con
> el que se probó en Windows, las pruebas de banco y cómo comparar la Pi con el
> BIS real.

| Puerto | Hacia | Qué hace |
| :--- | :--- | :--- |
| 1 (`--bis`) | El BIS en modo binario | Escucha a 57600 8N1 con DTR y RTS a 0, como VitalRecorder. Si el BIS calla 1 s, le envía la petición de arranque que envía VitalRecorder, y la repite cada 5 s mientras siga callado. Nada más (`--listen-only`: ni eso) |
| 2 (`--masimo`) | Masimo | Una línea ASCII cada 5 s, a 9600 8N1, con los últimos valores del binario. Nada mientras el BIS calla, como un monitor desconectado |
| 3 (`--research`) | VitalRecorder en el PC de investigación | Reenvía cada trama de datos con el checksum bien, tal cual y en cuanto llega. Si VitalRecorder envía su petición de arranque, le contesta con los acuses, como el BIS |

- Si un puerto falla o se desenchufa, lo reabre él solo cada 2 s. Los puertos 2
  y 3 se escriben desde hilos propios: un problema en ellos nunca para el
  puerto 1.
- Lo que llegue por los puertos 2 o 3 (si Masimo o VitalRecorder envían algo) se
  cuenta y se avisa, y nunca se reenvía al BIS.
- Solo reenvía tramas completas, así que tras una reconexión VitalRecorder nunca
  recibe media trama.
- Cada 5 s escribe una línea con los últimos valores y los contadores:

  ```
  23:18:09  BIS 89.7  SQI 21.4  EMG 46.4  SEF 19.8  SR? 0.0 | in 862 B/s, EEG 8.0/s, values 1.0/s, bad 0 | port 2 open: 3 lines, 0 skipped | port 3 open: 34 sent, 0 not sent
  ```

  `bad` cuenta las tramas con el checksum mal (descartadas).
- Con `--record` guarda `<prefijo>_frames.csv` y `_summary.json` en el formato de
  `bis_binary`, así que `vital_correlator` puede comparar la grabación del
  traductor con un `.vital`, y `bis_binary` puede decodificarla:
  `py -m src.protocols.bis_binary dumps\puente1_frames.csv`.

El mismo código funciona en Windows y en la Pi; solo necesita `pyserial`.

## Asistente: asignar los adaptadores y arrancar

`src/bridge/cli.py` evita tener que saber qué `/dev/ttyUSBn` o `COMn` es cada
adaptador:

| Comando | Qué hace |
| :--- | :--- |
| `setup` | Pide los tres papeles por orden (BIS, Masimo, PC de investigación). En cada uno enchufas su adaptador y pulsas Enter: el que acaba de aparecer queda asignado. También vale escribir el número de uno ya conectado, `s` para saltar ese papel o `q` para salir sin guardar. Tras asignar el BIS lo escucha y dice si llega el binario. Guarda la asignación en `bridge_ports.json` y ofrece arrancar |
| `setup masimo` | Reasigna solo ese papel (también `bis` o `research`) |
| `start` | Arranca el traductor con la asignación guardada (`--record` para grabar) |
| `show` | La asignación y dónde está ahora cada adaptador |
| `check [PUERTO]` | Escucha el adaptador del BIS (o el puerto dado) y dice si el BIS manda binario, ASCII o nada. No envía nada |

Cada adaptador se reconoce por su número de serie (los FTDI lo tienen) o, si no
tiene uno propio (muchos Prolific), por la toma USB donde está enchufado. Por
eso da igual que `/dev/ttyUSB0`, `1` y `2` cambien de orden al reiniciar, pero
**un adaptador sin número de serie tiene que ir siempre en la misma toma**. Si un
adaptador falta o se desenchufa, el traductor lo sigue buscando cada 2 s.

En la Pi, por SSH desde el PC (`-t` porque hace preguntas):

```
ssh -t bisbridge ~/gwi_ma/pi/bridge.sh setup
```

Para que siga funcionando al cerrar el SSH, dentro de tmux. Ctrl+B y luego D lo
deja en marcha; el mismo comando vuelve a entrar:

```
ssh -t bisbridge tmux new -A -s puente ~/gwi_ma/pi/bridge.sh start
```

`pi/bridge.sh` ejecuta `python -m src.bridge.cli` con el entorno de la Pi.
`pi/setup.sh` instala tmux. En Windows:

```
py -m src.bridge.cli setup
```

## Prueba 1: solo el puerto 1

El BIS en modo binario en COM3 y VitalRecorder cerrado (un puerto COM no se puede
abrir desde dos programas a la vez):

```
py -m src.bridge.bis_bridge --bis COM3 --record
```

**Bien si** la línea de estado da unos 862 B/s, EEG 8/s, values 1/s, `bad 0`, y
el BIS, SQI y EMG que se ven en la pantalla del monitor. Ctrl+C para parar.

Para ver qué valores toman los campos sin confirmar (impedancia, banderas,
BISBIT) y compararlos con los del ASCII:

```
py -m src.protocols.bis_binary dumps\bridge_AAAAMMDD_HHMMSS_frames.csv --show 0
```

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

## Prueba 3: puerto 2, el ASCII emulado

Con dos adaptadores y el null-modem entre ellos, como en la prueba 2: el
traductor escribe el ASCII en COM4 y `serial_tap` lo graba en COM5, como si
fuera Masimo:

```
py -m src.bridge.bis_bridge --bis COM3 --masimo COM4
```

En otra ventana:

```
py -m src.acquisition.serial_tap COM5 --baud 9600 --names MASIMO --echo --prefix dumps\ascii_emulado
```

Comparar con el ASCII real del monitor:

```
py -m src.protocols.bis_ascii dumps\ascii_emulado_timeline.csv
py -m src.protocols.bis_ascii dumps\ascii2_timeline.csv
```

**Bien si** los dos dan 329 bytes, final `0d 0a 00`, una línea cada 5 s, la
misma cabecera y valores parecidos. La fecha es la del PC o la Pi, no la del
monitor.

### Si Masimo lee el BIS real pero no la Pi

Graba las dos salidas de la misma manera, con el mismo adaptador del PC:

1. **El BIS real en ASCII**, enchufado directo al adaptador del PC.
2. **El puerto 2 de la Pi**, con el puente en marcha y recibiendo el BIS en
   binario, a través del mismo null-modem que va a Masimo.

Con Wireshark (USBPcap; algún programa tiene que tener abierto el puerto a
9600) o con `serial_tap`, un par de minutos cada una. `serial_tap` apunta además
las líneas de control que ve el adaptador (CTS, DSR, DCD, RI); en Wireshark solo
se ven con un adaptador FTDI. Después:

```
py -m src.protocols.bis_ascii_compare dumps\bis_real.pcapng dumps\pi_puerto2.pcapng
```

Para cada una dice la longitud y el final de las líneas, los bytes de más, cada
cuánto llegan, el reloj de la línea frente al del PC, las líneas de control y la
cabecera. Después lista todas las diferencias de forma, que es lo que puede
hacer que Masimo acepte una y no la otra, y aparte los valores. Si Masimo envía
algo, la Pi lo dice en su estado: `puerto 2 (Masimo): llegan bytes`.

### Comparar el binario del BIS con el puerto 3 de la Pi

Igual, con Wireshark (USBPcap) y VitalRecorder abriendo el puerto del PC en
binario, un par de minutos cada una:

1. **El BIS real en binario**, enchufado directo al adaptador del PC. Mejor
   empezando con el BIS callado (recién encendido, o tras cambiar el modo de la
   salida serie y volver a binario): así VitalRecorder envía la petición de
   arranque y queda en la captura entera, con sus dos tramas.
2. **El puerto 3 de la Pi**, a través del null-modem al mismo adaptador.

```
py -m src.protocols.bis_binary_compare dumps\bis_binario.pcapng dumps\pi_puerto3.pcapng
```

Para cada una dice qué tramas llegan (tipo, tamaño, ritmo, números de secuencia,
saltos, checksum), los bytes fuera de tramas, cómo de regular llega el EEG, qué
envió VitalRecorder (la petición de arranque en hex) y cuánto tardó el acuse,
cuánto pasó entre abrir el puerto y la primera trama, la cabecera de los valores
y las líneas de control (con un adaptador FTDI). La Pi reenvía las tramas del BIS
tal cual, así que el contenido solo cambia porque las capturas son de momentos
distintos; las diferencias que lista son las que puede causar la Pi: tramas que
faltan o sobran, ritmos, saltos de secuencia, checksums, EEG a golpes, peticiones
sin acuse y líneas de control. También acepta el `_frames.csv` de `--record` o
un `.bin`, sin la parte de VitalRecorder.

## En la Pi

Lo mismo, con los nombres de puerto de la Pi. Por ejemplo, con el puerto 3 de la
Pi unido por null-modem al adaptador del PC de VitalRecorder:

```
python -m src.bridge.bis_bridge --bis /dev/ttyUSB0 --research /dev/ttyUSB1 --record
```

## Simulador de BIS (sin el monitor)

`src/bridge/bis_simulator.py` se comporta como el BIS en binario: calla hasta
recibir la petición de arranque, contesta cada trama del host con su acuse
(y escribe en hex lo que envió el host) y emite EEG y valores sintéticos al
ritmo del monitor: 8 tramas 0x32 y 1 trama 0x34 por segundo, unos 862 B/s.

- EEG1: seno de 10 Hz y 50 µV. EEG2: seno de 2 Hz y 50 µV más 20 Hz de 10 µV.
- BIS de 30 a 70 y vuelta cada 2 minutos (`--bis N` lo fija), SQI 95, EMG 35,
  SEF 15, TOTPOW 60. Los primeros 48 bytes de la 0x34 son los de una trama real.
- `--no-sensor`: como sin sensor (todo `0x8000`). `--started`: emite desde el
  principio, como un monitor ya arrancado.

Dos adaptadores unidos por un null-modem, en el mismo PC:

```
py -m src.bridge.bis_simulator
```

Enseña los puertos conectados y pregunta cuál emite (el del simulador) y cuál
recibe (el de VitalRecorder): se escribe su número, o se enchufa su USB cuando
lo pide y se pulsa Enter. Prueba el cable en los dos sentidos, dice en qué
puerto poner el BIS en VitalRecorder y arranca. Con los puertos ya sabidos:
`py -m src.bridge.bis_simulator COM4 --vr COM6`.

**Bien si** VitalRecorder muestra las dos curvas y el BIS subiendo y bajando.

## Si el BIS no manda nada

El traductor avisa si en 10 s no llega ni un byte. `check` dice qué pasa:

```
py -m src.bridge.cli check COM3
```

- `the BIS is sending ASCII`: la salida serie del BIS está en ASCII. Cambiarla a
  binario en el menú.
- `nothing heard`: tras encenderlo o cambiar de modo, el BIS calla hasta que
  recibe la petición de arranque (`docs/protocolos/bis_binario.md`, "Arranque").
  `check`, `setup` y `start` se la envían si calla. Mientras la petición no esté
  en el código, se les da con `--start-request` y el fichero `_H2D.bin` de la
  captura de VitalRecorder arrancando al BIS:

  ```
  py -m src.bridge.cli check COM3 --start-request dumps\vr_arranque_H2D.bin
  ```

- `nothing heard, not even after the start request`: BIS apagado, en otro modo o
  el cable.

## Pendiente

- Puerto 2: la cabecera de la línea (DSC, PIC, filtros, alarmas) va fija con los
  valores de nuestro monitor; no sabemos de dónde sacarla del binario.
- Qué envía el monitor en ASCII sin sensor o durante el chequeo de impedancias.
  El traductor envía lo que diga el binario (`0x8000` → `0.0`).
- Si Masimo acepta el ASCII emulado: solo con un Masimo delante.
- Servicio systemd y nombres fijos de los puertos en la Pi (fase 4).
