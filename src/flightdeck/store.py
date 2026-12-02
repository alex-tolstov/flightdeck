"""Persistence: read and write the domain model through SQLAlchemy."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from flightdeck.db import BalanceRow, DirectiveRow, EventRow, QuotaRow, RunRow, UsageRow
from flightdeck.models import (
    Balance,
    Directive,
    DirectiveKind,
    DirectiveStatus,
    Event,
    QuotaWindow,
    Run,
    RunState,
    Usage,
    utcnow,
)


class Store:
    def __init__(self, engine: AsyncEngine, sessionmaker: async_sessionmaker) -> None:
        self.engine = engine
        self._sessions = sessionmaker

    # -- runs ---------------------------------------------------------------

    async def get_run(self, run_id: str) -> Run | None:
        async with self._sessions() as s:
            row = await s.get(RunRow, run_id)
            return Run.model_validate(row.doc) if row else None

    async def get_runs(self, ids: Iterable[str]) -> dict[str, Run]:
        ids = list(ids)
        if not ids:
            return {}
        async with self._sessions() as s:
            rows = (await s.scalars(select(RunRow).where(RunRow.id.in_(ids)))).all()
            return {r.id: Run.model_validate(r.doc) for r in rows}

    async def save_runs(self, runs: Iterable[Run]) -> None:
        async with self._sessions() as s, s.begin():
            for run in runs:
                row = await s.get(RunRow, run.id)
                doc = run.model_dump(mode="json")
                if row is None:
                    s.add(
                        RunRow(
                            id=run.id,
                            source=run.source,
                            state=run.state.value,
                            updated_at=run.updated_at,
                            doc=doc,
                        )
                    )
                else:
                    row.source = run.source
                    row.state = run.state.value
                    row.updated_at = run.updated_at
                    row.doc = doc

    async def list_runs(
        self,
        *,
        states: Iterable[RunState] | None = None,
        since: datetime | None = None,
        limit: int = 200,
    ) -> list[Run]:
        q = select(RunRow).order_by(desc(RunRow.updated_at)).limit(limit)
        if states is not None:
            q = q.where(RunRow.state.in_([s.value for s in states]))
        if since is not None:
            q = q.where(RunRow.updated_at >= since)
        async with self._sessions() as s:
            rows = (await s.scalars(q)).all()
            return [Run.model_validate(r.doc) for r in rows]

    # -- events -------------------------------------------------------------

    async def add_events(self, events: Iterable[Event]) -> None:
        async with self._sessions() as s, s.begin():
            for e in events:
                s.add(
                    EventRow(
                        ts=e.ts,
                        source=e.source,
                        kind=e.kind,
                        level=e.level.value,
                        text=e.text,
                        run_id=e.run_id,
                        data=e.data,
                    )
                )

    async def list_events(self, *, limit: int = 100, run_id: str | None = None) -> list[Event]:
        q = select(EventRow).order_by(desc(EventRow.ts), desc(EventRow.id)).limit(limit)
        if run_id:
            q = q.where(EventRow.run_id == run_id)
        async with self._sessions() as s:
            rows = (await s.scalars(q)).all()
            return [
                Event(
                    ts=r.ts,
                    source=r.source,
                    kind=r.kind,
                    level=r.level,
                    text=r.text,
                    run_id=r.run_id,
                    data=r.data or {},
                )
                for r in rows
            ]

    async def prune_events(self, older_than_days: int) -> None:
        cutoff = utcnow() - timedelta(days=older_than_days)
        async with self._sessions() as s, s.begin():
            await s.execute(delete(EventRow).where(EventRow.ts < cutoff))

    # -- usage --------------------------------------------------------------

    async def upsert_usage(self, samples: Iterable[Usage]) -> None:
        async with self._sessions() as s, s.begin():
            for u in samples:
                row = await s.scalar(
                    select(UsageRow).where(
                        UsageRow.provider == u.provider,
                        UsageRow.model == u.model,
                        UsageRow.bucket_start == u.bucket_start,
                        UsageRow.bucket_width == u.bucket_width,
                        UsageRow.source == u.source,
                    )
                )
                values = u.model_dump(exclude={"provider", "model", "bucket_start",
                                               "bucket_width", "source"})
                if row is None:
                    s.add(UsageRow(provider=u.provider, model=u.model,
                                   bucket_start=u.bucket_start, bucket_width=u.bucket_width,
                                   source=u.source, **values))
                else:
                    for k, v in values.items():
                        setattr(row, k, v)

    async def list_usage(self, *, since: datetime, until: datetime | None = None) -> list[Usage]:
        q = select(UsageRow).where(UsageRow.bucket_start >= since)
        if until is not None:
            q = q.where(UsageRow.bucket_start < until)
        async with self._sessions() as s:
            rows = (await s.scalars(q.order_by(UsageRow.bucket_start))).all()
            return [
                Usage(
                    provider=r.provider,
                    model=r.model,
                    bucket_start=r.bucket_start,
                    bucket_width=r.bucket_width,
                    source=r.source,
                    input_tokens=r.input_tokens,
                    output_tokens=r.output_tokens,
                    cache_read_tokens=r.cache_read_tokens,
                    cache_write_tokens=r.cache_write_tokens,
                    requests=r.requests,
                    cost_usd=r.cost_usd,
                )
                for r in rows
            ]

    async def list_usage_sources(self, *, since: datetime) -> list[tuple[str, str]]:
        q = (
            select(UsageRow.provider, UsageRow.source)
            .where(UsageRow.bucket_start >= since)
            .distinct()
        )
        async with self._sessions() as s:
            rows = (await s.execute(q)).all()
            return [(str(r[0]), str(r[1])) for r in rows]

    # -- balances -----------------------------------------------------------

    async def upsert_balances(self, balances: Iterable[Balance]) -> None:
        async with self._sessions() as s, s.begin():
            for b in balances:
                key = f"{b.provider}|{b.source}|{b.kind}"
                row = await s.get(BalanceRow, key)
                if row is None:
                    s.add(BalanceRow(key=key, provider=b.provider, source=b.source, kind=b.kind,
                                     ts=b.ts, amount=b.amount, limit=b.limit,
                                     currency=b.currency))
                else:
                    row.ts, row.amount, row.limit, row.currency = (
                        b.ts, b.amount, b.limit, b.currency)

    async def list_balances(self) -> list[Balance]:
        async with self._sessions() as s:
            rows = (await s.scalars(select(BalanceRow))).all()
            return [
                Balance(provider=r.provider, source=r.source, ts=r.ts, kind=r.kind,
                        amount=r.amount, limit=r.limit, currency=r.currency)
                for r in rows
            ]

    # -- quotas -------------------------------------------------------------

    async def upsert_quotas(self, quotas: Iterable[QuotaWindow]) -> None:
        async with self._sessions() as s, s.begin():
            for q in quotas:
                row = await s.get(QuotaRow, q.id)
                doc = q.model_dump(mode="json")
                if row is None:
                    s.add(
                        QuotaRow(
                            id=q.id,
                            provider=q.provider,
                            source=q.source,
                            updated_at=q.updated_at,
                            doc=doc,
                        )
                    )
                elif q.updated_at >= row.updated_at:
                    row.provider = q.provider
                    row.source = q.source
                    row.updated_at = q.updated_at
                    row.doc = doc

    async def list_quotas(self) -> list[QuotaWindow]:
        provider_order = {"anthropic": 0, "google": 1, "openai": 2, "moonshot": 3}
        window_order = {"5h": 0, "7d": 1, "Fable": 2, "Opus": 3, "Sonnet": 4, "Credits": 5}
        async with self._sessions() as s:
            rows = (await s.scalars(select(QuotaRow))).all()
            items = [QuotaWindow.model_validate(r.doc) for r in rows]
        items.sort(
            key=lambda q: (
                provider_order.get(q.provider, 9),
                q.source,
                window_order.get(q.window, 9),
                q.id,
            )
        )
        return items

    # -- directives ---------------------------------------------------------

    @staticmethod
    def _to_directive(row: DirectiveRow) -> Directive:
        return Directive(
            id=row.id,
            run_id=row.run_id,
            kind=DirectiveKind(row.kind),
            dialog_id=row.dialog_id,
            text=row.text,
            status=DirectiveStatus(row.status),
            created_at=row.created_at,
            delivered_at=row.delivered_at,
            expires_at=row.expires_at,
        )

    async def enqueue_directive(self, directive: Directive) -> Directive:
        """Persist a directive, coalescing duplicate pending request_status items."""
        now = utcnow()
        async with self._sessions() as s, s.begin():
            if directive.kind == DirectiveKind.request_status:
                existing = await s.scalar(
                    select(DirectiveRow).where(
                        DirectiveRow.run_id == directive.run_id,
                        DirectiveRow.kind == DirectiveKind.request_status.value,
                        DirectiveRow.status == DirectiveStatus.pending.value,
                    )
                )
                if existing is not None:
                    if existing.expires_at is None or existing.expires_at > now:
                        existing.expires_at = directive.expires_at
                        return self._to_directive(existing)
                    existing.status = DirectiveStatus.expired.value
            row = DirectiveRow(
                id=directive.id,
                run_id=directive.run_id,
                kind=directive.kind.value,
                dialog_id=directive.dialog_id,
                text=directive.text,
                status=directive.status.value,
                created_at=directive.created_at,
                delivered_at=directive.delivered_at,
                expires_at=directive.expires_at,
            )
            s.add(row)
            return directive

    async def claim_directives(self, run_id: str) -> list[Directive]:
        """Atomically mark non-expired pending directives for a run as delivered."""
        now = utcnow()
        claimed: list[Directive] = []
        async with self._sessions() as s, s.begin():
            rows = (
                await s.scalars(
                    select(DirectiveRow)
                    .where(
                        DirectiveRow.run_id == run_id,
                        DirectiveRow.status == DirectiveStatus.pending.value,
                    )
                    .order_by(DirectiveRow.created_at)
                )
            ).all()
            for row in rows:
                if row.expires_at and row.expires_at <= now:
                    row.status = DirectiveStatus.expired.value
                    continue
                row.status = DirectiveStatus.delivered.value
                row.delivered_at = now
                claimed.append(self._to_directive(row))
        return claimed

    async def list_directives(self, run_id: str, *, limit: int = 20) -> list[Directive]:
        now = utcnow()
        async with self._sessions() as s:
            rows = (
                await s.scalars(
                    select(DirectiveRow)
                    .where(DirectiveRow.run_id == run_id)
                    .order_by(desc(DirectiveRow.created_at))
                    .limit(limit)
                )
            ).all()
            out: list[Directive] = []
            for row in rows:
                d = self._to_directive(row)
                if d.status == DirectiveStatus.pending and d.expires_at and d.expires_at <= now:
                    d.status = DirectiveStatus.expired
                out.append(d)
            return out

    async def purge(self, *, source: str | None = None) -> dict[str, int]:
        """Delete stored rows for one source (e.g. ``demo``) or all sources."""
        counts: dict[str, int] = {}
        async with self._sessions() as s, s.begin():
            if source is None:
                for label, model in (
                    ("runs", RunRow),
                    ("events", EventRow),
                    ("usage", UsageRow),
                    ("balances", BalanceRow),
                    ("quotas", QuotaRow),
                    ("directives", DirectiveRow),
                ):
                    res = await s.execute(delete(model))
                    counts[label] = res.rowcount or 0
            else:
                run_ids = (
                    await s.scalars(select(RunRow.id).where(RunRow.source == source))
                ).all()
                res_d = (
                    await s.execute(delete(DirectiveRow).where(DirectiveRow.run_id.in_(run_ids)))
                    if run_ids
                    else None
                )
                counts["directives"] = (res_d.rowcount or 0) if res_d else 0
                for label, model in (
                    ("runs", RunRow),
                    ("events", EventRow),
                    ("usage", UsageRow),
                    ("balances", BalanceRow),
                    ("quotas", QuotaRow),
                ):
                    res = await s.execute(delete(model).where(model.source == source))
                    counts[label] = res.rowcount or 0
        return counts
