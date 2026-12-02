"""The agent progress protocol.

Any agent, in any harness, can tell the hub where it is in its plan with one
small JSON document: POST /api/report, or the ``report_progress`` MCP tool,
which posts the same document.

    {"cwd": "/home/me/code/app",            # or "run_id": "claude_code:<session>"
     "phases": ["Analyse", "Migrate", "Verify"],
     "phase": "Migrate",                      # current phase; earlier ones become done
     "eta_minutes": 25,
     "message": "Moving partition 3 of 8"}

Every field is optional. ``phases`` replaces the plan (phases keep their state
when their name is unchanged); ``phase`` marks progress through it;
``complete_phase`` closes one; ``state`` overrides the run state.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from flightdeck.models import (
    Location,
    PanelPatch,
    Phase,
    PhaseState,
    Run,
    RunPatch,
    RunState,
    utcnow,
)


class ProgressReport(BaseModel):
    run_id: str | None = Field(None, description="Exact run id, if the agent knows it")
    session_id: str | None = Field(None, description="Native harness session/conversation id")
    cwd: str | None = Field(None, description="Working directory, used to find the run")
    harness: str | None = None
    title: str | None = None
    state: RunState | None = None
    message: str | None = None
    phases: list[str] | None = Field(None, description="The full plan, in order")
    phase: str | None = Field(None, description="The phase now in progress")
    complete_phase: str | None = None
    failed_phase: str | None = None
    eta_minutes: float | None = Field(None, ge=0)
    eta: datetime | None = None
    panel: PanelPatch | None = Field(None, description="Structured per-agent panel patch")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "phase"


def _find(phases: list[Phase], key: str) -> int | None:
    for i, p in enumerate(phases):
        if key in (p.id, p.name):
            return i
    slug = _slug(key)
    for i, p in enumerate(phases):
        if p.id == slug:
            return i
    return None


def build_patch(report: ProgressReport, run: Run | None, *, source: str) -> RunPatch:
    now = utcnow()
    run_id = run.id if run else report.run_id or f"{source}:{_slug(report.cwd or 'agent')}"
    phases = [p.model_copy() for p in run.phases] if run else []

    if report.phases is not None:
        previous = {p.name: p for p in phases}
        phases = [previous.get(name) or Phase(id=_slug(name), name=name)
                  for name in report.phases]

    if report.phase:
        idx = _find(phases, report.phase)
        if idx is None:
            phases.append(Phase(id=_slug(report.phase), name=report.phase))
            idx = len(phases) - 1
        for i, p in enumerate(phases):
            if i < idx and p.state != PhaseState.done:
                p.state = PhaseState.done
                p.finished_at = p.finished_at or now
                if p.started_at and p.duration_seconds is None:
                    elapsed = (p.finished_at - p.started_at).total_seconds()
                    p.duration_seconds = max(0.0, round(elapsed, 1))
            elif i == idx and p.state != PhaseState.active:
                p.state, p.started_at = PhaseState.active, p.started_at or now

    for key, state in ((report.complete_phase, PhaseState.done),
                       (report.failed_phase, PhaseState.failed)):
        if key and (idx := _find(phases, key)) is not None:
            phases[idx].state = state
            phases[idx].finished_at = now
            if phases[idx].started_at is not None:
                elapsed = (now - phases[idx].started_at).total_seconds()
                phases[idx].duration_seconds = max(0.0, round(elapsed, 1))

    fields: dict = {"id": run_id, "updated_at": now}
    extra: dict = {}
    if run is None:
        fields |= {"source": source, "location": Location.local, "cwd": report.cwd,
                   "state": RunState.working}
    if phases or report.phases is not None:
        fields["phases"] = phases
        extra["phases_source"] = "agent"
    if report.eta is not None:
        fields["eta"] = report.eta
    elif report.eta_minutes is not None:
        fields["eta"] = now + timedelta(minutes=report.eta_minutes)
    for name in ("harness", "title", "message", "state"):
        if (value := getattr(report, name)) is not None:
            fields[name] = value
    if report.title is not None:
        extra["title_source"] = "agent"
    if extra:
        fields["extra"] = extra
    if report.panel is not None:
        fields["panel"] = report.panel
        if (
            report.state is None
            and "dialog" in report.panel.model_fields_set
            and report.panel.dialog is not None
            and report.panel.dialog.answered_at is None
            and report.panel.dialog.dismissed_at is None
        ):
            fields["state"] = RunState.waiting
            if "message" not in fields:
                fields["message"] = report.panel.dialog.prompt
    if report.failed_phase and report.state is None:
        fields["state"] = RunState.failed
    return RunPatch(**fields)
