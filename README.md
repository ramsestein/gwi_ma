# Método Clínic: VitalRecorder y el concentrador Masimo en quirófano

Cómo llevar los equipos de un quirófano a la vez al **concentrador Masimo**
(uso clínico) y a un **PC de investigación con VitalRecorder**, sin cambiar lo
que recibe Masimo y sin que Masimo dependa del PC de investigación.

Cada equipo tiene su puerto serie ocupado por Masimo. El método lo resuelve con
una técnica por equipo, de la más sencilla a la más compleja:

| Capa | Equipo | Técnica | Masimo recibe | VitalRecorder recibe | Estado |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | BIS | **Raspberry Pi como conversor de protocolos**: lee el binario del BIS y emula su salida ASCII | El ASCII de siempre | El binario, con la curva de EEG | Probado |
| 2 | Ventilador Maquet/Getinge Servo (Servo-i, Servo-s, Servo-U) | **Cable en Y** RS-232 con el null-modem dentro | Lo de siempre | Lo mismo, por la otra rama | Probado |
| 3 | Monitor Dräger C700 | **Splitter** RS-232 con la rama del PC **solo escucha** (sin TX) | Lo de siempre: Masimo pide los datos | Las respuestas del monitor a Masimo | Banco |

```
 BIS (en binario) ──► Raspberry Pi ──┬── ASCII ────────────► Concentrador Masimo
                                     └── binario con EEG ──► PC de investigación

 Ventilador Servo ──► cable en Y ──┬───────────────────────► Concentrador Masimo
                                   └── null-modem ─────────► PC de investigación

 Monitor Dräger C700 ◄──► splitter ──┬── ida y vuelta ─────► Concentrador Masimo (pide los datos)
                                     └── sin TX ───────────► PC de investigación (solo escucha)

 PC de investigación: hub USB, un adaptador USB-RS232 por equipo y VitalRecorder.
```

## Por dónde empezar

1. [El método](docs/metodo.md): principios, las tres técnicas, cómo elegir la de
   un equipo nuevo, validación y seguridad.
2. Cada capa: [BIS](docs/capa1_bis.md), [ventilador Servo](docs/capa2_ventilador.md)
   y [monitor Dräger C700](docs/capa3_monitor.md).
3. [Cables](docs/cables.md) y [PC de investigación](docs/pc_investigacion.md).
4. [En quirófano](docs/quirofano.md): comprobaciones, qué hacer si algo falla y
   vuelta atrás.

Índice completo: [docs/README.md](docs/README.md).

## Qué hay en este repositorio

| Ruta | Contenido |
| :--- | :--- |
| `docs/` | La documentación del método, los protocolos del BIS y las notas de desarrollo |
| `src/` | Herramientas para sacar protocolos serie (captura, tramas, análisis), los decodificadores y comparadores del BIS y el prototipo del conversor ([herramientas](docs/desarrollo/herramientas.md)) |
| `pi/` | Scripts para usar el prototipo en la Raspberry Pi |
| `tests/` | Tests, con pseudoterminales y datos sintéticos |

El software que se instala en la Raspberry Pi está en su propio repositorio:
[interfaz_bis_medtronic_raspi](https://github.com/ramsestein/interfaz_bis_medtronic_raspi)
(`git clone`, `./install.sh`, `./puente configurar`, `./puente arrancar`).

Las herramientas solo necesitan Python 3 y `pyserial`, y funcionan en Windows y en
Linux. Se lanzan desde la raíz como módulos:

```bash
python -m pip install -r requirements.txt
```

```bash
python -m src.utils.serial_ports
```

```bash
python -m pytest -q tests
```

## Seguridad

- Todo se prueba primero en banco, sin paciente. A un equipo conectado a un
  paciente nunca se le envía nada que no le envíe ya su host habitual.
- Todo lo que se enchufa al puerto serie de un equipo conectado a un paciente va
  con aislamiento galvánico. El montaje lo revisa Electromedicina como sistema
  electromédico (IEC 60601-1).
- La Pi y los cables son fabricación propia (artículo 5.5 del MDR); su uso en
  investigación, con la aprobación del CEIm.
- Cada capa tiene vuelta atrás: volver al cable original.

## Datos

Este repositorio es público. Nunca se suben capturas, ficheros `.vital`, datos de
pacientes ni direcciones IP. `dumps/`, `recordings/`, `capture_*`, `*.pcapng` y
`*.vital` están en `.gitignore`.
