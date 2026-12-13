# Documentación del Método Clínic

## El método

| Documento | Contenido |
| :--- | :--- |
| [metodo.md](metodo.md) | El problema, los principios, las tres técnicas, cómo elegir para un equipo nuevo, cómo se valida y la seguridad |
| [capa1_bis.md](capa1_bis.md) | BIS: la Raspberry Pi como conversor (montaje, instalación, comprobación, limitaciones) |
| [capa2_ventilador.md](capa2_ventilador.md) | Ventilador Servo (Maquet/Getinge): el cable en Y con el null-modem dentro |
| [capa3_monitor.md](capa3_monitor.md) | Monitor Dräger C700: el splitter con la rama del PC solo escucha |
| [cables.md](cables.md) | Patillas, null-modem, cambiadores de género, Y, splitter y aislamiento |
| [pc_investigacion.md](pc_investigacion.md) | El PC que centraliza: adaptadores, Windows y VitalRecorder |
| [quirofano.md](quirofano.md) | Antes, durante y después del caso, qué hacer si algo falla y vuelta atrás |

## Protocolos

| Documento | Contenido |
| :--- | :--- |
| [protocolos/bis_ascii.md](protocolos/bis_ascii.md) | La salida ASCII del BIS (la que lee Masimo), campo a campo |
| [protocolos/bis_binario.md](protocolos/bis_binario.md) | La salida binaria del BIS (la que lee VitalRecorder): tramas, arranque, EEG y valores |

## Desarrollo

Cómo se sacaron los protocolos y se construyó el conversor.

| Documento | Contenido |
| :--- | :--- |
| [desarrollo/herramientas.md](desarrollo/herramientas.md) | Las herramientas de gwi_ma y para qué sirve cada una |
| [desarrollo/preparar_windows.md](desarrollo/preparar_windows.md) | Preparar un PC Windows para capturar (Python, Wireshark + USBPcap, VitalRecorder, adaptador) |
| [desarrollo/prototipo_traductor.md](desarrollo/prototipo_traductor.md) | El prototipo del traductor del BIS en este repositorio, pruebas de banco, comparaciones con el BIS real y simulador |
| [desarrollo/plan_puente_bis.md](desarrollo/plan_puente_bis.md) | El plan de trabajo del puente BIS: fases, decisiones y lo pendiente |
