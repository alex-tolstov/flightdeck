"""Builds connectors from the config and drives the pull loops."""

from __future__ import annotations

import asyncio
import logging
import random

from flightdeck.config import Settings
from flightdeck.connectors.base import Connector
from flightdeck.connectors.registry import available_connectors
from flightdeck.hub import Hub
from flightdeck.models import IngestBatch

log = logging.getLogger("flightdeck.runner")


def build_connectors(settings: Settings, hub: Hub) -> list[Connector]:
    classes = available_connectors()
    connectors: list[Connector] = []
    seen: set[str] = set()
    for cfg in settings.connectors:
        if not cfg.enabled:
            continue
        cls = classes.get(cfg.type)
        if cls is None:
            known = ", ".join(sorted(classes))
            raise ValueError(f"unknown connector type {cfg.type!r}; known: {known}")
        name = cfg.instance_name
        if name in seen:
            raise ValueError(f"two connectors are named {name!r}; give one a 'name'")
        seen.add(name)

        async def emit(batch: IngestBatch, _name: str = name):
            return await hub.ingest(batch, origin=_name)

        options = cfg.options
        if cfg.interval is not None:
            options["interval"] = cfg.interval
        connector = cls(name, options, emit=emit)
        mode = "+".join(m for m, on in (("pull", connector.is_pull), ("push", connector.is_push))
                        if on)
        hub.register_connector(name, cls.type, mode)
        connectors.append(connector)
    return connectors


class Runner:
    def __init__(self, hub: Hub, connectors: list[Connector]) -> None:
        self.hub = hub
        self.connectors = connectors
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        for c in self.connectors:
            await c.start()
            if c.is_pull:
                self._tasks.append(asyncio.create_task(self._loop(c), name=f"poll:{c.name}"))
        self._tasks.append(asyncio.create_task(self._housekeeping(), name="housekeeping"))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for c in self.connectors:
            await c.stop()

    async def poll_once(self, connector: Connector) -> None:
        try:
            batch = await connector.poll()
            if batch:
                await self.hub.ingest(batch, origin=connector.name)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("connector %s failed: %s", connector.name, exc, exc_info=log.isEnabledFor(
                logging.DEBUG))
            await self.hub.connector_failed(connector.name, f"{type(exc).__name__}: {exc}")
        else:
            await self.hub.connector_ok(connector.name)

    async def _loop(self, connector: Connector) -> None:
        interval = float(connector.option("interval", connector.default_interval or 60))
        while True:
            await self.poll_once(connector)
            errors = self.hub.connectors[connector.name].consecutive_errors
            delay = interval if errors == 0 else min(interval * 2**errors, 900)
            await asyncio.sleep(delay * random.uniform(0.9, 1.1))

    async def _housekeeping(self) -> None:
        while True:
            await self.hub.refresh_alerts()  # picks up runs that turned stale
            await self.hub.store.prune_events(self.hub.settings.server.event_retention_days)
            await asyncio.sleep(60)
