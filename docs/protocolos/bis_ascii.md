# Salida ASCII del BIS (modelo nuevo de Medtronic)

Lo observado con `passive_probe` y `serial_tap` en el puerto serie del modelo
nuevo, en el modo que trae configurado (el que usa Masimo).

## Lo confirmado

- **Habla solo**, sin peticiones del host: el PC solo escuchaba.
- **9600 baudios, 8N1.**
- **Una línea cada 5,00 s**, de **329 bytes**: 326 caracteres de texto y
  **CR LF NUL** (`0d 0a 00`) al final.
- **No lleva la curva de EEG**: son unos 66 bytes por segundo, y un solo canal de
  EEG a 128 Hz con 16 bits ya necesita 256 B/s.
- En 2 minutos no apareció ninguna línea con los nombres de las columnas.

## Formato

Fecha y hora (`MM/DD/AAAA HH:MM:SS`, 19 caracteres) y 34 campos de 8 caracteres.
Cada campo termina en `|`. Los números van alineados a la derecha y las palabras
(`On`, `None`, `Off`, `No`) a la izquierda.

Ejemplo (fecha cambiada):

```
01/01/2026 00:00:00|      10|      27|On      |None    |Off     |Off     |No      |     0.0|    19.8|    00db|    89.5|    63.9|    46.4|    21.4|      10|00000000|     0.0|     0.0|    8000|     0.0|     0.0|     0.0|    25.7|       7|00000000|     0.0|    19.8|    00db|    89.5|    63.9|    46.4|    21.4|       0|00000000|
```

## Significado de los campos

Coincide con la disposición de las columnas de las exportaciones `.spa` del
BIS VISTA tal como la recordamos. **Confirmado contra la pantalla** (segunda
sesión, 93 s): SEF (19-20 en pantalla), BIS (97) y EMG (44,5-52,2) están en las
posiciones 2, 4 y 6 del bloque combinado. En esa sesión la cabecera no cambió:
`10`, `27`, `On`, `None`, `Off`, `Off`, `No`.

| Campo | Ejemplo | Hipótesis |
| :--- | :--- | :--- |
| 0 | `01/01/2026 00:00:00` | Fecha y hora del reloj del monitor |
| 1 | `10` | DSC (convertidor de señal digital) |
| 2 | `27` | PIC |
| 3 | `On` | Filtros |
| 4 | `None` | Alarma activa |
| 5 | `Off` | Límite inferior de alarma |
| 6 | `Off` | Límite superior de alarma |
| 7 | `No` | Alarma silenciada |
| 8-16 | bloque 1 | Canal 1 |
| 17-25 | bloque 2 | Canal 2 |
| 26-34 | bloque 3 | Combinado |

Cada bloque tiene 9 campos:

| Posición | Ejemplo | Hipótesis | Por qué encaja |
| :--- | :--- | :--- | :--- |
| 1 | `0.0` | SR, tasa de supresión (%) | 0 en una persona despierta |
| 2 | `19.8` | SEF, frecuencia espectral de borde (Hz) | Entre 15 y 20 Hz |
| 3 | `00db` | BISBIT, banderas de estado en hexadecimal | Cambia sin patrón numérico |
| 4 | `89.5` | BIS | Entre 89 y 97: despierto |
| 5 | `63.9` | Potencia total (dB) | Alrededor de 62 |
| 6 | `46.4` | EMG (dB) | Alrededor de 42: alta, despierto |
| 7 | `21.4` | SQI (%) | Sube de 21 a 100 al asentarse la señal |
| 8 | `10` | Impedancia | Entero pequeño |
| 9 | `00000000` | Banderas de artefacto en hexadecimal | Cambia a `00000080`, `00000288`… |

Observaciones de los bloques:
- el bloque 3 repite el bloque 1, salvo la impedancia, que vale 0;
- el bloque 2 solo tiene SQI e impedancia, con BISBIT `8000` y lo demás a 0.
- en la segunda sesión: impedancia 12-13 en el canal 1 y 6-9 en el canal 2;
  banderas de artefacto `00000000`, `00000008`, `00000080`, `00000088`,
  `00000208`, `00000280`, `00002000`; BISBIT `00a1`, `02a1`, `02b1`, `00b1`.

## Relación con el binario

Cada bloque ASCII es el bloque binario de la misma posición del tipo 0x34
([`bis_binario.md`](bis_binario.md)), sin sus dos campos desconocidos:

- los valores en décimas (SR, BIS, SQI) se escriben con un decimal;
- los valores en centésimas (SEF, TOTPOW, EMG) se redondean a un decimal. No
  sabemos si el monitor redondea o trunca;
- `0x8000` (sin dato) sale como `0.0`, como en el canal 2;
- BISBIT en 4 cifras hexadecimales, banderas en 8, impedancia como entero.

SEF, BIS, TOTPOW, EMG y SQI están confirmados por los dos lados. SR, BISBIT,
impedancia y banderas salen del orden de los campos: falta ver los mismos
valores en el binario (`bis_binary` muestra el rango de cada campo).

`src/protocols/bis_ascii.py` construye la línea a partir del binario y resume
una captura ASCII:

```
py -m src.protocols.bis_ascii dumps\ascii2_timeline.csv
```

Da la longitud y el final de las líneas, el periodo, los valores de la
cabecera, el rango de cada campo y si cada línea se reconstruye byte a byte con
el formateador. Sirve para comparar el ASCII real con el del puerto 2.

## Por verificar

- [x] SEF, BIS y EMG coinciden con la pantalla.
- [x] El tercer byte del final de línea: `00`.
- [ ] Si la línea con los nombres de las columnas sale al arrancar el monitor o al
      cambiar el modo del puerto.
- [ ] Qué cambia sin sensor, durante el chequeo de impedancias y con artefactos.
- [ ] Si el intervalo de 5 s se puede configurar en el menú.
- [ ] Si es el mismo formato que el ASCII del BIS VISTA, que es el que lee Masimo.
