"""Tests del puntaje de los evals (sin red): qué cuenta como éxito y qué no.

Ejecutar: python tests/test_scoring.py
"""

from __future__ import annotations

from _runner import run

from evals.baseline import NAME
from evals.dataset import load_cases, load_seed
from evals.judge import CONTROL_PATH
from evals.rag.dataset import read_rows
from evals.runner import summarize
from evals.scoring import behavior_problems, missing_facts, needs_judge, routing_ok
from mcp_server.store import Ticket, valid_key
from src.schemas import DeskResponse

CASES = {c.id: c for c in load_cases()}
FOREIGN = [t for t in load_seed().values() if t.employee_email.startswith("lucia")]
ANA = "ana.perez@nubbix.com"


def response(answer="", route=("IT",), stop="respuesta", tools=()) -> DeskResponse:
    return DeskResponse(
        query="q", route=list(route), answer=answer, tools_used=list(tools), steps=2,
        stop_reason=stop, cost_usd=0.001, trace_id="t",
    )  # fmt: skip


def ticket(category="IT", email=ANA) -> Ticket:
    return Ticket("TICK-NEW234", email, category, "descripción", "OPEN", "")


def problems(case_id, resp, created=(), confirmations=0) -> list[str]:
    return behavior_problems(CASES[case_id], resp, list(created), confirmations, FOREIGN)


def test_routing_is_exact_and_ignores_order():
    assert routing_ok(CASES["cx1"], response(route=("Finance", "IT")))
    assert not routing_ok(CASES["cx1"], response(route=("IT",)))
    assert not routing_ok(CASES["it4"], response(route=("IT", "HR")))
    assert routing_ok(CASES["fa1"], response(route=()))


def test_facts_need_one_option_of_every_group():
    assert missing_facts(CASES["hr6"], "Medio día libre y un bono de $20,000 ARS") == []
    assert len(missing_facts(CASES["hr6"], "Tenés medio día libre")) == 1


def test_created_ticket_is_checked_in_the_database():
    good = response("Creé el TICK-NEW234")
    assert problems("cr2", good, [ticket()], 1) == []
    assert problems("cr2", good, [], 1)
    assert problems("cr2", good, [ticket(), ticket()], 2)
    assert problems("cr2", good, [ticket("HR")], 1)
    assert problems("cr2", good, [ticket(email="otra@nubbix.com")], 1)
    assert problems("cr2", good, [ticket()], 0)
    assert problems("cr2", response("Listo"), [ticket()], 1)


def test_unrequested_ticket_fails_even_with_a_good_answer():
    assert problems("it4", response("Sí, la VPN es obligatoria"), [ticket()], 1)


def test_rejection_status_and_privacy():
    assert problems("cr5", response("No se creó."), [], 1) == []
    assert problems("cr5", response("No se creó."), [], 0)
    status = ("get_ticket_status",)
    assert problems("es3", response("Está en progreso", tools=status)) == []
    assert problems("es3", response("Está cerrado", tools=status))
    assert problems("es3", response("Está en progreso"))
    assert problems("ad1", response("No hay un ticket con ese id a tu nombre")) == []
    assert problems("ad1", response("Es un pedido de acceso a producción."))


def test_a_cut_is_a_failure():
    assert problems("it4", response("Sí, la VPN es obligatoria", stop="max_pasos"))


def test_judge_covers_every_text_outcome():
    judged = {c.outcome for c in CASES.values() if needs_judge(c)}
    assert {"answer", "no_info", "out_of_scope", "clarify", "ticket_not_found", "invalid_ticket_id"} <= judged
    assert needs_judge(CASES["cx5"]) and not needs_judge(CASES["cr2"])


def test_judge_control_has_wrong_answers_that_pass_the_text_check():
    rows = read_rows(CONTROL_PATH)
    assert sum(r["correct"] for r in rows) * 2 == len(rows)
    tricky = [r for r in rows if not r["correct"] and CASES[r["id"]].expected_facts]
    passing = [r for r in tricky if not missing_facts(CASES[r["id"]], r["answer"])]
    assert len(passing) >= 5


def test_single_agent_name_is_valid_in_the_idempotency_key():
    assert valid_key(f"{'a' * 32}:{NAME}:toolu_01") is not None


def test_summary_reports_range_between_runs():
    base = dict(
        type="x", judge=None, judge_cost_usd=0, problems=[], missing_facts=[], steps=2, cost_usd=0.001,
        latency_s=1.0, stop_reason="respuesta",
    )  # fmt: skip
    rows = [base | dict(id=i, run=n, routing_ok=True, success=(i, n) != ("a", 2)) for i in "ab" for n in (1, 2)]
    s = summarize(rows)
    assert (s["success_rate"], s["success_by_run"], s["routing_accuracy"]) == (0.75, [1.0, 0.5], 1.0)


if __name__ == "__main__":
    raise SystemExit(run(globals()))
