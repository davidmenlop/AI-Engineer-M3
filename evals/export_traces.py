"""Exporta trazas de Langfuse a traces/, para revisarlas sin acceso al proyecto.

    python evals/export_traces.py                    # las de traces/demo.json
Requiere las variables LANGFUSE_*. No descarga nada que no esté en la lista.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import REPO_ROOT, load_settings  # noqa: E402
from src.observability.tracing import LangfuseTracer, build_tracer, mask_emails  # noqa: E402

FOLDER = REPO_ROOT / "traces"
SDK_METADATA = ("resourceAttributes", "scope", "attributes")


def observations(client: Any, trace_id: str) -> list[dict[str, Any]]:
    data = client.api.observations.get_many(
        trace_id=trace_id, fields="core,basic,io,usage,model,metadata", limit=100
    ).data
    rows = []
    for o in sorted(data, key=lambda o: (o.start_time, o.end_time or o.start_time)):
        metadata = o.metadata if isinstance(o.metadata, dict) else {}
        rows.append(
            {
                "id": o.id,
                "parent": o.parent_observation_id,
                "type": o.type,
                "name": o.name,
                "start": o.start_time.isoformat(),
                "seconds": round((o.end_time - o.start_time).total_seconds(), 3) if o.end_time else None,
                "level": o.level,
                "status_message": o.status_message,
                "model": getattr(o, "provided_model_name", None) or getattr(o, "model", None),
                "usage": o.usage_details,
                "cost_usd": o.total_cost,
                "input": _decoded(o.input),
                "output": _decoded(o.output),
                # Sin los atributos del SDK, que describen la máquina y no la consulta.
                "metadata": {k: v for k, v in metadata.items() if not k.startswith(SDK_METADATA)},
            }
        )
    return mask_emails(rows)


def _decoded(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def tree(rows: list[dict[str, Any]]) -> str:
    ids = {r["id"] for r in rows}

    def walk(parent: str | None, depth: int) -> list[str]:
        lines = []
        for r in rows:
            top = r["parent"] not in ids
            if (top if parent is None else r["parent"] == parent):
                cost = f"  USD {r['cost_usd']:.6f}" if r["type"] == "GENERATION" and r["cost_usd"] else ""
                note = f"  [{r['level']}] {r['status_message'] or ''}" if r["level"] != "DEFAULT" or r["status_message"] else ""
                lines.append(f"{'  ' * depth}{r['name']}{cost}{note}".rstrip())
                lines += walk(r["id"], depth + 1)
        return lines

    return "\n".join(walk(None, 0))


def main() -> int:
    load_settings()
    tracer = build_tracer()
    if not isinstance(tracer, LangfuseTracer):
        print("error: faltan las variables LANGFUSE_* en .env", file=sys.stderr)
        return 2
    demo = json.loads((FOLDER / "demo.json").read_text(encoding="utf-8"))
    sections = [
        "# Trazas de demostración\n",
        "Exportadas de Langfuse con `python evals/export_traces.py`. Cada JSON tiene todas las\n"
        "observaciones de una consulta: entradas, salidas, tokens, costo y tiempos. Los emails de\n"
        "empleados están enmascarados y los nombres son ficticios.\n",
    ]
    for item in demo:
        rows = observations(tracer._client, item["trace_id"])
        if not rows:
            print(f"error: la traza {item['trace_id']} no tiene observaciones", file=sys.stderr)
            return 1
        name = f"{item['name']}.json"
        payload = {**item, "observations": rows}
        (FOLDER / name).write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        cost = sum(r["cost_usd"] or 0 for r in rows if r["type"] == "GENERATION")
        sections.append(
            f"## {item['shows']}\n\n[`{name}`]({name}) · traza `{item['trace_id']}` · USD {cost:.6f}\n\n```\n{tree(rows)}\n```\n"
        )
        print(f"{name}: {len(rows)} observaciones")
    (FOLDER / "README.md").write_text("\n".join(sections), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
