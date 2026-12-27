"""Trazas en Langfuse: una por consulta, con cada nodo, llamada al modelo y tool anidados.

Sin claves configuradas todo es un no-op: el sistema funciona igual y no envía nada.
Los emails se enmascaran antes de salir del proceso, salvo los canales públicos que
figuran en la documentación.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.errors import GraphInterrupt

logger = logging.getLogger("tracing")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PUBLIC_EMAILS = {"it@nubbix.com"}


def mask_emails(data: Any) -> Any:
    if isinstance(data, str):
        return EMAIL.sub(lambda m: m[0] if m[0].lower() in PUBLIC_EMAILS else "[email]", data)
    if isinstance(data, dict):
        return {mask_emails(k): mask_emails(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [mask_emails(v) for v in data]
    return data


class _NoSpan:
    def update(self, **_: Any) -> None:
        pass


class Tracer:
    """Tracer sin destino. Es el que se usa por defecto y en los tests."""

    enabled = False

    @contextmanager
    def query(self, trace_id: str, name: str, **fields: Any) -> Iterator[Any]:
        yield _NoSpan()

    @contextmanager
    def span(self, name: str, kind: str = "span", **fields: Any) -> Iterator[Any]:
        yield _NoSpan()

    def url(self, trace_id: str) -> str | None:
        return None

    def flush(self) -> None:
        pass


class LangfuseTracer(Tracer):
    enabled = True

    def __init__(self, client: Any) -> None:
        self._client = client

    @contextmanager
    def query(self, trace_id: str, name: str, **fields: Any) -> Iterator[Any]:
        """Raíz de la traza: usa nuestro trace_id para poder ir de la respuesta a la traza."""
        with self._client.start_as_current_observation(
            trace_context={"trace_id": trace_id}, name=name, as_type="agent", **fields
        ) as span:
            yield span

    @contextmanager
    def span(self, name: str, kind: str = "span", **fields: Any) -> Iterator[Any]:
        waiting = None
        with self._client.start_as_current_observation(name=name, as_type=kind, **fields) as span:
            try:
                yield span
            except GraphInterrupt as exc:  # pausa para confirmar: no es un error de la traza
                span.update(status_message="espera la confirmación del empleado")
                waiting = exc
        if waiting is not None:
            raise waiting

    def url(self, trace_id: str) -> str | None:
        return self._client.get_trace_url(trace_id=trace_id)

    def flush(self) -> None:
        self._client.flush()


def build_tracer() -> Tracer:
    """Langfuse si están las dos claves; si no, un tracer que no envía nada."""
    if not (os.getenv("LANGFUSE_PUBLIC_KEY", "").strip() and os.getenv("LANGFUSE_SECRET_KEY", "").strip()):
        logger.info("sin claves de Langfuse: no se envían trazas")
        return Tracer()
    from langfuse import Langfuse, is_langfuse_span

    # El SDK de Anthropic emite su propia observación por llamada: exportarla también
    # contaría dos veces los tokens y el costo.
    client = Langfuse(mask=lambda *, data, **_: mask_emails(data), should_export_span=is_langfuse_span)
    return LangfuseTracer(client)
