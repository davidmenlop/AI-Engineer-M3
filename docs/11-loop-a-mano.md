# Capítulo 11 — Nubbix Desk: el loop de agente a mano

> Primer paso del Proyecto Integrador M3. Código: `agents/handwritten_agent.py`.
> Decisión: [ADR-053](apendice-a-decisiones.md).

En M2 el código decidía todo: buscar una vez y responder. Un agente deja que el modelo
elija qué herramienta usar y cuándo terminar. El riesgo es que no termine, repita
llamadas o gaste de más, así que los límites los pone el código.

```mermaid
flowchart TD
    A([Consulta]) --> B{¿Pasos, costo o<br/>tiempo agotados?}
    B -- sí --> X([Corte con stop_reason])
    B -- no --> C[Llamar al modelo]
    C -- falla tras reintentos<br/>o salida truncada --> X
    C --> D{¿Pide tools?}
    D -- sí --> E[Ejecutar tools]
    E -- resultado o<br/>error corregible --> B
    E -- error fatal o<br/>llamada repetida --> X
    D -- no --> F{¿Respuesta válida?}
    F -- no, se le explica --> B
    F -- sí --> G([Respuesta])
```

## Qué pasa con cada error

| Error | Ejemplo | Qué hace el loop |
|---|---|---|
| Transitorio | 429, 5xx, tool ocupada | reintenta con espera creciente, sin gastar pasos |
| Corregible | argumentos inválidos, tool inexistente, cita inventada | se lo informa al modelo |
| Fatal | clave inválida, índice roto, un bug | aborta con `error_fatal` |

## Probarlo

```bash
python -m agents.handwritten_agent --provider anthropic --pretty \
  --query "¿Cuándo se depositan los sueldos?"
python tests/test_handwritten_agent.py     # un test por corte y por tipo de error, sin red
```
