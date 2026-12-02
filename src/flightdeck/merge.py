"""Pure merge logic: how a RunPatch changes a stored Run."""

from __future__ import annotations

from datetime import datetime

from flightdeck.models import (
    PanelPatch,
    Phase,
    PhaseState,
    Run,
    RunPanel,
    RunPatch,
    RunState,
    utcnow,
)

_SCALAR_FIELDS = (
    "source",
    "harness",
    "harness_version",
    "title",
    "project",
    "location",
    "host",
    "cwd",
    "branch",
    "pid",
    "message",
    "started_at",
    "ended_at",
    "eta",
    "cost_usd",
    "url",
)


def _compute_duration(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return max(0.0, round((end - start).total_seconds(), 1))


def apply_patch(current: Run | None, patch: RunPatch) -> Run:
    if current is None:
        if patch.source is None:
            raise ValueError(f"run {patch.id!r} is new, so the patch must name its source")
        run = Run(id=patch.id, source=patch.source)
    else:
        run = current.model_copy(deep=True)

    now = patch.updated_at or utcnow()

    for field in _SCALAR_FIELDS:
        if field in patch.model_fields_set:
            # Title precedence: user > agent > passive transcript.
            if field == "title" and current is not None and current.title:
                cur_src = current.extra.get("title_source")
                inc_src = (patch.extra or {}).get("title_source")
                if cur_src == "user" and inc_src != "user":
                    continue
                if cur_src == "agent" and inc_src not in ("user", "agent"):
                    continue
            setattr(run, field, getattr(patch, field))

    if patch.state is not None:
        run.state = patch.state
        if patch.state in (RunState.done, RunState.failed) and run.ended_at is None:
            run.ended_at = now
        if patch.state in (RunState.working, RunState.waiting):
            run.ended_at = None

    if patch.phases is not None:
        # Never let passive transcript phases clobber explicit agent-reported mission phases.
        incoming_src = (patch.extra or {}).get("phases_source")
        current_src = run.extra.get("phases_source")
        if current_src != "agent" or incoming_src == "agent":
            run.phases = _merge_phase_list(run.phases, patch.phases, now)
    if patch.phase_ops:
        _apply_phase_ops(run, patch, now)
    if patch.models is not None:
        run.models = [m.model_copy() for m in patch.models]
    if patch.log_tail is not None:
        run.log_tail = patch.log_tail[-20:]
    if patch.panel is not None:
        _apply_panel_patch(run, patch.panel, now)
    if patch.extra:
        merged_extra = {**run.extra, **patch.extra}
        if run.extra.get("title_source") == "user" and patch.extra.get("title_source") != "user":
            merged_extra["title_source"] = "user"
        run.extra = merged_extra

    # Auto-dismiss stale open dialogs when the agent clearly moves on without a reply.
    dialog_explicitly_set = bool(
        patch.panel is not None and "dialog" in patch.panel.model_fields_set
    )
    if (
        not dialog_explicitly_set
        and run.panel
        and run.panel.dialog
        and run.panel.dialog.answered_at is None
        and run.panel.dialog.dismissed_at is None
        and patch.state is not None
        and patch.state != RunState.waiting
    ):
        run.panel.dialog.dismissed_at = now
        run.panel.dialog.dismissed_reason = "agent_resumed"

    # Sources can lag each other (a transcript scan vs. a hook), so time only moves forward.
    run.updated_at = now if current is None else max(current.updated_at, now)
    return run


def _merge_phase_list(existing: list[Phase], incoming: list[Phase], now: datetime) -> list[Phase]:
    """Replace phase list while preserving recorded start/finish timestamps & durations."""
    by_id = {p.id: p for p in existing}
    by_name = {p.name: p for p in existing}
    merged: list[Phase] = []
    for raw in incoming:
        p = raw.model_copy()
        prev = by_id.get(p.id) or by_name.get(p.name)
        if prev is not None:
            if p.started_at is None and prev.started_at is not None:
                p.started_at = prev.started_at
            if p.finished_at is None and prev.finished_at is not None and p.state in (
                PhaseState.done,
                PhaseState.failed,
            ):
                p.finished_at = prev.finished_at
            if p.duration_seconds is None and prev.duration_seconds is not None:
                p.duration_seconds = prev.duration_seconds
        if p.state in (PhaseState.active, PhaseState.waiting) and p.started_at is None:
            p.started_at = now
        if p.state in (PhaseState.done, PhaseState.failed):
            if p.finished_at is None:
                p.finished_at = now
            if p.duration_seconds is None:
                p.duration_seconds = _compute_duration(p.started_at, p.finished_at)
        merged.append(p)
    return merged


def _apply_panel_patch(run: Run, panel_patch: PanelPatch, now: datetime) -> None:
    panel = run.panel.model_copy(deep=True) if run.panel else RunPanel()
    fields = panel_patch.model_fields_set
    if "summary" in fields:
        panel.summary = panel_patch.summary
    if "metrics" in fields:
        panel.metrics = [m.model_copy() for m in (panel_patch.metrics or [])]
    if "checklist" in fields:
        panel.checklist = [c.model_copy() for c in (panel_patch.checklist or [])]
    if "charts" in fields:
        panel.charts = [c.model_copy(deep=True) for c in (panel_patch.charts or [])]
    if "artifacts" in fields:
        panel.artifacts = [a.model_copy() for a in (panel_patch.artifacts or [])]
    if panel_patch.artifact_ops:
        by_id = {a.id: idx for idx, a in enumerate(panel.artifacts)}
        for art in panel_patch.artifact_ops:
            copy = art.model_copy()
            if art.id in by_id:
                panel.artifacts[by_id[art.id]] = copy
            else:
                by_id[art.id] = len(panel.artifacts)
                panel.artifacts.append(copy)
    if "subagents" in fields:
        panel.subagents = [s.model_copy() for s in (panel_patch.subagents or [])][-25:]
    if panel_patch.subagent_ops:
        by_sid = {s.id: idx for idx, s in enumerate(panel.subagents)}
        for item in panel_patch.subagent_ops:
            copy = item.model_copy()
            if item.id in by_sid:
                prev = panel.subagents[by_sid[item.id]]
                copy.started_at = prev.started_at
                if not copy.description and prev.description:
                    copy.description = prev.description
                if copy.state in ("done", "failed"):
                    copy.finished_at = copy.finished_at or now
                    if copy.duration_seconds is None:
                        copy.duration_seconds = _compute_duration(copy.started_at, copy.finished_at)
                panel.subagents[by_sid[item.id]] = copy
            else:
                if copy.state in ("done", "failed") and copy.finished_at is None:
                    copy.finished_at = now
                if copy.duration_seconds is None:
                    copy.duration_seconds = _compute_duration(copy.started_at, copy.finished_at)
                by_sid[item.id] = len(panel.subagents)
                panel.subagents.append(copy)
        # Keep running subagents plus the most recent completed ones (max 25).
        running = [s for s in panel.subagents if s.state == "running"]
        finished = [s for s in panel.subagents if s.state != "running"][-max(1, 25 - len(running)):]
        panel.subagents = running + finished
    if "dialog" in fields:
        panel.dialog = panel_patch.dialog.model_copy() if panel_patch.dialog else None
    run.panel = panel


def _apply_phase_ops(run: Run, patch: RunPatch, now: datetime) -> None:
    by_id = {p.id: p for p in run.phases}
    for op in patch.phase_ops or []:
        phase = by_id.get(op.id)
        if phase is None:
            phase = Phase(id=op.id, name=op.name or op.id)
            run.phases.append(phase)
            by_id[op.id] = phase
        if op.name:
            phase.name = op.name
        if op.state is not None and op.state != phase.state:
            if op.state in (PhaseState.active, PhaseState.waiting) and phase.started_at is None:
                phase.started_at = now
            if op.state in (PhaseState.done, PhaseState.failed):
                phase.finished_at = now
                if phase.started_at is not None:
                    phase.duration_seconds = _compute_duration(phase.started_at, phase.finished_at)
            phase.state = op.state
