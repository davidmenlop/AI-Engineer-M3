# Capítulo 5: Router y especialistas (Fase 4)

> Clasificar primero, y que cada área vea solo lo suyo.

---

## 1. Objetivo

Rutear por intención a tres especialistas, con un presupuesto común por consulta. Código:
`src/router.py` y `agents/orchestrator.py`. Decisión: [ADR-056](apendice-a-decisiones.md).

## 2. El recorrido

1. **Router.** Una llamada a Claude Haiku 5.5 con su propio prompt (`prompts/router_v1.yaml`).
   Devuelve los dominios y la parte de cada uno:
   `{"routes": [{"domain": "HR", "task": "..."}]}`.
2. **Validación.** Un JSON roto, un dominio inexistente o repetido se le devuelve con el
   motivo. Si no lo corrige, la consulta corta con `error_router`: no se adivina un destino.
3. **Especialistas.** Tres instancias de `GraphAgent`, en paralelo si hay más de una.
4. **Merge por código.** Une las respuestas con el nombre del área, sin otra llamada al
   modelo que pueda alterar un dato.

## 3. Permisos por área

El documento de cada especialista está en `config/agents.yaml` y lo aplica
`search_knowledge_tool(retriever, source)` en los dos buscadores. El modelo no ve ese
parámetro, así que no puede pedir otro documento.

Filtrar también mejoró la búsqueda: sobre las preguntas de M2, evidence_recall pasó de 0,944
a 0,981, porque los fragmentos de otras áreas ya no ocupan lugar. Supone que el router eligió
bien.

## 4. Presupuesto compartido

La consulta tiene 12 pasos, USD 0,01 y 60 s. `Desk._share` divide en partes iguales los pasos
y el costo que dejó el router. El tiempo no se divide, porque los especialistas corren a la
vez. Ninguno supera sus propios límites.

## 5. Verificación

```bash
python -m agents.orchestrator --provider anthropic --email ana.perez@nubbix.com --pretty \
  --query "Me caso en octubre: ¿cuántos días tengo y qué día cobro el sueldo ese mes?"
python tests/test_orchestrator.py     # 13 tests: paralelismo, presupuesto, permisos, fallos
```

En `dev` (3 corridas), la ruta fue correcta en 30 de 30. Cada consulta costó unos USD 0,00075,
cerca de un 50 % más que el agente único de esta etapa. Si ese costo se justifica se decide
en la [fase 8](09-fase-8-evals.md).

## 6. Lo que se corrigió al probar

- **Especialistas que opinaban de más.** Recibían la consulta completa y HR contestaba "eso
  no es de mi área" sobre lo que IT respondía al lado. Ahora, si hay varios destinos, cada uno
  recibe solo su parte. Si hay uno solo, recibe la consulta original, para no perder datos al
  reescribirla.
- **Chroma fallaba al abrirse varias veces a la vez.** Los especialistas comparten un único
  `Retriever`.

## 7. Trade-off principal

Un error del router no se recupera: el especialista equivocado no tiene acceso a la
respuesta. Es el precio de los permisos por área, y la razón para medir el routing aparte.
