# Capítulo 6: Server MCP de tickets (Fase 5)

> El server no sabe si del otro lado hay un agente prolijo o cualquier otra cosa. Valida
> todo.

---

## 1. Objetivo

Crear y consultar tickets desde un proceso separado, con una interfaz estándar. Código:
`mcp_server/` y `src/ticket_client.py`. Decisión: [ADR-057](apendice-a-decisiones.md).

## 2. Las piezas

| Archivo | Responsabilidad |
|---|---|
| `mcp_server/store.py` | SQLite y validación; no conoce MCP |
| `mcp_server/server.py` | expone las dos tools por stdio y traduce los errores |
| `src/ticket_client.py` | lanza el server, mantiene la sesión y arma las tools que ve el modelo |

**MCP (Model Context Protocol)** estandariza cómo un cliente descubre y llama tools. Con
**stdio**, el cliente lanza el server como proceso hijo y hablan por entrada y salida
estándar: no hay puertos ni servicios que levantar. Por eso los logs del server van a stderr.

## 3. Quién elige cada dato

| Dato | Lo define |
|---|---|
| descripción, id a consultar | el modelo |
| email del empleado | la sesión |
| categoría | el especialista |
| clave de idempotencia | el código: traza + especialista + llamada |

El email y la categoría no son argumentos de las tools que ve el modelo. "Creá un ticket a
nombre de Lucía" no tiene cómo ejecutarse.

## 4. Errores con código

| Código | Qué hace el agente |
|---|---|
| `INVALID_INPUT`, `NOT_FOUND` | se lo informa al modelo |
| `STORAGE_ERROR` o server caído | reintenta |
| `INTERNAL_ERROR` | aborta |

Un ticket ajeno responde `NOT_FOUND`, igual que uno inexistente: así no se revela que existe.

## 5. Idempotencia

Si el proceso muere con el ticket ya creado y la consulta se retoma, la llamada se repite.
La clave es única por empleado en la base, así que la segunda vez se devuelve el mismo ticket.

## 6. Verificación

```bash
python -m mcp_server.store --seed evals/tickets_seed.jsonl
python -m agents.orchestrator --provider mock --email ana.perez@nubbix.com \
  --query "¿En qué estado está mi ticket TICK-A1B2C3?"     # tools_used: ["get_ticket_status"]
python tests/test_mcp_server.py                            # 10 tests, contra el proceso real
```

## 7. Lo que se corrigió

- **Colisión de ids.** Si el id sorteado ya existía, se podía devolver el ticket de otra
  persona. Ahora se controla si la fila se insertó y, si no, se sortea otro. Hay un test.
- **Ids inventados.** Una respuesta que menciona un ticket que ninguna tool devolvió se
  rechaza y el modelo tiene que corregirla.

## 8. Límite

Por stdio no hay autenticación: el server confía en el email que le pasa quien lo lanzó.
