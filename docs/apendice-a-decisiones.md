# Apéndice A — Registro de decisiones (ADR)

> Cada decisión técnica con su contexto, alternativas y consecuencias.
> Formato: **ADR-NNN**. Una decisión no se borra: se reemplaza por otra ADR.
> La numeración continúa la del Proyecto Integrador M1 (ADR-001 a ADR-033).

---

## Decisiones heredadas de M1

Siguen vigentes en este repositorio. El texto completo está en el
[Apéndice A de M1](https://github.com/davidmenlop/M1/blob/master/docs/apendice-a-decisiones.md).

| ADR | Decisión | Dónde se ve en M2 |
|---|---|---|
| 001–003 | Python 3.14, `uv`, `requirements.txt` con pins exactos | `.python-version`, `requirements.txt` |
| 009, 012 | Proveedor `mock` por defecto: clonar y correr sin claves | `config/providers.yaml`, `src/providers/mock_provider.py` |
| 013 | La consulta del usuario no se guarda en texto plano, solo su sha256 | `src/observability/metrics.py` |
| 014, 015 | Reintento con el error de validación, en un solo lugar; SDK con `max_retries=0` | `src/llm.py` |
| 016 | Anthropic sin `temperature` (la API la rechaza desde 2026-10-21) | `config/providers.yaml` |
| 020 | Prompts en YAML, inmutables: un cambio es una versión nueva | `prompts/` |
| 022 | Criterio de selección declarado antes de medir | ADR-040 |
| 026 | Resultados de evals con hashes y commit | `evals/rag/results/` |

---

## ADR-034 — Repositorio nuevo, con componentes de M1 copiados

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la consigna de M2 pide rutas (`evals/rag/dataset.jsonl`, `evals/rag/runner.py`, `src/`, `prompts/`) que en M1 ya existen con otro contenido (triage). M2 se entrega como repositorio propio.
- **Decisión:** repositorio nuevo con historial propio. Se copian de M1 la abstracción de proveedores, el cálculo de costo, la carga de configuración y el patrón de reintento con el error. Se descarta lo propio del triage (contrato, guardrails, caché, dataset).
- **Alternativas:** M2 como subcarpeta de M1 (choca con las rutas pedidas); M1 como dependencia instalable (acopla dos entregas que se corrigen por separado).
- **Consecuencias:** el repositorio es autocontenido. Una mejora en los proveedores de M1 no llega sola a M2.

## ADR-035 — Corpus sin modificar, verificado por hash

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la consigna exige los tres documentos sin modificar. Además, el golden dataset ubica su evidencia por posición de caracteres: un cambio mínimo la invalida.
- **Decisión:** `data/corpus/SHA256SUMS` guarda el hash de cada documento; la ingesta falla si alguno no coincide. `.gitattributes` normaliza a LF y los archivos ya vienen en LF, así que Git no los altera.
- **Consecuencias:** un corpus alterado se detecta antes de indexar. Actualizar el corpus exige regenerar los hashes y reetiquetar el dataset a propósito.

## ADR-036 — Embeddings locales multilingües (fastembed)

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** el corpus y las preguntas están en español rioplatense, con sinónimos coloquiales ("plata", "compu"). Ingesta y evaluación de retrieval tendrían que correr sin claves (ADR-012 de M1).
- **Decisión:** `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` vía `fastembed` (ONNX), 384 dimensiones, ~240 MB en disco, descargado una vez a `data/models/`. El mismo modelo indexa y consulta; su nombre queda en los metadatos de la colección y la consulta se niega a usar otro.
- **Alternativas:** `multilingual-e5-small` (la opción recomendada en el plan; `fastembed` no la ofrece); `multilingual-e5-large` (2,2 GB); `text-embedding-3-small` de OpenAI (mejor calidad probable, pero exige clave y red para indexar); el modelo por defecto de Chroma, `all-MiniLM-L6-v2` (entrenado en inglés).
- **Consecuencias:** ingesta y retrieval sin claves ni costo. La primera ingesta necesita red para descargar el modelo. Es un modelo chico: la búsqueda léxica compensa sus fallos con términos exactos (ADR-038).

## ADR-037 — Chroma local persistente, una colección por estrategia

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** hay que comparar dos estrategias sobre el mismo corpus y consultar sin reindexar.
- **Decisión:** `chromadb.PersistentClient` en `data/index/chroma/` (fuera de Git), distancia coseno, colecciones `rag_fixed` y `rag_structural`. La ingesta borra y recrea la colección de la estrategia; nunca agrega sobre un índice viejo. La colección guarda modelo, parámetros de chunking (con su sha256) y hash del corpus; la consulta falla si no coinciden con la configuración actual.
- **Alternativas:** una sola colección con la estrategia como metadato (un filtro olvidado mezcla estrategias); base gestionada (Pinecone, Qdrant Cloud: credenciales y red para 53 chunks).
- **Consecuencias:** consultar no indexa. Un cambio de parámetros obliga a reindexar, y el sistema lo avisa en vez de responder con un índice viejo.

## ADR-038 — BM25 con normalización para español, tokens persistidos

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la búsqueda vectorial falla con términos exactos (canales de Slack, montos, nombres de plataformas). Chroma no trae BM25 en modo local.
- **Decisión:** `rank_bm25.BM25Okapi`. Los textos se pasan a minúsculas y sin tildes, se quitan palabras vacías de una lista corta y se aplica stemming Snowball en español (`licencias` → `licenci`). Los tokens se guardan en `data/index/bm25_<estrategia>.json` en la ingesta; la consulta solo los lee.
- **Alternativas:** BM25 sobre texto crudo (sin stemming, "licencia" no encuentra "licencias"); búsqueda full-text de SQLite FTS5 (no trae stemming en español).
- **Consecuencias:** la consulta no reprocesa el corpus. La lista de palabras vacías es manual.

## ADR-039 — Fusión híbrida con Reciprocal Rank Fusion (k = 60)

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la similitud coseno (0–1) y BM25 (0–∞) están en escalas distintas; sumarlas exige normalizar y calibrar un peso.
- **Decisión:** RRF: cada buscador aporta 10 candidatos y cada chunk suma `1 / (60 + posición)` por ranking. El `score` del contrato es el RRF dividido por su máximo posible (`2 / 61`), en [0, 1]. `k = 60` es el valor del paper original (Cormack et al., 2009); no se ajustó.
- **Alternativas:** suma ponderada de puntajes normalizados (exige elegir un peso α, y con 49 preguntas se sobreajusta); solo vectorial o solo léxica (medidas como línea base).
- **Consecuencias:** sin hiperparámetros que calibrar. Con un corpus de 18–35 chunks casi todos los chunks aparecen en ambos rankings, así que el `score` híbrido varía poco (0,9–1,0): sirve para ordenar, no como medida de confianza.

## ADR-040 — Criterio de decisión de chunking, fijado antes de medir

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la elección de estrategia tiene que salir de métricas de retrieval y no acomodarse a los números después de verlos (ADR-022 de M1).
- **Decisión:** se comparan `fixed` y `structural` con el mismo dataset, el mismo modo (`hybrid`, el de producción) y el mismo `top_k = 3`. Orden de criterios, con diferencias menores a 0,03 tratadas como empate:
  1. **evidence_recall@3**: ¿la evidencia llega al contexto del modelo? Si no llega, la generación no puede responder bien.
  2. **MRR**: ¿la evidencia aparece primero?
  3. **precision@3**: cuánto ruido acompaña a la evidencia.
  4. **Tamaño del contexto** (caracteres que recibe el modelo): menos es más barato.

  `top_k = 3` se eligió antes de medir: con 18 chunks en `structural`, k = 5 ya trae más de un cuarto del corpus y las estrategias dejan de diferenciarse. Se reportan también k = 1 y k = 5 y los modos `vector` y `bm25`, como contexto.
- **Consecuencias:** la decisión es reproducible con un comando. La generación (groundedness) no decide la estrategia: se reporta para confirmar que el retrieval elegido sostiene buenas respuestas.

## ADR-041 — Evidencia literal y relevancia por solapamiento

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** los chunks esperados dependen de la estrategia: el mismo dato cae en chunks distintos según cómo se corte. Etiquetar ids a mano para cada estrategia duplica el trabajo y abre la puerta a etiquetar distinto.
- **Decisión:** cada pregunta guarda su evidencia como fragmentos literales del corpus (`source`, `quote`), validados como únicos en su documento. `evals/rag/dataset.py --write` calcula los `expected_chunks` de cada estrategia con una sola regla: un chunk es relevante si su tramo se solapa con el de alguna evidencia en al menos `min(30, largo de la evidencia)` caracteres. `--check` (y el runner) fallan si las etiquetas quedaron desactualizadas.
- **Alternativas:** ids de chunk etiquetados a mano por estrategia; relevancia por similitud semántica (circular: usa el mismo tipo de modelo que se evalúa).
- **Consecuencias:** la misma fórmula para ambas estrategias; el dataset declara qué chunks espera, como pide la consigna. Un cambio de parámetros de chunking reetiqueta solo.

## ADR-042 — evidence_recall además del recall a nivel chunk

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** `fixed` usa 60 caracteres de solapamiento: un dato corto puede quedar completo en dos chunks vecinos. El recall a nivel chunk exige recuperar ambos aunque uno ya alcance, y castiga a `fixed` por un artefacto de la regla, no del retrieval.
- **Decisión:** se reportan ambos. **recall@k** = chunks relevantes recuperados / esperados (definición clásica). **evidence_recall@k** = evidencias cubiertas / evidencias, donde una evidencia está cubierta si los chunks recuperados cubren al menos el 80 % de sus caracteres. Para decidir se usa evidence_recall (ADR-040).
- **Consecuencias:** la métrica principal mide lo que importa (si el dato llega al modelo) y es comparable entre estrategias. Hay que explicar dos recalls en el README. Los umbrales son distintos a propósito: un chunk que se solapa 30 caracteres con la evidencia cuenta como relevante para precision, hit y MRR, aunque cubra menos del 80 % de ella. Por eso una pregunta puede tener `hit = 1` y `evidence_recall = 0` (en `fixed`: q09, q11, q24).

## ADR-043 — Juez de groundedness: otro modelo, afirmación por afirmación

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** un modelo que se califica a sí mismo tiende a aprobarse. Un puntaje global 1–5 del juez es difícil de auditar.
- **Decisión:** el juez es Claude Sonnet 5.5 (`effort: medium`) y el generador, Claude Haiku 5.5. El juez descompone la respuesta en afirmaciones atómicas y marca cada una como sostenida o no por los chunks **citados** (no por todos los recuperados). El puntaje lo calcula el código: sostenidas / total. Las respuestas de rechazo no se juzgan.
- **Alternativas:** el mismo Haiku 5.5 como juez (20 veces más barato, sesgo de autoevaluación); un puntaje global del juez; métricas léxicas de solapamiento (no detectan un número cambiado).
- **Consecuencias:** cada afirmación no sostenida queda guardada con su motivo y se puede revisar. Costo del juez: unos USD 0,005 por respuesta. El juez no se calibró contra etiquetas humanas: es una limitación conocida.

## ADR-044 — Rechazo honesto con un texto fijo

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** el bonus pide medir automáticamente si el asistente reconoce que no sabe.
- **Decisión:** el prompt define un texto de rechazo exacto (`refusal_text` en el YAML). Se detecta por prefijo normalizado; en ese caso `chunks_related` queda vacío. Una respuesta parcial ("esto sí, esto no figura") no es un rechazo: lleva citas.
- **Alternativas:** clasificar el rechazo con el juez (otra llamada y otro error posible); umbral de score de retrieval (con RRF el score no discrimina, ADR-039).
- **Consecuencias:** el rechazo se mide con una comparación de texto. Si el modelo parafrasea el rechazo, cuenta como respuesta sin citas y se reintenta.

## ADR-045 — `chunks_related` solo con chunks citados, y citas validadas

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la consigna define `chunks_related` como "los chunks usados para responder". Devolver todos los recuperados presentaría como fuente chunks que el modelo no usó.
- **Decisión:** el modelo cita inline `[chunk_id]`. El pipeline extrae las citas, rechaza ids que no se recuperaron en esa consulta y respuestas sin citas, y reintenta con el motivo. `chunks_related` = recuperados citados, en orden de recuperación, con `{chunk_id, source, section, content, score}`.
- **Consecuencias:** toda cita apunta a un chunk real del índice. Si se agotan los reintentos se responde un fallback sin citas, que se cuenta aparte.

## ADR-046 — Generador: Claude Haiku 5.5 con `effort: low`

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** la tarea es redactar 1–4 oraciones a partir de 3 chunks cortos. En M1, Haiku 5.5 fue el modelo más barato y el único que resistió los 10 ataques.
- **Decisión:** Haiku 5.5, `effort: low`, `max_tokens: 3000` (el thinking consume parte). `gpt-4.1-mini` queda configurado como alternativa.
- **Consecuencias:** unos USD 0,0002 por consulta. No se compararon generadores: el foco del módulo es el retrieval.

## ADR-047 — JSON de salida en UTF-8

- **Fecha:** 2026-11-25
- **Estado:** aceptada (reemplaza ADR-008 de M1 para este proyecto)
- **Contexto:** M1 escapaba los acentos para evitar problemas de consola en Windows. El formato de ejemplo de la consigna muestra texto con acentos.
- **Decisión:** `ensure_ascii=False` y `sys.stdout` reconfigurado a UTF-8.
- **Consecuencias:** JSON legible y válido para cualquier consumidor UTF-8.

## ADR-048 — Dataset congelado antes de la primera medición

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** si el dataset se ajusta después de ver qué estrategia gana, la comparación pierde valor.
- **Decisión:** el dataset (49 preguntas) y este criterio se commitean antes de correr el runner por primera vez. Un cambio posterior del dataset se documenta como corrección, con su motivo, y las corridas viejas dejan de compararse (el runner las filtra por sha256 del dataset).
- **Consecuencias:** la elección es auditable en el historial de Git. Las preguntas las redactó un asistente de IA; después una persona revisó y aprobó las 49 etiquetas con `evals/rag/review_labels.py`, sin disputas, por lo que no cambió el sha256 ni ninguna medición (`evals/rag/dataset_review.jsonl`).

## ADR-049 — Estrategia elegida: `structural`

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** aplicación del criterio de ADR-040 a la primera corrida (`evals/rag/results/retrieval_20261125T164259Z.json`, commit `c6a7f3c`, árbol limpio).
- **Decisión:** `structural`. Con `hybrid` y k = 3: evidence_recall 0,982 contra 0,802 de `fixed` (+0,180, muy por encima del umbral de empate de 0,03). El primer criterio decide; MRR también favorece a `structural` (0,897 contra 0,762).
- **Trade-offs aceptados:** `fixed` tiene mejor precision@3 (0,452 contra 0,373), porque sus chunks son más chicos y cada pregunta tiene más chunks relevantes, y le pasa al modelo menos texto (unos 855 caracteres contra 1.458 con k = 3). Con este corpus, el costo extra de contexto es de centésimos de centavo por consulta.
- **Confirmación en generación** (no decide, ADR-040): groundedness 0,971 contra 0,919 y falsos rechazos 0 % contra 4,8 %.
- **Trazabilidad:** las dos corridas de generación guardan `git.dirty = true` porque el JSON de la corrida de retrieval todavía no estaba commiteado; el código, el dataset y los prompts eran los del commit `c6a7f3c` (sin diferencias en `src/`, `ingest/`, `evals/*.py`, `prompts/` ni `config/` hasta `7cd3f3f`).
- **Actualización (ADR-052):** para cumplir el mínimo de 20 chunks, `structural` pasó a subdividir secciones a 590 caracteres. Con 20 chunks: evidence_recall@3 0,958 contra 0,802; la decisión se mantiene.
- **Consecuencias:** `retrieval.default_strategy: structural` en `config/rag.yaml`. Ese valor ya estaba en el primer commit, puesto antes de medir como default provisional. La medición lo confirmó; si hubiera ganado `fixed`, se habría cambiado. La ventaja depende de que el corpus tenga secciones cortas y bien delimitadas (285–534 caracteres); con secciones largas, `structural` las subdivide por línea (`max_chars`).

## ADR-050 — Re-ranking con cross-encoder: opcional, adoptado solo si se gana su costo

- **Fecha:** 2026-11-25
- **Estado:** aceptada (el criterio; el resultado va en ADR-051)
- **Contexto:** extra credit. En q29 la fusión RRF deja afuera la sección de Soporte de IT, primera en BM25 (ADR-039). Un cross-encoder lee pregunta y chunk juntos y puede corregir ese orden, a cambio de latencia.
- **Decisión:** `BAAI/bge-reranker-v2-m3-int8` (BGE-M3 multilingüe cuantizado a INT8, ~570 MB, local con fastembed) reordena los 10 primeros candidatos de la búsqueda híbrida y se quedan los 3 mejores. El `score` pasa a ser la sigmoide del logit del modelo, en [0, 1]. Se activa con `--rerank` y queda desactivado por defecto hasta medirlo.
- **Criterio fijado antes de medir:** se activa por defecto si, en `structural` + `hybrid` + k = 3, mejora evidence_recall@3 en al menos 0,03 **y** agrega menos de 1.000 ms al p95 de latencia de recuperación. Si no, queda como opción documentada con su delta medido.
- **Alternativas:** `jina-reranker-v2-base-multilingual` (1,1 GB); `bge-reranker-v2-m3` sin cuantizar (2,3 GB); rerankers solo en inglés (`ms-marco-MiniLM`); re-ranking con el LLM (una llamada más por consulta).
- **Consecuencias:** otra descarga en la primera ejecución con `--rerank`. Con evidence_recall en 0,982 queda poco margen de mejora en `structural`: el efecto esperable está en `fixed` y en las preguntas que cruzan documentos.

## ADR-051 — Re-ranking medido: queda opcional, desactivado por defecto

- **Fecha:** 2026-11-25
- **Estado:** aceptada
- **Contexto:** aplicación del criterio de ADR-050 a `evals/rag/results/retrieval_20261125T174156Z.json` (commit `1374323`, árbol limpio), modo `hybrid`, k ∈ {1, 3, 5}, ambas estrategias.
- **Resultado en `structural`, k = 3:** evidence_recall 0,982 → 1,000 (+0,018), MRR 0,897 → 1,000, precision@3 0,373 → 0,389. Corrige q29 y q42 (cruzan documentos) y sube al primer lugar la evidencia en otras 8 preguntas. Latencia de recuperación p50 10 → 3.777 ms, p95 18 → 4.468 ms (CPU, Apple Silicon, ONNX INT8).
- **Decisión:** no cumple el criterio: mejora menos de 0,03 y agrega mucho más de 1.000 ms al p95. Queda **desactivado por defecto** (`rerank.enabled: false`) y disponible con `--rerank`.
- **Por qué no alcanza:** sin re-ranking, `structural` ya recupera el 98 % de la evidencia. El reranker gana en el orden (MRR) y en 2 preguntas de 42, a cambio de multiplicar por ~400 la latencia de recuperación y de sumar unos 4 s a una respuesta que hoy tarda ~1,1 s.
- **En `fixed` sí aporta mucho** (evidence_recall@3 0,802 → 0,921, MRR 0,762 → 0,988; mejora 7 preguntas y empeora 1, q10), pero `fixed` con re-ranking sigue por debajo de `structural` sin él: la elección de ADR-049 no cambia.
- **Actualización (ADR-052, 20 chunks):** en `evals/rag/results/retrieval_20261127T004928Z.json`, evidence_recall@3 0,958 → 1,000 (+0,042): ahora **sí** cumple la mejora mínima, pero sigue sumando más de 3,5 s al p50 de recuperación, así que no cumple el límite de latencia. La decisión se mantiene.
- **Consecuencias:** si el corpus crece y `structural` pierde recall, o si la latencia deja de importar (respuestas asincrónicas), activarlo es un cambio de una línea en `config/rag.yaml`. Con GPU o un reranker más chico, la latencia bajaría.

## ADR-052 — `structural` subdivide secciones a 590 caracteres para cumplir el mínimo de 20 chunks

- **Fecha:** 2026-11-26
- **Estado:** aceptada (modifica los parámetros de ADR-049; la elección de estrategia no cambia)
- **Contexto:** la consigna pide al menos 20 chunks. Con `max_chars = 1200`, `structural` daba 18 (una sección `##` por chunk) y se dio por cumplido el mínimo con `fixed` (35). Pero la estrategia que usa el asistente es `structural`, así que lo que se entrega no cumplía la consigna.
- **Decisión:** `chunking.structural.max_chars = 590`. Criterio fijado **antes de medir**: el mayor múltiplo de 10 que da al menos 20 chunks, para cambiar lo mínimo el diseño evaluado. Con 591 empiezan a salir 20 y con 600 se vuelve a 18. Solo se parten las dos secciones más largas de HR (*Licencias y Vacaciones* y *Licencias por Enfermedad y Ausentismo*), por líneas completas y repitiendo los encabezados. Las otras 16 secciones quedan idénticas. Resultado: 20 chunks de 164 a 580 caracteres.
- **Alternativas:** un `max_chars` más bajo, con más margen (500 da 27 chunks), pero aleja más el diseño del que se midió; partir por párrafo siempre, que es otra estrategia y obligaba a repetir la comparación; elegir `fixed`, que cumple pero recupera bastante peor (0,802 contra 0,958).
- **Efecto medido** (`hybrid`, k = 3, mismo dataset y criterio de ADR-040):
  - **Retrieval** (`evals/rag/results/retrieval_20261127T002855Z.json`): evidence_recall@3 0,982 → 0,958; MRR 0,897 → 0,873; precision@3 0,373 → 0,365. Se pierde q12: la oración *"Nubbix no descuenta haberes por licencias médicas..."* quedó sola en la última parte de su sección, sin la palabra "enfermedad", y no entra en el top 3.
  - **Generación** (`evals/rag/results/generation_20261127T003206Z.json`): groundedness 0,971 → 0,981; respuestas 100 % sostenidas 90,5 % → 92,9 %; citas a chunks relevantes 0,988 → 0,948; rechazo correcto 7/7 y 0 falsos rechazos, como antes. En q12 el modelo no inventa: responde lo que encontró y dice que no tiene el dato del descuento.
  - **ADR-049 se mantiene:** `structural` sigue muy por encima de `fixed` (0,958 contra 0,802, +0,156).
- **Riesgo aceptado:** el mínimo se cumple justo (20). Si el corpus cambia y baja de 20, `tests/test_chunking.py` falla, porque ahora exige al menos 20 chunks en las dos estrategias y en la que usa el asistente.
- **Consecuencias:** se reindexó `structural` y se regeneraron los chunks esperados del dataset con `python evals/rag/dataset.py --write`. Las evidencias no cambiaron, así que la revisión humana sigue vigente (está atada a pregunta y evidencia, no a los ids de los chunks). Los capítulos 2 a 9 quedan como registro de lo medido con 18 chunks; el capítulo 10 documenta este cambio.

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
