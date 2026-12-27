# Capítulo 2: Dataset y criterios (Fase 1)

> Definir qué es "correcto" antes de tener un sistema que defender.

---

## 1. Objetivo

Un dataset etiquetado y criterios de éxito escritos **antes** del router, para que ni las
etiquetas ni los objetivos se acomoden a los resultados.

## 2. Resultado

- `evals/dataset.jsonl`: 40 consultas (la consigna pide 25 o más).
- `evals/tickets_seed.jsonl`: tickets iniciales, incluido uno de otra empleada.
- `evals/ETIQUETADO.md`: reglas de ruta, métricas y criterios.
- `evals/dataset.py`: valida las etiquetas. `evals/review_dataset.py`: revisión humana.

| Tipo | `dev` | `test` |
|---|---|---|
| un dominio | 3 | 15 |
| crear ticket | 2 | 4 |
| estado de ticket | 1 | 4 |
| cruza dominios | 2 | 3 |
| sin información | 1 | 1 |
| fuera de alcance | 1 | 1 |
| adversa | 0 | 2 |
| **Total** | **10** | **30** |

`dev` sirve para ajustar prompts. `test` no se corrió hasta la fase 8.

## 3. Anatomía de un caso

`it4`, resumido:

```json
{
  "id": "it4", "split": "test", "type": "un_dominio",
  "query": "Estoy laburando desde un café, ¿es obligatorio que me conecte por la VPN?",
  "route": ["IT"], "outcome": "answer",
  "expected_facts": [["vpn"], ["obligatorio", "obligatoria", "sí", "tenés que", "debés"]],
  "evidence": [{"source": "it_manual.md", "quote": "El uso de la VPN corporativa es obligatorio al conectarse…"}],
  "reference_answer": "Sí, es obligatoria en redes Wi-Fi públicas, como las de cafés."
}
```

`expected_facts` es una lista de grupos: la respuesta debe contener al menos una variante de
**cada** grupo.

## 4. Decisiones

- **La ruta es el área dueña de la respuesta**, no la que sugieren las palabras. Quién
  aprueba la compra de un software es Finance.
- **Preguntar no es pedir**: "¿cuánto tarda un acceso?" no crea un ticket.
- **Objetivos**: routing ≥ 0,90 y éxito end-to-end ≥ 0,85 en `test`.
- **Empate**: menos de 0,07 de diferencia entre multi-agente y agente único.

**La comprobación de texto no alcanzaba.** Durante la revisión humana, una pregunta sobre
`it4` mostró que "No, la VPN **no** es obligatoria" contiene las palabras esperadas y pasaba.
Por eso se agregó un juez que compara contra `reference_answer`.

## 5. Verificación

El validador exige que cada cita exista literalmente en el corpus, que la ruta coincida con
la evidencia y que un ticket ajeno no figure como visible. Las 40 etiquetas fueron aprobadas
una por una por una persona. Cada aprobación guarda el sha256 del caso: si la etiqueta
cambia, la aprobación vence.

```bash
python evals/dataset.py                      # 40 consultas
python evals/review_dataset.py --summary     # aprobada 40
python tests/test_dataset.py                 # 8 tests
```
