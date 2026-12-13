# Capa 3: monitor Philips, con un splitter que solo escucha

**Estado: banco.** En banco, VitalRecorder graba el monitor por la rama que solo
escucha. Falta probarlo en quirófano.

## Por qué un splitter que solo escucha

El monitor no envía sus datos por su cuenta: Masimo se los pide. Con el monitor
solo puede hablar un host a la vez. Si VitalRecorder le pidiera datos por la
misma línea, estropearía la sesión de Masimo.

Así que la conexión monitor ⇄ Masimo se deja como está y un splitter RS-232 la
duplica. La rama del PC **no lleva la patilla de transmisión**: el PC recibe lo
que el monitor responde a Masimo, pero no puede enviar nada. Masimo sigue siendo
el único interlocutor del monitor, y nada que haga el PC puede llegarle.

## Montaje

```
Monitor Philips ◄──► splitter RS-232 ◄──────────────────► concentrador Masimo (pide los datos)
                          └── rama sin TX ── adaptador USB-RS232 ── PC de investigación (solo escucha)
```

En VitalRecorder, el monitor se añade con su driver de Philips en el puerto COM
del adaptador de la rama del splitter
([pc_investigacion.md](pc_investigacion.md)).

## Qué implica

- **El PC solo recibe mientras Masimo pregunta.** Si Masimo está apagado o
  desconectado del monitor, VitalRecorder no recibe nada del monitor.
- **El PC recibe lo que pide Masimo, nada más.** Si Masimo no pide un dato (por
  ejemplo, una curva), VitalRecorder tampoco lo tendrá.
- **Datos del paciente.** Las respuestas del monitor pueden llevar el nombre o
  el número de historia del paciente. Las capturas de esta rama no se suben al
  repositorio ni se comparten.

## Comprobar

En banco (hecho) y después en quirófano (pendiente):

1. **Masimo no nota el splitter.** Masimo muestra el monitor igual que con el
   cable original, con VitalRecorder abierto, cerrado y con el adaptador del PC
   desenchufado.
2. **VitalRecorder graba** los valores del monitor durante todo el caso.
3. **Si hay que mirar qué pasa por la rama del PC**, con VitalRecorder cerrado:

   ```bash
   py -m src.connection.passive_probe COMx
   ```

   con el COM del adaptador del splitter en lugar de `COMx`. Por esa rama no se
   puede transmitir, así que nunca llega nada al monitor.

## Si algo falla

| Síntoma | Qué mirar |
| :--- | :--- |
| VitalRecorder no recibe nada | Que Masimo esté conectado y leyendo el monitor; el COM del adaptador en VitalRecorder |
| Masimo deja de ver el monitor | Quitar el splitter y volver al cable original (vuelta atrás). Después, revisar el splitter en banco |

## Pendiente

- Prueba en quirófano, con Masimo conectado, durante casos completos.
- Documentar el modelo del monitor, la velocidad del puerto, el splitter y las
  patillas de cada rama, y el driver de VitalRecorder que se usa.
