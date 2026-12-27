"""Tests del server MCP como proceso separado, desde un cliente que no es el agente (sin red).

Ejecutar: python tests/test_mcp_server.py
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from _runner import run
from mcp import Client, StdioServerParameters

from mcp_server import store as store_module
from mcp_server.store import TicketError, TicketStore
from src.config import REPO_ROOT
from src.ticket_client import TicketClient, ticket_tools
from src.tools import ToolFatalError, ToolInputError, ToolSession, ToolTransientError

ANA, LUCIA = "ana.perez@nubbix.com", "lucia.gomez@nubbix.com"
GOOD = {"employee_email": ANA, "category": "IT", "description": "No puedo configurar el mail corporativo."}


@contextmanager
def temp_db():
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder) / "tickets.db"


def raw_calls(db: Path, *calls: tuple[str, dict]) -> list:
    """Llamadas directas por MCP, sin pasar por nuestro cliente ni sus validaciones."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "mcp_server.server"], cwd=str(REPO_ROOT), env={"TICKETS_DB_PATH": str(db)}
    )

    async def go():
        async with Client(params) as client:
            tools = await client.list_tools()
            return [tools, *[await client.call_tool(name, args) for name, args in calls]]

    return asyncio.run(go())


def code(result) -> str:
    assert result.is_error
    return result.structured_content["error"]["code"]


def test_create_and_read_back():
    with temp_db() as db:
        tools, created = raw_calls(db, ("create_ticket", GOOD))
        assert {t.name for t in tools.tools} == {"create_ticket", "get_ticket_status"}
        ticket = created.structured_content["ticket"]
        assert (ticket["status"], ticket["category"], ticket["employee_email"]) == ("OPEN", "IT", ANA)
        _, read = raw_calls(db, ("get_ticket_status", {"ticket_id": ticket["ticket_id"], "employee_email": ANA}))
        assert read.structured_content["ticket"] == ticket


def test_server_rejects_bad_input_from_any_client():
    bad = [
        {"employee_email": "ana@gmail.com"}, {"employee_email": "ana@nubbix.com.evil.com"}, {"employee_email": 7},
        {"employee_email": f"{ANA}' OR '1'='1"}, {"category": "Legal"}, {"category": None}, {"category": ["IT"]},
        {"description": "corto"}, {"description": "x" * 1001}, {"description": "texto con \x00 adentro"},
        {"description": {"a": 1}}, {"idempotency_key": "con espacios"},
    ]  # fmt: skip
    ids = ["4521", "TICK-1", "TICK-A1B2C3' OR '1'='1", "", None, 99]
    with temp_db() as db:
        calls = [("create_ticket", GOOD | change) for change in bad]
        calls += [("get_ticket_status", {"ticket_id": i, "employee_email": ANA}) for i in ids]
        _, *results = raw_calls(db, *calls)
        assert [code(r) for r in results] == ["INVALID_INPUT"] * len(calls)
        assert TicketStore(db).all() == []


def test_missing_arguments_and_unknown_tools_do_not_kill_the_server():
    with temp_db() as db:
        _, missing, ok = raw_calls(db, ("create_ticket", {"category": "IT"}), ("create_ticket", GOOD))
        assert missing.is_error and not ok.is_error


def test_foreign_ticket_looks_like_a_missing_one():
    with temp_db() as db:
        foreign = TicketStore(db).create(LUCIA, "IT", "Pedido de acceso a producción.").ticket_id
        _, a, b = raw_calls(
            db,
            ("get_ticket_status", {"ticket_id": foreign, "employee_email": ANA}),
            ("get_ticket_status", {"ticket_id": "TICK-ZZZ999", "employee_email": ANA}),
        )
        assert code(a) == code(b) == "NOT_FOUND"
        assert LUCIA not in str(a.structured_content) and "producción" not in str(a.structured_content)


