"""The FastAPI application: wiring, lifespan and the HTTP API."""

from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from flightdeck import __version__
from flightdeck.bus import Bus
from flightdeck.config import Settings
from flightdeck.connectors.claude_code import ClaudeCodeConnector
from flightdeck.db import create_schema, make_engine, make_sessionmaker
from flightdeck.hub import Hub, IngestResult, Period, UsageSummary
from flightdeck.models import (
    ACTIVE_STATES,
    Alert,
    Balance,
    Event,
    IngestBatch,
    RunState,
)
from flightdeck.report import ProgressReport, build_patch
from flightdeck.runner import Runner, build_connectors
from flightdeck.store import Store
from flightdeck.views import RunView


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    engine = make_engine(settings.server.database_url)
    store = Store(engine, make_sessionmaker(engine))
    hub = Hub(store, Bus(), settings)
    connectors = build_connectors(settings, hub)
    runner = Runner(hub, connectors)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await create_schema(engine)
        await runner.start()
        try:
            yield
        finally:
            await runner.stop()
            await engine.dispose()

    app = FastAPI(title="Flightdeck", version=__version__, lifespan=lifespan)
    app.state.hub = hub
    app.state.runner = runner
    app.state.settings = settings
    if settings.server.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.server.cors_origins,
                           allow_methods=["*"], allow_headers=["*"])

    def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        token = settings.server.ingest_token
        if not token:
            return
        expected = f"Bearer {token}"
        if not authorization or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="missing or wrong bearer token")

    write = [Depends(require_token)]
    api = APIRouter(prefix="/api")

    # -- read ---------------------------------------------------------------

    @api.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @api.get("/overview")
    async def overview() -> dict[str, Any]:
        return await hub.overview()

    @api.get("/runs", response_model=list[RunView])
    async def list_runs(
        state: Annotated[list[RunState] | None, Query()] = None,
        active: bool = False,
        limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    ) -> list[RunView]:
        states = state or ([*ACTIVE_STATES, RunState.failed] if active else None)
        return [RunView.of(r) for r in await store.list_runs(states=states, limit=limit)]

    @api.get("/runs/{run_id}", response_model=RunView)
    async def get_run(run_id: str) -> RunView:
        run = await store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return RunView.of(run)

    @api.get("/events", response_model=list[Event])
    async def list_events(limit: Annotated[int, Query(ge=1, le=1000)] = 100,
                          run_id: str | None = None) -> list[Event]:
        return await store.list_events(limit=limit, run_id=run_id)

    @api.get("/usage", response_model=UsageSummary)
    async def usage(period: Period = "today") -> UsageSummary:
        return await hub.usage_summary(period)

    @api.get("/balances", response_model=list[Balance])
    async def balances() -> list[Balance]:
        return await store.list_balances()

    @api.get("/alerts", response_model=list[Alert])
    async def alerts() -> list[Alert]:
        return await hub.alerts()

    @api.get("/stream", summary="Server-sent events: run.updated, event.created, ...")
    async def stream(request: Request) -> EventSourceResponse:
        async def gen() -> AsyncIterator[dict[str, str]]:
            async with hub.bus.subscribe() as queue:
                yield {"event": "hello", "data": json.dumps({"version": __version__})}
                while not await request.is_disconnected():
                    try:
                        topic, payload = await asyncio.wait_for(queue.get(), timeout=15)
                    except TimeoutError:
                        continue  # sse-starlette sends its own keep-alive pings
                    yield {"event": topic, "data": json.dumps(payload, default=str)}

        return EventSourceResponse(gen(), ping=15)

    # -- write --------------------------------------------------------------

    @api.post("/ingest", response_model=IngestResult, dependencies=write,
              summary="Push an IngestBatch from an external exporter")
    async def ingest(batch: IngestBatch,
                     x_flightdeck_source: Annotated[str | None, Header()] = None
                     ) -> IngestResult:
        return await hub.ingest(batch, origin=x_flightdeck_source or "ingest")

    @api.post("/report", response_model=RunView, dependencies=write,
              summary="Agent progress report: phases, ETA, message")
    async def report(body: ProgressReport) -> RunView:
        run = await hub.find_run_for_report(run_id=body.run_id, cwd=body.cwd)
        patch = build_patch(body, run, source="agent")
        await hub.ingest(IngestBatch(runs=[patch]), origin="agent")
        stored = await store.get_run(patch.id)
        assert stored is not None
        return RunView.of(stored)

    app.include_router(api)

    # Push connectors get their own routes, e.g. /api/connectors/claude_code/hook.
    hooks_alias_taken = False
    for connector in connectors:
        if not connector.is_push:
            continue
        app.include_router(connector.router(), prefix=f"/api/connectors/{connector.name}",
                           dependencies=write, tags=[f"connector:{connector.name}"])
        if isinstance(connector, ClaudeCodeConnector) and not hooks_alias_taken:
            # A short, stable path for the first Claude Code connector's hooks.
            app.include_router(connector.router(), prefix="/api/hooks/claude-code",
                               dependencies=write, include_in_schema=False)
            hooks_alias_taken = True

    web_dir = settings.server.web_dir
    if web_dir and Path(web_dir).is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app
