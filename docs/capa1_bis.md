# Capa 1: BIS, con una Raspberry Pi como conversor

**Estado: probado.**

## Por qué un conversor

El BIS (el modelo nuevo de Medtronic) tiene un puerto serie con dos modos, y
solo uno a la vez:

| Modo | Quién lo lee | Qué lleva |
| :--- | :--- | :--- |
| ASCII, 9600 8N1, una línea cada 5 s | Masimo | BIS, SQI, EMG, SEF… Sin curva de EEG |
| Binario, 57600 8N1 | VitalRecorder | Los mismos valores, cada segundo, y la EEG de 2 canales a 128 Hz |

Un cable en Y no sirve: Masimo necesita el ASCII y la investigación la curva,
que solo va en binario. Así que el BIS se pone en binario y una Raspberry Pi
hace de traductor: lee el binario y da a cada uno lo suyo.

| Puerto de la Pi | Hacia | Qué hace |
| :--- | :--- | :--- |
| 1 | El BIS | Lee el binario (EEG y valores). Si el BIS calla, le envía la petición de arranque, como VitalRecorder. No le envía nada más |
| 2 | Masimo | Una línea ASCII cada 5 s, con el mismo formato que el BIS en modo ASCII, hecha con los últimos valores. Nada mientras el BIS calla, como un monitor desconectado |
| 3 | PC de investigación | Reenvía el binario tal cual llega: VitalRecorder ve un BIS y graba el EEG como siempre |

La Pi es el único host del BIS. Masimo no depende del PC de investigación: si el
PC se apaga, el puerto 2 sigue igual.

## Montaje

```
BIS ── adaptador USB-RS232 ── Pi, puerto 1

Pi, puerto 2 ── adaptador ══ null-modem H-H ══ cable de Masimo ── concentrador Masimo

Pi, puerto 3 ── adaptador ══ null-modem H-H ══ adaptador USB-RS232 ── PC de investigación
```

### Material

| Elemento | Notas |
| :--- | :--- |
| Raspberry Pi 3B (o posterior), tarjeta SD y fuente oficial | Con 3 o 4 adaptadores USB, una fuente floja provoca cortes (`vcgencmd get_throttled` tiene que dar `0x0`) |
| 3 adaptadores USB-RS232 para la Pi | Mejor FTDI: tienen número de serie y la Pi los reconoce en cualquier toma. Con paciente, con aislamiento galvánico |
| 1 adaptador USB-RS232 en el PC de investigación | El del BIS en el hub del PC |
| 2 null-modem hembra-hembra | Pi ⇄ Masimo y Pi ⇄ PC. Si son hembra-macho, con un cambiador de género hembra-hembra |
| El cable de Masimo que iba al BIS | Sin cambios |

**Por qué null-modem.** Un adaptador USB-RS232 se enchufa directo al BIS y
funciona: el puerto del BIS es hembra y transmite por la patilla 2, y el
adaptador recibe por la 2. Cuando la Pi ocupa el lugar del BIS, su adaptador
transmite por la 3, así que entre ella y Masimo, o entre ella y el PC, hay que
cruzar 2 y 3. Detalles en [cables.md](cables.md).

### El BIS

La salida serie en **binario** (en el menú del monitor). Tras encenderlo o
cambiar de modo, el BIS calla hasta que recibe la petición de arranque: la Pi se
la envía sola.

## Instalar y poner en marcha

El software de la Pi está en su propio repositorio:
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi).
Solo necesita Python 3 y `pyserial`, y también funciona en Windows. Su README
tiene todos los detalles. En resumen, por SSH en la Pi:

```bash
git clone https://github.com/ramsestein/interfaz_bis_medtronic_raspi.git
```

```bash
cd interfaz_bis_medtronic_raspi && ./install.sh
```

```bash
./puente configurar
```

`configurar` pide los tres puertos por orden: conectas el cable, enchufas el
adaptador y pulsas Enter. Cada adaptador queda asignado por su número de serie
(o por la toma USB, si no tiene) y se prueba su cable:

| Puerto | Prueba | Bien si |
| :--- | :--- | :--- |
| BIS | Escucha 3 s; si el BIS calla, le envía la petición de arranque | Llegan tramas y muestra BIS, SQI y EMG |
| Masimo | Envía 3 líneas ASCII | Llegan a la otra punta (Masimo, un terminal a 9600 8N1 o un tapón de lazo) |
| PC | Espera la petición de arranque de VitalRecorder y luego reenvía el BIS 15 s | VitalRecorder muestra el EEG |

La prueba del PC aprende la petición de arranque de VitalRecorder y la guarda.

Para que funcione sin la sesión SSH abierta:

```bash
tmux new -A -s puente ./puente arrancar
```

O como servicio, que arranca al encender la Pi y se rearranca si se cae:

```bash
./install.sh --servicio
```

En el PC de investigación, VitalRecorder lee el BIS en el puerto COM del
adaptador conectado a la Pi, igual que si fuera el monitor
([pc_investigacion.md](pc_investigacion.md)).

