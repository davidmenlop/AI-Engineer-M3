# Capítulo 3: El loop de agente a mano (Fase 2)

> Sin framework, para que se vea qué es un agente: un `while` con un modelo adentro y
> muchas razones para salir.

---

## 1. Objetivo

Un agente que elija qué buscar y cuándo responder, que **siempre termine** y que trate cada
error según su tipo. Código: `agents/handwritten_agent.py`. Decisión:
[ADR-053](apendice-a-decisiones.md).

## 2. El loop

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

En código, lo esencial de `HandwrittenAgent.run`:

```python
while True:
    self._check_limits(state)
    turn = self._call_model(system, state)
    if turn.tool_calls:
        results = [self._handle_call(call, state) for call in turn.tool_calls]
        state.messages.append({"role": "tool", "results": results})
    else:
        self._finish_or_correct(turn.text, state)
```

No hay `break`: toda salida es una excepción `Stop` con su motivo, así que no se puede
terminar sin un `stop_reason`.

## 3. Cuándo para

| Corte | Límite por agente (`config/agents.yaml`) |
|---|---|
| `max_pasos` | 6 llamadas al modelo |
| `presupuesto` | USD 0,005 |
| `tiempo` | 60 s |
| `llamada_repetida` | la primera repetición se avisa sin ejecutarla; la segunda corta |
| `salida_truncada` | el modelo llegó a su máximo de tokens |

El costo se conoce después de cada llamada, así que puede excederse por una, no más.

## 4. Qué pasa con cada error

| Tipo | Ejemplo | Qué hace el loop |
|---|---|---|
| Transitorio | 429, 5xx, tool ocupada | reintenta con espera creciente, sin gastar pasos |
| Corregible | argumentos inválidos, tool inexistente, cita inventada | se lo informa al modelo |
| Fatal | clave inválida, índice roto, un bug | aborta con `error_fatal` |

## 5. Verificación

```bash
python -m agents.handwritten_agent --provider anthropic --pretty \
  --query "¿Cuándo se depositan los sueldos?"
python tests/test_handwritten_agent.py     # 18 tests: cada corte y cada tipo de error
```

Con el modelo real, las 10 consultas `dev` repetidas 5 veces terminaron en `respuesta` 50 de
50.

## 6. Lo que se corrigió al probar

- **La primera corrida real falló con un 401**: la clave no era válida. Cortó con
  `error_fatal` y sin reintentar, que es lo diseñado.
- **Falso rechazo en `hr1`** ("vacaciones con 3 años de antigüedad"): encontraba el fragmento
  correcto y lo descartaba en 4 de 5 corridas, porque el texto no menciona la antigüedad. Se
  agregó al prompt que una regla general alcanza si cubre el caso. Pasó a 5 de 5.
