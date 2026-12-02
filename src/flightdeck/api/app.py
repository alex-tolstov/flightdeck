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
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from flightdeck import __version__
from flightdeck.artifacts import ArtifactAccessError, render_markdown_html, resolve_artifact_path
from flightdeck.bus import Bus
from flightdeck.config import Settings
from flightdeck.connectors.antigravity import AntigravityConnector
from flightdeck.connectors.claude_code import ClaudeCodeConnector
from flightdeck.connectors.codex import CodexConnector
from flightdeck.connectors.gemini_cli import GeminiCLIConnector
from flightdeck.db import create_schema, make_engine, make_sessionmaker
from flightdeck.hub import Hub, IngestResult, Period, UsageSummary
from flightdeck.models import (
    ACTIVE_STATES,
    Alert,
    Balance,
    Directive,
    DirectiveKind,
    Event,
    IngestBatch,
    QuotaWindow,
    RunState,
)
from flightdeck.report import ProgressReport, build_patch
from flightdeck.runner import Runner, build_connectors
from flightdeck.store import Store
from flightdeck.sysinfo import SystemMetrics
from flightdeck.views import RunView


class DirectiveCreate(BaseModel):
    kind: DirectiveKind = DirectiveKind.request_status
    text: str = ""
    dialog_id: str | None = None
    ttl_seconds: int | None = Field(None, ge=1, le=86400)


class ReplyCreate(BaseModel):
    text: str = Field(..., min_length=1)
    dialog_id: str | None = None


class DialogDismiss(BaseModel):
    reason: str = "user_dismissed"
    dialog_id: str | None = None


class TitleUpdate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)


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
        system_stop = asyncio.Event()

        async def _system_loop() -> None:
            while not system_stop.is_set():
                try:
                    await hub.sample_system(publish=True)
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(system_stop.wait(), timeout=10.0)
                except TimeoutError:
                    continue

        system_task = asyncio.create_task(_system_loop(), name="flightdeck-system-sampler")
        try:
            yield
        finally:
            system_stop.set()
            system_task.cancel()
            try:
                await system_task
            except asyncio.CancelledError:
                pass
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

    @api.get("/quotas", response_model=list[QuotaWindow])
    async def quotas() -> list[QuotaWindow]:
        return await store.list_quotas()

    @api.get("/system", response_model=SystemMetrics)
    async def system_metrics() -> SystemMetrics:
        return await hub.get_system()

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
              summary="Agent progress report: phases, ETA, message, panel")
    async def report(body: ProgressReport) -> RunView:
        run = await hub.find_run_for_report(
            run_id=body.run_id,
            cwd=body.cwd,
            harness=body.harness,
            session_id=body.session_id,
        )
        patch = build_patch(body, run, source="agent")
        await hub.ingest(IngestBatch(runs=[patch]), origin="agent")
        stored = await store.get_run(patch.id)
        assert stored is not None
        return RunView.of(stored)

    @api.get("/runs/{run_id}/directives", response_model=list[Directive],
             summary="List recent directives for a run")
    async def list_directives(run_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 20
                              ) -> list[Directive]:
        return await hub.list_directives(run_id, limit=limit)

    @api.post("/runs/{run_id}/directives", response_model=Directive, dependencies=write,
              summary="Enqueue a Hub->Agent directive (request_status, note, reply)")
    async def create_directive(run_id: str, body: DirectiveCreate) -> Directive:
        run = await store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return await hub.enqueue_directive(
            run_id,
            body.kind,
            body.text,
            dialog_id=body.dialog_id,
            ttl_seconds=body.ttl_seconds,
        )

    @api.post("/runs/{run_id}/directives/claim", response_model=list[Directive], dependencies=write,
              summary="Atomically claim pending directives for hook or MCP delivery")
    async def claim_directives(run_id: str) -> list[Directive]:
        return await hub.claim_directives(run_id)

    @api.post("/runs/{run_id}/reply", response_model=RunView, dependencies=write,
              summary="Answer a waiting agent dialog or send a reply")
    async def reply_run(run_id: str, body: ReplyCreate) -> RunView:
        try:
            updated = await hub.reply_to_run(run_id, body.text, dialog_id=body.dialog_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        return RunView.of(updated)

    @api.post("/runs/{run_id}/dialogs/dismiss", response_model=RunView, dependencies=write,
              summary="Dismiss or expire an open agent dialog")
    async def dismiss_dialog(run_id: str, body: DialogDismiss) -> RunView:
        try:
            updated = await hub.dismiss_dialog(
                run_id, reason=body.reason, dialog_id=body.dialog_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        return RunView.of(updated)

    @api.post("/runs/{run_id}/title", response_model=RunView, dependencies=write,
              summary="Rename a run with a user-chosen title")
    async def rename_run(run_id: str, body: TitleUpdate) -> RunView:
        try:
            updated = await hub.rename_run(run_id, body.title)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="run not found") from exc
        return RunView.of(updated)

    @api.get("/runs/{run_id}/dialogs/{dialog_id}/wait",
             summary="Long-poll until a user answers a waiting dialog")
    async def wait_dialog(
        run_id: str,
        dialog_id: str,
        wait_seconds: Annotated[float, Query(alias="timeout", ge=0.1, le=300.0)] = 60.0,
    ) -> dict[str, Any]:
        answer = await hub.wait_for_dialog_reply(run_id, dialog_id, wait_seconds=wait_seconds)
        return {"answered": answer is not None, "answer": answer}

    @api.get("/runs/{run_id}/artifacts/{artifact_id}",
             summary="Open a registered run artifact in a separate browser tab")
    async def get_artifact(run_id: str, artifact_id: str) -> Response:
        run = await store.get_run(run_id)
        if run is None or not run.panel:
            raise HTTPException(status_code=404, detail="artifact not found")
        artifact = next((a for a in run.panel.artifacts if a.id == artifact_id), None)
        if artifact is None:
            raise HTTPException(status_code=404, detail="artifact not found")
        if artifact.kind == "url":
            if not artifact.target.startswith(("http://", "https://")):
                raise HTTPException(status_code=400, detail="only http(s) artifact URLs allowed")
            return RedirectResponse(url=artifact.target, status_code=302)
        try:
            resolved, media_type = resolve_artifact_path(
                artifact, run, settings.server.artifact_roots
            )
        except ArtifactAccessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        if media_type == "text/markdown":
            content = resolved.read_text(encoding="utf-8", errors="replace")
            return HTMLResponse(render_markdown_html(artifact.label, content))
        return FileResponse(path=resolved, media_type=media_type)

    app.include_router(api)

    # Push connectors get their own routes, e.g. /api/connectors/claude_code/hook.
    aliases: dict[type, tuple[str, bool]] = {
        ClaudeCodeConnector: ("/api/hooks/claude-code", False),
        AntigravityConnector: ("/api/hooks/antigravity", False),
        CodexConnector: ("/api/hooks/codex", False),
        GeminiCLIConnector: ("/api/hooks/gemini-cli", False),
    }
    for connector in connectors:
        if not connector.is_push:
            continue
        app.include_router(connector.router(), prefix=f"/api/connectors/{connector.name}",
                           dependencies=write, tags=[f"connector:{connector.name}"])
        for cls, (path, taken) in list(aliases.items()):
            if isinstance(connector, cls) and not taken:
                app.include_router(connector.router(), prefix=path,
                                   dependencies=write, include_in_schema=False)
                aliases[cls] = (path, True)

    web_dir = settings.server.web_dir
    if web_dir and Path(web_dir).is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app
