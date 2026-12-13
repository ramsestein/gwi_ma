# Plan: puente BIS VISTA → Masimo con Raspberry Pi

> Documento de trabajo: el plan, las fases y las decisiones con que se construyó
> el conversor del BIS. El montaje resultante está en
> [capa1_bis.md](../capa1_bis.md), y el método completo, con el ventilador y el
> monitor, en [metodo.md](../metodo.md).

## Objetivo

Hoy el BIS VISTA envía por su puerto serie el protocolo **ASCII** al concentrador
de Masimo, y el ASCII no lleva la curva de EEG. Queremos la curva sin perder lo
que recibe Masimo.

Solución: una Raspberry Pi que hace de traductor, con tres adaptadores USB-RS232.

```
BIS VISTA ⇄ [1: binario, la Pi es el host] ⇄ Raspberry Pi ⇄ [2: ASCII, la Pi emula al BIS] ⇄ Masimo
                                                    └──⇄ [3: Vista Binary, la Pi emula al BIS] ⇄ PC con VitalRecorder
```

- **Puerto 1, BIS:** la Pi mantiene su propia sesión binaria con el monitor, como
  hace VitalRecorder, y guarda los últimos valores y la EEG.
- **Puerto 2, Masimo:** la Pi se comporta exactamente como un BIS en modo ASCII,
  con el mismo formato, la misma cadencia y los mismos estados (sensor
  desconectado, artefacto, SQI bajo…).
- **Puerto 3, investigación:** la Pi se comporta como un BIS en Vista Binary, de
  modo que VitalRecorder se conecta a ella como si fuera el monitor y registra la
  curva. Responde a las peticiones de VitalRecorder con los datos de su propia
  sesión.
- Los tres lados están desacoplados. **La Pi es el único host del BIS.** Si
  VitalRecorder hablara con el BIS a través de la Pi, Masimo dependería de que el
  PC de investigación estuviera encendido.
- Si el BIS vuelve a ASCII (por ejemplo, tras un reinicio), la Pi lo detecta y lo
  pasa tal cual a Masimo.
- **Decidido:** el puerto 3 sale en Vista Binary, para mantener los drivers y
  formatos de los ordenadores que ya se usan.

**Modelo nuevo.** El BIS que tenemos ahora es el modelo nuevo de Medtronic
(nombre exacto por confirmar, posiblemente el BIS Advance). La fase 1 empieza por
auditarlo desde cero (fase 1.0). Resultados:
- en ASCII habla solo a 9600 8N1, una línea cada 5 s, sin EEG;
- en binario emite solo a 57600 8N1, y **VitalRecorder lo lee con la curva de
  EEG** sin enviarle nada. Así que el binario del modelo nuevo es el que la Pi
  leerá en el puerto 1 y reenviará en el puerto 3;
- comparado con el `.vital`, la EEG está decodificada exacta (2 canales a 128 Hz,
  0,05 µV por cuenta) y también BIS, SQI, EMG, SEF y TOTPOW. Faltan SR, BISBIT,
  impedancias y banderas (`docs/protocolos/bis_binario.md`).

Los protocolos no son públicos. Los aprendemos solo con el PC y el BIS:

- el **ASCII**, registrando lo que emite el BIS;
- el **binario**, observando a VitalRecorder, que ya sabe hablarlo, y usando sus
  ficheros `.vital` (valores ya decodificados) como referencia.

**Dónde encaja.** El PC de investigación, con VitalRecorder y un hub USB, es el
que recoge todos los equipos del quirófano. La Pi solo hace falta para el BIS,
porque Masimo y VitalRecorder leen el monitor con protocolos distintos: es un
conversor de protocolos entre el BIS y ese PC.

| Equipo | Cómo llega al PC de investigación |
| :--- | :--- |
| BIS | A través de la Pi (puerto 3), en binario |
| Ventilador Servo (Maquet/Getinge) | Un cable en Y con el null-modem dentro: una rama a Masimo y la otra directa al adaptador USB del PC ([capa2_ventilador.md](../capa2_ventilador.md)) |
| Monitor Dräger C700 | Un splitter RS-232 duplica la conexión del monitor con Masimo, que es quien le pide los datos. La rama del PC no lleva la patilla de transmisión: el PC solo escucha. En banco, VitalRecorder graba así ([capa3_monitor.md](../capa3_monitor.md)) |

