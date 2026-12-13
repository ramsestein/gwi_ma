# El PC de investigación

Un PC con Windows y VitalRecorder recoge todos los equipos del quirófano. Cada
equipo llega por su propio adaptador USB-RS232, todos en un hub USB.

| Equipo | Adaptador del PC conectado a | Driver en VitalRecorder |
| :--- | :--- | :--- |
| BIS | El puerto 3 de la Pi, con un null-modem ([capa 1](capa1_bis.md)) | BIS, como si fuera el monitor |
| Ventilador Servo (Maquet/Getinge) | La rama del PC del cable en Y ([capa 2](capa2_ventilador.md)) | El de Maquet/Getinge Servo |
| Monitor Dräger C700 | La rama sin TX del splitter ([capa 3](capa3_monitor.md)) | El de Dräger |

## Material

- PC con Windows y VitalRecorder (vitaldb.net).
- Hub USB con alimentación propia: varios adaptadores consumen más de lo que da
  una toma del PC.
- Un adaptador USB-RS232 por equipo. Mejor FTDI: tienen número de serie y
  Windows les guarda el mismo COM en cualquier toma. Con los que no lo tienen
  (muchos Prolific), el COM depende de la toma: cada uno siempre en la misma.

## Preparar Windows

1. Enchufar cada adaptador y apuntar su COM en el Administrador de dispositivos →
   Puertos (COM y LPT). Ninguno con aviso amarillo (un Prolific con aviso suele
   ser un chip antiguo o falso: cambiarlo por un FTDI). Desde este repositorio,
   `py -m src.utils.serial_ports` también los lista.
2. Etiquetar cada adaptador con su equipo.
3. Que Windows no duerma los adaptadores: Opciones de energía → Configuración
   avanzada → Configuración de USB → **Suspensión selectiva de USB:
   deshabilitada**, y el equipo sin suspensión.
4. La hora del PC en hora (sincronizada con la red si se puede): VitalRecorder
   pone a los datos la hora del PC.

## VitalRecorder

Cada equipo se añade con su driver en el COM de su adaptador. VitalRecorder no
sabe que el BIS llega a través de la Pi: lo trata como el monitor.

Los `.vital` se guardan en el PC o en el almacenamiento del estudio. Pueden llevar
datos del paciente: nunca van a este repositorio.

## Herramientas de comprobación

Desde este repositorio en el PC ([desarrollo/preparar_windows.md](desarrollo/preparar_windows.md)
explica cómo instalarlo):

| Para | Orden |
| :--- | :--- |
| Listar los adaptadores | `py -m src.utils.serial_ports` |
| Escuchar un puerto sin enviar nada (velocidad, formato, texto o binario) | `py -m src.connection.passive_probe COMx` |
| Grabar lo que llega por un puerto, con hora | `py -m src.acquisition.serial_tap COMx --baud 9600 --prefix dumps\captura` |
| Probar un adaptador con tapón de lazo, o dos con null-modem | `py -m src.utils.serial_loopback COMx COMy --baud 57600` |

`COMx` y `COMy` son los COM de los adaptadores. Un puerto COM solo lo puede abrir
un programa a la vez: para estas herramientas, VitalRecorder cerrado (o sin ese
equipo).
