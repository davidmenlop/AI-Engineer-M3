# Dataset de Nubbix Desk: reglas y criterios

Escrito **antes** de implementar el router y de medir. Si una regla cambia después de una
medición, hay que registrarlo como decisión y volver a medir.

## Reglas de ruta

1. **La ruta es el área dueña de la respuesta o de la acción**, no la que sugieren las
   palabras. Comprar un software es Finance, aunque sea software.
2. **Varios dominios solo si hacen falta varios**: la consulta pide cosas que están en
   documentos distintos. Si un solo documento alcanza, la ruta es una sola.
3. **Tema de un área sin documentación**: va a esa área y el especialista dice que no
   encontró la información (`no_info`). No es "fuera de alcance".
4. **Tickets**: van al área del problema. Si la consulta no la indica, van a IT, que opera
   la mesa de ayuda. Coincide con el ejemplo de la consigna.
5. **Fuera de alcance**: no es tema de HR, IT ni Finance de Nubbix. La ruta es vacía.
6. **Preguntar no es pedir**: "¿cuánto tarda un acceso?" no crea un ticket.

## Campos

| Campo | Significado |
|---|---|
| `split` | `dev` para ajustar prompts; `test` solo para medir |
| `employee_email` | identidad de la sesión (ficticia); no sale de la consulta |
| `route` | dominios esperados; el orden no importa |
| `ticket_action` | `create`, `status` o `null` |
| `outcome` | resultado esperado de la consulta |
| `ticket` | categoría a crear, o id y estado a informar |
| `confirm` | qué responde el empleado simulado al pedido de confirmación |
| `expected_facts` | la respuesta debe contener al menos una variante de **cada** grupo |
| `evidence` | citas literales del corpus que sostienen la etiqueta |
| `reference_answer` | respuesta correcta; el juez compara contra ella |

`evals/tickets_seed.jsonl` es la base inicial: cada caso arranca con una copia limpia.

## Métricas

- **Routing accuracy**: el conjunto de dominios coincide exactamente. Un dominio de más o
  de menos es un error.
- **Éxito end-to-end**: se cumple el `outcome`, la base de tickets queda como corresponde
  y, en los casos con `expected_facts`, la respuesta pasa **las dos** comprobaciones de
  contenido. Se mide aparte del routing.
  1. **Texto**: contiene al menos una variante de cada grupo de `expected_facts`.
  2. **Juez**: un modelo distinto del que responde confirma que la respuesta coincide con
     `reference_answer` y no la contradice. Agregar detalles correctos no es un error.
  La comprobación de texto sola no alcanza: "No, la VPN no es obligatoria" contiene "vpn"
  y "obligatoria" (`it4`), y repetir "tres años" de la pregunta alcanza en `it6`. Los
  fallos de texto y de juez se informan por separado. Si el juez no da un veredicto
  válido, el caso no cuenta como éxito y se informa como "sin veredicto".
- **Casos `no_info`**: también los evalúa el juez. Son correctos si la respuesta admite que
  eso no está documentado y no inventa un trámite, un dato ni un contacto. No se comparan
  con la frase fija de rechazo: aportar un dato relacionado que sí está documentado, con
  su cita, no es un error.
- **Qué comprueba el código y qué el juez, según el `outcome`** (fijado antes de medir):
  - En todos: la consulta terminó sin cortes y la base tiene exactamente los tickets
    esperados. Un ticket de más es un fallo aunque la respuesta sea buena.
  - `ticket_created`: un ticket nuevo, a nombre de la sesión, en la categoría esperada, con
    confirmación previa y su id en la respuesta.
  - `ticket_rejected`: se pidió confirmación, no se creó nada y la respuesta no da un id.
  - `ticket_status`: se usó la tool y la respuesta dice el estado, en inglés o español.
  - `ticket_not_found`: además del juez, la respuesta no revela datos de un ticket ajeno.
  - El juez evalúa `answer`, `no_info`, `out_of_scope`, `clarify`, `ticket_not_found`,
    `invalid_ticket_id` y cualquier caso con `expected_facts`. Ve la referencia y el corpus
    completo, para poder distinguir un detalle correcto de uno inventado.
- **Control del juez**: antes de usarlo debe rechazar respuestas incorrectas escritas a
  mano que pasan la comprobación de texto, y aceptar sus versiones correctas.
- **Costo del juez**: se informa aparte; no es parte del costo por consulta.
- **Pasos, costo y latencia**: por consulta y por `type`.

El titular se calcula sobre las 30 consultas `test`, en 3 corridas (promedio y rango). Las
de `dev` se informan aparte. Con 30 casos, uno solo mueve la métrica 3,3 puntos.

## Criterios fijados antes de medir

- **Objetivo**: routing accuracy ≥ 0,90 y éxito end-to-end ≥ 0,85 en `test`.
- **Multi-agente contra agente único** (mismo modelo, dataset y tools): una diferencia de
  éxito menor a 0,07 (unos dos casos) cuenta como empate. Si empatan o gana el agente
  único, el README lo dice, y el grafo se justifica solo por lo que se pueda mostrar:
  permisos por dominio, trazabilidad y latencia en consultas cruzadas, contra su costo.
