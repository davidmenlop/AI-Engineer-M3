"""Cliente del server MCP de tickets y las tools que ven los agentes.

El server corre en otro proceso, que se lanza con la primera llamada. El cliente MCP es
asíncrono y los agentes no: un hilo con su event loop mantiene la sesión abierta y sirve a
los especialistas que corren en paralelo.

El modelo solo elige el id o la descripción. El email sale de la sesión, y la categoría,
del especialista: no figuran entre los argumentos que puede completar.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import sys
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Literal

from mcp import Client, StdioServerParameters
from pydantic import BaseModel, ConfigDict, Field

from src.config import REPO_ROOT
from src.tools import Tool, ToolFatalError, ToolInputError, ToolOutput, ToolSession, ToolTransientError

logger = logging.getLogger("tickets")
START_TIMEOUT_S = 20
CALL_TIMEOUT_S = 10


class TicketClient:
    def __init__(self, tickets_db: Path) -> None:
        self._params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_server.server"],
            cwd=str(REPO_ROOT),
            # El SDK pasa solo variables básicas: el server no recibe las claves de API.
            env={"TICKETS_DB_PATH": str(tickets_db)},
        )
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: Client | None = None
        self._stop: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        atexit.register(self.close)

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Devuelve el ticket, o lanza el ToolError que corresponde al código del server."""
        self._ensure_started()
        future = asyncio.run_coroutine_threadsafe(self._session.call_tool(tool, arguments), self._loop)
        try:
            result = future.result(CALL_TIMEOUT_S)
        except Exception as exc:  # conexión cortada, timeout o error de protocolo
            future.cancel()
            self.close()  # la próxima llamada levanta un server nuevo
            raise ToolTransientError(f"sin respuesta del server de tickets ({type(exc).__name__})") from exc
        payload = result.structured_content or {}
        if not result.is_error and "ticket" in payload:
            return payload["ticket"]
        error = payload.get("error") or {}
        code, message = error.get("code", "PROTOCOL_ERROR"), error.get("message", "respuesta sin formato conocido")
        if code in ("INVALID_INPUT", "NOT_FOUND"):
            raise ToolInputError(f"{code}: {message}")
        if code == "STORAGE_ERROR":
            raise ToolTransientError(message)
        raise ToolFatalError(f"{code}: {message}")

    def _ensure_started(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            ready: Future[None] = Future()
            self._thread = threading.Thread(target=lambda: asyncio.run(self._serve(ready)), name="mcp-tickets", daemon=True)
            self._thread.start()
            try:
                ready.result(START_TIMEOUT_S)
            except Exception as exc:
                raise ToolTransientError(f"no se pudo iniciar el server de tickets ({type(exc).__name__})") from exc

    async def _serve(self, ready: Future[None]) -> None:
        """Abre la sesión y la mantiene hasta close(): se abre y se cierra en la misma tarea."""
        try:
            async with Client(self._params) as session:
                self._loop, self._session, self._stop = asyncio.get_running_loop(), session, asyncio.Event()
                ready.set_result(None)
                await self._stop.wait()
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            else:
                logger.warning("la sesión con el server de tickets terminó: %s", type(exc).__name__)

    def close(self) -> None:
        with self._lock:
            thread, self._thread = self._thread, None
            if thread is None or not thread.is_alive() or self._loop is None:
                return
            self._loop.call_soon_threadsafe(self._stop.set)
            thread.join(5)


class StatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticket_id: str = Field(description="El id tal como lo escribió el empleado. Formato: TICK-XXXXXX")


class CreateArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    description: str = Field(
        min_length=10, max_length=1000, description="El problema, con los datos que dio el empleado y sin agregar otros"
    )


class CreateAnyArgs(CreateArgs):
    category: Literal["HR", "IT", "Finance"] = Field(description="Área del problema; si no se sabe, IT")


def _as_output(ticket: dict[str, Any], prefix: str) -> ToolOutput:
    shown = {k: ticket[k] for k in ("ticket_id", "category", "status", "description")}
    return ToolOutput(f"{prefix}: {json.dumps(shown, ensure_ascii=False)}")


def ticket_tools(client: TicketClient, category: str | None) -> list[Tool]:
    """Las tools de tickets de un especialista. Solo puede crear en su propia categoría.

    Con ``category=None`` la elige el modelo: es el caso del agente único de los evals.
    """

    def status(args: StatusArgs, session: ToolSession) -> ToolOutput:
        arguments = {"ticket_id": args.ticket_id, "employee_email": session.employee_email}
        return _as_output(client.call("get_ticket_status", arguments), "Ticket")

    def create(args: CreateArgs, session: ToolSession) -> ToolOutput:
        arguments = {
            "employee_email": session.employee_email,
            "category": category or args.category,
            "description": args.description,
            "idempotency_key": session.call_key,  # un reintento no crea un segundo ticket
        }
        return _as_output(client.call("create_ticket", arguments), "Ticket creado")

    return [
        Tool(
            name="get_ticket_status",
            description="Consulta el estado de un ticket del empleado. Solo ve tickets propios.",
            args_model=StatusArgs,
            run=status,
            with_session=True,
        ),
        Tool(
            name="create_ticket",
            description=(
                f"Crea un ticket para {f'el área de {category}' if category else 'un área'} a nombre del empleado. Usala solo si pide crear un "
                "ticket. El sistema le pide la confirmación al empleado: no la pidas vos."
            ),
            args_model=CreateArgs if category else CreateAnyArgs,
            run=create,
            with_session=True,
            confirm=lambda args: {"category": category or args.category, "description": args.description},
        ),
    ]


def default_tickets_db() -> Path:
    value = os.getenv("TICKETS_DB_PATH", "").strip() or "data/tickets.db"
    return Path(value) if Path(value).is_absolute() else REPO_ROOT / value