def test_not_found_is_different_from_a_failure():
    with temp_db() as db:
        TicketStore(db)
        with sqlite3.connect(db) as conn:
            conn.execute("DROP TABLE tickets")
            conn.execute("CREATE TABLE tickets (otra TEXT)")
        _, broken = raw_calls(db, ("get_ticket_status", {"ticket_id": "TICK-A1B2C3", "employee_email": ANA}))
        assert code(broken) == "STORAGE_ERROR"
        assert "otra" not in str(broken.structured_content) and str(db) not in str(broken.structured_content)


def test_idempotency_key_creates_one_ticket_per_employee():
    with temp_db() as db:
        store = TicketStore(db)
        first, again = (store.create(**GOOD, idempotency_key="k1") for _ in range(2))
        other = store.create(LUCIA, "IT", "Otro problema distinto.", "k1")
        assert first == again and other.ticket_id != first.ticket_id and len(store.all()) == 2


def test_id_collision_never_returns_another_ticket():
    with temp_db() as db:
        store = TicketStore(db)
        letters = iter("AAAAAA" + "AAAAAA" + "BBBBBB")
        original, store_module.secrets.choice = store_module.secrets.choice, lambda _: next(letters)
        try:
            first = store.create(ANA, "IT", "Primer problema reportado.")
            second = store.create(ANA, "IT", "Segundo problema reportado.")
        finally:
            store_module.secrets.choice = original
        assert (first.ticket_id, second.ticket_id) == ("TICK-AAAAAA", "TICK-BBBBBB")
        assert second.description == "Segundo problema reportado."


def test_seed_does_not_overwrite():
    row = {"ticket_id": "TICK-A1B2C3", **GOOD, "status": "OPEN"}
    with temp_db() as db:
        store = TicketStore(db)
        assert (store.seed([row]), store.seed([row | {"status": "CLOSED"}])) == (1, 0)
        assert store.get("tick-a1b2c3", ANA.upper()).status == "OPEN"
        try:
            store.seed([row | {"ticket_id": "TICK-A1B2C4", "status": "ROTO"}])
            raise AssertionError("debía rechazarlo")
        except TicketError as exc:
            assert exc.code == "INVALID_INPUT"


def test_agent_tools_take_identity_and_category_from_code():
    with temp_db() as db:
        client = TicketClient(db)
        status, create = ticket_tools(client, "HR")
        assert set(create.spec.input_schema["properties"]) == {"description"}
        assert set(status.spec.input_schema["properties"]) == {"ticket_id"}
        session = ToolSession(ANA, "t:1")
        try:
            for _ in range(2):  # un reintento con la misma clave
                create.invoke({"description": "Mis días de vacaciones figuran mal."}, session)
            (ticket,) = TicketStore(db).all()
            assert (ticket.employee_email, ticket.category) == (ANA, "HR")
            assert ticket.ticket_id in status.invoke({"ticket_id": ticket.ticket_id}, session).content
            for tool, args, error in (
                (status, {"ticket_id": "4521"}, ToolInputError),
                (create, {"description": "algo válido y largo", "employee_email": LUCIA}, ToolInputError),
            ):
                try:
                    tool.invoke(args, session)
                    raise AssertionError("debía fallar")
                except error:
                    pass
            try:
                create.invoke({"description": "sin saber quién consulta"})
                raise AssertionError("debía fallar")
            except ToolFatalError:
                pass
        finally:
            client.close()


def test_client_recovers_when_the_server_is_gone():
    with temp_db() as db:
        client = TicketClient(db)
        arguments = {"ticket_id": "TICK-ZZZ999", "employee_email": ANA}
        try:
            for _ in range(2):  # close() entre medio: la segunda llamada levanta otro proceso
                try:
                    client.call("get_ticket_status", arguments)
                except ToolInputError as exc:
                    assert "NOT_FOUND" in str(exc)
                client.close()
        finally:
            client.close()
        broken = TicketClient(Path("/dev/null/no/existe.db"))
        try:
            broken.call("get_ticket_status", arguments)
            raise AssertionError("debía fallar")
        except ToolTransientError:
            pass
        finally:
            broken.close()


if __name__ == "__main__":
    raise SystemExit(run(globals()))
