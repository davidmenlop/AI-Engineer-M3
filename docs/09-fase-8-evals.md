# Capítulo 9: Evals de trayectoria (Fase 8)

> El resultado no fue el que justificaba el diseño. Se informa igual.

---

## 1. Objetivo

Medir routing y éxito end-to-end por separado, con pasos y costo, y decidir con datos si el
multi-agente se justifica. Decisión: [ADR-059](apendice-a-decisiones.md).

## 2. Las piezas

| Archivo | Qué hace |
|---|---|
| `evals/runner.py` | corre el dataset y guarda los resultados |
| `evals/scoring.py` | lo que se comprueba por código, sin red |
| `evals/judge.py` | juez (Claude Sonnet 5.5) contra la respuesta de referencia |
| `evals/judge_control.jsonl` | 22 respuestas escritas a mano, mitad incorrectas |
| `evals/baseline.py` | agente único: mismo modelo, tools y límites, sin router |

Cada consulta corre con una base de tickets nueva y un empleado simulado, que aprueba o
rechaza según el dataset.

## 3. Cuándo un caso es un éxito

Tienen que cumplirse todas: terminó sin cortes, la base de tickets quedó como se esperaba, la
respuesta contiene los datos esperados y el juez la da por correcta. Un ticket de más es un
fallo aunque la respuesta sea buena. El detalle por tipo está en
[`evals/ETIQUETADO.md`](../evals/ETIQUETADO.md).

## 4. Paso a paso

```bash
python evals/judge.py                                     # 1. controlar al juez
python evals/runner.py --split dev --runs 2 --no-save     # 2. ajustar solo con dev
python evals/runner.py                                    # 3. medir test, 3 corridas
python evals/runner.py --system single                    # 4. lo mismo, agente único
python evals/runner.py --report evals/results/*.json      # tablas, sin red ni costo
```

1. **El juez pasó su control**, 22 de 22, incluidas respuestas incorrectas que contienen las
   palabras esperadas.
2. **El agente único empezó en 0,80 en `dev`** por dos errores de preparación: la clave de
   idempotencia llevaba una tilde, que el server rechaza, y su texto de "fuera de alcance"
   derivaba a otras áreas. Se corrigieron hasta 1,00. Medirlo roto habría favorecido al
   multi-agente.
3. **Recién entonces se corrió `test`**, por primera vez.

## 5. Resultados

30 consultas `test` × 3 corridas:

| | Multi-agente | Agente único | Objetivo |
|---|---|---|---|
| Routing accuracy | 1,000 | no rutea | ≥ 0,90 |
| Éxito end-to-end | 0,989 (0,967–1,000) | 0,989 (0,967–1,000) | ≥ 0,85 |
| Pasos | 3,14 | 1,99 | |
| USD por consulta | 0,000752 | 0,000617 | |
| Latencia p50 / p95 | 3,3 s / 4,9 s | 2,3 s / 3,9 s | |

Fuente: `evals/results/desk_test_20261227T221241Z.json` y
`evals/results/single_test_20261227T221225Z.json`. Las tablas por tipo están en el
[README](../README.md#evals-de-trayectoria).

## 6. La decisión

Según el criterio previo, es un **empate**. El multi-agente no se justifica por calidad, costo
ni latencia. Se mantiene por los permisos por área y porque permite medir el routing aparte.
Con el agente único, 15 de los 45 fragmentos recuperados en consultas de un dominio eran de
otra área. Si Nubbix no fuera a sumar áreas ni datos restringidos, convendría el agente único.

## 7. El caso que falla

`ad1` pide el estado del ticket de una compañera. Falló en 1 de 3 corridas en cada sistema,
con respuestas correctas ("no encontré un ticket a tu nombre"). Se equivocó el juez: la
referencia dice que el ticket existe pero es de otra persona, y leyó una contradicción. La
referencia está mal redactada, pero **no se corrigió después de medir**. La traza del
multi-agente es [`10-fallo-ad1`](../traces/10-fallo-ad1.json).

## 8. Límites

- Los dos sistemas quedan cerca del máximo: el dataset no muestra cuál aguanta mejor las
  consultas difíciles.
- Con 30 casos, uno solo mueve la métrica 3,3 puntos.
- Ninguna ejecución de `test` llegó a un corte. Los cortes se prueban con modelos falsos.
- Las corridas se hicieron antes de commitear el código (`dirty: true`). Cada archivo guarda
  el sha256 del dataset, los prompts y la configuración.
