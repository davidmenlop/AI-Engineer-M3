# Capítulo 8: Trazas en Langfuse (Fase 7)

> Si no se puede reconstruir qué hizo el agente, no se puede explicar por qué falló.

---

## 1. Objetivo

Una traza por consulta, con el routing, cada nodo, cada llamada al modelo y cada tool. Se
hizo junto con la fase 3, para tener trazas desde el primer grafo. Código:
`src/observability/tracing.py`. Decisión: [ADR-055](apendice-a-decisiones.md).

## 2. Qué se ve

```
nubbix-desk                      consulta, respuesta, ruta, pasos, costo, stop_reason
  router                         tokens, costo, intentos
  especialista IT
    limites
    modelo
      llm                        entrada, salida, tokens, costo
    confirmar
    tools
      get_ticket_status          argumentos y resultado
    limites
    modelo
      llm
    validar
```

El id de la traza es el `trace_id` de la respuesta: se va de una a la otra sin buscar. Los
cortes quedan en nivel `WARNING` y los errores en `ERROR`, con su motivo. Una pausa por
confirmación no se marca como error.

## 3. Configurarlo

Completar `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` y `LANGFUSE_BASE_URL` en `.env`. La URL
tiene que ser la de la región del proyecto. Sin claves, el tracer no hace nada y el sistema
funciona igual.

## 4. Privacidad

Los emails se enmascaran antes de salir del proceso, salvo `it@nubbix.com`, que es un canal
público del corpus. El texto de la consulta **sí** se envía: sin él no se puede explicar un
fallo. Otros datos personales que alguien escriba en ella no se detectan.

## 5. Revisarlas sin acceso al proyecto

[`traces/`](../traces/README.md) tiene diez trazas exportadas con
`python evals/export_traces.py`. La lista está en `traces/demo.json`.

## 6. Verificación

`python tests/test_tracing.py` (5 tests) controla que la traza esté anidada, que los costos
sumen el total de la consulta, que un fallo sea visible y que sin claves no se envíe nada.

## 7. Lo que se corrigió

- **Costo contado dos veces.** El SDK de Anthropic emite su propia observación por llamada y
  Langfuse la sumaba a la nuestra. Se descubrió al comparar el total de la traza con el de la
  respuesta. Ahora se exportan solo las propias.
- **Metadatos del SDK en el export.** El primer export incluía el identificador público del
  proyecto. Se filtran antes de escribir los archivos.
