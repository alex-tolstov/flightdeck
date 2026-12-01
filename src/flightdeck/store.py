"""Persistence: read and write the domain model through SQLAlchemy."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from flightdeck.db import BalanceRow, EventRow, RunRow, UsageRow
from flightdeck.models import Balance, Event, Run, RunState, Usage, utcnow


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