## Modelo de trabajo

- El código vive en `gwi_ma` y se sube a `main`.
- La Pi (Raspberry Pi 3 Model B, 64 bits, Python 3.13) se maneja por SSH desde el
  PC del equipo. No ejecuta Claude.
- En la Pi solo se instala lo necesario para el puente: Python, `pyserial` y git.
  Los análisis pesados (numpy, scipy, gráficas) se hacen en el PC.
- **El repositorio es público.** Ninguna captura, `.vital`, dato de paciente ni
  IP va al repo. Las capturas de banco se guardan en local o en un repositorio
  privado.

## Qué necesitamos

### Hardware

| Elemento | Para qué |
| :--- | :--- |
| Raspberry Pi 3B, tarjeta SD, fuente oficial | El traductor (ya la tenemos) |
| 3 adaptadores USB-RS232 para la Pi, mejor con chip FTDI y **aislamiento galvánico** | Puertos 1 (BIS), 2 (Masimo) y 3 (investigación) |
| 1 adaptador USB-RS232 para el PC de captura | Conectar VitalRecorder al BIS |
| Cables o adaptadores null-modem y de género DB-9 | Pi ⇄ Masimo y Pi ⇄ PC de investigación. Un adaptador USB-RS232 se enchufa directo al BIS y funciona: su puerto es hembra y transmite por la patilla 2. Así que en los dos hace falta un null-modem hembra-hembra (Pi ⇄ PC probado) |
| Polímetro | Identificar qué patilla transmite cada equipo |
| PC con VitalRecorder y captura USB (ver más abajo) | Host de referencia que habla binario con el BIS |
| BIS VISTA con sensor de prueba o simulador (lo que tenga Electromedicina) | Sesiones de captura en banco |
| Concentrador Masimo, cuando llegue | Validación final del puerto 2 |

Siempre que el BIS esté conectado a una persona, todo lo que se enchufe a su
puerto serie tiene que ir aislado.

### Captura en el PC

**Decidido: PC con Windows**, con VitalRecorder y Wireshark + USBPcap.
`usbpcap_conversation` ya lee estas capturas. En ese PC también se puede usar
`serial_tap` (con Python y `pyserial`):

- para la ASCII de la fase 1a;
- en modo puente, con dos adaptadores físicos, para poner el PC entre dos
  equipos (no hacen falta puertos virtuales; com0com no funciona con Secure Boot).

### Software

**Ya disponible en `gwi_ma`:**

| Herramienta | Uso |
| :--- | :--- |
| `bis_bridge` | El traductor: escucha el binario del BIS (puerto 1), emula el ASCII hacia Masimo (puerto 2) y reenvía las tramas a VitalRecorder (puerto 3); reabre los puertos solo, muestra los últimos valores y graba (`docs/desarrollo/prototipo_traductor.md`) |
| `bridge.cli` | Asistente del traductor para la terminal (SSH en la Pi): asigna los adaptadores enchufándolos de uno en uno, arranca, muestra la asignación y comprueba si el BIS emite (`pi/bridge.sh`) |
| `bis_ascii` | Construye la línea ASCII del BIS a partir del binario y resume una captura ASCII (formato, periodo, rango de cada campo) para comparar la real con la emulada |
| `vital_correlator` | Compara la captura decodificada con el `.vital`: escala de la EEG y qué campo es cada valor (BIS, SQI, EMG, SR, SEF…) |
| `bis_binary` | Decodificador del binario del BIS: tramas, checksum, tipos, onda de EEG y campos (`docs/protocolos/bis_binario.md`) |
| `passive_probe` | Escucha un puerto a todas las velocidades y formatos sin enviar nada, y dice si el equipo habla solo, a qué velocidad, en texto o binario, con qué ráfagas y cabecera |
| `serial_tap` | Captura con marca de tiempo de uno o dos puertos, en Windows o en la Pi. Modo escucha (Y pasiva, nunca escribe) o modo puente (reenvía entre los dos puertos). Marcas de evento tecleadas. Mismo formato de `_timeline.csv` que `usbpcap_conversation` |
| `serial_loopback` | Prueba en bucle entre dos adaptadores unidos por null-modem: tramas perdidas o corruptas y retardo, a varias velocidades |
| `serial_ports` | Lista los adaptadores USB-serie y genera las reglas udev de nombres fijos |
| `pi/setup.sh` | Prepara la Pi: paquetes, grupo `dialout`, repo y venv con `pyserial` |
| `data_logger` | Registro simple de un puerto a fichero binario |
| `usbpcap_conversation` | Conversación ordenada VitalRecorder ⇄ BIS y configuración del puerto, a partir de una captura USBPcap |
| `baud_detector` | Velocidad del puerto |
| `framing_scanner`, `packet_finder`, `stat_analyzer` | Estructura de las tramas |
| `checksum_cracker` | Checksum o CRC |
| `entropy_analyzer`, `semantic_explorer`, `lut_detector`, `bit_analyzer` | Significado de los campos |
| `waveform_profiler`, `fft_analyzer` | Localizar y validar la EEG en las tramas |
| `differential_analyzer` | Comparar sesiones (estados distintos) |
| `handshake_replay` | Reproducir el arranque del protocolo desde la Pi |

