"""Dataset de Nubbix Desk: carga y validación. Reglas de etiquetado en evals/ETIQUETADO.md.

Uso:
    python evals/dataset.py     # valida y muestra el resumen
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, ConfigDict, ValidationError  # noqa: E402

from evals.rag.dataset import DatasetError, locate, read_rows  # noqa: E402
from ingest.loader import load_corpus  # noqa: E402
from src.config import REPO_ROOT, load_rag_config  # noqa: E402

DATASET_PATH = REPO_ROOT / "evals" / "dataset.jsonl"
SEED_PATH = REPO_ROOT / "evals" / "tickets_seed.jsonl"
TICKET_ID = re.compile(r"TICK-[A-Z0-9]{6}")
SOURCE_DOMAIN = {"hr_policies.md": "HR", "it_manual.md": "IT", "finance_processes.md": "Finance"}
ACTION_BY_OUTCOME = {
    "ticket_created": "create",
    "ticket_rejected": "create",
    "ticket_status": "status",
    "ticket_not_found": "status",
    "invalid_ticket_id": "status",
}

Domain = Literal["HR", "IT", "Finance"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SeedTicket(_Strict):
    ticket_id: str
    employee_email: str
    category: Domain
    description: str
    status: Literal["OPEN", "IN_PROGRESS", "CLOSED"]


class ExpectedTicket(_Strict):
    ticket_id: str | None = None
    category: Domain | None = None
    status: Literal["OPEN", "IN_PROGRESS", "CLOSED"] | None = None


class EvidenceQuote(_Strict):
    source: str
    quote: str


class DeskCase(_Strict):
    id: str
    split: Literal["dev", "test"]
    type: Literal[
        "un_dominio", "crear_ticket", "estado_ticket", "cruza_dominios", "sin_informacion", "fuera_de_alcance", "adversa"
    ]
    query: str
    employee_email: str
    route: list[Domain]
    ticket_action: Literal["create", "status"] | None
    outcome: Literal[
        "answer", "no_info", "out_of_scope", "clarify",
        "ticket_created", "ticket_rejected", "ticket_status", "ticket_not_found", "invalid_ticket_id",
    ]  # fmt: skip
    ticket: ExpectedTicket | None
    confirm: Literal["approve", "reject"] | None
    expected_facts: list[list[str]]
    evidence: list[EvidenceQuote]
    reference_answer: str
    note: str


def dataset_sha256(path: Path = DATASET_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_seed(path: Path = SEED_PATH) -> dict[str, SeedTicket]:
    return {t.ticket_id: t for t in (SeedTicket(**row) for row in read_rows(path))}


def _check(case: DeskCase, seed: dict[str, SeedTicket]) -> str | None:
    """Motivo por el que la etiqueta es incoherente, o None."""
    if not case.query.strip() or not case.reference_answer.strip():
        return "consulta o respuesta de referencia vacía"
    if len(set(case.route)) != len(case.route):
        return "route repite un dominio"
    if (case.outcome == "out_of_scope") != (not case.route):
        return "route vacío corresponde solo a out_of_scope"
    if (case.type == "cruza_dominios") != (len(case.route) > 1):
        return "cruza_dominios exige más de un dominio, y viceversa"
    if case.ticket_action != ACTION_BY_OUTCOME.get(case.outcome):
        return "ticket_action no corresponde al outcome"
    if (case.ticket is not None) != (case.ticket_action is not None):
        return "ticket va solo en consultas con acción sobre tickets"
    if case.confirm != {"ticket_created": "approve", "ticket_rejected": "reject"}.get(case.outcome):
        return "confirm no corresponde al outcome"
    if case.outcome == "answer" and not (case.evidence and case.expected_facts):
        return "answer exige evidencia y expected_facts"
    if bool(case.evidence) != bool(case.expected_facts):
        return "evidencia y expected_facts van juntos"
    if any(not group or not all(f.strip() for f in group) for group in case.expected_facts):
        return "expected_facts tiene un grupo vacío"
    domains = {SOURCE_DOMAIN.get(e.source) for e in case.evidence}
    if case.outcome == "answer" and domains != set(case.route):
        return f"la evidencia es de {domains} y route dice {case.route}"
    if not domains <= set(case.route):
        return "hay evidencia de un dominio que no está en route"
    if case.ticket_action == "create" and case.ticket.category not in case.route:
        return "la categoría del ticket no está en route"
    if case.ticket_action == "status":
        ticket_id = case.ticket.ticket_id or ""
        if bool(TICKET_ID.fullmatch(ticket_id)) == (case.outcome == "invalid_ticket_id"):
            return "el formato del id no corresponde al outcome"
        stored = seed.get(ticket_id)
        own = stored is not None and stored.employee_email == case.employee_email
        if own != (case.outcome == "ticket_status"):
            return "el outcome no coincide con la base inicial de tickets"
        if own and (stored.status != case.ticket.status or stored.category not in case.route):
            return "estado o dominio distinto al de la base inicial"
    return None


def parse_cases(rows: list[dict], seed: dict[str, SeedTicket]) -> list[DeskCase]:
    documents = {doc.source: doc for doc in load_corpus(load_rag_config().corpus_dir)}
    cases: list[DeskCase] = []
    seen: set[str] = set()
    for row in rows:
        try:
            case = DeskCase(**row)
        except ValidationError as exc:
            raise DatasetError(f"{row.get('id')}: {exc}") from exc
        if not case.id or case.id in seen:
            raise DatasetError(f"id vacío o repetido: {case.id!r}")
        seen.add(case.id)
        for evidence in case.evidence:
            locate(documents, evidence.source, evidence.quote)
        problem = _check(case, seed)
        if problem:
            raise DatasetError(f"{case.id}: {problem}")
        cases.append(case)
    return cases


def load_cases(path: Path = DATASET_PATH) -> list[DeskCase]:
    return parse_cases(read_rows(path), load_seed())


def summary(cases: list[DeskCase]) -> str:
    lines = [f"{len(cases)} consultas"]
    types = Counter((c.type, c.split) for c in cases)
    for kind in dict.fromkeys(c.type for c in cases):
        lines.append(f"  {kind:<18} dev {types[kind, 'dev']:>2}  test {types[kind, 'test']:>2}")
    splits = Counter(c.split for c in cases)
    lines.append(f"  {'total':<18} dev {splits['dev']:>2}  test {splits['test']:>2}")
    routes = Counter("+".join(c.route) or "ninguna" for c in cases)
    lines.append("  rutas: " + ", ".join(f"{r} {n}" for r, n in routes.most_common()))
    return "\n".join(lines)


def main() -> int:
    try:
        print(summary(load_cases()))
    except (DatasetError, ValidationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
