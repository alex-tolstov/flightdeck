"""The hub: merges what sources send, stores it and fans changes out."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from flightdeck.alerts import ConnectorStatus, derive_alerts
from flightdeck.bus import Bus
from flightdeck.config import Settings
from flightdeck.merge import apply_patch
from flightdeck.models import (
    ACTIVE_STATES,
    Alert,
    Event,
    EventLevel,
    IngestBatch,
    Run,
    RunState,
    Usage,
    utcnow,
)
from flightdeck.store import Store

Period = Literal["today", "7d", "30d"]

_STATE_EVENTS: dict[RunState, tuple[str, EventLevel]] = {
    RunState.working: ("is working", EventLevel.info),
    RunState.waiting: ("is waiting for input", EventLevel.warning),
    RunState.review: ("is ready for review", EventLevel.success),
    RunState.failed: ("failed", EventLevel.error),
    RunState.done: ("finished", EventLevel.success),
}


class IngestResult(BaseModel):
    runs: int = 0
    events: int = 0
    usage: int = 0
    balances: int = 0


class ModelTotals(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float | None = None


class SourceTotals(BaseModel):
    """Usage of one provider as seen by one source.

    Two sources can see the same tokens, e.g. Anthropic's billing API and the
    local Claude Code logs, so totals are never summed across sources.
    """

    source: str
    total_tokens: int = 0
    cost_usd: float | None = None
    models: list[ModelTotals] = Field(default_factory=list)


class ProviderUsage(BaseModel):
    provider: str
    sources: list[SourceTotals] = Field(default_factory=list)


class UsagePoint(BaseModel):
    day: str
    provider: str
    source: str
    total_tokens: int


class UsageSummary(BaseModel):
    period: Period
    since: datetime
    providers: list[ProviderUsage]
    daily: list[UsagePoint]


class Hub:
    def __init__(self, store: Store, bus: Bus, settings: Settings) -> None:
        self.store = store
        self.bus = bus
        self.settings = settings
        self.connectors: dict[str, ConnectorStatus] = {}
        self._lock = asyncio.Lock()
        self._last_alert_ids: tuple[str, ...] = ()

    # -- ingest -------------------------------------------------------------

    async def ingest(self, batch: IngestBatch, *, origin: str) -> IngestResult:
        """Apply a batch. ``origin`` names the connector or the exporter sending it."""
        result = IngestResult()
        async with self._lock:
            events = list(batch.events)
            if batch.runs:
                stored = await self.store.get_runs(p.id for p in batch.runs)
                merged: dict[str, Run] = {}
                for patch in batch.runs:
                    if patch.source is None and patch.id not in stored and patch.id not in merged:
                        patch = patch.model_copy(update={"source": origin})
                    before = merged.get(patch.id) or stored.get(patch.id)
                    after = apply_patch(before, patch)
                    merged[patch.id] = after
                    if self._is_noteworthy(before, after):
                        events.append(self._state_event(after, is_new=before is None))
                await self.store.save_runs(merged.values())
                for run in merged.values():
                    self.bus.publish("run.updated", run.model_dump(mode="json"))
                result.runs = len(merged)

            if events:
                await self.store.add_events(events)
                for event in events:
                    self.bus.publish("event.created", event.model_dump(mode="json"))
                result.events = len(events)

            if batch.usage:
                await self.store.upsert_usage(batch.usage)
                self.bus.publish("usage.updated", {"source": origin})
                result.usage = len(batch.usage)

            if batch.balances:
                await self.store.upsert_balances(batch.balances)
                self.bus.publish("balance.updated",
                                 [b.model_dump(mode="json") for b in batch.balances])
                result.balances = len(batch.balances)

        if batch.runs or batch.balances:
            await self.refresh_alerts()
        return result

    @staticmethod
    def _is_noteworthy(before: Run | None, after: Run) -> bool:
        if before is None:
            # A source discovering an old, idle session (e.g. on first start)
            # is not news; a new session that is doing something is.
            return after.state in (RunState.working, RunState.waiting, RunState.failed)
        return before.state != after.state

    @staticmethod
    def _state_event(run: Run, *, is_new: bool) -> Event:
        name = run.title or run.project or run.id
        verb, level = _STATE_EVENTS[run.state]
        kind = f"run.{run.state}"
        if is_new and run.state == RunState.working:
            verb, kind = "started", "run.started"
        return Event(source=run.source, kind=kind, level=level, text=f"{name} {verb}",
                     run_id=run.id, data={"message": run.message} if run.message else {})

    # -- connector health ---------------------------------------------------

    def register_connector(self, name: str, type_: str, mode: str) -> None:
        self.connectors[name] = ConnectorStatus(name=name, type=type_, mode=mode)

    async def connector_ok(self, name: str) -> None:
        status = self.connectors[name]
        recovered = status.consecutive_errors > 0
        status.last_ok, status.consecutive_errors = utcnow(), 0
        if recovered:
            await self.refresh_alerts()

    async def connector_failed(self, name: str, error: str) -> None:
        status = self.connectors[name]
        status.consecutive_errors += 1
        status.last_error, status.last_error_at = error, utcnow()
        if status.consecutive_errors == 1:
            await self.store.add_events([Event(source=name, kind="connector.error",
                                               level=EventLevel.error,
                                               text=f"Source {name} failed: {error}")])
            await self.refresh_alerts()

    # -- read models --------------------------------------------------------

    async def alerts(self) -> list[Alert]:
        runs = await self.store.list_runs(states=[*ACTIVE_STATES, RunState.failed],
                                          since=utcnow() - timedelta(days=2))
        balances = await self.store.list_balances()
        return derive_alerts(runs, balances, self.connectors, self.settings.alerts)

    async def refresh_alerts(self) -> None:
        alerts = await self.alerts()
        ids = tuple(a.id for a in alerts)
        if ids != self._last_alert_ids:
            self._last_alert_ids = ids
            self.bus.publish("alerts.updated", [a.model_dump(mode="json") for a in alerts])

    async def find_run_for_report(self, *, run_id: str | None, cwd: str | None) -> Run | None:
        """Resolve which run an agent progress report belongs to.

        An explicit id wins. Otherwise the most recently updated active run in
        the same working directory is used, which is what an MCP server started
        by the agent in its project directory can tell us.
        """
        if run_id:
            return await self.store.get_run(run_id)
        if cwd:
            for run in await self.store.list_runs(states=ACTIVE_STATES, limit=500):
                if run.cwd and run.cwd.rstrip("/") == cwd.rstrip("/"):
                    return run
        return None

    def _period_start(self, period: Period) -> datetime:
        tz = ZoneInfo(self.settings.server.timezone)
        today = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        days = {"today": 0, "7d": 6, "30d": 29}[period]
        return today - timedelta(days=days)

    async def usage_summary(self, period: Period = "today") -> UsageSummary:
        since = self._period_start(period)
        samples = await self.store.list_usage(since=since)
        tz = ZoneInfo(self.settings.server.timezone)

        per_model: dict[tuple[str, str, str], ModelTotals] = {}
        daily: dict[tuple[str, str, str], int] = defaultdict(int)
        for u in _drop_coarse_duplicates(samples):
            key = (u.provider, u.source, u.model)
            totals = per_model.setdefault(key, ModelTotals(model=u.model))
            tokens = u.input_tokens + u.output_tokens + u.cache_read_tokens + u.cache_write_tokens
            totals.input_tokens += u.input_tokens
            totals.output_tokens += u.output_tokens
            totals.cache_read_tokens += u.cache_read_tokens
            totals.cache_write_tokens += u.cache_write_tokens
            totals.total_tokens += tokens
            if u.cost_usd is not None:
                totals.cost_usd = (totals.cost_usd or 0.0) + u.cost_usd
            day = u.bucket_start.astimezone(tz).date().isoformat()
            daily[(day, u.provider, u.source)] += tokens

        providers: dict[str, dict[str, SourceTotals]] = defaultdict(dict)
        for (provider, source, _), totals in per_model.items():
            src = providers[provider].setdefault(source, SourceTotals(source=source))
            src.models.append(totals)
            src.total_tokens += totals.total_tokens
            if totals.cost_usd is not None:
                src.cost_usd = (src.cost_usd or 0.0) + totals.cost_usd
        out = []
        for provider, sources in sorted(providers.items()):
            for src in sources.values():
                src.models.sort(key=lambda m: m.total_tokens, reverse=True)
            out.append(ProviderUsage(provider=provider, sources=list(sources.values())))
        points = [UsagePoint(day=d, provider=p, source=s, total_tokens=t)
                  for (d, p, s), t in sorted(daily.items())]
        return UsageSummary(period=period, since=since, providers=out, daily=points)

    async def overview(self) -> dict[str, Any]:
        """Everything the annunciator panel needs in one call."""
        active = await self.store.list_runs(states=[*ACTIVE_STATES, RunState.failed],
                                            since=utcnow() - timedelta(days=2))
        counts = {s.value: 0 for s in RunState}
        for run in active:
            counts[run.state.value] += 1
        now = utcnow()
        etas = sorted((r for r in active if r.eta and r.eta > now and r.state == RunState.working),
                      key=lambda r: r.eta)
        next_finish = None
        if etas:
            r = etas[0]
            next_finish = {"run_id": r.id, "title": r.title or r.project, "eta": r.eta}
        return {
            "counts": counts,
            "next_finish": next_finish,
            "alerts": [a.model_dump(mode="json") for a in await self.alerts()],
            "balances": [b.model_dump(mode="json") for b in await self.store.list_balances()],
            "sources": {
                name: {"type": s.type, "mode": s.mode, "healthy": s.healthy,
                       "last_ok": s.last_ok, "last_error": s.last_error}
                for name, s in self.connectors.items()
            },
        }


def _drop_coarse_duplicates(samples: list[Usage]) -> list[Usage]:
    """Keep the finest bucket width per (provider, source, model, day).

    A connector may report both hourly and daily buckets for the same tokens.
    """
    rank = {"1m": 0, "1h": 1, "1d": 2}
    finest: dict[tuple[str, str, str, str], int] = {}
    for u in samples:
        key = (u.provider, u.source, u.model, u.bucket_start.date().isoformat())
        finest[key] = min(finest.get(key, 9), rank.get(u.bucket_width, 9))
    return [
        u for u in samples
        if rank.get(u.bucket_width, 9)
        == finest[(u.provider, u.source, u.model, u.bucket_start.date().isoformat())]
    ]