**Por escribir en `gwi_ma`:**

| Herramienta | Fase | Qué hace |
| :--- | :--- | :--- |
| Simulador de BIS | 3 | Reproduce sesiones grabadas para probar la Pi sin monitor |
| Servicio del traductor | 4 | systemd, watchdog, modo "pasar tal cual", registro e imagen de solo lectura |

**Externo:** VitalRecorder, Wireshark con USBPcap y la librería `vitaldb` (pip,
en el PC de análisis).

### Información y gestiones (empezar ya, tardan)

- Manual del BIS VISTA: apartados del protocolo serie y del menú de mantenimiento.
- Modelo nuevo: manual del operador y de servicio (salidas de datos, conectores,
  modos del puerto serie), si es compatible con los protocolos del BIS VISTA, y si
  su software de exportación de casos (BIS Advance Connect, si es ese modelo)
  sirve como referencia de valores y EEG.
- Medtronic: especificación de los protocolos ASCII, Vista Binary y Legacy Binary,
  y qué sale por el USB tipo B.
- Masimo: qué espera su driver del BIS en ASCII (velocidad, formato, si envía
  peticiones).
- Electromedicina: préstamo de BIS y sensor de prueba para banco, y visto bueno
  para el montaje.
- Regulatorio: fabricación propia según el artículo 5.5 del MDR, análisis de
  riesgos y, si es investigación, el CEIm.

## Fases

El traductor se escribe en Python con `pyserial`, así que el mismo código funciona
en Windows (prototipo, fase 3) y en la Pi (fase 4).

### Fase 0: preparación

**PC Windows** (guía paso a paso en `docs/desarrollo/preparar_windows.md`):
- [ ] Python, git y el repo, con las dependencias.
- [ ] Wireshark con USBPcap.
- [ ] VitalRecorder.
- [ ] Adaptador USB-RS232 reconocido como puerto COM, sin suspensión USB, y si es
      FTDI, con latencia de 1 ms.
- [ ] `check_setup` sin fallos.
- [ ] Ensayo sin BIS: prueba en bucle con captura USBPcap, y
      `usbpcap_conversation` reconstruye las dos direcciones.

**Pi:**
- [x] Accesible por SSH con clave (`ssh bisbridge`).
- [ ] `pi/setup.sh` (git, venv, `pyserial`, grupo `dialout`, repo).
- [ ] Reglas udev con `serial_ports` (`/dev/ttyBIS`, `/dev/ttyMASIMO`, `/dev/ttyRESEARCH`).
- [ ] `serial_loopback` entre dos adaptadores, a varias velocidades.

**Material y gestiones:** comprar lo que falte y lanzar las consultas a Medtronic,
Masimo y Electromedicina.

### Fase 1.0: reconocer el modelo nuevo (auditoría desde cero)

