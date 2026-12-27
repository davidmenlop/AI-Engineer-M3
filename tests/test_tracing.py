"""Tests de las trazas con un cliente falso (sin red).

Ejecutar: python tests/test_tracing.py
"""

from __future__ import annotations

import os
from contextlib import contextmanager

from _runner import run
from test_handwritten_agent import GOOD, Harness, ask, say

from agents.graph_agent import GraphAgent
from src.observability.tracing import LangfuseTracer, build_tracer, mask_emails
from src.providers.base import ProviderFatalError


class FakeClient:
    """Registra cada observación con su padre, como las anida Langfuse."""

    def __init__(self) -> None:
        self.spans: list[dict] = []
        self._stack: list[str] = []

    @contextmanager
    def start_as_current_observation(self, **fields):
        record = dict(fields, parent=self._stack[-1] if self._stack else None)
        self.spans.append(record)
        self._stack.append(fields["name"])

        class Span:
            def update(self, **changes):
                record.update(changes)

        try:
            yield Span()
        finally:
            self._stack.pop()


def traced(*turns) -> tuple[FakeClient, object]:
    client = FakeClient()
    harness = Harness(*turns, build=lambda *a, **k: GraphAgent(*a, tracer=LangfuseTracer(client), **k))
    return client, harness.agent.run("¿Cuántos días de vacaciones tengo?", trace_id="a" * 32)


def test_query_is_one_nested_trace():
    client, result = traced(ask("vacaciones"), say(GOOD))
    root = client.spans[0]
    assert (root["trace_context"], root["output"]) == ({"trace_id": result.trace_id}, GOOD)
    assert root["metadata"]["stop_reason"] == "respuesta"
    parents = {(s["name"], s["parent"]) for s in client.spans[1:]}
    assert {("modelo", "nubbix-desk"), ("llm", "modelo"), ("search_knowledge", "tools")} <= parents


def test_generation_costs_add_up_to_the_query_cost():
    client, result = traced(ask("vacaciones"), say(GOOD))
    costs = [s["cost_details"]["total"] for s in client.spans if s["as_type"] == "generation"]
    assert len(costs) == result.steps and abs(sum(costs) - result.cost_usd) < 1e-12


def test_failure_is_visible_in_the_trace():
    client, _ = traced(ProviderFatalError("401"))
    levels = {s["name"]: s.get("level") for s in client.spans}
    assert (levels["llm"], levels["nubbix-desk"]) == ("ERROR", "WARNING")


def test_emails_are_masked_except_public_channels():
    data = {"messages": [{"content": "soy ana.perez@nubbix.com, escribí a it@nubbix.com"}]}
    assert mask_emails(data) == {"messages": [{"content": "soy [email], escribí a it@nubbix.com"}]}


def test_without_keys_nothing_is_sent():
    names = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
    saved = {n: os.environ.pop(n, None) for n in names}
    try:
        assert build_tracer().enabled is False
    finally:
        os.environ.update({n: v for n, v in saved.items() if v is not None})


if __name__ == "__main__":
    raise SystemExit(run(globals()))
