# Capítulo 10: Cierre (Fase 9)

> Un proyecto está terminado cuando funciona en una carpeta que no es la tuya.

---

## 1. Objetivo

Que alguien pueda clonar el repositorio, seguir el README y revisar todo sin pedir accesos.

## 2. Qué se hizo

- **README** reescrito alrededor de Nubbix Desk. El de M2 está en
  [`m2/asistente-rag.md`](m2/asistente-rag.md).
- **Trazas exportadas** a `traces/`, sin claves ni emails de empleados.
- **`--max-steps`** en el orquestador, para mostrar un corte real.
- **Este manual**, un capítulo por fase. Los capítulos de M2 pasaron a [`m2/`](m2/README.md).

## 3. Verificación en un clon nuevo

Se clonó desde GitHub y se siguió el README sin claves:

| Paso | Resultado |
|---|---|
| instalar y correr la ingesta | 35 chunks `fixed`, 20 `structural` |
| cargar tickets de ejemplo | 4 agregados |
| consultar un ticket por MCP | responde, 3 pasos |
| `--max-steps 2` | corta con `max_pasos` |
| tests | 144/144 |
| `--report` | mismas cifras que el README |

La pausa y la aprobación de un ticket se probaron en una copia limpia, antes de publicar.

```bash
git clone https://github.com/davidmenlop/AI-Engineer-M3.git && cd AI-Engineer-M3
# seguir "Inicio rápido" del README y después:
for f in tests/test_*.py; do python "$f" 2>/dev/null | tail -1; done
```

## 4. Checklist de la consigna

| Pedido | Dónde está |
|---|---|
| Agente a mano | `agents/handwritten_agent.py` · [capítulo 3](03-fase-2-loop-a-mano.md) |
| Grafo con estado tipado y checkpointer | `agents/graph_agent.py`, `agents/orchestrator.py` · [4](04-fase-3-langgraph.md), [5](05-fase-4-multi-agente.md) |
| Router y 3 especialistas | `src/router.py`, `config/agents.yaml` · [5](05-fase-4-multi-agente.md) |
| Presupuesto de pasos y costo con corte | `config/agents.yaml` · [3](03-fase-2-loop-a-mano.md), [5](05-fase-4-multi-agente.md) |
| Server MCP con 2 tools, en otro proceso | `mcp_server/` · [6](06-fase-5-server-mcp.md) |
| Trazas en Langfuse | `traces/` · [8](08-fase-7-trazabilidad.md) |
| Dataset de 25 consultas o más | `evals/dataset.jsonl` (40) · [2](02-fase-1-dataset-y-criterios.md) |
| Runner con routing, éxito, pasos y costo | `evals/runner.py` · [9](09-fase-8-evals.md) |
| Prompts en YAML, router aparte | `prompts/` |
| Bonus: confirmación humana | [7](07-fase-6-confirmacion.md) |
| Extra: especialistas en paralelo | [5](05-fase-4-multi-agente.md) |

## 5. Qué mejorar primero

1. Un dataset con consultas más difíciles, y la referencia de `ad1` corregida.
2. Autenticación real en lugar de `--email`.
3. Vencimiento de las consultas sin confirmar y borrado de checkpoints viejos.
