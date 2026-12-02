"""Read models the API returns: a run plus the numbers the UI derives from it."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import computed_field

from flightdeck.merge import checklist_mirrors_phases
from flightdeck.models import PhaseState, Run, RunState, utcnow


class RunView(Run):
    @computed_field
    @property
    def tokens(self) -> int:
        return self.total_tokens

    @computed_field
    @property
    def phases_done(self) -> int:
        return sum(1 for p in self.phases if p.state == PhaseState.done)

    @computed_field
    @property
    def current_phase_name(self) -> str | None:
        phase = self.current_phase
        return phase.name if phase else None

    @computed_field
    @property
    def subtasks_done(self) -> int:
        if not self.panel or checklist_mirrors_phases(self.panel.checklist, self.phases):
            return 0
        return sum(1 for item in self.panel.checklist if item.done)

    @computed_field
    @property
    def subtasks_total(self) -> int:
        if not self.panel or checklist_mirrors_phases(self.panel.checklist, self.phases):
            return 0
        return len(self.panel.checklist)

    @computed_field
    @property
    def has_open_dialog(self) -> bool:
        return bool(
            self.panel
            and self.panel.dialog
            and self.panel.dialog.answered_at is None
            and self.panel.dialog.dismissed_at is None
        )

    @computed_field
    @property
    def active_subagents(self) -> int:
        if not self.panel:
            return 0
        return sum(1 for s in self.panel.subagents if s.state == "running")

    @computed_field
    @property
    def completed_subagents(self) -> int:
        if not self.panel:
            return 0
        return sum(1 for s in self.panel.subagents if s.state != "running")

    @computed_field
    @property
    def eta_estimated(self) -> datetime | None:
        """The agent's own ETA, else an estimate from measured finished phase durations."""
        if self.state not in (RunState.working, RunState.waiting):
            return None
        phase_starts = [p.started_at for p in self.phases if p.started_at is not None]
        mission_start = min(phase_starts) if phase_starts else None
        if self.eta and (mission_start is None or self.eta >= mission_start):
            return self.eta
        durations: list[timedelta] = []
        for p in self.phases:
            if p.state != PhaseState.done:
                continue
            if p.duration_seconds is not None and p.duration_seconds >= 15.0:
                durations.append(timedelta(seconds=p.duration_seconds))
            elif p.started_at and p.finished_at:
                delta = p.finished_at - p.started_at
                if delta.total_seconds() >= 15.0:
                    durations.append(delta)
        remaining = [p for p in self.phases if p.state != PhaseState.done]
        if not durations or not remaining:
            return None
        avg = sum(durations, timedelta()) / len(durations)
        now = utcnow()
        eta = now + avg * (len(remaining) - 1)
        current = remaining[0]
        if current.started_at:
            eta += max(avg - (now - current.started_at), timedelta())
        else:
            eta += avg
        if eta <= now:
            return None
        return eta

    @classmethod
    def of(cls, run: Run) -> RunView:
        return cls.model_validate(run.model_dump())
