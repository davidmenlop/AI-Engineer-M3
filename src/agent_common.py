"""Piezas que comparten el loop a mano y el grafo: mismas reglas, distinto control de flujo."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

from src.citations import extract_citations, unknown_citations
from src.config import AgentLimits
from src.providers.base import ToolCall

logger = logging.getLogger("agent")
FALLBACK_ANSWER = (
    "No pude completar tu consulta de forma confiable. "
    "Probá reformularla o escribí directamente a People, IT o Finance."
)
TICKET_ID = re.compile(r"TICK-[A-Z0-9]{6}")
REPEATED_CALL = "Ya hiciste esta misma llamada. Usá el resultado anterior o cambiá los argumentos."


class Stop(Exception):
    """Corte del loop. Lleva el stop_reason y, si terminó bien, la respuesta."""

    def __init__(self, reason: str, answer: str | None = None, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.answer = answer
        self.detail = detail


def retry_transient(
    action: Callable[[], Any],
    transient: type[Exception],
    limits: AgentLimits,
    *,
    sleep: Callable[[float], None],
    check_time: Callable[[], None],
) -> Any:
    """Reintenta solo errores transitorios, con espera creciente y sin pasar el tiempo máximo."""
    for attempt in range(limits.max_retries + 1):
        try:
            return action()
        except transient as exc:
            if attempt == limits.max_retries:
                raise
            logger.warning("error transitorio (intento %d): %s", attempt + 1, exc)
            sleep(limits.retry_backoff_s * 2**attempt)
            check_time()


def call_signature(call: ToolCall) -> str:
    return f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"


def tool_result(call: ToolCall, content: str, is_error: bool) -> dict[str, Any]:
    return {"tool_call_id": call.id, "content": content, "is_error": is_error}


def invented_tickets(answer: str, messages: list[dict[str, Any]]) -> list[str]:
    """Ids de ticket en la respuesta que no salieron de la consulta ni de una tool."""
    seen = json.dumps([m for m in messages if m["role"] != "assistant"], ensure_ascii=False).upper()
    return [t for t in dict.fromkeys(TICKET_ID.findall(answer)) if t not in seen]


def answer_problem(answer: str, citable: list[str], *, needs_citation: bool = True) -> str | None:
    """Por qué la respuesta final no es aceptable, o None."""
    if not answer:
        return "está vacía."
    cited = extract_citations(answer)
    unknown = unknown_citations(cited, citable)
    if unknown:
        return f"citaste ids que no recuperaste: {unknown}. Ids válidos: {citable}."
    if needs_citation and citable and not cited:
        return "no tiene citas. Citá cada fragmento usado, o devolvé el texto fijo si no contienen la respuesta."
    return None


def correction_message(problem: str) -> dict[str, Any]:
    return {"role": "user", "content": f"Tu respuesta no cumplió las reglas: {problem}\nRespondé de nuevo corrigiendo eso."}
