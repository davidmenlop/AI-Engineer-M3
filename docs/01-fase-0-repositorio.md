# Capítulo 1: Repositorio (Fase 0)

> Partir de M2 sin arrastrar su confusión: el RAG se reutiliza, sus evals se apartan.

---

## 1. Objetivo

Tener un repositorio de M3 que conserve la base RAG de M2 funcionando igual, con lugar para
el dataset y los evals nuevos.

## 2. Qué se reutilizó de M2

| Pieza | Uso en M3 |
|---|---|
| `ingest/`, `src/retriever.py` | la búsqueda híbrida es la tool `search_knowledge` |
| `src/providers/`, `src/llm.py` | proveedores, reintento con el error de validación |
| `src/citations.py` | controlar que las citas existan |
| `prompts/`, `src/prompts.py` | prompts versionados, con sha256 |
| `config/providers.yaml` | modelos, roles y precios |

## 3. Paso a paso

1. **Verificar el corpus**: los tres documentos son idénticos (SHA-256) a los de la consigna.
2. **Mover los evals de M2 a `evals/rag/`**, para que `evals/dataset.jsonl` y
   `evals/runner.py` sean los de M3, como pide la consigna.
3. **Agregar dependencias con versión exacta**: `langgraph`, `langgraph-checkpoint-sqlite`,
   `mcp` y `langfuse`.
4. **Excluir de Git** las bases de tickets y de checkpoints: pueden tener datos de empleados.

```bash
uv venv --python 3.14 && source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env
python -m ingest.ingest --strategy all
```

## 4. Verificación

Mover archivos no debía cambiar nada. Los 66 tests de M2 pasaban antes de empezar, y después
del cambio las métricas de retrieval dieron lo mismo (`structural`, híbrida: evidence_recall
0,958, MRR 0,873).

```bash
python tests/test_retrieval.py
python evals/rag/runner.py --no-save      # sin claves
```

## 5. Errores comunes

| Síntoma | Causa | Solución |
|---|---|---|
| La consulta falla por el índice | falta la ingesta (el índice no se versiona) o cambió la configuración | `python -m ingest.ingest --strategy all` |
| La primera ingesta tarda | descarga el modelo de embeddings (~240 MB) | esperar; queda en `data/models/` |
