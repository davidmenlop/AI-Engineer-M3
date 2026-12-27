# Apéndice A: Registro de decisiones (ADR)

> Cada decisión técnica de Nubbix Desk con su contexto, alternativas y consecuencias.
> Una decisión no se borra: se reemplaza por otra. La numeración continúa la de M1
> (001 a 033) y la de M2 (034 a 052, en [su apéndice](m2/apendice-a-decisiones.md)).

## Decisiones heredadas que siguen vigentes

| ADR | Decisión | Dónde se ve en M3 |
|---|---|---|
| 009, 012 | `mock` por defecto: clonar y correr sin claves | `src/providers/mock_provider.py` recorre el grafo completo |
| 013 | Las métricas locales no guardan la consulta, solo su sha256 | matizada por ADR-054 y ADR-055: checkpoints y trazas sí la llevan |
| 014, 015 | Reintento con el error de validación, en un solo lugar | `src/llm.py`: lo usan el router y el juez |
| 016 | Anthropic sin `temperature` | `config/providers.yaml` |
| 048 | Dataset y criterio congelados antes de medir | `evals/ETIQUETADO.md` |
| 049, 052 | Chunking `structural`, 20 chunks | la búsqueda de los especialistas |
| 051 | Re-ranking desactivado | la búsqueda de los especialistas |

## ADR-053 — Loop a mano: el código decide cuándo parar y qué hacer con cada error

- **Fecha:** 2026-12-27
- **Estado:** aceptada; los valores de los límites son iniciales, todavía sin medir
- **Contexto:** primer agente de Nubbix Desk (M3), sin framework, en `agents/handwritten_agent.py`. Usa todo el corpus y servirá de referencia contra el sistema multi-agente.
- **Decisión sobre los cortes:** un paso es una llamada al modelo. Antes de cada una se revisan pasos (6), costo (USD 0,005) y tiempo (60 s). Una llamada idéntica a una tool no se vuelve a ejecutar: la primera repetición se le avisa al modelo y la segunda corta. Cada final tiene su `stop_reason`, y los valores están en `config/agents.yaml`.
- **Decisión sobre los errores:** el tipo decide. Los transitorios (429, 5xx, tool ocupada) los reintenta el código con espera creciente, sin gastar pasos. Los argumentos inválidos, una tool inexistente o una tool que sigue caída se le informan al modelo. Una clave inválida, un índice roto o un bug abortan la consulta.
- **Respuesta final:** se rechaza si está vacía, cita un fragmento que no recuperó o buscó y no citó nada. El modelo recibe el motivo y corregir gasta un paso, así que también está acotado.
- **Alternativas:** dejar que el modelo decida cuándo parar (no hay garantía de que pare); cortar en la primera repetición (pierde casos que se corrigen con un aviso); estimar el costo de la llamada antes de hacerla (más estricto, pero depende de adivinar los tokens de salida).
- **Ajuste con el modelo real** (consultas `dev`, 5 repeticiones): ante "vacaciones con 3 años de antigüedad" recuperaba el fragmento correcto pero lo descartaba en 4 de 5 casos, porque el texto no menciona la antigüedad. Se agregó al prompt que una regla general alcanza si cubre el caso; pasó a 5 de 5. A cambio, los rechazos ya no siempre usan la frase fija, así que `no_info` se evalúa con el juez.
- **Consecuencias:** el presupuesto puede excederse por una llamada, porque el costo se conoce después de hacerla. Si el modelo responde sin haber buscado nada, no se le exige cita, para permitir pedidos de aclaración: los evals tienen que mostrar si eso deja pasar datos inventados. El agente solo funciona con `anthropic` y `mock`; `openai` avisa que no soporta herramientas.

## ADR-054 — El agente único pasa a LangGraph con las mismas reglas

