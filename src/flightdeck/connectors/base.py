"""The connector interface.

A connector turns one external source into ``IngestBatch`` objects.

* A **pull** connector implements ``poll()``; the hub calls it every
  ``interval`` seconds and ingests what it returns.
* A **push** connector implements ``router()`` and receives HTTP calls
  (webhooks, Claude Code hooks). It calls ``self.emit(batch)`` to ingest.
* A connector may do both, e.g. Claude Code: it scans transcripts (pull) and
  receives hooks (push).

Third-party connectors are ordinary Python classes registered through the
``flightdeck.connectors`` entry point group. Sources that are not Python, or
that run on another machine, can skip this interface entirely and POST an
``IngestBatch`` to ``/api/ingest`` (see docs/connectors.md).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

import httpx
from fastapi import APIRouter

from flightdeck.models import IngestBatch

Emit = Callable[[IngestBatch], Awaitable[Any]]


class ConnectorError(RuntimeError):
    """A recoverable failure; the runner records it and retries with backoff."""


class Connector:
    #: The ``type`` used in the config file.
    type: ClassVar[str]
    #: Default seconds between polls; ``None`` for push-only connectors.
    default_interval: ClassVar[float | None] = None

    def __init__(self, name: str, options: dict[str, Any], *, emit: Emit,
                 http: httpx.AsyncClient | None = None) -> None:
        self.name = name
        self.options = options
        self._emit = emit
        self._http = http

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0),
                headers={"User-Agent": "flightdeck/0.1 (+https://github.com/flightdeck)"},
            )
        return self._http

    @property
    def is_pull(self) -> bool:
        return type(self).poll is not Connector.poll

    @property
    def is_push(self) -> bool:
        return type(self).router is not Connector.router

    async def start(self) -> None:
        """Called once before the first poll."""

    async def stop(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def poll(self) -> IngestBatch:
        raise NotImplementedError

    def router(self) -> APIRouter:
        raise NotImplementedError

    async def emit(self, batch: IngestBatch) -> Any:
        return await self._emit(batch)

    def option(self, key: str, default: Any = None) -> Any:
        return self.options.get(key, default)

    def require(self, key: str) -> Any:
        value = self.options.get(key)
        if value in (None, ""):
            raise ConnectorError(f"connector {self.name!r}: option {key!r} is required")
        return value
