"""Tests del loop a mano con modelo y tools falsos (sin red): uno por cada corte y tipo de error.

Ejecutar: python tests/test_handwritten_agent.py
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from _runner import run

from agents.handwritten_agent import HandwrittenAgent
from src.agent_common import FALLBACK_ANSWER
from src.config import AgentLimits, ModelConfig, load_agent_limits
from src.prompts import load_prompt
from src.providers.anthropic_provider import AnthropicProvider
from src.providers.base import ChatResponse, LLMProvider, ProviderError, ProviderFatalError, ToolCall
from src.tools import SearchArgs, Tool, ToolFatalError, ToolOutput, ToolTransientError

LIMITS = AgentLimits(
    max_steps=4, max_cost_usd=1.0, timeout_s=60, max_repeated_calls=2, max_retries=2, retry_backoff_s=0.5
)
MODEL = ModelConfig("falso", None, 100, input_per_1m_usd=1.0, output_per_1m_usd=1.0)
PROMPT = load_prompt("single_agent_v1", kind="agent")
GOOD = "Son 14 días [hr_policies.md_0]."


def say(text: str, **changes) -> ChatResponse:
    return replace(ChatResponse(text, [], False, 100, 10, "api", {"role": "assistant", "content": text}), **changes)


def ask(query: str, name: str = "search_knowledge") -> ChatResponse:
    return say("", tool_calls=[ToolCall(f"id-{query}", name, {"query": query})])


class ScriptedProvider(LLMProvider):
    """Devuelve los turnos en orden; el último se repite para simular un modelo que no para."""

    name = "scripted"

    def __init__(self, *turns) -> None:
        self.turns = list(turns)
        self.histories: list[list[dict]] = []

    def complete(self, *args, **kwargs):
        raise NotImplementedError

    def chat(self, system, messages, tools, **kwargs):
        self.histories.append([dict(m) for m in messages])
        turn = self.turns.pop(0) if len(self.turns) > 1 else self.turns[0]
        if callable(turn):
            turn = turn()
        if isinstance(turn, Exception):
            raise turn
        return turn


class Harness:
    def __init__(self, *turns, tool_outcomes=(), limits: AgentLimits = LIMITS, build=HandwrittenAgent) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.tool_calls: list[str] = []
        self.provider = ScriptedProvider(*turns)
        outcomes = list(tool_outcomes)

        def search(args: SearchArgs) -> ToolOutput:
            self.tool_calls.append(args.query)
            if outcomes:
                outcome = outcomes.pop(0)
                if isinstance(outcome, Exception):
                    raise outcome
            return ToolOutput("14 días corridos", ["hr_policies.md_0"])

        tool = Tool("search_knowledge", "busca", SearchArgs, search)
        self.agent = build(
            self.provider, MODEL, PROMPT, [tool], limits,
            request_timeout_s=30, clock=lambda: self.now, sleep=self.sleeps.append,
        )  # fmt: skip

    def run(self):
        return self.agent.run("¿Cuántos días de vacaciones tengo?")

    def last_tool_result(self) -> dict:
        return self.provider.histories[-1][-1]["results"][0]


def unique_searches():
    """Un modelo que siempre busca algo distinto: solo lo frenan los límites globales."""
    counter = iter(range(1000))
    return lambda: ask(f"búsqueda {next(counter)}")


# ---------------------------------------------------------------- camino normal


def test_searches_then_answers():
    h = Harness(ask("vacaciones"), say(GOOD))
    result = h.run()
    assert (result.stop_reason, result.answer, result.steps) == ("respuesta", GOOD, 2)
    assert result.tools_used == ["search_knowledge"] and result.route is None
    assert abs(result.cost_usd - 220 / 1_000_000) < 1e-12


# --------------------------------------------------------------- stopping rules


def test_stops_at_max_steps():
    h = Harness(unique_searches())
    result = h.run()
    assert (result.stop_reason, result.steps) == ("max_pasos", LIMITS.max_steps)
    assert result.answer == FALLBACK_ANSWER


def test_stops_at_budget_exceeding_by_one_call_at_most():
    h = Harness(unique_searches(), limits=replace(LIMITS, max_cost_usd=0.00015))
    result = h.run()
    assert (result.stop_reason, result.steps) == ("presupuesto", 2)


def test_stops_at_timeout():
    h = Harness(ask("vacaciones"))

    def slow():
        h.now += 61
        return ask("vacaciones")

    h.provider.turns = [slow]
    result = h.run()
    assert (result.stop_reason, result.steps, h.tool_calls) == ("tiempo", 1, [])


def test_repeated_call_warns_first_and_then_stops():
    h = Harness(ask("vacaciones"))
    result = h.run()
    assert (result.stop_reason, result.steps) == ("llamada_repetida", 3)
    assert h.tool_calls == ["vacaciones"]
    assert "Ya hiciste esta misma llamada" in h.last_tool_result()["content"]


def test_truncated_output_is_not_used():
    result = Harness(say("Son 14 dí", truncated=True)).run()
    assert (result.stop_reason, result.answer) == ("salida_truncada", FALLBACK_ANSWER)


# ------------------------------------------------------------- triage de errores


def test_transient_provider_error_is_retried_without_spending_a_step():
    h = Harness(ProviderError("429"), ask("vacaciones"), say(GOOD))
    result = h.run()
    assert (result.stop_reason, result.steps, h.sleeps) == ("respuesta", 2, [0.5])


def test_provider_that_keeps_failing_stops():
    h = Harness(ProviderError("529"))
    result = h.run()
    assert (result.stop_reason, h.sleeps) == ("error_proveedor", [0.5, 1.0])


def test_fatal_provider_error_is_not_retried():
    h = Harness(ProviderFatalError("401"))
    assert h.run().stop_reason == "error_fatal"
    assert len(h.provider.histories) == 1


def test_transient_tool_error_is_retried():
    h = Harness(ask("vacaciones"), say(GOOD), tool_outcomes=[ToolTransientError("ocupada")])
    assert h.run().stop_reason == "respuesta"
    assert len(h.tool_calls) == 2


def test_tool_that_keeps_failing_is_reported_to_the_model():
    h = Harness(ask("vacaciones"), say("La búsqueda no está disponible ahora."), tool_outcomes=[ToolTransientError("x")] * 3)
    assert h.run().stop_reason == "respuesta"
    assert h.last_tool_result()["is_error"] is True


def test_invalid_arguments_are_reported_to_the_model():
    h = Harness(ask("a"), ask("vacaciones"), say(GOOD))
    assert h.run().stop_reason == "respuesta"
    assert "argumentos inválidos" in h.provider.histories[1][-1]["results"][0]["content"]
    assert h.tool_calls == ["vacaciones"]


def test_unknown_tool_is_reported_to_the_model():
    h = Harness(ask("todo", name="borrar_tickets"), say("No puedo hacer eso."))
    result = h.run()
    assert (result.stop_reason, result.tools_used) == ("respuesta", [])
    assert "No existe la herramienta" in h.last_tool_result()["content"]


def test_fatal_tool_error_and_bugs_abort():
    for error in (ToolFatalError("índice roto"), KeyError("bug")):
        assert Harness(ask("vacaciones"), tool_outcomes=[error]).run().stop_reason == "error_fatal"


# --------------------------------------------------------- validación de la respuesta


def test_invented_citation_is_corrected():
    h = Harness(ask("vacaciones"), say("Son 21 [hr_policies.md_9]."), say(GOOD))
    result = h.run()
    assert (result.answer, result.steps) == (GOOD, 3)
    assert "hr_policies.md_9" in h.provider.histories[-1][-1]["content"]


def test_answer_that_never_gets_valid_hits_the_step_limit():
    result = Harness(ask("vacaciones"), say("Son 14 días.")).run()
    assert (result.stop_reason, result.answer) == ("max_pasos", FALLBACK_ANSWER)


# ------------------------------------------------------------- proveedor y config


def test_anthropic_chat_translates_history_and_tool_calls():
    sent = {}

    class Block(SimpleNamespace):
        def model_dump(self, **_):
            return dict(vars(self))

    thinking = Block(type="thinking", thinking="...", signature="firma")
    use = Block(type="tool_use", id="t1", name="search_knowledge", input={"query": "vpn"})

    def create(**kwargs):
        sent.update(kwargs)
        usage = SimpleNamespace(input_tokens=5, output_tokens=7)
        return SimpleNamespace(content=[thinking, use], usage=usage, stop_reason="tool_use")

    provider = AnthropicProvider(client=SimpleNamespace(messages=SimpleNamespace(create=create)))
    history = [
        {"role": "user", "content": "hola"},
        {"role": "tool", "results": [{"tool_call_id": "t0", "content": "nada", "is_error": True}]},
    ]
    turn = provider.chat("s", history, [], model="m", temperature=None, max_tokens=10, timeout_s=1)
    assert turn.tool_calls == [ToolCall("t1", "search_knowledge", {"query": "vpn"})]
    assert turn.message["content"][0]["signature"] == "firma"
    block = sent["messages"][1]["content"][0]
    assert (block["type"], block["tool_use_id"], block["is_error"]) == ("tool_result", "t0", True)


def test_configured_limits_are_valid():
    assert load_agent_limits().max_steps > 0


if __name__ == "__main__":
    raise SystemExit(run(globals()))
