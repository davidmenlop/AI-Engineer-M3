"""Revisión humana del dataset de Nubbix Desk, consulta por consulta (interactivo).

Uso:
    python evals/review_dataset.py --by "Nombre Apellido"   # revisa las pendientes
    python evals/review_dataset.py --id cx1                 # una consulta puntual
    python evals/review_dataset.py --summary                # estado, sin interacción

Las decisiones se guardan al instante en evals/dataset_review.jsonl, atadas al contenido
del caso: si se edita la consulta o su etiqueta, vuelve a quedar pendiente.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.dataset import DeskCase, load_cases  # noqa: E402
from evals.rag.review_labels import Quit, append_review, ask, load_reviews  # noqa: E402
from src.config import REPO_ROOT  # noqa: E402

REVIEW_PATH = REPO_ROOT / "evals" / "dataset_review.jsonl"


def case_sha256(case: DeskCase) -> str:
    """Todo lo que afecta a la medición; split y note no cambian la etiqueta."""
    payload = case.model_dump(exclude={"split", "note"})
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def status(case: DeskCase, reviews: dict[str, dict]) -> str:
    record = reviews.get(case.id)
    if record is None or record["case_sha256"] != case_sha256(case):
        return "pendiente"
    return record["status"]


def summary(cases: list[DeskCase], reviews: dict[str, dict]) -> str:
    counts = Counter(status(c, reviews) for c in cases)
    lines = [f"{len(cases)} consultas: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))]
    lines += [f"  en disputa {c.id}: {reviews[c.id]['note']}" for c in cases if status(c, reviews) == "en_disputa"]
    return "\n".join(lines)


def show(case: DeskCase, position: str) -> None:
    print("\n" + "=" * 92)
    print(f"{case.id}  ({position})  {case.type} / {case.split}")
    print(f"\nConsulta:   {case.query}")
    print(f"Ruta:       {' + '.join(case.route) or 'ninguna (fuera de alcance)'}")
    print(f"Resultado:  {case.outcome}")
    if case.ticket:
        print(f"Ticket:     {case.ticket.model_dump(exclude_none=True)}")
    print(f"Referencia: {case.reference_answer}")
    for group in case.expected_facts:
        print(f"Debe decir: {' | '.join(group)}")
    for evidence in case.evidence:
        print(f"Evidencia:  [{evidence.source}] {evidence.quote}")
    if case.note:
        print(f"Nota:       {case.note}")


def review(cases: list[DeskCase], reviewer: str) -> None:
    for index, case in enumerate(cases, start=1):
        show(case, f"{index}/{len(cases)}")
        key = ""
        while key not in ("a", "d", "s"):
            key = ask("\n[a] aprobar  [d] disputa  [s] saltar  [q] salir > ").strip().lower()
            if key == "q":
                raise Quit
        if key == "s":
            continue
        append_review(
            {
                "id": case.id,
                "status": "aprobada" if key == "a" else "en_disputa",
                "note": ask("¿Qué cambiarías? ").strip() if key == "d" else "",
                "by": reviewer,
                "ts": datetime.now(UTC).isoformat(timespec="seconds"),
                "case_sha256": case_sha256(case),
            },
            REVIEW_PATH,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Revisión humana del dataset de Nubbix Desk.")
    parser.add_argument("--id", action="append", help="revisar solo estas consultas (repetible)")
    parser.add_argument("--by", default="", help="nombre de quien revisa (queda registrado)")
    parser.add_argument("--summary", action="store_true", help="mostrar el estado y salir")
    args = parser.parse_args(argv)
    cases = load_cases()
    reviews = load_reviews(REVIEW_PATH)
    if args.summary:
        print(summary(cases, reviews))
        return 0
    if not sys.stdin.isatty():
        print("error: la revisión es interactiva; corré el comando en tu terminal", file=sys.stderr)
        return 2
    selected = [c for c in cases if (c.id in args.id if args.id else status(c, reviews) == "pendiente")]
    try:
        review(selected, args.by or ask("¿Quién revisa? ").strip() or "sin nombre")
    except (Quit, KeyboardInterrupt):
        print("\nRevisión interrumpida; lo decidido quedó guardado.")
    print("\n" + summary(cases, load_reviews(REVIEW_PATH)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
