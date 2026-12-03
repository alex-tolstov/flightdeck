"""The hub: merges what sources send, stores it and fans changes out."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from flightdeck.alerts import ConnectorStatus, derive_alerts
from flightdeck.bus import Bus
from flightdeck.config import Settings
from flightdeck.connectors.claude_code import format_subagent_event
from flightdeck.merge import apply_patch
from flightdeck.models import (
    ACTIVE_STATES,
    Alert,
    Directive,
    DirectiveKind,
    Event,
    EventLevel,
    IngestBatch,
    PanelPatch,
    Run,
    RunPatch,
    RunState,
    Usage,
    utcnow,
)
from flightdeck.store import Store
from flightdeck.sysinfo import SystemMetrics, SystemSampler
from flightdeck.views import RunView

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
    quotas: int = 0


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
        self._dialog_waiters: dict[tuple[str, str], asyncio.Event] = {}
        self.system_sampler = SystemSampler()
        self.latest_system: SystemMetrics | None = None

    async def sample_system(self, *, publish: bool = True) -> SystemMetrics:
        metrics = await asyncio.to_thread(self.system_sampler.sample)
        self.latest_system = metrics
        if publish:
            self.bus.publish("system.updated", metrics.model_dump(mode="json"))
        return metrics

    async def get_system(self) -> SystemMetrics:
        if self.latest_system is None or (
            utcnow() - self.latest_system.sampled_at > timedelta(seconds=15)
        ):
            return await self.sample_system(publish=False)
        return self.latest_system

    # -- ingest -------------------------------------------------------------

    async def ingest(self, batch: IngestBatch, *, origin: str) -> IngestResult:
        """Apply a batch. ``origin`` names the connector or the exporter sending it."""
        result = IngestResult()
        async with self._lock:
            events = list(batch.events)
            known_runs: dict[str, Run] = {}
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
                    self.bus.publish("run.updated", RunView.of(run).model_dump(mode="json"))
                known_runs.update(stored)
                known_runs.update(merged)
                result.runs = len(merged)

            if events:
                missing_ids = {
                    ev.run_id for ev in events if ev.run_id and ev.run_id not in known_runs
                }
                if missing_ids:
                    known_runs.update(await self.store.get_runs(missing_ids))
                events = [
                    self._enrich_event(ev, known_runs.get(ev.run_id))
                    if ev.run_id
                    else ev
                    for ev in events
                ]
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

            if batch.quotas:
                await self.store.upsert_quotas(batch.quotas)
                self.bus.publish(
                    "quota.updated", [q.model_dump(mode="json") for q in batch.quotas]
                )
                result.quotas = len(batch.quotas)

        if batch.runs or batch.balances or batch.quotas:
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
        data: dict[str, Any] = {"run_name": name}
        if run.project:
            data["project"] = run.project
        if run.title:
            data["run_title"] = run.title
        if run.message:
            data["message"] = run.message
        return Event(
            source=run.source,
            kind=kind,
            level=level,
            text=f"{name} {verb}",
            run_id=run.id,
            data=data,
        )

    @staticmethod
    def _enrich_event(event: Event, run: Run | None) -> Event:
        """Attach run/project context and resolve subagent details when known."""
        if run is None:
            return event
        data = dict(event.data)
        run_name = run.title or run.project or run.id
        if run.project:
            data.setdefault("project", run.project)
        if run.title:
            data.setdefault("run_title", run.title)
        data.setdefault("run_name", run_name)

        text = event.text
        label = run.project or run.title
        rewritten = False
        if event.kind == "claude_code.SubagentStop" and run.panel:
            aid = data.get("agent_id")
            sub = next((s for s in run.panel.subagents if s.id == aid), None) if aid else None
            if sub is not None:
                atype = sub.agent_type if sub.agent_type.lower() != "subagent" else None
                if atype and not data.get("agent_type"):
                    data["agent_type"] = atype
                if sub.description and not data.get("description"):
                    data["description"] = sub.description
                text = format_subagent_event(
                    "finished",
                    data.get("agent_type") or atype,
                    data.get("description") or sub.description,
                    project=label,
                )
                rewritten = True
        if not rewritten and not event.kind.startswith("run.") and label:
            lower_text = text.lower()
            has_ctx = (
                lower_text.startswith(label.lower())
                or (run.project and run.project.lower() in lower_text)
                or (run.title and run.title.lower() in lower_text)
            )
            if not has_ctx:
                text = f"{label} · {text}"

        if text == event.text and data == event.data:
            return event
        return event.model_copy(update={"text": text, "data": data})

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
        quotas = await self.store.list_quotas()
        return derive_alerts(runs, balances, self.connectors, self.settings.alerts, quotas=quotas)

    async def refresh_alerts(self) -> None:
        alerts = await self.alerts()
        ids = tuple(a.id for a in alerts)
        if ids != self._last_alert_ids:
            self._last_alert_ids = ids
            self.bus.publish("alerts.updated", [a.model_dump(mode="json") for a in alerts])

    async def find_run_for_report(
        self,
        *,
        run_id: str | None,
        cwd: str | None,
        harness: str | None = None,
        session_id: str | None = None,
    ) -> Run | None:
        """Resolve which run an agent progress report belongs to.

        Priority:
        1. Explicit ``run_id``.
        2. Native ``session_id`` matching ``<source>:<session_id>``.
        3. Most recently updated active run matching ``(cwd, harness)``.
        4. Most recently updated active run matching ``cwd`` (only if harness unset).
        """
        if run_id:
            return await self.store.get_run(run_id)
        if not cwd and not session_id:
            return None
        active = await self.store.list_runs(states=ACTIVE_STATES, limit=500)
        if session_id:
            suffix = f":{session_id}"
            matches = [r for r in active if r.id.endswith(suffix)]
            if harness:
                for run in matches:
                    if (run.harness or "").lower() == harness.lower():
                        return run
            if matches:
                return matches[0]
        if cwd:
            norm = cwd.rstrip("/")
            if harness:
                for run in active:
                    if (
                        run.cwd
                        and run.cwd.rstrip("/") == norm
                        and (run.harness or "").lower() == harness.lower()
                    ):
                        return run
                return None
            for run in active:
                if run.cwd and run.cwd.rstrip("/") == norm:
                    return run
        return None

    # -- directives & interactive dialogs (ADR 018) -------------------------

    async def enqueue_directive(
        self,
        run_id: str,
        kind: DirectiveKind,
        text: str = "",
        *,
        dialog_id: str | None = None,
        ttl_seconds: int | None = None,
    ) -> Directive:
        now = utcnow()
        ttl = ttl_seconds if ttl_seconds is not None else (
            300 if kind == DirectiveKind.request_status else 1800
        )
        default_text = (
            "Please report current progress" if kind == DirectiveKind.request_status else ""
        )
        directive = Directive(
            id=uuid.uuid4().hex[:12],
            run_id=run_id,
            kind=kind,
            dialog_id=dialog_id,
            text=text or default_text,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl) if ttl > 0 else None,
        )
        saved = await self.store.enqueue_directive(directive)
        self.bus.publish("directive.updated", saved.model_dump(mode="json"))
        return saved

    async def claim_directives(self, run_id: str) -> list[Directive]:
        claimed = await self.store.claim_directives(run_id)
        for d in claimed:
            self.bus.publish("directive.updated", d.model_dump(mode="json"))
        return claimed

    async def list_directives(self, run_id: str, *, limit: int = 20) -> list[Directive]:
        return await self.store.list_directives(run_id, limit=limit)

    async def reply_to_run(
        self,
        run_id: str,
        text: str,
        *,
        dialog_id: str | None = None,
    ) -> Run:
        run = await self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        now = utcnow()
        resolved_dialog_id = dialog_id
        panel_patch: PanelPatch | None = None
        if run.panel and run.panel.dialog:
            cur_dialog = run.panel.dialog
            if resolved_dialog_id is None or cur_dialog.id == resolved_dialog_id:
                resolved_dialog_id = cur_dialog.id
                answered = cur_dialog.model_copy(update={"answer": text, "answered_at": now})
                panel_patch = PanelPatch(dialog=answered)

        patch_fields: dict[str, Any] = {
            "id": run_id,
            "updated_at": now,
            "message": f"User replied: {text[:120]}",
        }
        if run.state == RunState.waiting:
            patch_fields["state"] = RunState.working
        if panel_patch is not None:
            patch_fields["panel"] = panel_patch

        name = run.title or run.project or run.id
        event = Event(
            source="ui",
            kind="run.reply",
            level=EventLevel.info,
            text=f"Replied to {name}: {text[:80]}",
            run_id=run_id,
            ts=now,
        )
        await self.ingest(IngestBatch(runs=[RunPatch(**patch_fields)], events=[event]), origin="ui")
        await self.enqueue_directive(
            run_id, DirectiveKind.reply, text, dialog_id=resolved_dialog_id
        )
        if resolved_dialog_id:
            waiter = self._dialog_waiters.get((run_id, resolved_dialog_id))
            if waiter:
                waiter.set()
        updated = await self.store.get_run(run_id)
        assert updated is not None
        return updated

    async def dismiss_dialog(
        self,
        run_id: str,
        *,
        reason: str = "user_dismissed",
        dialog_id: str | None = None,
    ) -> Run:
        run = await self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        now = utcnow()
        resolved_dialog_id = dialog_id
        panel_patch: PanelPatch | None = None
        if run.panel and run.panel.dialog and run.panel.dialog.answered_at is None:
            cur_dialog = run.panel.dialog
            if resolved_dialog_id is None or cur_dialog.id == resolved_dialog_id:
                resolved_dialog_id = cur_dialog.id
                dismissed = cur_dialog.model_copy(
                    update={"dismissed_at": now, "dismissed_reason": reason}
                )
                panel_patch = PanelPatch(dialog=dismissed)
        patch_fields: dict[str, Any] = {"id": run_id, "updated_at": now}
        if run.state == RunState.waiting:
            patch_fields["state"] = RunState.working
        if panel_patch is not None:
            patch_fields["panel"] = panel_patch
        await self.ingest(IngestBatch(runs=[RunPatch(**patch_fields)]), origin="ui")
        if resolved_dialog_id:
            waiter = self._dialog_waiters.get((run_id, resolved_dialog_id))
            if waiter:
                waiter.set()
        updated = await self.store.get_run(run_id)
        assert updated is not None
        return updated

    async def rename_run(self, run_id: str, title: str) -> Run:
        run = await self.store.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        patch = RunPatch(
            id=run_id,
            title=title.strip()[:120],
            extra={"title_source": "user"},
            updated_at=utcnow(),
        )
        await self.ingest(IngestBatch(runs=[patch]), origin="ui")
        updated = await self.store.get_run(run_id)
        assert updated is not None
        return updated

    async def wait_for_dialog_reply(
        self,
        run_id: str,
        dialog_id: str,
        *,
        wait_seconds: float = 180.0,
    ) -> str | None:
        run = await self.store.get_run(run_id)
        if (
            run
            and run.panel
            and run.panel.dialog
            and run.panel.dialog.id == dialog_id
            and run.panel.dialog.answer is not None
        ):
            return run.panel.dialog.answer

        key = (run_id, dialog_id)
        event = self._dialog_waiters.setdefault(key, asyncio.Event())
        try:
            async with asyncio.timeout(wait_seconds):
                await event.wait()
        except TimeoutError:
            return None
        finally:
            if self._dialog_waiters.get(key) is event:
                self._dialog_waiters.pop(key, None)

        run = await self.store.get_run(run_id)
        if run and run.panel and run.panel.dialog and run.panel.dialog.id == dialog_id:
            return run.panel.dialog.answer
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

        # Keep every active source (seen in the last 30d or reporting a balance) visible
        # across all periods so switching to "Today" never silently jumps from a billing API
        # source (0 today) to a local transcript source.
        known_sources = await self.store.list_usage_sources(since=self._period_start("30d"))
        balances = await self.store.list_balances()
        balance_sources = {(b.provider, b.source) for b in balances}
        for provider, source in set(known_sources) | balance_sources:
            if source not in providers[provider]:
                is_billing = source == provider or (provider, source) in balance_sources
                providers[provider][source] = SourceTotals(
                    source=source,
                    total_tokens=0,
                    cost_usd=0.0 if is_billing else None,
                    models=[],
                )

        out = []
        for provider, sources in sorted(providers.items()):
            ordered = sorted(
                sources.values(),
                key=lambda s: (0 if s.source == provider else 1, s.source),
            )
            for src in ordered:
                src.models.sort(key=lambda m: m.total_tokens, reverse=True)
            out.append(ProviderUsage(provider=provider, sources=ordered))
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
            "quotas": [q.model_dump(mode="json") for q in await self.store.list_quotas()],
            "quota_config": {
                "warn_below_pct": self.settings.alerts.quota_warn_pct,
                "critical_below_pct": self.settings.alerts.quota_critical_pct,
                "default_hidden": list(self.settings.quotas.default_hidden),
                "default_mode": self.settings.quotas.default_mode,
            },
            "system": (await self.get_system()).model_dump(mode="json"),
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
