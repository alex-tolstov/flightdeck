"""Pure merge logic: how a RunPatch changes a stored Run."""

from __future__ import annotations

import re
from datetime import datetime

from flightdeck.models import (
    ChecklistItem,
    PanelPatch,
    Phase,
    PhaseState,
    Run,
    RunPanel,
    RunPatch,
    RunState,
    utcnow,
)

_TITLE_RANK: dict[str | None, int] = {
    None: 1,
    "prompt": 1,
    "summary": 2,
    "agent": 3,
    "custom": 3,
    "user": 4,
}


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def checklist_mirrors_phases(checklist: list[ChecklistItem], phases: list[Phase]) -> bool:
    """Return True if checklist items are just a copy/rewording of the mission phases."""
    if not checklist or not phases:
        return False
    phase_norms = [p.name.strip().lower() for p in phases]
    phase_toks = [_tokens(p.name) for p in phases]

    def _matches(text: str, idx: int) -> bool:
        norm = text.strip().lower()
        if not norm:
            return False
        toks = _tokens(norm)
        # Check same-index phase first, then any phase.
        candidates = [idx] if idx < len(phases) else []
        candidates.extend(i for i in range(len(phases)) if i != idx)
        for pi in candidates:
            pn = phase_norms[pi]
            if not pn:
                continue
            if norm == pn or (len(pn) >= 4 and pn in norm) or (len(norm) >= 4 and norm in pn):
                return True
            pt = phase_toks[pi]
            smaller = min(len(toks), len(pt))
            if smaller >= 2 and len(toks & pt) / smaller >= 0.6:
                return True
        return False

    matched = sum(1 for i, item in enumerate(checklist) if _matches(item.text, i))
    if len(checklist) == 1:
        return matched == 1
    # Same length (or nearly same length) and majority of items mirror phases
    return (matched / len(checklist)) >= 0.6 and (matched / len(phases)) >= 0.5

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
    prev_phase_names = {p.name for p in run.phases}
    prev_active = next(
        (p.id for p in run.phases if p.state in (PhaseState.active, PhaseState.waiting)),
        None,
    )

    for field in _SCALAR_FIELDS:
        if field in patch.model_fields_set:
            # Title precedence: user(4) > agent/custom(3) > summary(2) > prompt/unset(1).
            # A prompt-level title never overwrites an existing non-empty title.
            if field == "title" and current is not None and current.title:
                cur_rank = _TITLE_RANK.get(current.extra.get("title_source"), 1)
                inc_rank = _TITLE_RANK.get((patch.extra or {}).get("title_source"), 1)
                if inc_rank < cur_rank or (inc_rank == 1 and cur_rank == 1):
                    continue
            setattr(run, field, getattr(patch, field))

    if patch.state is not None:
        run.state = patch.state
        if patch.state in (RunState.done, RunState.failed) and run.ended_at is None:
            run.ended_at = now
        if patch.state in (RunState.working, RunState.waiting):
            run.ended_at = None

    phases_replaced_mission = False
    if patch.phases is not None:
        # Never let passive transcript phases clobber explicit agent-reported mission phases.
        incoming_src = (patch.extra or {}).get("phases_source")
        current_src = run.extra.get("phases_source")
        if current_src != "agent" or incoming_src == "agent":
            new_names = {p.name for p in patch.phases}
            if prev_phase_names and new_names:
                overlap = len(prev_phase_names & new_names)
                if overlap < max(1, len(new_names) // 2):
                    phases_replaced_mission = True
            run.phases = _merge_phase_list(run.phases, patch.phases, now)
    if patch.phase_ops:
        _apply_phase_ops(run, patch, now)

    new_active = next(
        (p.id for p in run.phases if p.state in (PhaseState.active, PhaseState.waiting)),
        None,
    )
    active_phase_changed = prev_active is not None and new_active != prev_active

    if patch.models is not None:
        run.models = [m.model_copy() for m in patch.models]
    if patch.log_tail is not None:
        run.log_tail = patch.log_tail[-20:]
    if patch.panel is not None:
        _apply_panel_patch(run, patch.panel, now)

    checklist_explicit = bool(
        patch.panel is not None and "checklist" in patch.panel.model_fields_set
    )
    # Clear stale mission ETA when a brand-new mission starts without an explicit new ETA.
    if phases_replaced_mission and "eta" not in patch.model_fields_set:
        run.eta = None
    # Clear stale checklist when moving to a new phase or new mission without fresh steps.
    if (
        (phases_replaced_mission or active_phase_changed)
        and not checklist_explicit
        and run.panel is not None
        and run.panel.checklist
    ):
        run.panel.checklist = []
    # Never keep a checklist that merely mirrors/rewords the mission phases.
    if (
        run.panel is not None
        and run.panel.checklist
        and checklist_mirrors_phases(run.panel.checklist, run.phases)
    ):
        run.panel.checklist = []

    if patch.extra:
        merged_extra = {**run.extra, **patch.extra}
        cur_src = run.extra.get("title_source")
        inc_src = patch.extra.get("title_source")
        if cur_src and _TITLE_RANK.get(inc_src, 0) < _TITLE_RANK.get(cur_src, 0):
            merged_extra["title_source"] = cur_src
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
        if p.state == PhaseState.todo:
            p.started_at = None
            p.finished_at = None
            p.duration_seconds = None
        elif p.state in (PhaseState.active, PhaseState.waiting):
            if (
                p.started_at is None
                and prev is not None
                and prev.state in (PhaseState.active, PhaseState.waiting)
                and prev.started_at is not None
            ):
                p.started_at = prev.started_at
            if p.started_at is None:
                p.started_at = now
            p.finished_at = None
            p.duration_seconds = None
        elif p.state in (PhaseState.done, PhaseState.failed):
            if prev is not None:
                if p.started_at is None and prev.started_at is not None:
                    p.started_at = prev.started_at
                if p.finished_at is None and prev.finished_at is not None:
                    p.finished_at = prev.finished_at
                if (
                    p.duration_seconds is None
                    and prev.duration_seconds is not None
                    and prev.state == p.state
                ):
                    p.duration_seconds = prev.duration_seconds
            if p.finished_at is None:
                p.finished_at = now
            if (
                p.duration_seconds is None
                and p.started_at is not None
                and p.finished_at >= p.started_at
            ):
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
                if (
                    not copy.agent_type or copy.agent_type.lower() == "subagent"
                ) and prev.agent_type:
                    copy.agent_type = prev.agent_type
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
            if op.state == PhaseState.todo:
                phase.started_at = None
                phase.finished_at = None
                phase.duration_seconds = None
            elif op.state in (PhaseState.active, PhaseState.waiting):
                if phase.state in (PhaseState.done, PhaseState.failed) or phase.started_at is None:
                    phase.started_at = now
                phase.finished_at = None
                phase.duration_seconds = None
            elif op.state in (PhaseState.done, PhaseState.failed):
                phase.finished_at = now
                if phase.started_at is not None and phase.finished_at >= phase.started_at:
                    phase.duration_seconds = _compute_duration(phase.started_at, phase.finished_at)
            phase.state = op.state
