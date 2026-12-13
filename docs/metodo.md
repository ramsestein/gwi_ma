# El método

## El problema

En quirófano, el concentrador Masimo recoge los datos de los equipos (BIS,
ventilador, monitor) para el uso clínico. Para investigación queremos los mismos
datos, y las curvas, grabados con VitalRecorder en un PC aparte.

Cada equipo tiene un solo puerto serie (o pocos), y ese puerto ya está ocupado
por Masimo. El método resuelve cómo dar los datos de cada equipo a los dos sin
cambiar lo que recibe Masimo.

## Principios

1. **Masimo primero.** Masimo recibe lo mismo que antes y nada del lado de
   investigación puede pararlo. Si el PC de investigación se apaga, se cuelga o
   se desconecta, Masimo sigue igual.
2. **Un solo interlocutor por equipo.** Con cada equipo habla un solo host.
   Los demás escuchan o reciben una copia.
3. **El PC de investigación centraliza.** Un único PC con VitalRecorder y un hub
   USB recibe todos los equipos, con un adaptador USB-RS232 por equipo
   ([pc_investigacion.md](pc_investigacion.md)).
4. **Lo mínimo para cada equipo.** Un cable pasivo (en Y o splitter) cuando basta.
   Un conversor activo (la Raspberry Pi) solo cuando Masimo y VitalRecorder
   necesitan protocolos distintos del mismo equipo.
5. **Comparar con el original.** Cada montaje se da por bueno cuando lo que
   reciben Masimo y VitalRecorder es lo mismo que con el equipo conectado
   directamente. Se compara con capturas y con los `.vital`.
6. **Banco antes que quirófano.** Todo se prueba primero sin paciente. A un
   equipo conectado a un paciente nunca se le envía nada que no le envíe ya su
   host habitual.

## Las tres técnicas

| Técnica | Cuándo | Equipo | Estado |
| :--- | :--- | :--- | :--- |
| **Conversor de protocolos** (Raspberry Pi) | Masimo y VitalRecorder leen el equipo con protocolos distintos. La Pi es el único host del equipo y da a cada uno el suyo | BIS ([capa 1](capa1_bis.md)) | Probado |
| **Cable en Y** con el null-modem dentro | Los dos leen el mismo protocolo, y la Y no estorba a Masimo (comprobado) | Ventilador Servo, de Maquet/Getinge ([capa 2](capa2_ventilador.md)) | Probado |
| **Splitter** con la rama del PC solo escucha | Los dos leen el mismo protocolo, pero solo Masimo puede hablar con el equipo. El PC oye las respuestas sin poder transmitir | Monitor Dräger C700 ([capa 3](capa3_monitor.md)) | Banco |

Para un equipo nuevo, la misma pregunta en orden:

1. ¿Masimo y VitalRecorder entienden el mismo protocolo del equipo? Si no, hace
   falta un conversor, como con el BIS.
2. Si lo entienden, ¿puede el PC compartir la línea con Masimo sin estorbarle?
   Si sí, un cable en Y, como con el Servo. Si no, o no se sabe, un splitter con
   la rama del PC solo escucha, como con el Dräger C700: es el más seguro, porque el
   PC no puede transmitir.

## Esquema del quirófano

```
 BIS (en binario) ──► Raspberry Pi ──┬── ASCII ────────────► Concentrador Masimo
                                     └── binario con EEG ──► PC de investigación

 Ventilador Servo ──► cable en Y ──┬───────────────────────► Concentrador Masimo
                                   └── null-modem ─────────► PC de investigación

 Monitor Dräger C700 ◄──► splitter ──┬── ida y vuelta ─────► Concentrador Masimo (pide los datos)
                                     └── sin TX ───────────► PC de investigación (solo escucha)

 PC de investigación: hub USB, un adaptador USB-RS232 por equipo y VitalRecorder.
```

## Cómo se valida cada capa

1. **En banco, sin paciente.** El equipo con un sensor de prueba o un simulador.
   - Lo que recibe Masimo con el montaje es igual que con el equipo conectado
     directamente: mismas líneas o tramas, mismo ritmo, mismas líneas de control.
     Para el BIS lo comparan `bis_ascii_compare` y `bis_binary_compare`
     ([capa1_bis.md](capa1_bis.md)).
   - VitalRecorder graba igual que conectado directamente: mismas pistas y
     mismos valores (`vital_correlator` compara una grabación con el `.vital`).
   - Fallos provocados: cerrar VitalRecorder, desenchufar el adaptador del PC,
     apagar el PC. Masimo tiene que seguir igual. Con el BIS, además: reiniciar
     la Pi, desenchufar cada adaptador y reiniciar el BIS.
2. **En quirófano.** Con Masimo conectado y el procedimiento de vuelta atrás a
   mano ([quirofano.md](quirofano.md)).

## Seguridad y regulación

- **Aislamiento.** Todo lo que se conecta al puerto serie de un equipo
  conectado a un paciente va con aislamiento galvánico (adaptadores USB-RS232
  aislados). El conjunto es un sistema electromédico según IEC 60601-1:
  Electromedicina revisa el montaje (aislamiento, corrientes de fuga).
- **Fabricación propia.** La Pi y los cables son un producto de fabricación propia
  según el artículo 5.5 del MDR: análisis de riesgos y documentación. Si es
  investigación, con la aprobación del CEIm.
- **Red.** Si la Pi o el PC se conectan a la red del hospital, con Informática
  (IEC 80001-1). La Pi funciona sin red.
- **Datos.** Las grabaciones y capturas pueden llevar datos que identifican al
  paciente (un monitor puede enviarlos con sus valores). Se quedan en
  el PC de investigación o en el almacenamiento del estudio, nunca en este
  repositorio, que es público.
- **Vuelta atrás.** Cada capa se deshace volviendo al cable original
  ([quirofano.md](quirofano.md#vuelta-atrás)).
