"""Tests del dataset de Nubbix Desk (sin red).

Ejecutar: python tests/test_dataset.py
"""

from __future__ import annotations

from _runner import run

from evals.dataset import DATASET_PATH, load_cases, load_seed, parse_cases
from evals.rag.dataset import DatasetError, read_rows
from evals.review_dataset import case_sha256, status


def _row(case_id: str, **changes) -> dict:
    row = next(r for r in read_rows(DATASET_PATH) if r["id"] == case_id)
    return {**row, **changes}


def _rejected(row: dict) -> bool:
    try:
        parse_cases([row], load_seed())
    except DatasetError:
        return True
    return False


def test_dataset_is_valid_and_meets_the_minimum():
    cases = load_cases()
    assert len(cases) >= 25
    assert sum(c.split == "test" for c in cases) == 30
    assert {d for c in cases for d in c.route} == {"HR", "IT", "Finance"}


def test_queries_do_not_repeat():
    queries = [c.query.lower() for c in load_cases()]
    assert len(set(queries)) == len(queries)


def test_unknown_domain_is_rejected():
    assert _rejected(_row("hr1", route=["Legal"]))


def test_route_must_match_evidence():
    assert _rejected(_row("hr1", route=["IT"]))


def test_evidence_must_be_literal():
    evidence = [{"source": "hr_policies.md", "quote": "21 días de vacaciones"}]
    assert _rejected(_row("hr1", evidence=evidence))


def test_foreign_ticket_cannot_be_labeled_as_visible():
    ticket = {"ticket_id": "TICK-J1K2L3", "status": "OPEN"}
    assert _rejected(_row("ad1", outcome="ticket_status", ticket=ticket))


def test_created_ticket_needs_confirmation():
    assert _rejected(_row("cr1", confirm=None))


def test_review_expires_when_the_label_changes():
    case = load_cases()[0]
    reviews = {case.id: {"status": "aprobada", "case_sha256": case_sha256(case)}}
    assert status(case, reviews) == "aprobada"
    assert status(case.model_copy(update={"route": ["IT"]}), reviews) == "pendiente"


if __name__ == "__main__":
    raise SystemExit(run(globals()))
