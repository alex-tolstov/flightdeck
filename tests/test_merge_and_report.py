from datetime import timedelta

import pytest

from flightdeck.merge import apply_patch
from flightdeck.models import PhaseOp, PhaseState, Run, RunPatch, RunState, utcnow
from flightdeck.report import ProgressReport, build_patch
from flightdeck.views import RunView


def test_new_run_needs_a_source():
    with pytest.raises(ValueError):
        apply_patch(None, RunPatch(id="x"))


def test_patch_only_touches_given_fields():
    run = apply_patch(None, RunPatch(id="x", source="s", title="A", message="hi"))
    run = apply_patch(run, RunPatch(id="x", state=RunState.waiting))
    assert (run.title, run.message, run.state) == ("A", "hi", RunState.waiting)
    run = apply_patch(run, RunPatch(id="x", message=None))
    assert run.message is None and run.title == "A"


def test_done_sets_ended_at_and_working_clears_it():
    run = apply_patch(None, RunPatch(id="x", source="s", state=RunState.done))
    assert run.ended_at is not None
    run = apply_patch(run, RunPatch(id="x", state=RunState.working))
    assert run.ended_at is None


def test_updated_at_never_moves_back():
    now = utcnow()
    run = apply_patch(None, RunPatch(id="x", source="s", updated_at=now))
    run = apply_patch(run, RunPatch(id="x", updated_at=now - timedelta(minutes=5)))
    assert run.updated_at == now


def test_phase_ops_append_and_transition():
    run = apply_patch(None, RunPatch(id="x", source="s", phase_ops=[
        PhaseOp(id="1", name="Plan"), PhaseOp(id="2", name="Build")]))
    run = apply_patch(run, RunPatch(id="x", phase_ops=[PhaseOp(id="1", state=PhaseState.done)]))
    assert [p.state for p in run.phases] == [PhaseState.done, PhaseState.todo]
    assert run.phases[0].finished_at is not None
    assert run.current_phase.name == "Build"


def test_report_plan_then_progress():
    patch = build_patch(ProgressReport(cwd="/w", phases=["Analyse", "Migrate", "Verify"],
                                       phase="Analyse", eta_minutes=30), None, source="agent")
    run = apply_patch(None, patch)
    assert run.id == "agent:w"
    assert [p.state for p in run.phases] == [PhaseState.active, PhaseState.todo, PhaseState.todo]
    assert run.eta is not None

    run = apply_patch(run, build_patch(ProgressReport(phase="Verify"), run, source="agent"))
    assert [p.state for p in run.phases] == [PhaseState.done, PhaseState.done, PhaseState.active]

    # Re-sending the plan keeps the state of phases whose names did not change.
    run = apply_patch(run, build_patch(
        ProgressReport(phases=["Analyse", "Migrate", "Verify", "Report"]), run, source="agent"))
    assert [p.state for p in run.phases][-1] == PhaseState.todo
    assert run.phases[0].state == PhaseState.done

    run = apply_patch(run, build_patch(ProgressReport(failed_phase="Verify"), run, source="agent"))
    assert run.state == RunState.failed


def test_eta_estimated_from_finished_phases():
    now = utcnow()
    run = Run(id="x", source="s")
    run = apply_patch(run, RunPatch(id="x", phases=[]))
    view = RunView.of(run)
    assert view.eta_estimated is None

    from flightdeck.models import Phase
    run.phases = [
        Phase(id="1", name="a", state=PhaseState.done, started_at=now - timedelta(minutes=20),
              finished_at=now - timedelta(minutes=10)),
        Phase(id="2", name="b", state=PhaseState.active, started_at=now - timedelta(minutes=4)),
        Phase(id="3", name="c"),
    ]
    eta = RunView.of(run).eta_estimated
    # 6 min left of the current phase plus 10 for the last one.
    assert timedelta(minutes=15) < eta - now < timedelta(minutes=17)


def test_unknown_phase_does_not_mark_future_todo_phases_done():
    patch = build_patch(
        ProgressReport(
            cwd="/w",
            phases=["Step 1", "Step 2", "Step 3", "Step 4"],
            phase="Step 2",
        ),
        None,
        source="agent",
    )
    run = apply_patch(None, patch)
    assert [p.state for p in run.phases] == [
        PhaseState.done,
        PhaseState.active,
        PhaseState.todo,
        PhaseState.todo,
    ]

    # Reporting an ad-hoc phase not in the plan finishes Step 2 and inserts right after it,
    # leaving untouched Step 3 and Step 4 as todo (never falsely marked done).
    run = apply_patch(
        run,
        build_patch(ProgressReport(phase="Ad-hoc hotfix"), run, source="agent"),
    )
    assert [p.name for p in run.phases] == [
        "Step 1",
        "Step 2",
        "Ad-hoc hotfix",
        "Step 3",
        "Step 4",
    ]
    assert [p.state for p in run.phases] == [
        PhaseState.done,
        PhaseState.done,
        PhaseState.active,
        PhaseState.todo,
        PhaseState.todo,
    ]


def test_reentering_earlier_phase_resets_later_done_phases_and_clears_finished_at():
    now = utcnow()
    from flightdeck.models import Phase

    run = Run(
        id="claude_code:test",
        source="claude_code",
        phases=[
            Phase(id="p1", name="P1", state=PhaseState.done, finished_at=now - timedelta(hours=2)),
            Phase(
                id="p2",
                name="P2",
                state=PhaseState.done,
                started_at=now - timedelta(hours=2),
                finished_at=now - timedelta(hours=1),
                duration_seconds=3600.0,
            ),
            Phase(
                id="p3",
                name="P3",
                state=PhaseState.done,
                finished_at=now - timedelta(minutes=30),
            ),
            Phase(
                id="p4",
                name="P4",
                state=PhaseState.done,
                finished_at=now - timedelta(minutes=10),
            ),
        ],
        extra={"phases_source": "agent"},
    )
    # Re-entering P2 must clear P2's stale finished_at/duration and reset P3 & P4 to todo.
    run = apply_patch(run, build_patch(ProgressReport(phase="P2"), run, source="agent"))
    assert [p.state for p in run.phases] == [
        PhaseState.done,
        PhaseState.active,
        PhaseState.todo,
        PhaseState.todo,
    ]
    assert run.phases[1].finished_at is None
    assert run.phases[1].duration_seconds is None
    assert run.phases[1].started_at is not None
    assert run.phases[2].finished_at is None
    assert run.phases[3].finished_at is None


def test_eta_estimated_returns_none_when_sole_remaining_phase_exceeds_average():
    now = utcnow()
    from flightdeck.models import Phase

    run = Run(
        id="x",
        source="s",
        state=RunState.working,
        phases=[
            Phase(
                id="1",
                name="a",
                state=PhaseState.done,
                started_at=now - timedelta(hours=3),
                finished_at=now - timedelta(hours=2, minutes=40),
                duration_seconds=1200.0,
            ),
            Phase(
                id="2",
                name="b",
                state=PhaseState.active,
                started_at=now - timedelta(hours=2),
            ),
        ],
    )
    # Sole remaining phase has already run 2h > 20m avg: do not report ETA "<1m" (now).
    assert RunView.of(run).eta_estimated is None
