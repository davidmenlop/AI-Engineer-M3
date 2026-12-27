"""El mismo agente que handwritten_agent.py, como grafo de LangGraph.

Mismas reglas, tools y prompt. Lo que cambia es quién maneja el control de flujo:

- cada etapa es un nodo y las decisiones son aristas condicionales;
- el estado es tipado y cada nodo devuelve solo lo que cambió;
- el checkpointer guarda el estado después de cada nodo, así una consulta interrumpida
  se retoma sin repetir lo hecho (``resume``).

El tiempo máximo cuenta tiempo activo, sumado nodo a nodo: el que pasa entre una
interrupción y su reanudación no consume presupuesto.

Uso:
    python -m agents.graph_agent --query "¿Cuándo se depositan los sueldos?" --pretty
    python -m agents.graph_agent --diagram     # flowchart Mermaid generado desde el grafo
"""

from __future__ import annotations

import argparse
import json
import logging
import operator
import sqlite3
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from src.agent_common import (
    FALLBACK_ANSWER,
    REPEATED_CALL,
    Stop,
    answer_problem,
    call_signature,
    correction_message,
    invented_tickets,
    retry_transient,
    tool_result,
)
from src.citations import is_refusal, normalize_text
from src.config import (
    AgentLimits,
    ConfigError,
    ModelConfig,
    load_agent_limits,
    load_model_config,
    load_rag_config,
    load_settings,
)
from src.observability.pricing import compute_cost
from src.observability.tracing import Tracer, build_tracer
from src.prompts import PromptError, PromptSpec, load_prompt
from src.providers.base import (
    LLMProvider,
    Message,
    ProviderError,
    ProviderFatalError,
    ProviderUnavailable,
    ToolCall,
)
from src.providers.factory import build_provider
from src.retriever import Retriever
from src.schemas import DeskResponse
from src.tools import Tool, ToolInputError, ToolSession, ToolTransientError, search_knowledge_tool
from src.vector_store import IndexNotReady

logger = logging.getLogger("graph")
DEFAULT_PROMPT = "single_agent_v1"
NODES_PER_STEP = 5  # limites -> modelo -> confirmar -> tools, con margen
REJECTED = "El empleado rechazó esta acción: no se ejecutó. Informalo y no vuelvas a intentarla."


class AgentState(TypedDict):
    """Todo es serializable: el checkpointer lo guarda después de cada nodo."""

    query: str
    session: dict[str, str]  # employee_email, key: los fija el sistema, no el modelo
    budget: dict[str, float]  # max_steps, max_cost_usd, timeout_s de esta corrida
    messages: Annotated[list[Message], operator.add]
    pending_calls: list[dict[str, Any]]
    approvals: dict[str, bool]  # id de la llamada -> qué decidió el empleado
    draft: str
    steps: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    active_s: float
    seen_calls: dict[str, int]
    tools_used: Annotated[list[str], operator.add]
    citable: list[str]
    stop_reason: str | None
    answer: str | None


Update = dict[str, Any]


