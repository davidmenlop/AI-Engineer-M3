# Apéndice B: Glosario

> Términos de agentes que aparecen en este manual. Los de RAG y evaluación de retrieval
> están en el [glosario de M2](m2/apendice-b-glosario.md).

---

## Agentes

**Agente.** Un modelo que elige, en cada vuelta, qué herramienta usar o si ya puede responder.

**Tool (herramienta).** Función que el modelo puede pedir. La ejecuta el código, no el modelo.

**Paso.** Una llamada al modelo. Incluye la del router.

**Trayectoria.** La secuencia completa de decisiones de una consulta: ruta, tools, resultados y final.

**Stopping rule.** Condición que corta el loop. Acá las aplica el código y cada una tiene su `stop_reason`.

**Error transitorio, corregible y fatal.** Lo que puede andar si se repite, lo que el modelo puede arreglar y lo que nadie en el loop arregla.

## Grafo

**LangGraph.** Framework que modela un agente como nodos y aristas sobre un estado compartido.

**Nodo y arista condicional.** Una etapa que devuelve lo que cambió, y la decisión de a dónde seguir.

**Reducer.** Regla para combinar lo que devuelve un nodo con el estado anterior.

**Checkpointer.** Guarda el estado después de cada nodo, para retomar.

**Interrupt.** Pausa del grafo a la espera de un dato externo.

## Multi-agente

**Router.** Clasifica la consulta y la reparte. No la responde.

**Especialista.** Agente con el documento y los permisos de una sola área.

**Merge.** Une las respuestas de los especialistas. Acá es código.

**Baseline (agente único).** El sistema más simple contra el que se compara, con el mismo modelo y las mismas tools.

## Integración

**MCP (Model Context Protocol).** Protocolo estándar para exponer tools a un cliente de IA.

**stdio.** Transporte en el que el cliente lanza el server y hablan por entrada y salida estándar.

**Clave de idempotencia.** Identificador de una operación: repetirla devuelve el mismo resultado sin duplicarla.

**Human-in-the-loop (HITL).** Una persona aprueba o rechaza una acción antes de que ocurra.

**Traza, observación, generación.** El registro de una consulta, cada una de sus partes y las que son llamadas a un modelo.

## Evaluación

**Routing accuracy.** Proporción de consultas cuyo conjunto de dominios coincide exactamente con el esperado.

**Éxito end-to-end.** Proporción de consultas resueltas: resultado, base de tickets y contenido correctos.

**`dev` y `test`.** Consultas para ajustar y consultas para medir. No se mezclan.

**Control del juez.** Respuestas de resultado conocido, para comprobar que el juez las distingue antes de usarlo.
