"""Router: decide qué especialistas atienden la consulta. No la responde.

La salida del modelo se valida antes de usarla. Un dominio inexistente, repetido o un JSON
roto se le devuelve con el motivo; si no se corrige, el orquestador corta con
``error_router`` en lugar de adivinar un destino.
"""

from __future__ import annotations

from collections.abc import Collection

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.config import ModelConfig
from src.llm import CallResult, OutputRejected, call_validated, extract_json
from src.prompts import PromptSpec
from src.providers.base import LLMProvider


class Route(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    domain: str
    task: str = Field(min_length=3)


class RouterOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routes: list[Route]


class Router:
    def __init__(
        self,
        provider: LLMProvider,
        model: ModelConfig,
        prompt: PromptSpec,
        domains: Collection[str],
        *,
        max_retries: int,
    ) -> None:
        if prompt.kind != "router":
            raise ValueError("el router necesita un prompt de tipo router")
        self._provider = provider
        self.model = model
        self.prompt = prompt
        self._domains = list(domains)
        self._max_retries = max_retries

    def route(self, query: str, timeout_s: float) -> CallResult[list[Route]]:
        system, user = self.prompt.render(question=query)
        result = call_validated(
            self._provider, self.model, system, user, self._parse,
            max_retries=self._max_retries, timeout_s=timeout_s,
        )  # fmt: skip
        if result.value is not None and len(result.value) == 1:
            # Con un solo destino no hace falta reescribir: la consulta original no pierde nada.
            result.value = [Route(domain=result.value[0].domain, task=query)]
        return result

    def _parse(self, text: str) -> list[Route]:
        try:
            routes = RouterOutput.model_validate(extract_json(text)).routes
        except ValidationError as exc:
            raise OutputRejected(f"el JSON no tiene la forma pedida: {exc.errors()[0]['msg']}") from exc
        domains = [r.domain for r in routes]
        unknown = [d for d in domains if d not in self._domains]
        if unknown:
            raise OutputRejected(f"dominios inexistentes: {unknown}. Opciones: {self._domains}")
        if len(set(domains)) != len(domains):
            raise OutputRejected("hay dominios repetidos: juntá sus partes en una sola ruta")
        return sorted(routes, key=lambda r: self._domains.index(r.domain))
