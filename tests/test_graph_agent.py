"""Tests del agente en LangGraph: misma trayectoria que el loop a mano, y checkpoints (sin red).

Ejecutar: python tests/test_graph_agent.py
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

from _runner import run
from test_handwritten_agent import GOOD, LIMITS, Harness, ask, say, unique_searches

from agents.graph_agent import GraphAgent, open_checkpointer
from src.agent_common import FALLBACK_ANSWER
from src.config import REPO_ROOT
from src.providers.base import ProviderError, ProviderFatalError
from src.tools import ToolFatalError, ToolTransientError

# Cada guion se arma de nuevo por agente: algunos turnos tienen estado.
SCRIPTS = {
    "respuesta": lambda: dict(turns=[ask("vacaciones"), say(GOOD)]),
    "max_pasos": lambda: dict(turns=[unique_searches()]),
    "presupuesto": lambda: dict(turns=[unique_searches()], limits=replace(LIMITS, max_cost_usd=0.00015)),
    "llamada_repetida": lambda: dict(turns=[ask("vacaciones")]),
    "salida_truncada": lambda: dict(turns=[say("Son 14 dí", truncated=True)]),
    "error_proveedor": lambda: dict(turns=[ProviderError("529")]),
    "error_fatal": lambda: dict(turns=[ProviderFatalError("401")]),
    "proveedor se recupera": lambda: dict(turns=[ProviderError("429"), ask("vacaciones"), say(GOOD)]),
    "tool se recupera": lambda: dict(turns=[ask("vacaciones"), say(GOOD)], tool_outcomes=[ToolTransientError("x")]),
    "tool caída": lambda: dict(turns=[ask("vacaciones"), say("No disponible.")], tool_outcomes=[ToolTransientError("x")] * 3),
    "tool fatal": lambda: dict(turns=[ask("vacaciones")], tool_outcomes=[ToolFatalError("índice roto")]),
    "argumentos inválidos": lambda: dict(turns=[ask("a"), ask("vacaciones"), say(GOOD)]),
    "tool inexistente": lambda: dict(turns=[ask("x", name="borrar"), say("No puedo.")]),
    "cita inventada": lambda: dict(turns=[ask("vacaciones"), say("21 [hr_policies.md_9]."), say(GOOD)]),
    "nunca cita": lambda: dict(turns=[ask("vacaciones"), say("Son 14 días.")]),
}


def trajectory(build, script) -> dict:
    options = script()
    harness = Harness(*options.pop("turns"), build=build, **options)
    result = harness.run().model_dump(exclude={"trace_id"})
    return result | {"historiales": harness.provider.histories, "tools": harness.tool_calls, "esperas": harness.sleeps}


def test_same_trajectory_as_the_handwritten_loop():
    from agents.handwritten_agent import HandwrittenAgent

    for name, script in SCRIPTS.items():
        by_hand, graph = trajectory(HandwrittenAgent, script), trajectory(GraphAgent, script)
        assert graph == by_hand, f"{name}: {by_hand} != {graph}"
        if name in ("max_pasos", "presupuesto", "llamada_repetida", "salida_truncada", "error_proveedor", "error_fatal"):
            assert (graph["stop_reason"], graph["answer"]) == (name, FALLBACK_ANSWER)


def test_stops_at_timeout():
    h = Harness(ask("vacaciones"), build=GraphAgent)

    def slow():
        h.now += 61
        return ask("vacaciones")

    h.provider.turns = [slow]
    result = h.run()
    assert (result.stop_reason, result.steps, h.tool_calls) == ("tiempo", 1, [])


def test_interrupted_query_resumes_from_disk_without_repeating_work():
    class Killed(BaseException):
        """Simula que el proceso muere: nada en el agente lo captura."""

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "checkpoints.sqlite"

        def with_disk(*args, **kwargs):
            return GraphAgent(*args, checkpointer=open_checkpointer(path), **kwargs)

        first = Harness(ask("vacaciones"), Killed(), build=with_disk)
        first.provider.turns[1] = lambda: (_ for _ in ()).throw(Killed())
        try:
            first.agent.run("¿Cuántos días de vacaciones tengo?", trace_id="t1")
            raise AssertionError("debía interrumpirse")
        except Killed:
            pass

        second = Harness(say(GOOD), build=with_disk)
        second.now = 10_000.0  # pasó mucho tiempo: no consume presupuesto
        result = second.agent.resume("t1")
        assert (result.stop_reason, result.answer, result.steps) == ("respuesta", GOOD, 2)
        assert (first.tool_calls, second.tool_calls) == (["vacaciones"], [])
        first.agent.graph.checkpointer.conn.close()
        second.agent.graph.checkpointer.conn.close()


def test_resume_of_unknown_query_fails_clearly():
    with tempfile.TemporaryDirectory() as folder:
        saver = open_checkpointer(Path(folder) / "c.sqlite")
        h = Harness(say(GOOD), build=lambda *a, **k: GraphAgent(*a, checkpointer=saver, **k))
        try:
            h.agent.resume("nada")
            raise AssertionError("debía fallar")
        except ValueError as exc:
            assert "nada" in str(exc)
        finally:
            saver.conn.close()


def test_readme_diagram_matches_the_graph():
    diagram = Harness(say(GOOD), build=GraphAgent).agent.diagram()
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert diagram in readme, "actualizá el README con: python -m agents.graph_agent --diagram"


if __name__ == "__main__":
    raise SystemExit(run(globals()))
