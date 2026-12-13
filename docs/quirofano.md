# En quirófano

## Antes del caso

1. **Pi (capa 1).** Encendida, con el servicio en marcha o el puente dentro de
   `tmux`. La línea de estado con unos 862 B/s, EEG 8/s, valores 1/s y `malas 0`
   (por SSH: `journalctl -u bis-puente -f` con el servicio).
2. **Masimo.** Muestra el BIS, el ventilador y el monitor.
3. **VitalRecorder.** Abierto, con los tres equipos recibiendo: la curva de EEG
   del BIS, los valores del ventilador y los del monitor.
4. Empezar la grabación.

## Durante el caso

- No desenchufar adaptadores ni cables. Si se suelta uno de la Pi, ella sola lo
  reabre al volver.
- `BIS -` en la Pi, o guiones en Masimo, es el monitor sin calcular el BIS
  (sensor sin buena señal), no un fallo del montaje.

## Después del caso

- Parar la grabación y guardar el `.vital` donde indique el estudio.
- La Pi puede quedarse encendida con el servicio.

## Si algo falla

| Síntoma | Capa | Qué hacer |
| :--- | :--- | :--- |
| Masimo sin BIS | 1 | Línea de estado de la Pi. Si la Pi no responde, vuelta atrás de la capa 1 |
| VitalRecorder sin BIS, Masimo bien | 1 | El adaptador del PC y el null-modem del puerto 3. Masimo no depende de esto: se puede seguir el caso |
| Masimo sin ventilador | 2 | Vuelta atrás de la capa 2 |
| VitalRecorder sin ventilador, Masimo bien | 2 | El adaptador de la rama del PC y su COM en VitalRecorder |
| Masimo sin monitor | 3 | Vuelta atrás de la capa 3 |
| VitalRecorder sin monitor, Masimo bien | 3 | Que Masimo esté leyendo el monitor (el PC solo oye sus respuestas) y el COM en VitalRecorder |

La regla: si Masimo pierde un equipo, se vuelve al cable original de ese equipo.
Si solo lo pierde VitalRecorder, el caso sigue y se revisa después.

## Vuelta atrás

Cada capa vuelve a como estaba antes del montaje:

| Capa | Cómo |
| :--- | :--- |
| 1, BIS | El cable de Masimo directo al BIS, y la salida serie del BIS en ASCII. VitalRecorder pierde el BIS |
| 2, Servo | Quitar la Y y poner el cable original del ventilador a Masimo |
| 3, Dräger C700 | Quitar el splitter y poner el cable original del monitor a Masimo |

Tener a mano en el quirófano los cables originales.
