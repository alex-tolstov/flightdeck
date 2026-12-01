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
