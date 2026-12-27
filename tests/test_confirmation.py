"""Tests de la confirmación antes de crear un ticket (human-in-the-loop), con base real y modelo falso.

Ejecutar: python tests/test_confirmation.py
"""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path

from _runner import run
from test_handwritten_agent import LIMITS, MODEL, ScriptedProvider, say
from test_orchestrator import CONFIG, DOMAINS, SPECIALIST, RouterProvider, routes

from agents.graph_agent import REJECTED, GraphAgent, open_checkpointer
from agents.orchestrator import WAITING, Desk
from mcp_server.store import TicketStore
from src.prompts import for_area, load_prompt
from src.providers.base import ToolCall
from src.router import Router
from src.ticket_client import ticket_tools
from src.tools import ToolInputError

ANA, LUCIA = "ana.perez@nubbix.com", "lucia.gomez@nubbix.com"


class DirectClient:
    """Reemplaza el transporte MCP: el server ya se prueba en test_mcp_server.py."""

    def __init__(self, store: TicketStore) -> None:
        self.store = store
        self.fail_after_create = 0

    def call(self, tool, arguments):
        if tool == "create_ticket":
            ticket = self.store.create(**arguments)
            if self.fail_after_create:
                self.fail_after_create -= 1
                raise KeyboardInterrupt  # el proceso muere con el ticket ya creado
            return ticket.to_dict()
        try:
            return self.store.get(**arguments).to_dict()
        except Exception as exc:
            raise ToolInputError(str(exc)) from exc


def create(description="No puedo configurar el mail.", call_id="c1", **extra):
    return say("", tool_calls=[ToolCall(call_id, "create_ticket", {"description": description, **extra})])


class Bench:
    def __init__(self, folder: str, scripts: dict, *route) -> None:
        self.store = TicketStore(Path(folder) / "tickets.db")
        self.client = DirectClient(self.store)
        self.models = {d: ScriptedProvider(*scripts.get(d, [say("nada")])) for d in DOMAINS}
        self.route = route
        self.checkpoints = Path(folder) / "c.sqlite"
        self.savers = []
        self.desk = self.new_desk()

    def new_desk(self) -> Desk:
        """Otro proceso con la misma base de checkpoints."""
        saver = open_checkpointer(self.checkpoints)
        self.savers.append(saver)
        agents = {
            d: GraphAgent(self.models[d], MODEL, for_area(SPECIALIST, d), ticket_tools(self.client, d), LIMITS, request_timeout_s=30)
            for d in DOMAINS
        }
        router = Router(RouterProvider(routes(*self.route)), MODEL, load_prompt("router_v1", kind="router"), DOMAINS, max_retries=0)
        return Desk(router, agents, CONFIG, LIMITS, request_timeout_s=30, checkpointer=saver)


@contextmanager
def bench(scripts, *route):
    with tempfile.TemporaryDirectory() as folder:
        b = Bench(folder, scripts, *route)
        try:
            yield b
        finally:
            for saver in b.savers:
                saver.conn.close()


IT = ("IT", "crear un ticket")


def last_result(model: ScriptedProvider) -> str:
    return model.histories[-1][-1]["results"][0]["content"]


def test_nothing_is_created_before_the_answer_and_approval_creates_one():
    with bench({"IT": [create(), say("Listo, creé tu ticket.")]}, IT) as b:
        waiting = b.desk.run("creame un ticket", ANA)
        assert (waiting.stop_reason, b.store.all()) == (WAITING, [])
        assert waiting.pending[0].details == {"category": "IT", "description": "No puedo configurar el mail."}
        done = b.new_desk().resume(waiting.trace_id, ANA, approve=True)  # desde otro proceso
        (ticket,) = b.store.all()
        assert (done.stop_reason, done.tools_used) == ("respuesta", ["create_ticket"])
        assert (ticket.employee_email, ticket.category) == (ANA, "IT")
        assert len(b.models["IT"].histories) == 2  # retomar no repitió la llamada al modelo


