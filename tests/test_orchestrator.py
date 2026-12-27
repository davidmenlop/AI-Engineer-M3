"""Tests del router y del orquestador con modelos falsos (sin red).

Ejecutar: python tests/test_orchestrator.py
"""

from __future__ import annotations

import json
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

from _runner import run
from test_handwritten_agent import LIMITS, MODEL, ScriptedProvider, ask, say

from agents.graph_agent import GraphAgent, open_checkpointer
from agents.orchestrator import OUT_OF_SCOPE, Desk, build_desk
from evals.dataset import SOURCE_DOMAIN
from src.agent_common import FALLBACK_ANSWER
from src.config import REPO_ROOT, DeskConfig, load_desk_config, load_rag_config, load_settings
from src.prompts import for_area, load_prompt
from src.providers.base import LLMProvider, LLMResponse, ProviderFatalError
from src.retriever import Retriever
from src.router import Router
from src.tools import SearchArgs, Tool, ToolOutput, search_knowledge_tool

EMAIL = "ana.perez@nubbix.com"
DOMAINS = ["HR", "IT", "Finance"]
CONFIG = DeskConfig(max_steps=12, max_cost_usd=1.0, timeout_s=60, specialists={})
SPECIALIST = load_prompt("specialist_v1", kind="agent")


def routes(*pairs) -> str:
    return json.dumps({"routes": [{"domain": d, "task": t} for d, t in pairs]})


class RouterProvider(LLMProvider):
    name = "router"

    def __init__(self, *texts) -> None:
        self.texts = list(texts)
        self.prompts: list[str] = []

    def complete(self, system, user, **kwargs):
        self.prompts.append(user)
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        if isinstance(text, Exception):
            raise text
        return LLMResponse(text, 100, 10, "api")


class DeskHarness:
    def __init__(self, *router_texts, scripts=None, config=CONFIG, checkpointer=None) -> None:
        self.router = RouterProvider(*router_texts)
        self.models = {
            d: ScriptedProvider(*(scripts or {}).get(d, [ask("dato"), say(f"Respuesta de {d} [{d.lower()}.md_0].")]))
            for d in DOMAINS
        }
        self.searches: list[str] = []
        specialists = {
            d: GraphAgent(self.models[d], MODEL, for_area(SPECIALIST, d), [self._tool(d)], LIMITS, request_timeout_s=30)
            for d in DOMAINS
        }
        router = Router(self.router, MODEL, load_prompt("router_v1", kind="router"), DOMAINS, max_retries=2)
        self.desk = Desk(router, specialists, config, LIMITS, request_timeout_s=30, checkpointer=checkpointer)

    def _tool(self, domain: str) -> Tool:
        def search(args: SearchArgs) -> ToolOutput:
            self.searches.append(domain)
            return ToolOutput("dato", [f"{domain.lower()}.md_0"])

        return Tool("search_knowledge", "busca", SearchArgs, search)


# ---------------------------------------------------------------------- routing


def test_single_domain_goes_to_one_specialist_with_the_original_query():
    h = DeskHarness(routes(("IT", "reescrita por el router")))
    result = h.desk.run("¿Cómo pido acceso a Jira?", EMAIL)
    assert (result.route, result.answer, result.stop_reason) == (["IT"], "Respuesta de IT [it.md_0].", "respuesta")
    assert h.searches == ["IT"]
    assert result.agents[0].task == "¿Cómo pido acceso a Jira?"
    assert result.steps == 3 and abs(result.cost_usd - 330 / 1_000_000) < 1e-12


def test_cross_domain_merges_in_fixed_order_with_each_part():
    h = DeskHarness(routes(("Finance", "reintegro"), ("IT", "robo")))
    result = h.desk.run("Me robaron la notebook, ¿qué hago y me reintegran los gastos?", EMAIL)
    assert result.route == ["IT", "Finance"]
    assert result.answer == "IT: Respuesta de IT [it.md_0].\n\nFinance: Respuesta de Finance [finance.md_0]."
    seen = h.models["Finance"].histories[0][0]["content"]
    assert "reintegro" in seen and "robaron" not in seen  # cada uno recibe solo su parte


