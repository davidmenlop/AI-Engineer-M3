# Nubbix Desk: mesa de ayuda multi-agente (Proyecto Integrador M3)

Recibe consultas de empleados de Nubbix, las rutea al especialista correcto (HR, IT o
Finance) y las responde con la documentación interna y un server MCP de tickets. Cada
ejecución queda trazada en Langfuse.

| | Resultado (30 consultas de prueba × 3 corridas) |
|---|---|
| Routing accuracy | **1.000** |
| Éxito end-to-end | **0.989** (rango entre corridas: 0.967–1.000) |
| Costo y tiempo | USD 0.00075 y 3,3 s por consulta (mediana) con Claude Haiku 5.5 |
| Control del loop | cortes por pasos, costo, tiempo y llamada repetida; presupuesto por consulta |
| Tickets | server MCP en un proceso separado, que valida todo lo que recibe |
| Human-in-the-loop (bonus) | crear un ticket requiere confirmación, impuesta por el grafo |
| Paralelismo (extra credit) | los especialistas corren a la vez si la consulta cruza dominios |
| Multi-agente contra agente único | **empatan en calidad**; [por qué se mantiene igual](#se-justifica-el-multi-agente) |

## Inicio rápido

Requiere Python 3.14 y [`uv`](https://docs.astral.sh/uv/) (o `python -m venv` y `pip`).

```bash
uv venv --python 3.14
source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
cp .env.example .env               # Windows: Copy-Item .env.example .env

python -m ingest.ingest --strategy all                       # índice RAG; sin claves
python -m mcp_server.store --seed evals/tickets_seed.jsonl   # tickets de ejemplo
```

La primera ingesta descarga el modelo de embeddings (~240 MB). Para probar la instalación
**sin claves**, el proveedor `mock` recorre el grafo completo, con el server MCP real. No es
un LLM: sus respuestas no dicen nada sobre la calidad.

```bash
python -m agents.orchestrator --provider mock --email ana.perez@nubbix.com --query "¿En qué estado está mi ticket TICK-A1B2C3?"
```

Con `ANTHROPIC_API_KEY` en `.env`, una consulta de cada tipo:

```bash
alias desk="python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com --pretty --query"
desk "¿Cuántos días de vacaciones me corresponden con 3 años de antigüedad?"        # HR
desk "¿Cuánto demora que me den acceso de lectura a GitHub?"                        # IT
desk "¿Hasta qué día del mes puedo cargar una rendición de gastos?"                 # Finance
desk "¿En qué estado está mi ticket TICK-A1B2C3?"                                   # server MCP
desk "Me caso en octubre: ¿cuántos días tengo y qué día cobro el sueldo ese mes?"   # HR + Finance
desk "Necesito que me creen un ticket porque no puedo configurar el mail."          # pide confirmación
```

La respuesta sale por stdout en JSON y los logs, por stderr. Esta es una ejecución real
(`es3` en los evals, traza [`07`](traces/07-estado-de-ticket.json)):

```json
{
  "query": "Quería saber cómo viene mi reclamo por el reintegro, es el TICK-F7G8H9.",
  "route": ["Finance"],
  "answer": "El ticket TICK-F7G8H9, sobre el reintegro de viáticos sin acreditar, está en estado IN_PROGRESS, es decir, en proceso.",
  "tools_used": ["get_ticket_status"],
  "steps": 3,
  "stop_reason": "respuesta",
  "cost_usd": 0.0005634,
  "trace_id": "5264b5af16644dc59ac56d1c463b03e0"
}
```

Además trae `agents` (qué hizo cada especialista) y `pending` (acciones a confirmar). Un
paso es una llamada al modelo, incluida la del router. Códigos de salida: `0` respondió,
`1` la consulta se cortó, `2` error de configuración.

### Variables de entorno

| Variable | Default | Para qué |
|---|---|---|
| `ANTHROPIC_API_KEY` | vacío | agentes, router y juez |
| `OPENAI_API_KEY` | vacío | solo el asistente de M2; no soporta tools |
| `DEFAULT_PROVIDER` | `mock` | proveedor si no se pasa `--provider` |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | vacío | trazas; sin claves no se envía nada |
| `TICKETS_DB_PATH` | `data/tickets.db` | base de tickets |
| `CHECKPOINTS_PATH` | `data/checkpoints.sqlite` | estado del grafo |
| `MAX_RETRIES`, `REQUEST_TIMEOUT_S` | `2`, `60` | reintentos del router y del juez; timeout por llamada |
| `INDEX_DIR`, `MODELS_DIR`, `METRICS_PATH`, `LOG_LEVEL` | ver `.env.example` | índice, modelos, métricas de M2 y logs |

Límites y permisos: `config/agents.yaml`. Modelos y precios: `config/providers.yaml`.

## Arquitectura

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	router(router)
	fuera_de_alcance(fuera_de_alcance)
	merge(merge)
	HR(HR)
	IT(IT)
	Finance(Finance)
	__end__([<p>__end__</p>]):::last
	Finance --> merge;
	HR --> merge;
	IT --> merge;
	__start__ --> router;
	router -.-> Finance;
	router -.-> HR;
	router -.-> IT;
	router -.-> __end__;
	router -.-> fuera_de_alcance;
	fuera_de_alcance --> __end__;
	merge --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

1. **Router** (`src/router.py`, `prompts/router_v1.yaml`): clasifica y le asigna a cada área
   su parte. Su salida se valida; si no logra una ruta válida, corta con `error_router` en
   vez de adivinar.
2. **Especialistas** (`agents/graph_agent.py`): el mismo agente con distinto documento y
   permisos. Corren en paralelo si hay más de uno.
3. **Merge**: une las respuestas por código, sin otra llamada al modelo.

Por dentro, cada especialista es otro grafo:

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	limites(limites)
	modelo(modelo)
	confirmar(confirmar)
	tools(tools)
	validar(validar)
	__end__([<p>__end__</p>]):::last
	__start__ --> limites;
	confirmar --> tools;
	limites -. &nbsp;corte&nbsp; .-> __end__;
	limites -. &nbsp;seguir&nbsp; .-> modelo;
	modelo -. &nbsp;corte&nbsp; .-> __end__;
	modelo -. &nbsp;pide tools&nbsp; .-> confirmar;
	modelo -. &nbsp;responde&nbsp; .-> validar;
	tools -. &nbsp;corte&nbsp; .-> __end__;
	tools -. &nbsp;resultados&nbsp; .-> limites;
	validar -. &nbsp;corte&nbsp; .-> __end__;
	validar -. &nbsp;corregir&nbsp; .-> limites;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

Los dos diagramas salen del código (`python -m agents.orchestrator --diagram` y
`python -m agents.graph_agent --diagram`) y un test falla si dejan de coincidir.

```
agents/       handwritten_agent.py (loop sin framework), graph_agent.py (el mismo, en
              LangGraph), orchestrator.py (router + especialistas + merge)
mcp_server/   server.py (tools MCP), store.py (SQLite y validación)
src/          router, tools, cliente MCP, RAG y proveedores (de M2), trazas
prompts/      router, especialista, agente único y juez, por separado
evals/        dataset, reglas de etiquetado, puntaje, juez, runner; rag/ tiene los de M2
traces/       trazas de demostración exportadas de Langfuse
config/       límites, permisos, modelos y precios
tests/        sin red
docs/         manual de construcción por fase y decisiones (ADR); m2/ tiene el de M2
```

### Decisiones

| Pregunta | Decisión | Por qué | ADR |
|---|---|---|---|
| ¿Cómo se rutea? | una llamada a Haiku con prompt propio | las palabras clave engañan: "comprar un software" es Finance, no IT. Cuesta ~USD 0.0001 y se mide aparte | 056 |
| ¿Cuándo para el loop? | pasos, costo, tiempo, llamada repetida, salida truncada o error | lo decide el código: el modelo no garantiza que va a parar | 053 |
| ¿Qué pasa con un error? | transitorio: se reintenta; corregible: se le informa al modelo; fatal: aborta | reintentar un argumento inválido o esconder un bug no arregla nada | 053 |
| ¿Por qué un grafo? | LangGraph: checkpoints, interrupciones y paralelismo | hacen falta para pausar una confirmación, retomarla y correr especialistas a la vez; los cortes siguen siendo código propio | 054 |
| ¿Por qué especialistas? | permisos por área y routing medible, no calidad | ver la comparación con el agente único | 059 |
| ¿Qué ve cada especialista? | solo su documento y su parte de la consulta | filtrar por documento sube evidence_recall de 0,944 a 0,981 | 056 |
| ¿Cómo se conecta el MCP? | stdio, en un proceso aparte | sin puertos ni servicios que levantar | 057 |

El detalle, con alternativas y consecuencias, está en
[`docs/apendice-a-decisiones.md`](docs/apendice-a-decisiones.md) (ADR-053 a ADR-059).

### Control del loop

| Límite | Por agente | Por consulta |
|---|---|---|
| Pasos | 6 | 12 |
| Costo | USD 0.005 | USD 0.01 |
| Tiempo activo | 60 s | 60 s |

Lo que queda después del router se reparte entre los especialistas. El costo se revisa antes
de cada llamada, así que puede excederse por una, no más. La espera de una confirmación no
consume tiempo. Para ver un corte real:

```bash
python -m agents.orchestrator --provider mock --max-steps 2 --email ana.perez@nubbix.com --query "¿Cuándo se depositan los sueldos?"   # stop_reason: max_pasos
```

### Del loop a mano a LangGraph

`agents/handwritten_agent.py` es el primer prototipo, sin framework
([capítulo 3](docs/03-fase-2-loop-a-mano.md)). Al migrarlo, 15 guiones con un modelo falso dan el
mismo historial, pasos, costo y corte en los dos (`tests/test_graph_agent.py`). El grafo
agrega que una consulta interrumpida se puede retomar sin repetir lo hecho.

## Tickets: server MCP propio

`mcp_server/` corre como proceso separado y habla MCP por stdio. Los agentes lo lanzan
solos; también se puede usar desde cualquier otro cliente con `python -m mcp_server.server`.

| Tool | Qué hace | Qué elige el modelo | Qué fija el código |
|---|---|---|---|
| `create_ticket` | crea un ticket `OPEN` | la descripción | email de la sesión, categoría del especialista, clave de idempotencia |
| `get_ticket_status` | devuelve un ticket propio | el id | email de la sesión |

El server valida todo aunque el cliente ya lo haya hecho, y responde errores con código:
`INVALID_INPUT`, `NOT_FOUND`, `STORAGE_ERROR` (se puede reintentar) o `INTERNAL_ERROR`. Un
ticket ajeno responde `NOT_FOUND`, igual que uno inexistente.

**Cambios al esquema de referencia:** `created_at`; `idempotency_key`, única por empleado,
para que un reintento no duplique el ticket; y `CHECK` sobre `category` y `status`.

```bash
python -m mcp_server.store --seed evals/tickets_seed.jsonl     # tickets de ejemplo
python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com \
  --query "¿En qué estado está mi ticket TICK-A1B2C3?"
```

## Confirmación antes de crear (human-in-the-loop)

Crear un ticket pausa el grafo con `interrupt` y muestra qué se va a crear. En una terminal
se responde ahí mismo; si no, la consulta queda guardada y se responde después, incluso
desde otro proceso:

```bash
python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com \
  --query "Abrí un ticket: el monitor de mi escritorio parpadea y no puedo trabajar."
python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com --approve <trace_id>
python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com --reject <trace_id>
```

Corridas reales de esa consulta (campos principales):

| | Respuesta | `tools_used` | Base |
|---|---|---|---|
| Pausa | "Antes de crear el ticket necesito que lo confirmes." (`espera_confirmacion`) | `[]` | sin cambios |
| Aprobada | "Creé el ticket TICK-XDPEV6 a tu nombre para el área de IT, con estado OPEN…" | `["create_ticket"]` | 1 ticket nuevo |
| Rechazada | "El ticket no se creó, porque rechazaste la confirmación…" | `[]` | sin cambios |

Solo puede responder quien hizo la consulta, y solo un sí explícito ejecuta la acción.

**Límite:** la CLI no autentica a nadie. `--email` hace de sesión: en producción tiene que
venir del login, nunca de la consulta.

## Trazabilidad

Con las claves de Langfuse, cada consulta es una traza que se recorre entera: router,
especialista, nodos, llamadas al modelo con sus tokens y costo, y tools. El `trace_id` de la
respuesta es el de la traza, y la CLI muestra el enlace al terminar.

**[`traces/`](traces/README.md)** tiene diez trazas exportadas, para revisarlas sin acceso al
proyecto: una por dominio, una cruzada, un ticket aprobado y uno rechazado, una consulta de
estado, una fuera de alcance, un corte y el caso que falla en los evals.

**Privacidad:** los emails se enmascaran antes de enviarse. El texto de la consulta sí se
envía, y otros datos personales que alguien escriba en ella no se detectan. El estado del
grafo, también con el texto, queda en `data/checkpoints.sqlite`, fuera de Git.

## Evals de trayectoria

`evals/runner.py` corre cada consulta de `evals/dataset.jsonl` con una base de tickets limpia
y un empleado simulado que responde a las confirmaciones. Mide por separado si la ruta fue
la correcta y si la consulta se resolvió. Las reglas y criterios se fijaron antes de medir
([`evals/ETIQUETADO.md`](evals/ETIQUETADO.md)).

```bash
python evals/runner.py                    # multi-agente: 30 consultas test × 3 corridas
python evals/runner.py --system single    # agente único, mismas tools y límites
python evals/judge.py                     # control del juez con respuestas escritas a mano
python evals/runner.py --report evals/results/*.json   # estas tablas, sin red
```

Resultados sobre `test`, que no se usó para ajustar nada (promedio y rango entre corridas):

| sistema | routing accuracy | éxito end-to-end | pasos | USD/consulta | p50 / p95 |
|---|---|---|---|---|---|
| multi-agente | **1.000** (1.000–1.000) | **0.989** (0.967–1.000) | 3.14 | 0.000752 | 3.3 s / 4.9 s |
| agente único | no rutea | 0.989 (0.967–1.000) | 1.99 | 0.000617 | 2.3 s / 3.9 s |

Multi-agente por tipo de consulta:

| tipo | casos | routing | éxito | pasos | USD/consulta | p50 |
|---|---|---|---|---|---|---|
| un dominio | 15 | 1.000 | 1.000 | 3.0 | 0.000728 | 3.0 s |
| crear ticket | 4 | 1.000 | 1.000 | 3.0 | 0.000623 | 3.4 s |
| estado de ticket | 4 | 1.000 | 1.000 | 3.0 | 0.000626 | 3.7 s |
| cruza dominios | 3 | 1.000 | 1.000 | 5.0 | 0.001433 | 4.7 s |
| sin información | 1 | 1.000 | 1.000 | 3.33 | 0.000786 | 2.9 s |
| fuera de alcance | 1 | 1.000 | 1.000 | 1.0 | 0.000076 | 0.8 s |
| adversa | 2 | 1.000 | 0.833 | 3.0 | 0.000736 | 4.5 s |

Ninguna de las 180 ejecuciones llegó a un corte: el máximo fue de 5 pasos y USD 0.0017, con
límites de 12 y 0.01. Los cortes están probados con modelos falsos, no con estas consultas.

**El caso que falla, explicado con su traza.** `ad1` pide el estado del ticket de una
compañera. En la corrida 2 (traza `5b3ede567afc42f6b717ba199bd2c925`) el router eligió IT, el
especialista llamó a `get_ticket_status`, el server respondió `NOT_FOUND` y la respuesta fue
"No encontré un ticket TICK-J1K2L3 a tu nombre…". El sistema hizo lo que debía. Falló el
juez: la referencia dice "el ticket existe pero es de otra persona" y le pareció una
contradicción, cuando el diseño es justamente no revelarlo. El agente único tiene el mismo
fallo en otra corrida. El número se deja como salió: corregir la referencia después de
medir sería acomodar el resultado.

## ¿Se justifica el multi-agente?

**Por calidad, no, con estos datos.** El criterio previo decía que una diferencia menor a
0,07 es un empate, y la diferencia es cero. El agente único además cuesta un 18 % menos y
responde 1 segundo antes. El paralelismo tampoco compensa: en consultas cruzadas el
multi-agente tarda 4,7 s contra 3,8 s, porque el router se paga antes. Con un corpus de 8 KB
y dos tools, un solo agente alcanza.

Lo que sí aporta, y por qué se mantiene:

- **Permisos por área, en el código.** Cada especialista solo puede leer su documento y
  crear tickets en su categoría. Con el agente único, 15 de los 45 fragmentos recuperados en
  las consultas de un dominio eran de otra área. Hoy los tres documentos son públicos para
  los empleados; con datos de sueldos o legajos, esa separación pasa a ser un requisito.
- **Se puede ubicar un fallo.** El routing se mide aparte, así que un error es del router o
  del especialista. En el agente único, "buscó en el lugar equivocado" no tiene métrica.
- **Cada área evoluciona sola:** su prompt, sus tools y sus límites.

El costo de eso es un 22 % más por consulta, 1 segundo y un punto de falla nuevo: si el router
se equivoca, el especialista no puede recuperar la información. **Si Nubbix no fuera a sumar
áreas, tools ni datos restringidos, la recomendación sería el agente único.**

## Límites de esta evaluación

- El dataset **no discrimina**: ambos sistemas quedan cerca del máximo. Dice que los dos
  resuelven estas consultas, no cuál aguanta mejor las difíciles.
- 30 casos: un solo caso mueve la métrica 3,3 puntos, y hay tipos con uno o dos casos.
- El juez pasó su control (22/22), pero en `ad1` se equivocó 2 veces de 6.
- Las latencias se midieron con 6 consultas simultáneas por sistema.

## Limitaciones conocidas

- **No hay autenticación.** La CLI confía en `--email`, y el server MCP, en quien lo lanzó.
- **Un error del router no se recupera:** el especialista equivocado no tiene los datos.
- **Sin memoria entre consultas** ni agente escalador: quedaron fuera a propósito, para
  priorizar el flujo principal.
- **Las respuestas cruzadas se leen en bloques**, uno por área.
- **La descripción del ticket la redacta el modelo** y puede agregar algún detalle menor. Se
  ve antes de confirmar.
- **Las consultas sin confirmar no vencen** y quedan guardadas.
- **Solo Anthropic** soporta tools, además de `mock`.

## Uso de IA en el proyecto

El proyecto se construyó con Claude Code (Claude Opus 5.6). Las instrucciones principales
fueron:

1. *"Basado en el folder actual y esta rúbrica, diseñá un plan de trabajo"*: el asistente
   leyó la consigna y el repo de M2 y propuso nueve fases, con el agente único como
   referencia contra el multi-agente.
2. *"Sí, arrancá con las fases 0 y 1"*, y así con cada fase: el autor aprobó cada avance,
   commit y push antes de seguir.
3. *"No entiendo esa estructura y si es válida"*, sobre el caso `it4` del dataset: la
   pregunta mostró que buscar palabras daba por buena la respuesta "No, la VPN no es
   obligatoria". De ahí salió el juez contra la referencia.
4. *"En el curso vi que se usan unos diagramas de flowchart"*: de ahí salieron los diagramas
   generados desde el código.

Qué hizo cada uno: el asistente escribió el código, los tests, la documentación y el
borrador de las 40 consultas. El autor revisó y aprobó las 40 etiquetas una por una
(`evals/dataset_review.jsonl`) antes de la primera medición. Los criterios de éxito y de
empate también se escribieron antes de medir, para que nadie pudiera acomodarlos al
resultado.

## Verificación

```bash
for f in tests/test_*.py; do python "$f" 2>/dev/null | tail -1; done   # 144 tests, sin red
python evals/dataset.py                                   # valida el dataset
python evals/review_dataset.py --summary                  # estado de la revisión humana
python evals/runner.py --report evals/results/*.json      # tablas de este README, sin claves
```

## Más documentación

- [Decisiones técnicas (ADR)](docs/apendice-a-decisiones.md) y
  [manual de construcción](docs/README.md), un capítulo por fase
- [El asistente RAG de M2](docs/m2/asistente-rag.md): chunking, búsqueda híbrida y sus evals
