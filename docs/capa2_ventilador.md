# Capa 2: ventilador Servo, con un cable en Y

**Estado: probado.**

Ventiladores Maquet/Getinge de la familia Servo: Servo-i, Servo-s y Servo-U.

## Por qué un cable en Y

Masimo y VitalRecorder leen el ventilador con el mismo protocolo del Servo, así
que no hace falta traducir nada: basta con que la salida del ventilador llegue a
los dos.

## Montaje

```
Ventilador Servo ── cable en Y ───┬───────────────────────── concentrador Masimo
                                  └── null-modem (en la Y) ── adaptador USB-RS232 ── PC de investigación
```

- Un cable RS-232 en Y: un conector al puerto serie del ventilador y dos ramas.
- Una rama va a Masimo, como iba antes el cable del ventilador.
- La otra rama lleva el null-modem dentro (2 y 3 cruzados), así que se enchufa
  directamente al adaptador USB-RS232 del PC de investigación, sin más cables.

En VitalRecorder, el ventilador se añade con su driver de Maquet/Getinge Servo en el puerto
COM de ese adaptador ([pc_investigacion.md](pc_investigacion.md)).

## Comprobar

1. **Masimo no nota la Y.** Masimo muestra el ventilador igual que con el cable
   original, con VitalRecorder abierto y con VitalRecorder cerrado, y con el
   adaptador del PC desenchufado.
2. **VitalRecorder graba.** Los valores de la pantalla del ventilador aparecen en
   VitalRecorder durante todo el caso.
3. **Si hay que mirar qué pasa por la rama del PC**, sin enviar nada:

   ```bash
   py -m src.connection.passive_probe COMx
   ```

   con VitalRecorder cerrado y, en lugar de `COMx`, el COM del adaptador de la Y
   (`py -m src.utils.serial_ports` lista los adaptadores). Dice la velocidad, el
   formato y si los datos son texto o binario.

## Si algo falla

| Síntoma | Qué mirar |
| :--- | :--- |
| VitalRecorder no recibe nada | El COM del adaptador en VitalRecorder, y que el adaptador vaya en la rama con null-modem |
| Masimo deja de ver el ventilador | Quitar la Y y volver al cable original (vuelta atrás). Después, revisar la Y en banco |

## Por documentar

Para que otro centro pueda fabricar la Y:

- puerto serie del ventilador que se usa, y si la misma Y sirve para Servo-i,
  Servo-s y Servo-U;
- velocidad y formato del puerto;
- patillas de cada rama: qué lleva la rama de Masimo, qué lleva la del PC y si
  la del PC tiene conectada su línea de transmisión;
- driver de VitalRecorder que se usa.
