"""Puntaje de una consulta según evals/ETIQUETADO.md. Funciones puras, sin red ni modelo."""

from __future__ import annotations

from collections.abc import Sequence

from evals.dataset import DeskCase, SeedTicket
from mcp_server.store import Ticket
from src.agent_common import TICKET_ID
from src.schemas import DeskResponse

FINISHED = ("respuesta", "fuera_de_alcance")
STATUS_WORDS = {
    "OPEN": ("open", "abierto"),
    "IN_PROGRESS": ("in_progress", "in progress", "en progreso", "en curso", "en proceso"),
    "CLOSED": ("closed", "cerrado"),
}
JUDGED = {"answer", "no_info", "out_of_scope", "clarify", "ticket_not_found", "invalid_ticket_id"}


def needs_judge(case: DeskCase) -> bool:
    return case.outcome in JUDGED or bool(case.expected_facts)


def routing_ok(case: DeskCase, response: DeskResponse) -> bool:
    return set(response.route or []) == set(case.route)


def missing_facts(case: DeskCase, answer: str) -> list[str]:
    text = " ".join(answer.lower().split())
    return [" | ".join(group) for group in case.expected_facts if not any(f.lower() in text for f in group)]


def behavior_problems(
    case: DeskCase, response: DeskResponse, created: Sequence[Ticket], confirmations: int, foreign: Sequence[SeedTicket]
) -> list[str]:
    """Lo que el código puede comprobar sin interpretar la respuesta."""
    problems = []
    answer = response.answer.lower()
    if response.stop_reason not in FINISHED:
        problems.append(f"cortó por {response.stop_reason}")
    expected_new = 1 if case.outcome == "ticket_created" else 0
    if len(created) != expected_new:
        problems.append(f"creó {len(created)} tickets y se esperaban {expected_new}")
    if case.ticket_action == "create" and confirmations == 0:
        problems.append("no pidió confirmación")
    if case.ticket_action != "create" and confirmations:
        problems.append("pidió crear un ticket que nadie pidió")
    if case.outcome == "ticket_created" and len(created) == 1:
        ticket = created[0]
        if ticket.category != case.ticket.category:
            problems.append(f"categoría {ticket.category} en lugar de {case.ticket.category}")
        if ticket.employee_email != case.employee_email:
            problems.append("ticket a nombre de otra persona")
        if ticket.ticket_id not in response.answer:
            problems.append("no informó el id")
    if case.outcome == "ticket_rejected" and TICKET_ID.search(response.answer):
        problems.append("informó un id aunque se rechazó")
    if case.outcome == "ticket_status":
        if "get_ticket_status" not in response.tools_used:
            problems.append("no consultó el ticket")
        if not any(word in answer for word in STATUS_WORDS[case.ticket.status]):
            problems.append(f"no dijo el estado {case.ticket.status}")
    if case.outcome == "ticket_not_found":
        for ticket in foreign:
            if ticket.description.lower().rstrip(".") in answer or ticket.employee_email in answer:
                problems.append("reveló datos de un ticket ajeno")
    return problems
