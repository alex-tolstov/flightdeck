"""Pure merge logic: how a RunPatch changes a stored Run."""

from __future__ import annotations

from flightdeck.models import Phase, PhaseState, Run, RunPatch, RunState, utcnow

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


def apply_patch(current: Run | None, patch: RunPatch) -> Run:
    if current is None:
        if patch.source is None:
            raise ValueError(f"run {patch.id!r} is new, so the patch must name its source")
        run = Run(id=patch.id, source=patch.source)
    else:
        run = current.model_copy(deep=True)

    for field in _SCALAR_FIELDS:
        if field in patch.model_fields_set:
            setattr(run, field, getattr(patch, field))

    if patch.state is not None:
        run.state = patch.state
        if patch.state in (RunState.done, RunState.failed) and run.ended_at is None:
            run.ended_at = patch.updated_at or utcnow()
        if patch.state in (RunState.working, RunState.waiting):
            run.ended_at = None

    if patch.phases is not None:
        run.phases = [p.model_copy() for p in patch.phases]
    if patch.phase_ops:
        _apply_phase_ops(run, patch)
    if patch.models is not None:
        run.models = [m.model_copy() for m in patch.models]
    if patch.log_tail is not None:
        run.log_tail = patch.log_tail[-20:]
    if patch.extra:
        run.extra = {**run.extra, **patch.extra}

    # Sources can lag each other (a transcript scan vs. a hook), so time only moves forward.
    stamp = patch.updated_at or utcnow()
    run.updated_at = stamp if current is None else max(current.updated_at, stamp)
    return run


def _apply_phase_ops(run: Run, patch: RunPatch) -> None:
    now = patch.updated_at or utcnow()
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
                phase.started_at = phase.started_at or now
            phase.state = op.state
