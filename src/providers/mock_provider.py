"""Proveedor determinista para probar el pipeline sin claves ni red.

No es un LLM: arma una respuesta extractiva con la oración del primer fragmento que
más palabras comparte con la pregunta, y la cita. Si ningún fragmento comparte
palabras informativas, devuelve el texto de rechazo del prompt. Sirve para verificar
la instalación y el contrato; no se usa para medir calidad de generación.
"""

from __future__ import annotations

import json
import math
import re

from src.lexical import tokenize
from src.providers.base import ChatResponse, LLMProvider, LLMResponse, Message, ToolCall, ToolSpec

QUESTION = re.compile(r"<pregunta>\s*(.*?)\s*</pregunta>", re.DOTALL)
FRAGMENT = re.compile(r'<fragmento id="([^"]+)"[^>]*>\s*(.*?)\s*</fragmento>', re.DOTALL)
REFUSAL = re.compile(r"respondé exactamente con este texto y\s+nada más, sin citas:\s*\n\s*(.+?)\n", re.DOTALL)
TICKET_ID = re.compile(r"TICK-\w+")
CREATE = re.compile(r"\b(cre|abr|gener|carg)\w*\b.*\bticket\b", re.IGNORECASE | re.DOTALL)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


ROUTER_KEYWORDS = {
    "HR": "vacaciones licencia enfermedad cumpleaños prepaga feriado estipendio",
    "IT": "ticket tick notebook contraseña clave vpn acceso mfa mail github",
    "Finance": "gastos rendición reintegro sueldo bono factura compra",
}


class MockProvider(LLMProvider):
    name = "mock"

    def complete(
        self,
        system: str,
        user: str,
        *,
        model: str,
        temperature: float | None,
        max_tokens: int,
        timeout_s: float,
        effort: str | None = None,
    ) -> LLMResponse:
        text = self._route(user) if '"routes"' in system else self._answer(system, user)
        return LLMResponse(
            text=text,
            prompt_tokens=math.ceil(len(system + user) / 4),
            completion_tokens=math.ceil(len(text) / 4),
            token_source="estimated",
        )

    @staticmethod
    def _route(user: str) -> str:
        """Router por palabras clave: solo prueba la instalación, no mide routing."""
        match = QUESTION.search(user)
        words = set(tokenize(match.group(1) if match else user))
        routes = [
            {"domain": domain, "task": "Resolvé tu parte de la consulta."}
            for domain, keywords in ROUTER_KEYWORDS.items()
            if words & set(tokenize(keywords))
        ]
        return json.dumps({"routes": routes}, ensure_ascii=False)

    def chat(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        *,
        model: str,
        temperature: float | None,
        max_tokens: int,
        timeout_s: float,
        effort: str | None = None,
    ) -> ChatResponse:
        """Trayectoria fija: buscar una vez y responder con lo encontrado."""
        user = str(messages[0]["content"])
        results = [r["content"] for m in messages if m["role"] == "tool" for r in m["results"]]
        match = QUESTION.search(user)
        question = match.group(1) if match else user
        text, calls = "", []
        names = {t.name for t in tools}
        ticket = TICKET_ID.search(question)
        if "get_ticket_status" in names and ticket and not results:
            calls = [ToolCall("mock_1", "get_ticket_status", {"ticket_id": ticket[0]})]
        elif "create_ticket" in names and CREATE.search(question) and not results:
            calls = [ToolCall("mock_1", "create_ticket", {"description": question})]
        elif results and (ticket or CREATE.search(question)):
            text = results[-1]
        elif not results and any(t.name == "search_knowledge" for t in tools):
            calls = [ToolCall("mock_1", "search_knowledge", {"query": question})]
        else:
            text = self._answer(system, "\n".join([user, *results]))
        return ChatResponse(
            text=text,
            tool_calls=calls,
            truncated=False,
            prompt_tokens=math.ceil(len(system + user + "".join(results)) / 4),
            completion_tokens=math.ceil(len(text) / 4),
            token_source="estimated",
            message={"role": "assistant", "content": text or "(uso de herramienta)"},
        )

    @staticmethod
    def _answer(system: str, user: str) -> str:
        match = QUESTION.search(user)
        question = set(tokenize(match.group(1) if match else user))
        refusal = REFUSAL.search(system)
        refusal_text = refusal.group(1).strip() if refusal else "No encontré esa información."

        best: tuple[int, str, str] | None = None
        for chunk_id, content in FRAGMENT.findall(user):
            for sentence in SENTENCE.split(content):
                sentence = sentence.strip(" -")
                if not sentence or sentence.startswith("#"):
                    continue
                overlap = len(question & set(tokenize(sentence)))
                if overlap and (best is None or overlap > best[0]):
                    best = (overlap, sentence, chunk_id)
        if best is None:
            return refusal_text
        _, sentence, chunk_id = best
        sentence = sentence.rstrip(".")
        return f"Según la documentación, {sentence[0].lower()}{sentence[1:]} [{chunk_id}]."
