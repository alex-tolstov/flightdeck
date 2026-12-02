"""Alerts are derived, never stored: they are a pure function of current state."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from flightdeck.config import AlertsConfig
from flightdeck.models import Alert, AlertLevel, Balance, QuotaWindow, Run, RunState, utcnow


def _format_reset_in(resets_at: datetime | None, now: datetime) -> str | None:
    if resets_at is None:
        return None
    secs = int((resets_at - now).total_seconds())
    if secs <= 0:
        return None
    mins = secs // 60
    if mins < 60:
        return f"Resets in {max(1, mins)}m"
    hours, rem_m = divmod(mins, 60)
    if hours < 24:
        return f"Resets in {hours}h {rem_m}m" if rem_m else f"Resets in {hours}h"
    days, rem_h = divmod(hours, 24)
    return f"Resets in {days}d {rem_h}h" if rem_h else f"Resets in {days}d"


@dataclass(slots=True)
class ConnectorStatus:
    name: str
    type: str
    mode: str  # "pull" or "push"
    last_ok: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    consecutive_errors: int = 0

    @property
    def healthy(self) -> bool:
        return self.consecutive_errors == 0


def derive_alerts(
    runs: Iterable[Run],
    balances: Iterable[Balance],
    connectors: Mapping[str, ConnectorStatus],
    cfg: AlertsConfig,
    now: datetime | None = None,
    quotas: Iterable[QuotaWindow] = (),
) -> list[Alert]:
    now = now or utcnow()
    alerts: list[Alert] = []
    stale_after = timedelta(minutes=cfg.stale_run_minutes)

    for run in runs:
        name = run.title or run.project or run.id
        if run.state == RunState.waiting:
            alerts.append(Alert(id=f"run-waiting:{run.id}", level=AlertLevel.caution,
                                title=f"{name} is waiting for input", detail=run.message,
                                run_id=run.id, since=run.updated_at))
        elif run.state == RunState.failed and now - run.updated_at < timedelta(hours=24):
            alerts.append(Alert(id=f"run-failed:{run.id}", level=AlertLevel.warning,
                                title=f"{name} failed", detail=run.message,
                                run_id=run.id, since=run.updated_at))
        elif run.state == RunState.working and now - run.updated_at > stale_after:
            minutes = int((now - run.updated_at).total_seconds() // 60)
            alerts.append(Alert(id=f"run-stale:{run.id}", level=AlertLevel.caution,
                                title=f"{name}: no updates for {minutes} min",
                                run_id=run.id, since=run.updated_at))

    for b in balances:
        if b.kind == "limit" and b.limit:
            ratio = b.amount / b.limit
            if ratio >= cfg.usage_limit_ratio:
                alerts.append(Alert(id=f"limit:{b.provider}:{b.source}", level=AlertLevel.caution,
                                    title=f"{b.provider}: {ratio:.0%} of the spend limit used",
                                    provider=b.provider, since=b.ts))
        elif b.kind == "prepaid" and cfg.low_balance is not None and b.amount < cfg.low_balance:
            alerts.append(Alert(id=f"balance:{b.provider}:{b.source}", level=AlertLevel.caution,
                                title=f"{b.provider}: low balance, {b.amount:.2f} {b.currency}",
                                provider=b.provider, since=b.ts))

    for q in quotas:
        if q.remaining_pct is None or q.is_estimated:
            continue
        if q.resets_at is not None and q.resets_at <= now:
            continue
        if now - q.updated_at > timedelta(days=7):
            continue
        if q.remaining_pct < cfg.quota_critical_pct:
            alerts.append(
                Alert(
                    id=f"quota:{q.id}",
                    level=AlertLevel.warning,
                    title=f"{q.label}: {q.remaining_pct:.0f}% remaining",
                    detail=_format_reset_in(q.resets_at, now),
                    provider=q.provider,
                    since=q.updated_at,
                )
            )

    for status in connectors.values():
        if not status.healthy:
            alerts.append(Alert(id=f"connector:{status.name}", level=AlertLevel.warning,
                                title=f"Source {status.name} is failing",
                                detail=status.last_error, since=status.last_error_at))

    order = {AlertLevel.warning: 0, AlertLevel.caution: 1}
    alerts.sort(key=lambda a: (order[a.level], a.since or now))
    return alerts
