# Capítulo 0: Introducción

> En M2 el código decidía cada paso. En M3 decide el modelo, y el trabajo pasa a ser
> ponerle límites, darle solo los permisos que necesita y poder reconstruir lo que hizo.

---

## 1. El problema

Nubbix ya tiene un asistente que responde con la documentación interna ([M2](m2/README.md)).
Pero una mesa de ayuda recibe más que preguntas: consultas que cruzan áreas, pedidos de
tickets y seguimientos. **Nubbix Desk** las atiende con agentes: rutea cada consulta al
especialista de HR, IT o Finance, que busca en su documento o usa un server de tickets.

## 2. El contrato

Cada consulta devuelve un `DeskResponse` (`src/schemas.py`):

| Campo | Qué dice |
|---|---|
| `query`, `answer` | la consulta y la respuesta, con citas si usó documentación |
| `route` | dominios elegidos; vacío si está fuera de alcance |
| `tools_used`, `steps`, `cost_usd` | qué hizo y cuánto gastó; un paso es una llamada al modelo |
| `stop_reason` | por qué terminó: `respuesta`, `fuera_de_alcance`, `espera_confirmacion` o un corte |
| `trace_id` | id de la traza en Langfuse y del estado guardado |
| `pending` | acciones que esperan confirmación |
| `agents` | lo mismo, por especialista |

## 3. Principios

1. **El modelo propone, el código dispone.** Límites, permisos y confirmaciones no dependen
   del prompt.
2. **Primero a mano, después con framework.** Así se sabe qué aporta LangGraph y qué no.
3. **Medir por etapas.** Routing y resultado final por separado.
4. **Criterio antes que resultado.** Objetivos y definición de empate se escribieron antes de
   la primera medición.
5. **Clonar y correr sin claves**, heredado de M1 y M2.

## 4. Arquitectura

```
consulta + email de la sesión
   │
   ▼
router (LLM) ──▶ HR │ IT │ Finance  (en paralelo) ──▶ merge (código) ──▶ respuesta
   │                  │
   │                  ├─ search_knowledge ──▶ índice de M2, solo el documento del área
   │                  └─ create_ticket / get_ticket_status ──▶ server MCP (otro proceso) ──▶ SQLite
   │                        └─ crear pausa el grafo hasta que el empleado confirme
   └─▶ fuera de alcance

estado: data/checkpoints.sqlite          trazas: Langfuse
```

Los diagramas de los grafos, generados desde el código, están en el
[README](../README.md#arquitectura).

## 5. Las fases

| Fase | Qué agregó | Commit | Capítulo |
|---|---|---|---|
| 0 | base del repositorio | `1878ca6` | [1](01-fase-0-repositorio.md) |
| 1 | dataset y criterios | `cda12fd`, `53e1255` | [2](02-fase-1-dataset-y-criterios.md) |
| 2 | loop a mano | `202444a` | [3](03-fase-2-loop-a-mano.md) |
| 3 | migración a LangGraph | `adacfd3` | [4](04-fase-3-langgraph.md) |
| 4 | router y especialistas | `cdfa414` | [5](05-fase-4-multi-agente.md) |
| 5 | server MCP de tickets | `bb51c85` | [6](06-fase-5-server-mcp.md) |
| 6 | confirmación humana | `bb51c85` | [7](07-fase-6-confirmacion.md) |
| 7 | trazas en Langfuse (hecha junto con la 3) | `adacfd3` | [8](08-fase-7-trazabilidad.md) |
| 8 | evals de trayectoria | `502c2b3` | [9](09-fase-8-evals.md) |
| 9 | README, trazas exportadas y clon limpio | `15028f1` | [10](10-fase-9-cierre.md) |

Quedaron fuera a propósito la memoria entre consultas y el agente escalador, para priorizar
el flujo principal.
