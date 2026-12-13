# Cables

Todo va por RS-232 con conectores DB-9 y solo hacen falta tres patillas:
**2, 3 y 5** (recepción, transmisión y masa, vistas desde un PC). Ningún montaje
usa las líneas de control (DTR, RTS, CTS, DSR, DCD, RI).

## Quién transmite por qué patilla

| Extremo | Conector | Transmite por | Recibe por |
| :--- | :--- | :--- | :--- |
| Adaptador USB-RS232, puerto de un PC | Macho | 3 | 2 |
| BIS (comprobado) | Hembra | 2 | 3 |

Dos extremos que transmiten por patillas distintas se unen con un cable directo
(o enchufados uno en otro, como el adaptador en el BIS). Dos que transmiten por
la misma patilla necesitan un **null-modem**, que cruza la 2 con la 3 y une las
5.

- **Null-modem hembra-hembra:** entre dos conectores macho (dos adaptadores, o un
  adaptador y la punta macho del cable de Masimo). Si el que hay es hembra-macho,
  se añade un **cambiador de género** hembra-hembra.
- **Tapón de lazo:** un conector con la 2 y la 3 unidas. En un adaptador, lo que
  envía vuelve: prueba el adaptador sin nada más.

**Saber qué patilla transmite un equipo.** Con el equipo encendido y un polímetro
entre la masa (patilla 5) y las patillas 2 y 3: la que transmite está en reposo
a unos −5 a −12 V; la que recibe, cerca de 0 V.

## Los cables de cada capa

| Capa | Tramo | Cable |
| :--- | :--- | :--- |
| 1, BIS | BIS → Pi, puerto 1 | El adaptador enchufado directo al BIS (o con el cable que se usaba del BIS al PC) |
| 1, BIS | Pi, puerto 2 → Masimo | Null-modem hembra-hembra + el cable de Masimo que iba al BIS |
| 1, BIS | Pi, puerto 3 → PC | Null-modem hembra-hembra entre el adaptador de la Pi y el del PC |
| 2, Servo | Ventilador → Masimo y PC | Cable en Y: una rama a Masimo; la otra, con el null-modem dentro, directa al adaptador del PC |
| 3, Dräger C700 | Monitor ⇄ Masimo, copia al PC | Splitter RS-232: la conexión con Masimo sigue igual; la rama del PC no lleva la patilla de transmisión |

## Cable en Y y splitter

- **Cable en Y.** Un conector al equipo y dos ramas. Lo que transmite el equipo
  llega a las dos. En la Y del Servo, la rama del PC ya lleva el cruce del
  null-modem.
- **Splitter que solo escucha.** La rama del PC lleva solo lo que transmite el
  equipo (y la masa): el PC oye, pero su transmisión no va a ninguna parte. Es la
  opción cuando nadie más que Masimo puede hablar con el equipo.

## Aislamiento

Si el equipo está conectado a un paciente, todo lo que se enchufa a su puerto
serie va aislado: adaptadores USB-RS232 con aislamiento galvánico, o un aislador
RS-232 en línea.

## Etiquetas

Cada adaptador y cada cable con una etiqueta del equipo y del extremo (por
ejemplo, "BIS – Pi 1", "Pi 3 – PC"). En el PC, cada adaptador siempre en la misma
toma del hub.
