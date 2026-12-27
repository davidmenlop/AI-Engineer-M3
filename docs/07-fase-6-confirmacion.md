# Capítulo 7: Confirmación humana (Fase 6, bonus)

> Una confirmación pedida desde el prompt es una sugerencia. Una impuesta por el grafo es
> un control.

---

## 1. Objetivo

Que ningún ticket se cree sin un sí explícito del empleado. Código: nodo `confirmar` de
`agents/graph_agent.py` y `Desk.resume`. Decisión: [ADR-058](apendice-a-decisiones.md).

## 2. Cómo funciona

1. El modelo pide `create_ticket`.
2. El nodo `confirmar` llama a `interrupt` con la categoría y la descripción exactas.
3. El grafo se detiene, el estado queda guardado y la respuesta sale con
   `stop_reason: espera_confirmacion` y la acción en `pending`.
4. `Desk.resume` retoma con la decisión, incluso desde otro proceso.
5. `tools` ejecuta la acción solo si hay un `True` para esa llamada. Si no, le informa el
   rechazo al modelo.

**Por qué un nodo aparte.** Al retomar, LangGraph vuelve a correr desde el principio el nodo
que se pausó. Si la pausa estuviera en `modelo` o en `tools`, se repetirían una llamada paga o
una acción. `confirmar` no tiene efectos.

## 3. Probarlo

```bash
python -m agents.orchestrator --provider mock --email ana.perez@nubbix.com \
  --query "Necesito que me creen un ticket porque no puedo configurar el mail." < /dev/null
python -m agents.orchestrator --provider mock --email ana.perez@nubbix.com --approve <trace_id>
python -m agents.orchestrator --provider mock --email ana.perez@nubbix.com --reject <trace_id>
```

Cada consulta admite una sola respuesta: para probar las dos, hay que hacerla dos veces. En
una terminal, sin `< /dev/null`, la pregunta aparece ahí mismo.

Ejemplos reales de aprobación y rechazo: [README](../README.md#confirmación-antes-de-crear-human-in-the-loop)
y las trazas [`05`](../traces/05-ticket-aprobado.json) y [`06`](../traces/06-ticket-rechazado.json).

## 4. Efecto medido

- **`dev`, 3 corridas:** `cr1` creó exactamente un ticket en 3 de 3. Ninguna otra consulta
  pidió confirmación ni creó tickets.
- **`test`, 3 corridas:** ningún ticket de más ni de menos en las 90 ejecuciones.
- **Costo:** la pausa no agrega llamadas al modelo.

## 5. Verificación

`python tests/test_confirmation.py` (9 tests) cubre: nada se crea antes de responder, solo un
`True` aprueba, otra persona no puede responder, responder dos veces no duplica, y una caída
después de crear tampoco.

## 6. Límites

- Las consultas sin responder no vencen.
- El modelo redacta la descripción y a veces agrega algo menor. La confirmación es el momento
  de verlo.
