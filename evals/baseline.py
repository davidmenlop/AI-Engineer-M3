"""Agente único para comparar: el mismo agente, modelo y tools, sin router ni especialistas.

Busca en todo el corpus y elige la categoría del ticket. Se arma con la misma clase ``Desk``
para que la confirmación, las trazas y los límites sean idénticos.
"""

from __future__ import annotations

from agents.graph_agent import GraphAgent
from agents.orchestrator import Desk
from src.config import DeskConfig, load_agent_limits, load_desk_config, load_model_config, load_settings, role_defaults
from src.llm import CallResult
from src.observability.tracing import Tracer
from src.prompts import load_prompt
from src.providers.factory import build_provider
from src.retriever import Retriever
from src.router import Route
from src.ticket_client import TicketClient, ticket_tools
from src.tools import search_knowledge_tool

NAME = "general"  # va en la clave de idempotencia: solo ASCII
PROMPT = "single_agent_v2"


class NoRouter:
    """Manda todo al único agente, sin llamar a ningún modelo."""

    def __init__(self, model, prompt) -> None:
        self.model, self.prompt = model, prompt

    def route(self, query: str, timeout_s: float) -> CallResult[list[Route]]:
        return CallResult(value=[Route(domain=NAME, task=query)], attempts=0)


def build_single(provider_name: str | None, *, tracer: Tracer | None, tickets: TicketClient, retriever: Retriever) -> Desk:
    settings, config, limits = load_settings(), load_desk_config(), load_agent_limits()
    name, key = (provider_name, "default") if provider_name else role_defaults("router")
    model, prompt = load_model_config(name, key), load_prompt(PROMPT, kind="agent")
    agent = GraphAgent(
        build_provider(name), model, prompt,
        [search_knowledge_tool(retriever), *ticket_tools(tickets, None)],
        limits, request_timeout_s=settings.request_timeout_s, tracer=tracer,
    )  # fmt: skip
    return Desk(
        NoRouter(model, prompt), {NAME: agent},
        DeskConfig(config.max_steps, config.max_cost_usd, config.timeout_s, {}),
        limits, request_timeout_s=settings.request_timeout_s, tracer=tracer,
    )  # fmt: skip
