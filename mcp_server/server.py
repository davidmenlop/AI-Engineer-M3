"""Server MCP de tickets de Nubbix. Corre como proceso separado y habla por stdio.

    python -m mcp_server.server

No supone que el cliente es un agente bien portado: ``TicketStore`` valida cada dato. Los
errores vuelven con ``isError`` y un código estable en ``structuredContent.error.code``.

Límite conocido: por stdio no hay autenticación. El server exige un email y solo muestra
los tickets de ese email, pero confía en que el proceso que lo lanzó dice quién es.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field

from mcp_server.store import Ticket, TicketError, TicketStore, db_path

logger = logging.getLogger("mcp_server")


def _reply(payload: dict[str, Any], is_error: bool) -> CallToolResult:
    text = TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))
    return CallToolResult(content=[text], structured_content=payload, is_error=is_error)


def _run(tool: str, action: Callable[[], Ticket]) -> CallToolResult:
    try:
        ticket = action()
    except TicketError as exc:
        logger.warning("%s: %s", tool, exc.code)
        return _reply({"error": {"code": exc.code, "message": exc.message}}, True)
    except Exception:
        logger.exception("%s: error inesperado", tool)  # el detalle queda en el server
        return _reply({"error": {"code": "INTERNAL_ERROR", "message": "error interno del server"}}, True)
    logger.info("%s: ok %s", tool, ticket.ticket_id)
    return _reply({"ticket": ticket.to_dict()}, False)


def build_server(store: TicketStore) -> MCPServer:
    server = MCPServer("nubbix-tickets", instructions="Tickets de la mesa de ayuda interna de Nubbix.")

    # Los parámetros son Any a propósito: así la validación, y su error tipado, es siempre
    # la de TicketStore y no depende del mensaje del framework.
    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    def create_ticket(
        employee_email: Annotated[Any, Field(description="Email @nubbix.com del empleado que lo pide")],
        category: Annotated[Any, Field(description="IT, HR o Finance")],
        description: Annotated[Any, Field(description="El problema, entre 10 y 1000 caracteres")],
        idempotency_key: Annotated[Any, Field(description="Opcional: repetirla devuelve el mismo ticket")] = None,
    ) -> CallToolResult:
        """Crea un ticket en estado OPEN y lo devuelve."""
        return _run("create_ticket", lambda: store.create(employee_email, category, description, idempotency_key))

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    def get_ticket_status(
        ticket_id: Annotated[Any, Field(description="Id con formato TICK-XXXXXX")],
        employee_email: Annotated[Any, Field(description="Email @nubbix.com del dueño del ticket")],
    ) -> CallToolResult:
        """Devuelve un ticket del empleado, con su estado: OPEN, IN_PROGRESS o CLOSED."""
        return _run("get_ticket_status", lambda: store.get(ticket_id, employee_email))

    return server


def main() -> int:
    # stdout es el canal del protocolo: los logs van a stderr.
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    try:
        store = TicketStore(db_path())
    except TicketError as exc:
        print(f"error: {exc.message}: {db_path()}", file=sys.stderr)
        return 1
    build_server(store).run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
