"""Herramientas de los agentes y sus errores tipados.

El tipo de error decide qué hace el loop (triage):

- ToolInputError:     el modelo puede corregirlo -> se le informa y sigue.
- ToolTransientError: puede andar si se repite   -> lo reintenta el código.
- ToolFatalError:     nadie en el loop lo arregla -> se aborta la consulta.

Cualquier otra excepción es un bug y se trata como fatal.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from src.assistant import format_context
from src.providers.base import ToolSpec
from src.retriever import Retriever


class ToolError(RuntimeError):
    pass


class ToolInputError(ToolError):
    pass


class ToolTransientError(ToolError):
    pass


class ToolFatalError(ToolError):
    pass


@dataclass(frozen=True)
class ToolOutput:
    content: str
    chunk_ids: list[str] = field(default_factory=list)  # ids que la respuesta puede citar


@dataclass(frozen=True)
class ToolSession:
    """Lo que la tool sabe y el modelo no elige."""

    employee_email: str
    call_key: str  # única por llamada, estable si se reintenta o se retoma


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    run: Callable[..., ToolOutput]
    with_session: bool = False  # run(args, session) en vez de run(args)
    # Acción sensible: arma lo que se le muestra al empleado antes de ejecutarla.
    confirm: Callable[[Any], dict[str, Any]] | None = None

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.args_model.model_json_schema())

    def parse(self, arguments: dict[str, Any]) -> BaseModel:
        try:
            return self.args_model.model_validate(arguments)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            raise ToolInputError(f"argumentos inválidos: {problems}") from exc

    def invoke(self, arguments: dict[str, Any], session: ToolSession | None = None) -> ToolOutput:
        args = self.parse(arguments)
        if not self.with_session:
            return self.run(args)
        if session is None or not session.employee_email:
            raise ToolFatalError(f"{self.name} necesita saber qué empleado consulta")
        return self.run(args, session)


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=3, max_length=500, description="Qué buscar, en español y sobre un solo tema")


def search_knowledge_tool(
    retriever: Retriever,
    source: str | None = None,
    about: str = "políticas de HR, manual de IT y procesos de Finance",
) -> Tool:
    """``source`` fija el documento por código: el modelo no lo ve ni lo puede cambiar."""

    def run(args: SearchArgs) -> ToolOutput:
        chunks = retriever.retrieve(args.query, source=source)
        return ToolOutput(format_context(chunks) or "Sin resultados.", [c.chunk_id for c in chunks])

    return Tool(
        name="search_knowledge",
        description=(
            f"Busca en la documentación oficial de Nubbix ({about}) "
            "y devuelve los fragmentos más parecidos, cada uno con su id para citarlo. "
            "Siempre devuelve algo: que aparezca un fragmento no significa que responda la consulta."
        ),
        args_model=SearchArgs,
        run=run,
    )