Sin VitalRecorder no hay `.vital` de referencia, así que primero hay que saber
cómo habla el equipo. Todo lo de esta fase solo escucha, salvo el punto 4.

1. **Menú del monitor:** qué opciones de salida serie o de datos ofrece (modos,
   velocidad) y qué conectores tiene (DB-9, USB tipo B, red). Fotos del menú y de
   la parte trasera.
2. **¿Habla solo?** `passive_probe` en el puerto, una vez por cada modo de salida
   del menú. Dice velocidad, texto o binario, ráfagas, periodo y cabecera:
   `py -m src.connection.passive_probe COM3`. Si sale `SILENT`, repetir con
   `--listen 15 --control all`.
3. **VitalRecorder con su driver BIS** sobre ese puerto, con Wireshark capturando.
   Aunque no reciba nada, la captura muestra qué pide VitalRecorder (el protocolo
   del BIS VISTA) y si el equipo nuevo contesta.
4. **Si calla y VitalRecorder no lo despierta:** sondeo activo, **solo en banco y
   sin paciente**, enviando peticiones conocidas (las que envía VitalRecorder en
   el punto 3) y viendo si contesta. Herramienta por escribir cuando haga falta.
5. **Si habla:** sesiones largas con `serial_tap` y marcas de evento, recorriendo
   los estados de la fase 1. Como referencia de valores: fotos o vídeo de la
   pantalla con la hora, y la exportación del propio equipo si la tiene.

**Sale cuando** sabemos, para cada modo de salida: si habla solo o hay que
pedirle, la velocidad y el formato, y si es texto o binario.

### Fase 1: el BIS conectado al PC, en cada modo

Montaje: BIS ⇄ cable ⇄ adaptador USB-RS232 ⇄ PC Windows. Una sesión por modo del
puerto serie del BIS: **ASCII**, **Vista Binary** y **Legacy Binary**.

- **Arrancar Wireshark antes de abrir el puerto en VitalRecorder**, para tener la
  configuración del puerto y el arranque del protocolo.
- Si VitalRecorder no recibe datos en ASCII, capturar el ASCII con `serial_tap`.
  Un puerto COM no se puede abrir desde dos programas a la vez.
- Preguntas a responder:
  - ¿el BIS emite ASCII por sí solo o espera una petición?
  - ¿en qué modo binario recibe VitalRecorder la curva de EEG?

**Estados a recorrer en cada modo** (sesiones de 30 minutos o más):
- el BIS arranca con el PC ya conectado;
- el PC se conecta con el BIS ya en marcha;
- sensor desconectado, chequeo de impedancias, buena señal y artefactos;
- el PC se desconecta y se vuelve a conectar;
- el BIS se reinicia (¿conserva el modo del puerto?).

**Guardar de cada sesión:** el `.pcapng`, el `.vital` y notas con las horas de cada
evento. Si la exportación USB del BIS funciona a la vez que el puerto serie,
exportar también los `.spa`/`.r2a`: dan los valores procesados en paralelo y
sirven para cruzar el ASCII con el binario.

**Sale cuando** tenemos sesiones completas de los tres modos en todos los estados.

### Fase 2: sacar los protocolos, en el PC

1. `usbpcap_conversation`: la conversación ordenada y la configuración del puerto
   de cada sesión.
2. ASCII: campos, separadores, cadencia y cómo marca cada estado. Si la
   exportación USB funcionó en paralelo, el `.spa` dice qué es cada columna.
3. Binario:
   - `framing_scanner`, `packet_finder` y `checksum_cracker` dan las tramas y el
     checksum;
   - comandos del host: qué envía VitalRecorder, en qué orden y con qué cadencia;
   - tipos de trama del BIS: procesados, EEG, estados y errores;
   - `vital_correlator`: dónde va cada valor y su escala, usando el `.vital` como
     referencia.
4. Definición de los protocolos y decodificador.

**Sale cuando** el decodificador reproduce las muestras de EEG y los valores
procesados del `.vital` en todas las sesiones, y entendemos todos los mensajes
de los dos lados.

### Fase 3: prototipo del traductor en el PC Windows (BIS ⇄ PC ⇄ Masimo)