def test_specialists_run_in_parallel():
    barrier = threading.Barrier(2, timeout=5)  # si corrieran en serie, el primero vencería acá

    def together(domain):
        def turn():
            barrier.wait()
            return say(f"Listo {domain}.")
        return turn

    h = DeskHarness(routes(("HR", "una parte"), ("IT", "otra parte")), scripts={d: [together(d)] for d in ("HR", "IT")})
    assert h.desk.run("algo de HR e IT", EMAIL).stop_reason == "respuesta"


def test_out_of_scope_calls_no_specialist():
    h = DeskHarness(routes())
    result = h.desk.run("¿Me recomendás un restaurante?", EMAIL)
    assert (result.route, result.answer, result.stop_reason) == ([], OUT_OF_SCOPE, "fuera_de_alcance")
    assert h.searches == [] and result.steps == 1


def test_unknown_domain_is_corrected():
    h = DeskHarness(routes(("Legal", "contrato")), routes(("HR", "contrato")))
    result = h.desk.run("una consulta", EMAIL)
    assert (result.route, result.steps) == (["HR"], 4)
    assert "Legal" in h.router.prompts[1]


def test_router_that_never_validates_stops_without_guessing():
    for bad in ("no es json", routes(("Legal", "contrato")), routes(("IT", "una"), ("IT", "otra")), '{"routes": "IT"}'):
        h = DeskHarness(bad)
        result = h.desk.run("una consulta", EMAIL)
        assert (result.stop_reason, result.route, result.answer) == ("error_router", [], FALLBACK_ANSWER)
        assert h.searches == []


def test_fatal_provider_error_in_router_stops():
    assert DeskHarness(ProviderFatalError("401")).desk.run("una consulta", EMAIL).stop_reason == "error_fatal"


# ------------------------------------------------------------------ presupuesto


def test_budget_is_shared_between_specialists():
    def endless(prefix):
        counter = iter(range(1000))
        return [lambda: ask(f"{prefix} {next(counter)}")]

    h = DeskHarness(
        routes(("HR", "una parte"), ("IT", "otra parte")),
        scripts={"HR": endless("a"), "IT": endless("b")},
        config=replace(CONFIG, max_steps=6),
    )
    result = h.desk.run("consulta que no termina", EMAIL)
    assert [a.steps for a in result.agents] == [2, 2]
    assert (result.stop_reason, result.steps) == ("max_pasos", 5)


def test_one_failing_specialist_does_not_hide_the_other():
    h = DeskHarness(
        routes(("HR", "una parte"), ("IT", "otra parte")), scripts={"IT": [ProviderFatalError("401")]}
    )
    result = h.desk.run("dos partes", EMAIL)
    assert result.stop_reason == "error_fatal"
    assert "Respuesta de HR" in result.answer and FALLBACK_ANSWER in result.answer


# --------------------------------------------------------- permisos y persistencia


def test_search_is_restricted_to_the_domain_document():
    settings, rag = load_settings(), load_rag_config()
    retriever = Retriever.open("structural", settings, rag)
    queries = ("vacaciones", "contraseña y MFA", "reintegro de gastos", "sueldo", "ticket")
    for scope in load_desk_config().specialists.values():
        tool = search_knowledge_tool(retriever, scope["source"], scope["about"])
        found = [c for q in queries for c in tool.invoke({"query": q}).chunk_ids]
        assert found and all(c.startswith(scope["source"]) for c in found), (scope, found)


def test_specialists_match_the_dataset_domains():
    assert {s["source"]: d for d, s in load_desk_config().specialists.items()} == SOURCE_DOMAIN


def test_checkpoints_keep_the_final_state():
    with tempfile.TemporaryDirectory() as folder:
        saver = open_checkpointer(Path(folder) / "c.sqlite")
        h = DeskHarness(routes(("HR", "una parte"), ("IT", "otra parte")), checkpointer=saver)
        h.desk.run("dos partes", EMAIL, trace_id="t1")
        saved = h.desk.graph.get_state({"configurable": {"thread_id": "t1"}}).values
        saver.conn.close()
    assert saved["stop_reason"] == "respuesta" and len(saved["results"]) == 2


def test_readme_diagram_matches_the_graph():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert build_desk("mock", checkpoints=False).diagram() in readme, (
        "actualizá el README con: python -m agents.orchestrator --diagram"
    )


if __name__ == "__main__":
    raise SystemExit(run(globals()))
