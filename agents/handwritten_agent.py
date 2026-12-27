"""Agente con el loop escrito a mano, sin framework.

    modelo -> ¿pide tools? -- sí --> ejecutarlas --> resultados al historial --> modelo
                           -- no --> validar la respuesta --> fin

Un "paso" es una llamada al modelo. El loop termina siempre por una de estas razones:

    respuesta          el modelo contestó y la respuesta pasó la validación
    max_pasos          se agotaron los pasos
    presupuesto        se alcanzó el costo máximo
    tiempo             se alcanzó el tiempo máximo
    llamada_repetida   insistió con la misma tool y los mismos argumentos
    salida_truncada    el modelo llegó a max_tokens: su salida está incompleta
    error_proveedor    el LLM siguió fallando después de los reintentos
    error_fatal        error que no se arregla reintentando ni informando al modelo

Uso:
    python -m agents.handwritten_agent --query "¿Cuándo se depositan los sueldos?" --pretty
    python -m agents.handwritten_agent --query "..." --provider anthropic
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from src.citations import extract_citations, is_refusal, normalize_text, unknown_citations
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
from src.prompts import PromptError, PromptSpec, load_prompt
from src.providers.base import (
    ChatResponse,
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
from src.tools import Tool, ToolInputError, ToolOutput, ToolTransientError, search_knowledge_tool
from src.vector_store import IndexNotReady

logger = logging.getLogger("agent")
DEFAULT_PROMPT = "single_agent_v1"
FALLBACK_ANSWER = (
    "No pude completar tu consulta de forma confiable. "
    "Probá reformularla o escribí directamente a People, IT o Finance."
)


class Stop(Exception):
    """Corte del loop. Lleva el stop_reason y, si terminó bien, la respuesta."""

    def __init__(self, reason: str, answer: str | None = None, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.answer = answer
        self.detail = detail


@dataclass
class State:
    messages: list[Message]
    deadline: float
    steps: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seen_calls: Counter[str] = field(default_factory=Counter)
    tools_used: list[str] = field(default_factory=list)
    citable: list[str] = field(default_factory=list)


class HandwrittenAgent:
    def __init__(
        self,
        provider: LLMProvider,
        model: ModelConfig,
        prompt: PromptSpec,
        tools: list[Tool],
        limits: AgentLimits,
        *,
        request_timeout_s: float,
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
        self._clock = clock
        self._sleep = sleep

    # -------------------------------------------------------------- el loop

    def run(self, query: str) -> DeskResponse:
        query = query.strip()
        if not query:
            raise ValueError("la consulta está vacía")
        system, user = self._prompt.render(question=query)
        state = State([{"role": "user", "content": user}], deadline=self._clock() + self._limits.timeout_s)
        try:
            while True:
                self._check_limits(state)
                turn = self._call_model(system, state)
                if turn.tool_calls:
                    results = [self._handle_call(call, state) for call in turn.tool_calls]
                    state.messages.append({"role": "tool", "results": results})
                else:
                    self._finish_or_correct(turn.text, state)
        except Stop as stop:
            return self._result(query, state, stop)

    # ------------------------------------------------------- stopping rules

    def _check_limits(self, state: State) -> None:
        """Antes de cada llamada al modelo: así el costo se excede, como mucho, en una."""
        if state.steps >= self._limits.max_steps:
            raise Stop("max_pasos")
        if state.cost_usd >= self._limits.max_cost_usd:
            raise Stop("presupuesto")
        self._check_time(state)

    def _check_time(self, state: State) -> None:
        if self._clock() >= state.deadline:
            raise Stop("tiempo")

    def _check_repeated(self, call: ToolCall, state: State) -> bool:
        """True si es una repetición tolerada; corta si el modelo insiste."""
        signature = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)}"
        repeats = state.seen_calls[signature]
        state.seen_calls[signature] += 1
        if repeats >= self._limits.max_repeated_calls:
            raise Stop("llamada_repetida", detail=call.name)
        return repeats > 0

    # ----------------------------------------------------- triage de errores

    def _with_retries(self, action: Callable[[], Any], transient: type[Exception], state: State) -> Any:
        """Reintenta solo errores transitorios, con espera creciente y sin pasar el tiempo máximo."""
        for attempt in range(self._limits.max_retries + 1):
            try:
                return action()
            except transient as exc:
                if attempt == self._limits.max_retries:
                    raise
                logger.warning("error transitorio (intento %d): %s", attempt + 1, exc)
                self._sleep(self._limits.retry_backoff_s * 2**attempt)
                self._check_time(state)

    def _call_model(self, system: str, state: State) -> ChatResponse:
        def call() -> ChatResponse:
            return self._provider.chat(
                system,
                state.messages,
                [tool.spec for tool in self._tools.values()],
                model=self._model.id,
                temperature=self._model.temperature,
                max_tokens=self._model.max_tokens,
                timeout_s=max(0.1, min(self._request_timeout_s, state.deadline - self._clock())),
                effort=self._model.effort,
            )

        try:
            turn = self._with_retries(call, ProviderError, state)
        except ProviderError as exc:
            raise Stop("error_proveedor", detail=str(exc)) from exc
        except ProviderFatalError as exc:
            raise Stop("error_fatal", detail=str(exc)) from exc

        state.steps += 1
        state.prompt_tokens += turn.prompt_tokens
        state.completion_tokens += turn.completion_tokens
        state.cost_usd = compute_cost(
            state.prompt_tokens, state.completion_tokens,
            self._model.input_per_1m_usd, self._model.output_per_1m_usd,
        )  # fmt: skip
        logger.info(
            "paso=%d tools=%s tokens=%d/%d costo_acumulado=%.6f",
            state.steps, [c.name for c in turn.tool_calls], turn.prompt_tokens, turn.completion_tokens, state.cost_usd,
        )
        if turn.truncated:
            raise Stop("salida_truncada")
        if turn.message is not None:
            state.messages.append(turn.message)
        return turn

    def _handle_call(self, call: ToolCall, state: State) -> dict[str, Any]:
        """Ejecuta una tool y clasifica su error: informar al modelo, reintentar o abortar."""
        self._check_time(state)
        if self._check_repeated(call, state):
            return _tool_result(call, "Ya hiciste esta misma llamada. Usá el resultado anterior o cambiá los argumentos.", True)
        tool = self._tools.get(call.name)
        if tool is None:
            return _tool_result(call, f"No existe la herramienta '{call.name}'. Disponibles: {sorted(self._tools)}", True)
        state.tools_used.append(call.name)
        try:
            output: ToolOutput = self._with_retries(lambda: tool.invoke(call.arguments), ToolTransientError, state)
        except ToolInputError as exc:
            logger.info("tool=%s rechazó los argumentos: %s", call.name, exc)
            return _tool_result(call, str(exc), True)
        except ToolTransientError as exc:
            logger.warning("tool=%s sigue fallando: %s", call.name, exc)
            return _tool_result(call, f"La herramienta no está disponible en este momento: {exc}", True)
        except Stop:
            raise
        except Exception as exc:  # ToolFatalError o un bug: seguir solo escondería el problema
            raise Stop("error_fatal", detail=f"{call.name}: {type(exc).__name__}: {exc}") from exc
        state.citable += [c for c in output.chunk_ids if c not in state.citable]
        return _tool_result(call, output.content, False)

    # ---------------------------------------------------- respuesta final

    def _finish_or_correct(self, text: str, state: State) -> None:
        """Termina si la respuesta es válida; si no, le dice al modelo qué corregir (gasta un paso)."""
        answer = normalize_text(text)
        if answer and is_refusal(answer, self._prompt.refusal_text):
            raise Stop("respuesta", self._prompt.refusal_text)
        problem = self._answer_problem(answer, state)
        if problem is None:
            raise Stop("respuesta", answer)
        logger.warning("respuesta rechazada: %s", problem)
        state.messages.append(
            {"role": "user", "content": f"Tu respuesta no cumplió las reglas: {problem}\nRespondé de nuevo corrigiendo eso."}
        )

    @staticmethod
    def _answer_problem(answer: str, state: State) -> str | None:
        if not answer:
            return "está vacía."
        cited = extract_citations(answer)
        unknown = unknown_citations(cited, state.citable)
        if unknown:
            return f"citaste ids que no recuperaste: {unknown}. Ids válidos: {state.citable}."
        if state.citable and not cited:
            return "no tiene citas. Citá cada fragmento usado, o devolvé el texto fijo si no contienen la respuesta."
        return None

    def _result(self, query: str, state: State, stop: Stop) -> DeskResponse:
        trace_id = uuid.uuid4().hex
        level = logging.INFO if stop.reason == "respuesta" else logging.WARNING
        logger.log(level, "fin=%s pasos=%d costo=%.6f trace=%s %s",
                   stop.reason, state.steps, state.cost_usd, trace_id, stop.detail)  # fmt: skip
        return DeskResponse(
            query=query,
            route=None,
            answer=stop.answer or FALLBACK_ANSWER,
            tools_used=state.tools_used,
            steps=state.steps,
            stop_reason=stop.reason,
            cost_usd=state.cost_usd,
            trace_id=trace_id,
        )


def _tool_result(call: ToolCall, content: str, is_error: bool) -> dict[str, Any]:
    return {"tool_call_id": call.id, "content": content, "is_error": is_error}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agente con el loop escrito a mano.")
    parser.add_argument("--query", required=True)
    parser.add_argument("--provider", help="mock o anthropic (default: DEFAULT_PROVIDER)")
    parser.add_argument("--pretty", action="store_true", help="JSON indentado")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
        for noisy in ("httpx", "httpx2", "chromadb"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        rag = load_rag_config()
        name = args.provider or settings.default_provider
        agent = HandwrittenAgent(
            build_provider(name),
            load_model_config(name),
            load_prompt(DEFAULT_PROMPT, kind="agent"),
            [search_knowledge_tool(Retriever.open(rag.retrieval.default_strategy, settings, rag))],
            load_agent_limits(),
            request_timeout_s=settings.request_timeout_s,
        )
        result = agent.run(args.query)
    except (ConfigError, PromptError, IndexNotReady, ProviderUnavailable, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result.model_dump(), ensure_ascii=False, indent=2 if args.pretty else None))
    return 0 if result.stop_reason == "respuesta" else 1


if __name__ == "__main__":
    raise SystemExit(main())
