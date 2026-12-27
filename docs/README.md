# Manual de construcción

## Nubbix Desk: mesa de ayuda multi-agente (Proyecto Integrador M3)

> De un loop escrito a mano a un sistema con router, especialistas, tickets por MCP y
> confirmación humana, medido contra la alternativa más simple.

**Última actualización:** 2026-12-27.
**Fuente de verdad:** el código. Si el manual difiere, se corrige el manual.

Es el registro de construcción del proyecto: qué se hizo en cada fase, por qué, qué falló al
probarlo y cómo se verifica. Para instalar y usar el sistema, empezá por el
[README](../README.md).

## Capítulos

| Capítulo | Fase | Contenido |
|---|---|---|
| [0: Introducción](00-introduccion.md) | — | problema, contrato, principios, arquitectura y fases |
| [1: Repositorio](01-fase-0-repositorio.md) | 0 | qué se reutilizó de M2, dependencias |
| [2: Dataset y criterios](02-fase-1-dataset-y-criterios.md) | 1 | 40 consultas, revisión humana, objetivos previos |
| [3: Loop a mano](03-fase-2-loop-a-mano.md) | 2 | cortes y manejo de errores sin framework |
| [4: LangGraph](04-fase-3-langgraph.md) | 3 | estado tipado, checkpoints, equivalencia con el loop |
| [5: Router y especialistas](05-fase-4-multi-agente.md) | 4 | routing, permisos, paralelismo, presupuesto |
| [6: Server MCP](06-fase-5-server-mcp.md) | 5 | tickets, validación, idempotencia |
| [7: Confirmación humana](07-fase-6-confirmacion.md) | 6 | pausa, aprobación y rechazo |
| [8: Trazabilidad](08-fase-7-trazabilidad.md) | 7 | Langfuse, privacidad, trazas exportadas |
| [9: Evals](09-fase-8-evals.md) | 8 | juez, resultados, multi-agente contra agente único |
| [10: Cierre](10-fase-9-cierre.md) | 9 | clon limpio, checklist de la consigna, mejoras |

**Apéndices:** [A: Decisiones (ADR-053 a ADR-059)](apendice-a-decisiones.md) ·
[B: Glosario](apendice-b-glosario.md)

**Base heredada:** [manual de M2](m2/README.md), con chunking, búsqueda híbrida y evals de RAG.

## Convenciones

- Los comandos se ejecutan desde la raíz del repositorio, con el entorno activado.
- Los ids de consulta (`it4`, `ad1`) son los de `evals/dataset.jsonl`.
- Los resultados de `test` salen de `evals/results/`. Los de `dev` son de corridas de ajuste
  que no se guardaron.