def test_rejection_creates_nothing_and_the_model_is_told():
    with bench({"IT": [create(), say("No creé el ticket.")]}, IT) as b:
        waiting = b.desk.run("creame un ticket", ANA)
        done = b.desk.resume(waiting.trace_id, ANA, approve=False)
        assert (done.stop_reason, done.tools_used, b.store.all()) == ("respuesta", [], [])
        assert last_result(b.models["IT"]) == REJECTED


def test_only_an_explicit_true_approves():
    for answer in ("sí", 1, None, "false"):
        with bench({"IT": [create(), say("No creé el ticket.")]}, IT) as b:
            waiting = b.desk.run("creame un ticket", ANA)
            b.desk.resume(waiting.trace_id, ANA, approve=answer)
            assert b.store.all() == [], answer


def test_another_employee_cannot_answer():
    with bench({"IT": [create(), say("Listo.")]}, IT) as b:
        waiting = b.desk.run("creame un ticket", ANA)
        for trace_id, email in ((waiting.trace_id, LUCIA), ("inexistente", ANA)):
            try:
                b.desk.resume(trace_id, email, approve=True)
                raise AssertionError("debía rechazarlo")
            except ValueError as exc:
                assert "no tenés una consulta" in str(exc)
        assert b.store.all() == []


def test_answering_twice_does_not_create_twice():
    with bench({"IT": [create(), say("Listo.")]}, IT) as b:
        waiting = b.desk.run("creame un ticket", ANA)
        b.desk.resume(waiting.trace_id, ANA, approve=True)
        try:
            b.desk.resume(waiting.trace_id, ANA, approve=True)
            raise AssertionError("debía rechazarlo")
        except ValueError as exc:
            assert "no espera" in str(exc)
        assert len(b.store.all()) == 1


def test_crash_after_creating_does_not_duplicate_the_ticket():
    with bench({"IT": [create(), say("Listo.")]}, IT) as b:
        waiting = b.desk.run("creame un ticket", ANA)
        b.client.fail_after_create = 1
        try:
            b.desk.resume(waiting.trace_id, ANA, approve=True)
            raise AssertionError("debía interrumpirse")
        except KeyboardInterrupt:
            pass
        desk = b.new_desk()
        desk.graph.invoke(None, {"configurable": {"thread_id": waiting.trace_id}})
        assert len(b.store.all()) == 1


def test_two_specialists_can_wait_at_the_same_time():
    scripts = {
        "HR": [create("Me figuran mal los días.", "h1"), say("HR listo.")],
        "IT": [create("No funciona el teclado.", "i1"), say("IT listo.")],
    }
    with bench(scripts, ("HR", "un ticket de HR"), IT) as b:
        waiting = b.desk.run("dos tickets", ANA)
        assert [p.details["category"] for p in waiting.pending] == ["HR", "IT"]
        try:
            b.desk.resume(waiting.trace_id, ANA, approve=True)
            raise AssertionError("debía pedir cuál")
        except ValueError as exc:
            assert "2 acciones" in str(exc)
        one = b.desk.resume(waiting.trace_id, ANA, True, waiting.pending[1].id)
        assert (one.stop_reason, [t.category for t in b.store.all()]) == (WAITING, ["IT"])
        done = b.desk.resume(waiting.trace_id, ANA, False, one.pending[0].id)
        assert done.stop_reason == "respuesta" and len(b.store.all()) == 1


def test_invalid_arguments_never_reach_the_employee():
    scripts = {"IT": [create("corto"), create(employee_email=LUCIA), say("¿Cuál es el problema?")]}
    with bench(scripts, IT) as b:
        result = b.desk.run("creame un ticket", ANA)
        assert (result.stop_reason, result.pending, b.store.all()) == ("respuesta", [], [])


def test_invented_ticket_ids_are_rejected():
    with bench({"IT": [say("Creé el TICK-XYZ123."), say("¿Cuál es el problema?")]}, IT) as b:
        result = b.desk.run("creame un ticket", ANA)
        assert result.answer == "¿Cuál es el problema?"
        assert "TICK-XYZ123" in b.models["IT"].histories[-1][-1]["content"]


if __name__ == "__main__":
    raise SystemExit(run(globals()))