- **Fecha:** 2026-12-27
- **Estado:** aceptada
- **Contexto:** la consigna pide migrar el loop a mano a un grafo con estado tipado y checkpoints, y verificar que la trayectoria no cambie.
- **Decisión:** `agents/graph_agent.py` tiene cuatro nodos (`limites`, `modelo`, `tools`, `validar`) y aristas condicionales. Comparte con el loop a mano la validación, los reintentos y los mensajes (`src/agent_common.py`); el control de flujo está escrito en cada uno. El estado se guarda en SQLite después de cada nodo, con el `trace_id` como identificador, y `--resume` retoma una consulta interrumpida.
- **Qué aporta el framework:** persistencia y reanudación, el diagrama generado desde el código y, en las fases siguientes, paralelismo e interrupciones para confirmar acciones. **Qué no aporta:** los cortes y la clasificación de errores siguen siendo código propio. `recursion_limit` queda solo como red de seguridad.
- **Tiempo máximo:** cuenta tiempo activo, sumado nodo a nodo, y no reloj de pared. Así la espera de una confirmación humana no agota la consulta.
- **Alternativas:** el agente ReAct ya armado de LangGraph (menos código, pero sin control sobre los cortes por costo y por llamada repetida); `RetryPolicy` del framework (reintenta el nodo entero, incluidas las tools que ya funcionaron).
- **Verificación:** 15 guiones con modelo falso dan el mismo historial, costo, pasos y `stop_reason` en ambos agentes. Con el modelo real, 3 corridas de las 10 consultas `dev` por agente: 30/30 terminan en `respuesta` en los dos, con costo promedio de USD 0,00052 a mano y 0,00050 en el grafo. Los pasos solo varían en `fa1` y `ni1`, por variación del modelo.
- **Consecuencias:** el texto de la consulta queda en `data/checkpoints.sqlite`, a diferencia de las métricas, que solo guardan su sha256 (ADR-013). Es necesario para retomarla; el archivo está fuera de Git y no tiene borrado automático.

## ADR-055 — Trazas en Langfuse, una por consulta y sin emails

- **Fecha:** 2026-12-27
- **Estado:** aceptada
- **Decisión:** cada consulta es una traza cuyo id es el `trace_id` de la respuesta. Adentro van los nodos, cada llamada al modelo (entrada, salida, tokens, costo) y cada tool. Los cortes y errores quedan marcados con su nivel y motivo. Sin claves, el tracer no hace nada.
- **Privacidad:** a diferencia de las métricas locales (ADR-013), la traza lleva el texto de la consulta: sin él no se puede reconstruir un fallo. Los emails se enmascaran antes de salir del proceso, salvo los canales públicos del corpus (`it@nubbix.com`). Otros datos personales que alguien escriba en la consulta **no** se detectan.
- **Costo duplicado, detectado al verificar:** el SDK de Anthropic emite su propia observación por llamada y Langfuse la sumaba a la nuestra. Se exportan solo las propias.
- **Alternativas:** el callback de LangChain para LangGraph (menos código, pero no conoce nuestros proveedores ni sus precios); instrumentación automática del SDK (no ve nodos, tools ni cortes).

## ADR-056 — Orquestador con router por LLM, especialistas en paralelo y merge por código

- **Fecha:** 2026-12-27
- **Estado:** aceptada; el routing sobre `test` y la comparación con el agente único se miden en la fase de evals
- **Router:** una llamada a Haiku con su propio prompt (`router_v1`), que devuelve los dominios y la parte de cada uno. La salida se valida: un JSON roto o un dominio inexistente se reintenta con el motivo y, si no se corrige, la consulta corta con `error_router`. No se adivina un destino.
- **Especialistas:** HR, IT y Finance son el mismo agente de ADR-054, con distinto documento y área. El documento lo fija el código en los dos buscadores (Chroma y BM25); el modelo no lo ve ni puede cambiarlo.
- **Qué recibe cada uno:** la consulta original si hay un solo destino, para no perder datos al reescribirla; si hay varios, solo su parte. Al principio recibían también la consulta completa y HR contestaba "eso no es de mi área" sobre lo que IT respondía al lado.
- **Merge por código:** une las respuestas con el nombre del área. No cuesta otra llamada ni puede alterar citas. A cambio, una respuesta cruzada se lee como dos bloques y no como un texto único.
- **Presupuesto:** es de la consulta (12 pasos, USD 0,01, 60 s). Lo que queda después del router se reparte en partes iguales, y ningún especialista supera sus propios límites. Si uno falla, se entrega lo que resolvió el otro y `stop_reason` muestra el fallo.
- **Efecto de filtrar por documento** (preguntas de M2, k = 3, evidencias por documento): evidence_recall 0,944 → 0,981. Recupera evidencia de q29 y q42, que cruzan documentos, porque los fragmentos de otras áreas ya no ocupan lugar. Supone que el router eligió bien.
- **Alternativas:** clasificar por palabras clave (gratis, pero "comprar un software" iría a IT); un supervisor que decide en cada vuelta (más flexible, con más pasos y costo); merge con LLM (mejor redacción, con costo y riesgo de alterar datos).
- **Consecuencias:** toda consulta paga la llamada del router. Un error del router no se recupera: el especialista equivocado no tiene acceso a la respuesta.

## ADR-057 — Server MCP de tickets por stdio, que no confía en su cliente

