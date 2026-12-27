# Capítulo 4: Migración a LangGraph (Fase 3)

> El mismo agente, otro dueño del control de flujo. Si la trayectoria cambia, la migración
> está mal.

---

## 1. Objetivo

Pasar el loop a un grafo con estado tipado y checkpoints, sin cambiar su comportamiento.
Código: `agents/graph_agent.py`. Decisión: [ADR-054](apendice-a-decisiones.md).

## 2. Del loop al grafo

| En el loop | En el grafo |
|---|---|
| `_check_limits` | nodo `limites` |
| `_call_model` | nodo `modelo` |
| `_handle_call` | nodo `tools` |
| `_finish_or_correct` | nodo `validar` |
| `if turn.tool_calls` | arista condicional |
| `dataclass State` | `AgentState` (`TypedDict`), guardado después de cada nodo |

El nodo `confirmar` se agregó en la [fase 6](07-fase-6-confirmacion.md). Los reintentos, la
validación de respuestas y los mensajes de error viven en `src/agent_common.py` y los usan
los dos agentes.

## 3. Conceptos

- **Reducer.** Cada nodo devuelve solo lo que cambió. `messages` usa `operator.add`: lo nuevo
  se suma al historial. El resto de los campos se reemplaza.
- **Checkpointer.** Guarda el estado en SQLite con el `trace_id` como identificador. Una
  consulta interrumpida se retoma sin repetir lo hecho.
- **Tiempo activo.** El límite de 60 s suma el tiempo de cada nodo y no el reloj de pared.
  Así, esperar a una persona no agota la consulta.

## 4. Qué aporta el framework y qué no

Aporta persistencia, reanudación, interrupciones, paralelismo y un diagrama generado desde
el código. **No aporta** los cortes ni la clasificación de errores, que siguen siendo código
propio. `recursion_limit` queda solo como red de seguridad.

## 5. Verificación

15 guiones con un modelo falso dan el mismo historial, pasos, costo y `stop_reason` en los
dos agentes. Con el modelo real, sobre `dev` y 3 corridas:

| | A mano | LangGraph |
|---|---|---|
| Terminan en `respuesta` | 30/30 | 30/30 |
| Costo promedio | USD 0,00052 | USD 0,00050 |

```bash
python -m agents.graph_agent --diagram
python tests/test_graph_agent.py      # incluye interrumpir y retomar desde disco
```

## 6. A tener en cuenta

El texto de la consulta queda en `data/checkpoints.sqlite`. Hace falta para retomarla; el
archivo está fuera de Git y no se borra solo.
