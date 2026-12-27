"""Contrato común de los proveedores LLM."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(RuntimeError):
    """Error transitorio o del proveedor. El pipeline lo trata como reintentable."""


class ProviderUnavailable(RuntimeError):
    """Proveedor desconocido, no implementado o sin credenciales. Se detecta antes de llamar."""


class ProviderFatalError(RuntimeError):
    """Error del proveedor que no se corrige reintentando (p. ej. clave inválida)."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    prompt_tokens: int
    completion_tokens: int
    token_source: str


@dataclass(frozen=True)
class ToolSpec:
    """Lo que el modelo ve de una herramienta."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ChatResponse:
    """Un turno del modelo: texto, pedidos de herramientas, o ambos.

    ``message`` es el turno listo para volver al historial. Conserva los bloques
    originales del proveedor porque los modelos que piensan exigen recibirlos sin
    cambios junto con el resultado de sus herramientas.
    """

    text: str
    tool_calls: list[ToolCall]
    truncated: bool
    prompt_tokens: int
    completion_tokens: int
    token_source: str
    message: dict[str, Any] | None = field(default=None)


# El historial es una lista de dicts serializables (el grafo los guarda en checkpoints):
#   {"role": "user", "content": str}
#   {"role": "assistant", "content": <bloques del proveedor>}
#   {"role": "tool", "results": [{"tool_call_id": str, "content": str, "is_error": bool}]}
Message = dict[str, Any]


class LLMProvider(ABC):
    name: str

    def chat(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        *,
        model: str,
        temperature: float | None,
        max_tokens: int,
        timeout_s: float,
        effort: str | None = None,
    ) -> ChatResponse:
        """Un turno de conversación con herramientas. Opcional por proveedor."""
        raise ProviderUnavailable(f"el proveedor '{self.name}' no soporta herramientas; usá anthropic o mock")

    @abstractmethod
    def complete(
        self,
        system: str,
        user: str,
        *,
        model: str,
        temperature: float | None,
        max_tokens: int,
        timeout_s: float,
        effort: str | None = None,
    ) -> LLMResponse:
        """Una llamada al modelo.

        ``temperature`` y ``effort`` son opcionales: ``None`` significa "no enviar el
        parámetro". Cada proveedor decide qué acepta y falla explícitamente si recibe
        un valor que su API rechaza.
        """
        raise NotImplementedError