## Comprobar

### La línea de estado

Cada 5 s la Pi escribe:

```
10:15:02  BIS 45.2  SQI 98.0  EMG 30.1  SEF 15.3 | entra 862 B/s, EEG 8.0/s, valores 1.0/s, malas 0 | puerto 2 abierto: 12 líneas, 0 sin datos | puerto 3 abierto: 540 enviadas, 0 sin enviar
```

- Lo normal: unos 862 B/s, EEG 8/s, valores 1/s y `malas 0`.
- `BIS -` con `SQI 0.0` es lo que envía el monitor cuando no calcula el BIS
  (sensor sin buena señal). La Pi lo pasa tal cual: Masimo muestra guiones,
  como con el BIS directo.
- Si un adaptador se desenchufa, la Pi lo busca cada 2 s y lo reabre al volver.
  Los puertos 2 y 3 nunca paran la lectura del BIS.

### Comparar con el BIS real

Dos herramientas de este repositorio comparan una captura del BIS conectado
directamente al PC con una del puerto de la Pi. Las capturas se hacen con
Wireshark + USBPcap (o `serial_tap`), con el mismo adaptador del PC las dos
veces.

**Puerto 2 frente al BIS en ASCII:**

```bash
py -m src.protocols.bis_ascii_compare dumps\bis_real.pcapng dumps\pi_puerto2.pcapng
```

Longitud y final de las líneas, bytes de más, cada cuánto llegan, reloj de la
línea, cabecera y líneas de control.

**Puerto 3 frente al BIS en binario** (con VitalRecorder abriendo el puerto):

```bash
py -m src.protocols.bis_binary_compare dumps\bis_binario.pcapng dumps\pi_puerto3.pcapng
```

Tipos, tamaños y ritmo de las tramas, saltos de secuencia, checksums, bytes de
más, regularidad del EEG, peticiones sin acuse y líneas de control. Si la
captura del BIS empieza con el BIS callado, también escribe la petición de
arranque de VitalRecorder en hex.

Resultados hasta ahora:

| Comparación | Resultado |
| :--- | :--- |
| Puerto 2 frente al ASCII real | Misma forma: 329 bytes, final `0d 0a 00`, una línea cada 5 s, mismos campos y cabecera. El BIS real no activa ninguna línea de control: los puertos 2 y 3 de la Pi llevan DTR y RTS apagados |
| Puerto 3 frente al binario real | Sin diferencias: mismos tipos y tamaños de trama, 8 de EEG y 1 de valores por segundo, la misma regularidad, sin tramas perdidas ni checksums mal |
| Masimo con el puerto 2 | Lo acepta con la versión actual. En la primera prueba no lo aceptó; la versión actual apaga DTR y RTS en los puertos 2 y 3 |

Procedimiento de captura paso a paso:
[desarrollo/prototipo_traductor.md](desarrollo/prototipo_traductor.md).

## Si algo falla

| Síntoma | Qué mirar |
| :--- | :--- |
| `el BIS está enviando ASCII` | La salida serie del BIS en binario |
| El BIS no manda nada | Encendido, en binario y el cable. Si no hay petición de arranque guardada, `./puente probar pc` la aprende de VitalRecorder |
| Masimo no recibe | El null-modem hembra-hembra entre el adaptador y el cable de Masimo. Un tapón de lazo (patillas 2 y 3 unidas) prueba solo el adaptador |
| VitalRecorder no muestra el BIS | El null-modem entre los dos adaptadores, y en VitalRecorder el COM del adaptador del PC |
| `está abierto por otro programa` | El servicio está en marcha: `sudo systemctl stop bis-puente` antes de `configurar` o `probar` |
| Se corta el SSH | Con `tmux` o el servicio, el puente sigue. Si la Pi se reinició (`uptime`), mirar la fuente (`vcgencmd get_throttled`) |

## Limitaciones conocidas

- **Impedancia a 0 en el ASCII.** El BIS real escribe de 3 a 8. En el binario
  probablemente está en la cabecera de los valores (bytes 24 y 28), sin
  confirmar ([protocolos/bis_binario.md](protocolos/bis_binario.md)).
- **Campos sin confirmar.** SR, BISBIT y banderas de artefacto salen del binario
  por su posición, sin confirmar con el monitor. La cabecera de la línea ASCII va
  fija, con los valores de nuestro monitor.
- **La hora de la línea ASCII es la de la Pi.** La Pi 3B no tiene reloj propio:
  sin red no sabe la hora exacta. El BIS real también lleva su propio reloj (el
  nuestro iba 10 minutos adelantado).
- **La petición de arranque** se aprende de VitalRecorder en la prueba del cable
  del PC; aún no va fija en el código.

## Protocolos

- [protocolos/bis_ascii.md](protocolos/bis_ascii.md): la línea ASCII, campo a
  campo.
- [protocolos/bis_binario.md](protocolos/bis_binario.md): las tramas binarias,
  el arranque, la EEG y los valores.