class GraphAgent:
    def __init__(
        self,
        provider: LLMProvider,
        model: ModelConfig,
        prompt: PromptSpec,
        tools: list[Tool],
        limits: AgentLimits,
        *,
        request_timeout_s: float,
        checkpointer: BaseCheckpointSaver | None = None,
        tracer: Tracer | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if prompt.kind != "agent":
            raise ValueError("el agente necesita un prompt de tipo agent")
        self._provider = provider
        self._model = model
        self._prompt = prompt
        self._tools = {tool.name: tool for tool in tools}
        self._limits = limits
        self._request_timeout_s = request_timeout_s
        self._tracer = tracer or Tracer()
        self._clock = clock
        self._sleep = sleep
        self.graph = self._build(checkpointer)

    # --------------------------------------------------------------- el grafo

    def _build(self, checkpointer: BaseCheckpointSaver | None):
        graph = StateGraph(AgentState)
        graph.add_node("limites", self._node("limites", self._check_limits))
        graph.add_node("modelo", self._node("modelo", self._call_model))
        graph.add_node("confirmar", self._node("confirmar", self._confirm))
        graph.add_node("tools", self._node("tools", self._run_tools))
        graph.add_node("validar", self._node("validar", self._validate))
        graph.add_edge(START, "limites")
        graph.add_conditional_edges("limites", _unless_stopped("seguir"), {"seguir": "modelo", "corte": END})
        graph.add_conditional_edges("modelo", _after_model, {"pide tools": "confirmar", "responde": "validar", "corte": END})
        graph.add_edge("confirmar", "tools")
        graph.add_conditional_edges("tools", _unless_stopped("resultados"), {"resultados": "limites", "corte": END})
        graph.add_conditional_edges("validar", _unless_stopped("corregir"), {"corregir": "limites", "corte": END})
        return graph.compile(checkpointer=checkpointer)

    def _node(self, name: str, action: Callable[[AgentState, Update, Callable[[], float]], None]):
        """Envuelve un nodo: mide su tiempo, convierte un Stop en estado y deja un log."""

        def run(state: AgentState) -> Update:
            started = self._clock()
            update: Update = {}
            detail = ""

            def remaining() -> float:
                return state["budget"]["timeout_s"] - state["active_s"] - (self._clock() - started)

            with self._tracer.span(name) as span:
                try:
                    action(state, update, remaining)
                except Stop as stop:
                    update |= {"stop_reason": stop.reason, "answer": stop.answer}
                    detail = stop.detail
                span.update(
                    output={k: update[k] for k in ("steps", "cost_usd", "stop_reason", "citable") if k in update},
                    level="WARNING" if update.get("stop_reason") not in (None, "respuesta") else "DEFAULT",
                    status_message=detail or None,
                )
            update["active_s"] = state["active_s"] + self._clock() - started
            stopped = update.get("stop_reason")
            logger.log(
                logging.INFO if stopped in (None, "respuesta") else logging.WARNING,
                "nodo=%s pasos=%d costo=%.6f cambia=%s fin=%s %s",
                name, update.get("steps", state["steps"]), update.get("cost_usd", state["cost_usd"]),
                sorted(k for k in update if k != "active_s"), stopped, detail,
            )  # fmt: skip
            return update

        return run

    # ------------------------------------------------------------------ nodos

    def _check_limits(self, state: AgentState, update: Update, remaining: Callable[[], float]) -> None:
        if state["steps"] >= state["budget"]["max_steps"]:
            raise Stop("max_pasos")
        if state["cost_usd"] >= state["budget"]["max_cost_usd"]:
            raise Stop("presupuesto")
        _check_time(remaining)

    def _call_model(self, state: AgentState, update: Update, remaining: Callable[[], float]) -> None:
        system, _ = self._prompt.render(question=state["query"])

        def call():
            return self._provider.chat(
                system,
                state["messages"],
                [tool.spec for tool in self._tools.values()],
                model=self._model.id,
                temperature=self._model.temperature,
                max_tokens=self._model.max_tokens,
                timeout_s=max(0.1, min(self._request_timeout_s, remaining())),
                effort=self._model.effort,
            )

        with self._tracer.span(
            "llm", "generation", model=self._model.id,
            input=[{"role": "system", "content": system}, *state["messages"]],
        ) as span:  # fmt: skip
            try:
                turn = self._with_retries(call, ProviderError, remaining)
            except (ProviderError, ProviderFatalError) as exc:
                span.update(level="ERROR", status_message=str(exc))
                reason = "error_proveedor" if isinstance(exc, ProviderError) else "error_fatal"
                raise Stop(reason, detail=str(exc)) from exc
            span.update(
                output={"text": turn.text, "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in turn.tool_calls]},
                usage_details={"input": turn.prompt_tokens, "output": turn.completion_tokens},
                cost_details={
                    "total": compute_cost(
                        turn.prompt_tokens, turn.completion_tokens,
                        self._model.input_per_1m_usd, self._model.output_per_1m_usd,
                    )
                },
            )  # fmt: skip

        prompt_tokens = state["prompt_tokens"] + turn.prompt_tokens
        completion_tokens = state["completion_tokens"] + turn.completion_tokens
        update |= {
            "steps": state["steps"] + 1,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_usd": compute_cost(
                prompt_tokens, completion_tokens, self._model.input_per_1m_usd, self._model.output_per_1m_usd
            ),
        }
        if turn.truncated:
            raise Stop("salida_truncada")
        update |= {
            "messages": [turn.message] if turn.message is not None else [],
            "pending_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
            "draft": turn.text,
        }

    def _confirm(self, state: AgentState, update: Update, remaining: Callable[[], float]) -> None:
        """Pausa el grafo por cada acción sensible. No ejecuta nada: al retomar, el nodo corre de nuevo.

        Las llamadas inválidas o repetidas no se le muestran al empleado: ``tools`` las rechaza igual.
        """
        approvals: dict[str, bool] = {}
        for raw in state["pending_calls"]:
            call = ToolCall(**raw)
            tool = self._tools.get(call.name)
            if tool is None or tool.confirm is None or state["seen_calls"].get(call_signature(call)):
                continue
            try:
                details = tool.confirm(tool.parse(call.arguments))
            except ToolInputError:
                continue
            approvals[call.id] = interrupt({"action": call.name, "details": details}) is True
        update["approvals"] = approvals

    def _run_tools(self, state: AgentState, update: Update, remaining: Callable[[], float]) -> None:
        seen = dict(state["seen_calls"])
        citable = list(state["citable"])
        update |= {"seen_calls": seen, "citable": citable, "tools_used": []}
        results = [
            self._traced_call(ToolCall(**call), state, seen, citable, update["tools_used"], remaining)
            for call in state["pending_calls"]
        ]
        update |= {"messages": [{"role": "tool", "results": results}], "pending_calls": []}

    def _traced_call(self, call: ToolCall, *args: Any) -> dict[str, Any]:
        with self._tracer.span(call.name, "tool", input=call.arguments) as span:
            try:
                result = self._handle_call(call, *args)
            except Stop as stop:
                span.update(level="ERROR", status_message=f"{stop.reason} {stop.detail}".strip())
                raise
            span.update(output=result["content"], level="WARNING" if result["is_error"] else "DEFAULT")
            return result

    def _handle_call(
        self,
        call: ToolCall,
        state: AgentState,
        seen: dict[str, int],
        citable: list[str],
        used: list[str],
        remaining: Callable[[], float],
    ) -> dict[str, Any]:
        _check_time(remaining)
        signature = call_signature(call)
        repeats = seen.get(signature, 0)
        seen[signature] = repeats + 1
        if repeats >= self._limits.max_repeated_calls:
            raise Stop("llamada_repetida", detail=call.name)
        if repeats:
            return tool_result(call, REPEATED_CALL, True)
        tool = self._tools.get(call.name)
        if tool is None:
            return tool_result(call, f"No existe la herramienta '{call.name}'. Disponibles: {sorted(self._tools)}", True)
        session = ToolSession(state["session"]["employee_email"], f"{state['session']['key']}:{call.id}")
        try:
            if tool.confirm is not None:
                tool.parse(call.arguments)
                if state["approvals"].get(call.id) is not True:  # sin un sí explícito no se ejecuta
                    return tool_result(call, REJECTED, True)
            used.append(call.name)
            output = self._with_retries(lambda: tool.invoke(call.arguments, session), ToolTransientError, remaining)
        except ToolInputError as exc:
            return tool_result(call, str(exc), True)
        except ToolTransientError as exc:
            return tool_result(call, f"La herramienta no está disponible en este momento: {exc}", True)
        except Stop:
            raise
        except Exception as exc:  # ToolFatalError o un bug: seguir solo escondería el problema
            raise Stop("error_fatal", detail=f"{call.name}: {type(exc).__name__}: {exc}") from exc
        citable += [c for c in output.chunk_ids if c not in citable]
        return tool_result(call, output.content, False)

    def _validate(self, state: AgentState, update: Update, remaining: Callable[[], float]) -> None:
        answer = normalize_text(state["draft"])
        if answer and is_refusal(answer, self._prompt.refusal_text):
            raise Stop("respuesta", self._prompt.refusal_text)
        acted = any(name != "search_knowledge" for name in state["tools_used"])
        invented = invented_tickets(answer, state["messages"])
        if invented:
            problem = f"mencionaste tickets que ninguna herramienta devolvió: {invented}."
        else:
            problem = answer_problem(answer, state["citable"], needs_citation=not acted)
        if problem is None:
            raise Stop("respuesta", answer)
        update["messages"] = [correction_message(problem)]

    def _with_retries(self, action: Callable[[], Any], transient: type[Exception], remaining: Callable[[], float]) -> Any:
        return retry_transient(
            action, transient, self._limits, sleep=self._sleep, check_time=lambda: _check_time(remaining)
        )

    # -------------------------------------------------------------- ejecución

    def run(self, query: str, trace_id: str | None = None) -> DeskResponse:
        query = query.strip()
        if not query:
            raise ValueError("la consulta está vacía")
        return self._invoke(self._initial(query, self._limits), trace_id or uuid.uuid4().hex)

    def run_nested(self, task: str, budget: AgentLimits, session: dict[str, str]) -> AgentState:
        """Corre como parte de otro grafo: hereda su checkpointer y su traza."""
        limit = NODES_PER_STEP * (budget.max_steps + 1)
        return self.graph.invoke(self._initial(task, budget, session), {"recursion_limit": limit})

    def _initial(self, query: str, budget: AgentLimits, session: dict[str, str] | None = None) -> AgentState:
        _, user = self._prompt.render(question=query)
        return {
            "query": query,
            "session": session or {"employee_email": "", "key": ""},
            "budget": {
                "max_steps": budget.max_steps,
                "max_cost_usd": budget.max_cost_usd,
                "timeout_s": budget.timeout_s,
            },
            "messages": [{"role": "user", "content": user}],
            "pending_calls": [],
            "approvals": {},
            "draft": "",
            "steps": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "cost_usd": 0.0,
            "active_s": 0.0,
            "seen_calls": {},
            "tools_used": [],
            "citable": [],
            "stop_reason": None,
            "answer": None,
        }

    def resume(self, trace_id: str) -> DeskResponse:
        """Retoma una consulta interrumpida desde su último checkpoint."""
        if not self.graph.get_state(self._config(trace_id)).values:
            raise ValueError(f"no hay ninguna consulta guardada con el id {trace_id}")
        return self._invoke(None, trace_id)

    def _config(self, trace_id: str) -> dict[str, Any]:
        # recursion_limit es la red de seguridad del framework; el corte normal es max_pasos.
        limit = NODES_PER_STEP * (self._limits.max_steps + 1)
        return {"configurable": {"thread_id": trace_id}, "recursion_limit": limit}

    def _invoke(self, state: AgentState | None, trace_id: str) -> DeskResponse:
        options = {"durability": "sync"} if self.graph.checkpointer else {}
        with self._tracer.query(trace_id, "nubbix-desk", input=state["query"] if state else "(reanudada)") as span:
            final = self.graph.invoke(state, self._config(trace_id), **options)
            response = DeskResponse(
                query=final["query"],
                route=None,
                answer=final["answer"] or FALLBACK_ANSWER,
                tools_used=final["tools_used"],
                steps=final["steps"],
                stop_reason=final["stop_reason"],
                cost_usd=final["cost_usd"],
                trace_id=trace_id,
            )
            span.update(
                output=response.answer,
                metadata=response.model_dump(include={"route", "tools_used", "steps", "stop_reason", "cost_usd"}),
                level="DEFAULT" if response.stop_reason == "respuesta" else "WARNING",
            )
        return response

    def diagram(self) -> str:
        return self.graph.get_graph().draw_mermaid().strip()


def _check_time(remaining: Callable[[], float]) -> None:
    if remaining() <= 0:
        raise Stop("tiempo")


def _unless_stopped(otherwise: str) -> Callable[[AgentState], str]:
    return lambda state: "corte" if state["stop_reason"] else otherwise


def _after_model(state: AgentState) -> str:
    if state["stop_reason"]:
        return "corte"
    return "pide tools" if state["pending_calls"] else "responde"


def open_checkpointer(path: Path) -> SqliteSaver:
    path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(path, check_same_thread=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agente único sobre LangGraph.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query")
    group.add_argument("--resume", metavar="TRACE_ID", help="retomar una consulta interrumpida")
    group.add_argument("--diagram", action="store_true", help="imprimir el grafo como Mermaid")
    parser.add_argument("--provider", help="mock o anthropic (default: DEFAULT_PROVIDER)")
    parser.add_argument("--pretty", action="store_true", help="JSON indentado")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
        for noisy in ("httpx", "httpx2", "chromadb"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        rag = load_rag_config()
        name = "mock" if args.diagram else args.provider or settings.default_provider
        tools = [] if args.diagram else [
            search_knowledge_tool(Retriever.open(rag.retrieval.default_strategy, settings, rag))
        ]  # fmt: skip
        tracer = Tracer() if args.diagram else build_tracer()
        agent = GraphAgent(
            build_provider(name),
            load_model_config(name),
            load_prompt(DEFAULT_PROMPT, kind="agent"),
            tools,
            load_agent_limits(),
            request_timeout_s=settings.request_timeout_s,
            checkpointer=None if args.diagram else open_checkpointer(settings.checkpoints_path),
            tracer=tracer,
        )
        if args.diagram:
            print(agent.diagram())
            return 0
        result = agent.resume(args.resume) if args.resume else agent.run(args.query)
    except (ConfigError, PromptError, IndexNotReady, ProviderUnavailable, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result.model_dump(), ensure_ascii=False, indent=2 if args.pretty else None))
    tracer.flush()
    if tracer.enabled:
        logger.info("traza: %s", tracer.url(result.trace_id))
    return 0 if result.stop_reason == "respuesta" else 1


if __name__ == "__main__":
    raise SystemExit(main())