Necesita un Masimo. Mientras no llegue, en su lugar va otro puerto que registra
lo que le enviamos, comparado con el ASCII real de la fase 1.

1. **Primero, escuchar.** `serial_tap` con la Y (dos adaptadores solo-RX) sobre el
   cable BIS ⇄ Masimo, con el BIS en ASCII. ¿Masimo envía algo?, ¿qué velocidad y
   formato usa?
2. **Después, el traductor.** El BIS va en binario y el PC hace de host. Hacia
   Masimo, el PC emula el ASCII. Comprobamos qué capturamos del BIS y qué
   devolvemos a Masimo.

**Sale cuando** Masimo muestra y registra el BIS igual que con conexión directa,
en todos los estados.

### Fase 4: el traductor en la Pi, con el tercer puerto

- Mismo código que en la fase 3, en la Pi: puerto 1 al BIS y puerto 2 a Masimo.
- **Puerto 3 al PC con VitalRecorder:** la Pi emula al BIS en modo binario y
  VitalRecorder captura la curva como si estuviera conectado al monitor.
- Servicio systemd, watchdog, modo "pasar tal cual" si llega ASCII desde el BIS.

**Sale cuando** Masimo y VitalRecorder reciben a la vez lo mismo que con conexión
directa.

### Fase 5: pruebas en banco

- Pruebas de duración: 72 horas.
- Fallos provocados:
  - desconectar el BIS, el sensor, Masimo o el PC de VitalRecorder;
  - reiniciar la Pi y el BIS;
  - que el BIS vuelva a ASCII.
- Medir el retardo extremo a extremo.
- Imagen de la Pi con sistema de ficheros de solo lectura y sin internet.
- Procedimiento de vuelta atrás: cable directo y BIS a ASCII.

### Fase 6: validación y paso a clínica

- Electromedicina: sistema electromédico según IEC 60601-1 (aislamiento, fugas).
- Análisis de riesgos y gestión de la red con Informática (IEC 80001-1).
- Documentación de fabricación propia (artículo 5.5 del MDR) y, si aplica, el CEIm.
- Protección de datos de la EEG en el PC de investigación.
- Piloto controlado.

## Decisiones tomadas

- Modelo nuevo: la curva de EEG sale en su modo binario, que VitalRecorder lee.
  En ese modo el monitor calla hasta que un host le pide datos.

- El puerto 3 emula el modo binario que ya usan los ordenadores de investigación
  con VitalRecorder, para no cambiar nada en ellos.
- PC de captura y de prototipo con Windows (VitalRecorder + Wireshark con USBPcap).
- El traductor se prototipa en Windows y luego pasa a la Pi, con el mismo código.

## Decisiones abiertas

| Decisión | Se resuelve en |
| :--- | :--- |
| Modelo nuevo: ¿qué salidas tiene, habla solo y lo soporta VitalRecorder? Resultado: ASCII solo a 9600 8N1, una línea de 329 bytes cada 5 s, sin EEG; binario solo a 57600 8N1 con EEG, y VitalRecorder lo trata como un BIS VISTA (`docs/protocolos/bis_ascii.md`, `docs/protocolos/bis_binario.md`). Queda saber qué es cada campo de la línea ASCII respecto al binario | Fase 1.0 |
| Modelo nuevo: ¿su ASCII es el mismo que el del BIS VISTA que lee Masimo? | Fase 1.0 y Masimo |
| ¿El BIS emite ASCII por sí solo o espera una petición? Modelo nuevo: por sí solo | Fase 1 |
| ¿En qué modo binario recibe VitalRecorder la curva? | Fase 1 |
| Modo binario del puerto 1 (BIS) y del puerto 3 (VitalRecorder): Vista Binary o Legacy Binary | Fase 1 |
| ¿Acepta el driver de Masimo el ASCII emulado? Resultado: sí, con la versión actual (DTR y RTS apagados en los puertos 2 y 3). En la primera prueba no lo aceptó | Fase 3 |
| Modelo de adaptador aislado | Fase 0 |
| ¿El USB tipo B del BIS da algo útil en paralelo? | Respuesta de Medtronic |
