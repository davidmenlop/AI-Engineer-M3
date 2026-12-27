"""Nubbix Desk: orquestador que rutea por intención a especialistas de HR, IT y Finance.

    router -> especialistas (en paralelo si hay más de uno) -> merge

- El router clasifica con su propio prompt; su salida se valida antes de usarla.
- Cada especialista es un ``GraphAgent`` con su prompt, sus tools y su documento.
- El presupuesto es de la consulta: lo que deja el router se reparte entre especialistas.
- El merge une las respuestas por código, sin otra llamada al modelo.

Uso:
    python -m agents.orchestrator --query "¿Cuándo se depositan los sueldos?" --pretty
    python -m agents.orchestrator --diagram
"""

from __future__ import annotations

import argparse
import json
import logging
import operator
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from agents.graph_agent import GraphAgent, open_checkpointer
from src.agent_common import FALLBACK_ANSWER
from src.config import (
    AgentLimits,
    ConfigError,
    DeskConfig,
    load_agent_limits,
    load_desk_config,
    load_model_config,
    load_rag_config,
    load_settings,
    role_defaults,
)
from src.observability.tracing import Tracer, build_tracer
from src.prompts import PromptError, for_area, load_prompt
from src.providers.base import ProviderFatalError, ProviderUnavailable
from src.providers.factory import build_provider
from src.retriever import Retriever
from src.router import Router
from src.schemas import AgentRun, DeskResponse
from src.tools import search_knowledge_tool
from src.vector_store import IndexNotReady

logger = logging.getLogger("desk")
ROUTER_PROMPT = "router_v1"
SPECIALIST_PROMPT = "specialist_v1"
OK_REASONS = ("respuesta", "fuera_de_alcance")
OUT_OF_SCOPE = (
    "Soy la mesa de ayuda interna de Nubbix y solo puedo ayudarte con temas de HR, IT y Finance de la empresa."
)


class DeskState(TypedDict):
    query: str
    tasks: dict[str, str]  # dominio -> qué tiene que resolver
    router_steps: int
    router_cost_usd: float
    router_s: float
    results: Annotated[list[dict[str, Any]], operator.add]  # los especialistas escriben en paralelo
    answer: str | None
    stop_reason: str | None