- **Fecha:** 2026-12-27
- **Estado:** aceptada
- **Transporte:** stdio. El server es un proceso aparte que lanza el cliente, sin puertos ni servicios que levantar. No recibe las claves de API: solo variables básicas y la ruta de la base.
- **Validación en el server:** formato y dominio del email, categoría, formato del id, largo y caracteres de la descripción. Los parámetros se declaran sin tipo en el protocolo a propósito: así cualquier dato inválido devuelve nuestro código de error y no el texto del framework. Excepción: si falta un argumento obligatorio, el error lo arma el framework.
- **Errores:** `NOT_FOUND` e `INVALID_INPUT` se le informan al modelo; `STORAGE_ERROR` y la caída del server se reintentan; el resto aborta. Los mensajes no exponen rutas ni detalles internos.
- **Permisos mínimos:** el modelo no puede elegir el email ni la categoría, porque no son argumentos de sus tools. Un ticket ajeno responde igual que uno inexistente.
- **Idempotencia:** la clave es traza + especialista + llamada. Si el proceso muere con el ticket ya creado, retomar devuelve el mismo.
- **Respuestas:** además de las citas, se rechaza una respuesta que mencione un id de ticket que ninguna tool devolvió.
- **Alternativas:** HTTP (permite autenticar y compartir el server, pero hay que levantarlo aparte); que los agentes escriban en SQLite directo (más simple, sin frontera que valide).
- **Límite:** por stdio no hay autenticación. El server confía en el email que le pasa quien lo lanzó.

## ADR-058 — Crear un ticket requiere confirmación, y la impone el grafo

- **Fecha:** 2026-12-27
- **Estado:** aceptada
- **Decisión:** el nodo `confirmar` pausa con `interrupt` antes de `tools`. Muestra la categoría y la descripción exactas que se van a guardar. `tools` no ejecuta una acción sensible sin un `True` explícito para esa llamada, así que ni el modelo ni un pedido de "no me pidas confirmación" pueden saltárselo.
- **Por qué un nodo aparte:** al retomar, LangGraph vuelve a correr el nodo pausado desde el principio. Este no tiene efectos, así que repetirlo no llama de nuevo al modelo ni crea nada.
- **Quién responde:** solo el email que hizo la consulta. Las llamadas con argumentos inválidos no se le muestran: se le devuelven al modelo.
- **Efecto medido** (consultas `dev`, 3 corridas): `cr1` pidió confirmación y creó exactamente un ticket en 3 de 3; ninguna otra consulta pidió confirmación ni creó tickets. La pausa no agrega llamadas al modelo.
- **Alternativas:** pedir la confirmación desde el prompt (el modelo puede olvidarla o darla por hecha); confirmar también las consultas de estado (solo leen).
- **Consecuencias:** la descripción la redacta el modelo y a veces agrega algo menor ("en su dispositivo"). La confirmación es también el momento de detectarlo. Las consultas sin responder quedan en la base de checkpoints y no vencen.

## ADR-059 — Multi-agente y agente único empatan; se mantiene el multi-agente por permisos y diagnóstico

- **Fecha:** 2026-12-27
- **Estado:** aceptada
- **Contexto:** aplicación del criterio fijado en `evals/ETIQUETADO.md` antes de medir: menos de 0,07 de diferencia en éxito es empate.
- **Resultado** (30 consultas `test` × 3, `evals/results/desk_test_20261227T221241Z.json` y `single_test_20261227T221225Z.json`): éxito 0,989 en los dos; routing 1,000 en el multi-agente. El único cuesta USD 0,000617 contra 0,000752 y tarda 2,3 s contra 3,3 s (p50). En consultas cruzadas también es más rápido: 3,8 s contra 4,7 s.
- **Decisión:** se mantiene el multi-agente, que es lo que pide la consigna, pero **no se justifica por calidad, costo ni latencia**. Se justifica por permisos por área impuestos en el código y por poder medir el routing aparte. Sin planes de sumar áreas o datos restringidos, convendría el agente único.
- **Comparación justa:** el agente único usa el mismo modelo, tools, límites y confirmación, y sus propias reglas ajustadas en `dev` hasta llegar al 100 %. Su primera versión daba 0,80 por dos errores de preparación (una clave de idempotencia inválida y un texto de "fuera de alcance" que derivaba); medirla así habría favorecido al multi-agente.
- **Fallo del juez:** `ad1` falló una vez en cada sistema con respuestas correctas, por una referencia mal redactada. No se corrigió después de medir. Queda pendiente para una próxima versión del dataset.
- **Procedencia:** las corridas se hicieron con cambios sin commitear (`dirty: true`). Cada archivo guarda el sha256 del dataset, los prompts y la configuración para poder verificarlo.
