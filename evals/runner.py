"""Suite de evals de Nubbix Desk: routing accuracy y éxito end-to-end, con pasos y costo.

    python evals/runner.py                              # multi-agente, 30 consultas test, 3 corridas
    python evals/runner.py --system single              # agente único, para comparar
    python evals/runner.py --split dev --runs 1 --no-save
    python evals/runner.py --id cx2 --runs 1 --no-save
    python evals/runner.py --report evals/results/*.json   # tablas markdown, sin red

Cada consulta corre con una copia limpia de la base de tickets y un empleado simulado que
responde a la confirmación lo que indica el dataset. Criterios: evals/ETIQUETADO.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.orchestrator import ROUTER_PROMPT, SPECIALIST_PROMPT, build_desk  # noqa: E402
from evals.baseline import PROMPT as SINGLE_PROMPT  # noqa: E402
from evals.baseline import build_single  # noqa: E402
from evals.dataset import DeskCase, dataset_sha256, load_cases, load_seed  # noqa: E402
from evals.judge import AnswerJudge  # noqa: E402
from evals.rag.dataset import DatasetError  # noqa: E402
from evals.rag.metrics import percentile  # noqa: E402
from evals.rag.runner import git_state  # noqa: E402
from evals.scoring import behavior_problems, missing_facts, needs_judge, routing_ok  # noqa: E402
from mcp_server.store import TicketStore  # noqa: E402
from src.config import AGENTS_FILE, REPO_ROOT, ConfigError, load_rag_config, load_settings  # noqa: E402
from src.observability.tracing import Tracer, build_tracer  # noqa: E402
from src.prompts import load_prompt  # noqa: E402
from src.providers.base import ProviderUnavailable  # noqa: E402
from src.retriever import Retriever  # noqa: E402
from src.ticket_client import TicketClient  # noqa: E402
from src.vector_store import IndexNotReady  # noqa: E402

RESULTS_DIR = REPO_ROOT / "evals" / "results"
MAX_CONFIRMATIONS = 5


class Runner:
    def __init__(self, system: str, provider: str | None, judge: AnswerJudge | None, tracer: Tracer, folder: Path) -> None:
        self._system, self._provider, self._judge, self._tracer, self._folder = system, provider, judge, tracer, folder
        self._seed = load_seed()
        rag = load_rag_config()
        self._retriever = Retriever.open(rag.retrieval.default_strategy, load_settings(), rag)

    def __call__(self, job: tuple[DeskCase, int]) -> dict[str, Any]:
        case, run = job
        store = TicketStore(self._folder / f"{case.id}_{run}.db")
        store.seed([t.model_dump() for t in self._seed.values()])
        tickets = TicketClient(self._folder / f"{case.id}_{run}.db")
        shared = {"tracer": self._tracer, "tickets": tickets, "retriever": self._retriever}
        if self._system == "desk":
            desk = build_desk(self._provider, checkpoints=False, **shared)
        else:
            desk = build_single(self._provider, **shared)
        confirmations = 0
        started = time.perf_counter()
        try:
            response = desk.run(case.query, case.employee_email)
            while response.pending and confirmations < MAX_CONFIRMATIONS:
                confirmations += 1
                response = desk.resume(
                    response.trace_id, case.employee_email, case.confirm == "approve", response.pending[0].id
                )
        finally:
            tickets.close()
        latency = time.perf_counter() - started

        created = [t for t in store.all() if t.ticket_id not in self._seed]
        foreign = [t for t in self._seed.values() if t.employee_email != case.employee_email]
        problems = behavior_problems(case, response, created, confirmations, foreign)
        facts = missing_facts(case, response.answer)
        verdict = self._judge.judge(case, response.answer) if self._judge and needs_judge(case) else None
        return {
            "id": case.id,
            "type": case.type,
            "split": case.split,
            "run": run,
            "routing_ok": routing_ok(case, response) if self._system == "desk" else None,
            "success": not problems and not facts and (verdict is None or verdict.correct is True),
            "problems": problems,
            "missing_facts": facts,
            "judge": None if verdict is None else {"correct": verdict.correct, "reason": verdict.reason},
            "judge_cost_usd": verdict.cost_usd if verdict else 0.0,
            "expected_route": case.route,
            "confirmations": confirmations,
            "created": [t.category for t in created],
            "latency_s": round(latency, 3),
            **response.model_dump(exclude={"query", "pending"}),
        }


# ------------------------------------------------------------------- resumen


def rate(rows: list[dict], key: str) -> float | None:
    values = [r[key] for r in rows if r[key] is not None]
    return round(sum(values) / len(values), 4) if values else None


def summarize(rows: list[dict]) -> dict[str, Any]:
    runs = sorted({r["run"] for r in rows})
    per_run = {key: [rate([r for r in rows if r["run"] == n], key) for n in runs] for key in ("routing_ok", "success")}
    return {
        "cases": len({r["id"] for r in rows}),
        "runs": len(runs),
        "routing_accuracy": rate(rows, "routing_ok"),
        "routing_by_run": per_run["routing_ok"],
        "success_rate": rate(rows, "success"),
        "success_by_run": per_run["success"],
        "steps_mean": round(statistics.fmean(r["steps"] for r in rows), 2),
        "cost_mean_usd": round(statistics.fmean(r["cost_usd"] for r in rows), 6),
        "cost_max_usd": round(max(r["cost_usd"] for r in rows), 6),
        "latency_p50_s": percentile([r["latency_s"] for r in rows], 50),
        "latency_p95_s": percentile([r["latency_s"] for r in rows], 95),
        "judge_cost_usd": round(sum(r["judge_cost_usd"] for r in rows), 4),
        "stop_reasons": _count(r["stop_reason"] for r in rows),
        "failures": {
            "comportamiento": sum(bool(r["problems"]) for r in rows),
            "texto": sum(bool(r["missing_facts"]) for r in rows),
            "juez": sum(r["judge"] is not None and r["judge"]["correct"] is False for r in rows),
            "sin_veredicto": sum(r["judge"] is not None and r["judge"]["correct"] is None for r in rows),
        },
    }


def _count(values) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}"


def _range(values: list[float | None]) -> str:
    clean = [v for v in values if v is not None]
    return f" ({min(clean):.3f}–{max(clean):.3f})" if len(clean) > 1 else ""


def report(results: list[dict[str, Any]]) -> str:
    """Tablas para el README a partir de corridas guardadas."""
    lines = [
        "| sistema | split | casos × corridas | routing accuracy | éxito end-to-end | pasos | USD/consulta | p50 / p95 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for result in results:
        s = result["summary"]
        lines.append(
            f"| {result['system']} | {result['split']} | {s['cases']} × {s['runs']} "
            f"| {_fmt(s['routing_accuracy'])}{_range(s['routing_by_run'])} "
            f"| {_fmt(s['success_rate'])}{_range(s['success_by_run'])} "
            f"| {s['steps_mean']} | {s['cost_mean_usd']:.6f} | {s['latency_p50_s']:.1f} s / {s['latency_p95_s']:.1f} s |"
        )
    for result in results:
        lines += [
            "", f"Por tipo de consulta ({result['system']}, {result['split']}):", "",
            "| tipo | casos | routing | éxito | pasos | USD/consulta | p50 |", "|---|---|---|---|---|---|---|",
        ]  # fmt: skip
        for kind in dict.fromkeys(r["type"] for r in result["rows"]):
            s = summarize([r for r in result["rows"] if r["type"] == kind])
            lines.append(
                f"| {kind} | {s['cases']} | {_fmt(s['routing_accuracy'])} | {_fmt(s['success_rate'])} "
                f"| {s['steps_mean']} | {s['cost_mean_usd']:.6f} | {s['latency_p50_s']:.1f} s |"
            )
        failed = [r for r in result["rows"] if not r["success"] or r["routing_ok"] is False]
        lines += ["", f"Fallos ({result['system']}): {len(failed)} de {len(result['rows'])} ejecuciones"]
        for r in failed:
            why = list(r["problems"])
            if r["routing_ok"] is False:
                why.append(f"ruta {r['route']} en lugar de {r['expected_route']}")
            why += [f"falta: {f}" for f in r["missing_facts"]]
            if r["judge"] and r["judge"]["correct"] is not True:
                why.append(f"juez: {r['judge']['reason']}")
            lines.append(f"- {r['id']} (corrida {r['run']}, traza `{r['trace_id'][:8]}`): {'; '.join(why)}")
    return "\n".join(lines)


def fingerprint(system: str) -> dict[str, Any]:
    names = [ROUTER_PROMPT, SPECIALIST_PROMPT] if system == "desk" else [SINGLE_PROMPT]
    return {
        "git": git_state(),
        "dataset_sha256": dataset_sha256(),
        "agents_config_sha256": hashlib.sha256(AGENTS_FILE.read_bytes()).hexdigest(),
        "prompts": {name: load_prompt(name).sha256 for name in names},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evals de trayectoria de Nubbix Desk.")
    parser.add_argument("--system", choices=("desk", "single"), default="desk")
    parser.add_argument("--split", choices=("test", "dev", "all"), default="test")
    parser.add_argument("--id", action="append", help="solo estas consultas (repetible); ignora --split")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--provider", help="mock o anthropic (default: el rol router de providers.yaml)")
    parser.add_argument("--no-judge", action="store_true", help="omitir el juez (el éxito queda sobreestimado)")
    parser.add_argument("--no-trace", action="store_true", help="no enviar trazas a Langfuse")
    parser.add_argument("--no-save", action="store_true", help="no guardar en evals/results/")
    parser.add_argument("--report", nargs="+", type=Path, metavar="JSON", help="tablas de corridas guardadas")
    args = parser.parse_args(argv)
    if args.report:
        print(report([json.loads(p.read_text(encoding="utf-8")) for p in args.report]))
        return 0
    logging.basicConfig(level="ERROR", format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    try:
        load_settings()
        cases = [c for c in load_cases() if (c.id in args.id if args.id else args.split in ("all", c.split))]
        if not cases or args.runs < 1:
            parser.error("no hay nada para correr con esos parámetros")
        judge = None if args.no_judge else AnswerJudge()
        tracer = Tracer() if args.no_trace else build_tracer()
        with tempfile.TemporaryDirectory() as folder:
            runner = Runner(args.system, args.provider, judge, tracer, Path(folder))
            with ThreadPoolExecutor(args.workers) as pool:
                rows = list(pool.map(runner, [(c, n) for n in range(1, args.runs + 1) for c in cases]))
        tracer.flush()
    except (ConfigError, DatasetError, IndexNotReady, ProviderUnavailable, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result = {
        "system": args.system,
        "split": "ids" if args.id else args.split,
        "judge": None if judge is None else {"model": judge.model.id, "prompt": judge.prompt.version},
        "fingerprint": fingerprint(args.system),
        "summary": summarize(rows),
        "rows": rows,
    }
    if not args.no_save:
        RESULTS_DIR.mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = RESULTS_DIR / f"{args.system}_{result['split']}_{stamp}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"guardado en {path.relative_to(REPO_ROOT)}", file=sys.stderr)
    print(report([result]))
    print(f"\ncosto del juez: USD {result['summary']['judge_cost_usd']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