class Desk:
    def __init__(
        self,
        router: Router,
        specialists: Mapping[str, GraphAgent],
        config: DeskConfig,
        limits: AgentLimits,
        *,
        request_timeout_s: float,
        checkpointer: BaseCheckpointSaver | None = None,
        tracer: Tracer | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._router = router
        self._specialists = dict(specialists)
        self._config = config
        self._limits = limits
        self._request_timeout_s = request_timeout_s
        self._tracer = tracer or Tracer()
        self._clock = clock
        self.graph = self._build(checkpointer)

    # --------------------------------------------------------------- el grafo

    def _build(self, checkpointer: BaseCheckpointSaver | None):
        graph = StateGraph(DeskState)
        graph.add_node("router", self._route)
        graph.add_node("fuera_de_alcance", self._out_of_scope)
        graph.add_node("merge", self._merge)
        for domain in self._specialists:
            graph.add_node(domain, self._specialist_node(domain))
            graph.add_edge(domain, "merge")
        graph.add_edge(START, "router")
        graph.add_conditional_edges("router", _destinations, [*self._specialists, "fuera_de_alcance", END])
        graph.add_edge("fuera_de_alcance", END)
        graph.add_edge("merge", END)
        return graph.compile(checkpointer=checkpointer)

    # ------------------------------------------------------------------ nodos

    def _route(self, state: DeskState) -> dict[str, Any]:
        started = self._clock()
        model = self._router.model
        with self._tracer.span("router", "generation", model=model.id, input=state["query"]) as span:
            try:
                call = self._router.route(state["query"], min(self._request_timeout_s, self._config.timeout_s))
            except ProviderFatalError as exc:
                span.update(level="ERROR", status_message=str(exc))
                logger.error("router: %s", exc)
                return {"stop_reason": "error_fatal", "router_s": self._clock() - started}
            tasks = {r.domain: r.task for r in call.value or []}
            cost = call.usage.cost(model)
            span.update(
                output=tasks,
                usage_details={"input": call.usage.prompt_tokens, "output": call.usage.completion_tokens},
                cost_details={"total": cost},
                metadata={"prompt": self._router.prompt.version, "attempts": call.attempts},
                level="DEFAULT" if call.success else "ERROR",
                status_message=call.error,
            )
        logger.info("nodo=router ruta=%s intentos=%d costo=%.6f", list(tasks), call.attempts, cost)
        return {
            "tasks": tasks,
            "router_steps": call.usage.calls,
            "router_cost_usd": cost,
            "router_s": self._clock() - started,
            "stop_reason": None if call.success else "error_router",
        }

    def _share(self, state: DeskState) -> AgentLimits:
        """Lo que queda del presupuesto, en partes iguales. El tiempo no se divide: corren a la vez."""
        count = len(state["tasks"])
        return replace(
            self._limits,
            max_steps=min(self._limits.max_steps, (self._config.max_steps - state["router_steps"]) // count),
            max_cost_usd=min(self._limits.max_cost_usd, (self._config.max_cost_usd - state["router_cost_usd"]) / count),
            timeout_s=min(self._limits.timeout_s, self._config.timeout_s - state["router_s"]),
        )

    def _specialist_node(self, domain: str):
        def run(state: DeskState) -> dict[str, Any]:
            task = state["tasks"][domain]
            with self._tracer.span(f"especialista {domain}", "agent", input=task) as span:
                final = self._specialists[domain].run_nested(task, self._share(state))
                result = AgentRun(
                    domain=domain,
                    task=task,
                    answer=final["answer"] or FALLBACK_ANSWER,
                    tools_used=final["tools_used"],
                    steps=final["steps"],
                    stop_reason=final["stop_reason"],
                    cost_usd=final["cost_usd"],
                )
                span.update(
                    output=result.answer,
                    metadata=result.model_dump(include={"steps", "stop_reason", "cost_usd", "tools_used"}),
                    level="DEFAULT" if result.stop_reason == "respuesta" else "WARNING",
                )
            logger.info("nodo=%s pasos=%d costo=%.6f fin=%s", domain, result.steps, result.cost_usd, result.stop_reason)
            return {"results": [result.model_dump()]}

        return run

    def _out_of_scope(self, state: DeskState) -> dict[str, Any]:
        return {"answer": OUT_OF_SCOPE, "stop_reason": "fuera_de_alcance"}

    def _merge(self, state: DeskState) -> dict[str, Any]:
        """Une por código: no cuesta otra llamada ni puede alterar lo que dijo un especialista."""
        results = self._ordered(state)
        failed = [r["stop_reason"] for r in results if r["stop_reason"] != "respuesta"]
        if len(results) == 1:
            answer = results[0]["answer"]
        else:
            answer = "\n\n".join(f"{r['domain']}: {r['answer']}" for r in results)
        return {"answer": answer, "stop_reason": failed[0] if failed else "respuesta"}

    def _ordered(self, state: DeskState) -> list[dict[str, Any]]:
        order = list(self._specialists)
        return sorted(state["results"], key=lambda r: order.index(r["domain"]))

    # -------------------------------------------------------------- ejecución

    def run(self, query: str, trace_id: str | None = None) -> DeskResponse:
        query = query.strip()
        if not query:
            raise ValueError("la consulta está vacía")
        trace_id = trace_id or uuid.uuid4().hex
        initial: DeskState = {
            "query": query,
            "tasks": {},
            "router_steps": 0,
            "router_cost_usd": 0.0,
            "router_s": 0.0,
            "results": [],
            "answer": None,
            "stop_reason": None,
        }
        options = {"durability": "sync"} if self.graph.checkpointer else {}
        with self._tracer.query(trace_id, "nubbix-desk", input=query) as span:
            final = self.graph.invoke(initial, {"configurable": {"thread_id": trace_id}}, **options)
            results = self._ordered(final)
            response = DeskResponse(
                query=query,
                route=list(final["tasks"]),
                answer=final["answer"] or FALLBACK_ANSWER,
                tools_used=[t for r in results for t in r["tools_used"]],
                steps=final["router_steps"] + sum(r["steps"] for r in results),
                stop_reason=final["stop_reason"],
                cost_usd=round(final["router_cost_usd"] + sum(r["cost_usd"] for r in results), 8),
                trace_id=trace_id,
                agents=[AgentRun(**r) for r in results],
            )
            span.update(
                output=response.answer,
                metadata=response.model_dump(include={"route", "tools_used", "steps", "stop_reason", "cost_usd"}),
                level="DEFAULT" if response.stop_reason in OK_REASONS else "WARNING",
            )
        logger.info(
            "fin=%s ruta=%s pasos=%d costo=%.6f trace=%s",
            response.stop_reason, response.route, response.steps, response.cost_usd, trace_id,
        )  # fmt: skip
        return response

    def diagram(self) -> str:
        return self.graph.get_graph().draw_mermaid().strip()


def _destinations(state: DeskState) -> list[str]:
    if state["stop_reason"]:
        return [END]
    return list(state["tasks"]) or ["fuera_de_alcance"]


def build_desk(
    provider_name: str | None = None, *, tracer: Tracer | None = None, checkpoints: bool = True
) -> Desk:
    """Arma el sistema con la configuración del repo. Sin ``provider_name`` usa el rol router."""
    settings = load_settings()
    rag = load_rag_config()
    config = load_desk_config()
    limits = load_agent_limits()
    name, key = (provider_name, "default") if provider_name else role_defaults("router")
    provider = build_provider(name)
    model = load_model_config(name, key)
    retriever = Retriever.open(rag.retrieval.default_strategy, settings, rag)
    prompt = load_prompt(SPECIALIST_PROMPT, kind="agent")
    specialists = {
        domain: GraphAgent(
            provider, model, for_area(prompt, domain),
            [search_knowledge_tool(retriever, scope["source"], scope["about"])],
            limits, request_timeout_s=settings.request_timeout_s, tracer=tracer,
        )
        for domain, scope in config.specialists.items()
    }  # fmt: skip
    router = Router(
        provider, model, load_prompt(ROUTER_PROMPT, kind="router"), list(specialists), max_retries=settings.max_retries
    )
    return Desk(
        router, specialists, config, limits,
        request_timeout_s=settings.request_timeout_s,
        checkpointer=open_checkpointer(settings.checkpoints_path) if checkpoints else None,
        tracer=tracer,
    )  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nubbix Desk: mesa de ayuda multi-agente.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query")
    group.add_argument("--diagram", action="store_true", help="imprimir el grafo como Mermaid")
    parser.add_argument("--provider", help="mock o anthropic (default: DEFAULT_PROVIDER)")
    parser.add_argument("--pretty", action="store_true", help="JSON indentado")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
        for noisy in ("httpx", "httpx2", "chromadb"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        if args.diagram:
            print(build_desk("mock", checkpoints=False).diagram())
            return 0
        tracer = build_tracer()
        result = build_desk(args.provider or settings.default_provider, tracer=tracer).run(args.query)
    except (ConfigError, PromptError, IndexNotReady, ProviderUnavailable, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result.model_dump(), ensure_ascii=False, indent=2 if args.pretty else None))
    tracer.flush()
    if tracer.enabled:
        logger.info("traza: %s", tracer.url(result.trace_id))
    return 0 if result.stop_reason in OK_REASONS else 1


if __name__ == "__main__":
    raise SystemExit(main())
