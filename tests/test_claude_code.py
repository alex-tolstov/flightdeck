import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

from flightdeck.connectors.claude_code import (
    ClaudeCodeConnector,
    format_subagent_event,
    hooks_settings,
)
from flightdeck.models import PhaseState, RunState

from .conftest import FIXTURES

SID = "11111111-2222-3333-4444-555555555555"


async def _noop(batch):
    return None


def make(tmp_path: Path, **options) -> ClaudeCodeConnector:
    projects = tmp_path / "projects"
    shutil.copytree(FIXTURES / "projects", projects)
    return ClaudeCodeConnector("claude_code", {"projects_dir": str(projects),
                                               "lookback_hours": 24 * 365 * 10, **options},
                               emit=_noop)


async def test_transcript_tokens_are_counted_once_per_message(tmp_path):
    c = make(tmp_path)
    batch = await c.poll()
    assert len(batch.runs) == 1
    run = batch.runs[0]
    assert run.id == f"claude_code:{SID}"
    assert (run.cwd, run.branch, run.project) == ("/home/alex/code/app", "feat/x", "app")
    assert run.harness_version == "2.1.300"
    assert run.title == "Migrate the events table to ClickHouse"
    by_model = {(m.model, m.role): m for m in run.models}
    opus = by_model[("claude-opus-5-5", "main")]
    # msg_1 appears on two lines with the same usage; it must count once.
    assert (opus.input_tokens, opus.output_tokens) == (1000, 200)
    assert (opus.cache_read_tokens, opus.cache_write_tokens) == (5000, 300)
    assert opus.provider == "anthropic"
    assert by_model[("claude-haiku-5-5", "subagent")].output_tokens == 50
    assert not any(m.model == "<synthetic>" for m in run.models)
    assert any(line.startswith("→ Bash") for line in run.log_tail)

    hours = {(u.model, u.bucket_start.hour) for u in batch.usage}
    assert hours == {("claude-opus-5-5", 9), ("claude-haiku-5-5", 9)}


async def test_only_new_lines_are_read(tmp_path):
    c = make(tmp_path)
    await c.poll()
    second = await c.poll()
    assert second.runs == [] and second.usage == []

    path = next((tmp_path / "projects").rglob("*.jsonl"))
    with path.open("a") as fh:
        line = json.dumps({"sessionId": SID, "type": "assistant",
                           "timestamp": "2026-11-25T10:10:00Z",
                           "message": {"id": "msg_9", "model": "claude-opus-5-5",
                                       "usage": {"input_tokens": 7, "output_tokens": 3}}})
        fh.write(line[:-1])  # everything but the closing brace
    # The line has no newline yet, so it waits for the next poll.
    assert (await c.poll()).runs == []
    with path.open("a") as fh:
        fh.write("}\n")
    run = (await c.poll()).runs[0]
    opus = next(m for m in run.models if m.model == "claude-opus-5-5")
    assert opus.input_tokens == 1007


async def test_heuristic_state_from_file_age(tmp_path):
    c = make(tmp_path)
    c._read_new_lines()
    last = datetime(2026, 11, 25, 10, 5, tzinfo=UTC)
    assert c._collect(now=last + timedelta(seconds=30)).runs[0].state == RunState.working
    c.parser.sessions[SID].dirty = True
    assert c._collect(now=last + timedelta(hours=1)).runs[0].state == RunState.review
    c.parser.sessions[SID].dirty = True
    assert c._collect(now=last + timedelta(hours=7)).runs[0].state == RunState.done


async def test_hooks_drive_state_and_phases(tmp_path):
    c = make(tmp_path)
    base = {"session_id": SID, "cwd": "/home/alex/code/app"}

    b = c.handle_hook({**base, "hook_event_name": "PermissionRequest", "tool_name": "Bash",
                       "tool_input": {"command": "terraform apply"}})
    assert b.runs[0].state == RunState.waiting
    assert b.runs[0].message == "Allow Bash: terraform apply?"

    b = c.handle_hook({**base, "hook_event_name": "TaskCreated", "task_id": "1",
                       "task_subject": "Analyse schema"})
    assert b.runs[0].phase_ops[0].name == "Analyse schema"
    b = c.handle_hook({**base, "hook_event_name": "PreToolUse", "tool_name": "TaskUpdate",
                       "tool_input": {"taskId": "1", "status": "in_progress"}})
    assert b.runs[0].phase_ops[0].state == PhaseState.active
    b = c.handle_hook({**base, "hook_event_name": "TaskCompleted", "task_id": "1"})
    assert b.runs[0].phase_ops[0].state == PhaseState.done

    b = c.handle_hook({**base, "hook_event_name": "PreToolUse", "tool_name": "TodoWrite",
                       "tool_input": {"todos": [
                           {"content": "Plan", "status": "completed"},
                           {"content": "Build", "status": "in_progress"},
                           {"content": "Test", "status": "pending"}]}})
    assert [p.state for p in b.runs[0].phases] == [
        PhaseState.done, PhaseState.active, PhaseState.todo]

    b = c.handle_hook({**base, "hook_event_name": "Stop",
                       "last_assistant_message": "All done.\nDetails..."})
    assert (b.runs[0].state, b.runs[0].message) == (RunState.review, "All done.")

    # Once hooks are seen, transcript polls no longer guess the state.
    polled = await c.poll()
    assert polled.runs[0].state is None

    b = c.handle_hook({**base, "hook_event_name": "SessionEnd", "reason": "prompt_input_exit"})
    assert b.runs[0].state == RunState.done


def test_hooks_settings_shape():
    s = hooks_settings("http://127.0.0.1:8787/api/hooks/claude-code/hook", with_token=True)
    handler = s["hooks"]["Notification"][0]["hooks"][0]
    assert handler["type"] == "http"
    assert handler["allowedEnvVars"] == ["FLIGHTDECK_INGEST_TOKEN"]


async def test_passive_transcript_extracts_message_todos_metrics_and_artifacts(tmp_path: Path):
    proj = tmp_path / "projects" / "demo-proj"
    proj.mkdir(parents=True)
    f = proj / "sess-rich.jsonl"
    entries = [
        {
            "sessionId": "sess-rich",
            "cwd": str(tmp_path),
            "type": "user",
            "timestamp": "2026-12-02T08:00:00Z",
            "message": {"role": "user", "content": "Build onboarding"},
        },
        {
            "sessionId": "sess-rich",
            "cwd": str(tmp_path),
            "type": "assistant",
            "timestamp": "2026-12-02T08:01:00Z",
            "message": {
                "id": "m1",
                "model": "claude-opus-5-5",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "TodoWrite",
                        "input": {
                            "todos": [
                                {"content": "Design", "status": "completed"},
                                {"content": "Implement", "status": "in_progress"},
                            ]
                        },
                    },
                    {
                        "type": "tool_use",
                        "name": "Write",
                        "input": {"file_path": str(tmp_path / "plan.md")},
                    },
                    {"type": "text", "text": "Implementation underway."},
                ],
                "usage": {"input_tokens": 1000, "output_tokens": 500},
            },
        },
    ]
    f.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

    conn = ClaudeCodeConnector(
        "claude_code",
        {"projects_dir": str(tmp_path / "projects"), "lookback_hours": 24 * 365 * 10},
        emit=_noop,
    )
    batch = await conn.poll()
    assert len(batch.runs) == 1
    run = batch.runs[0]
    assert run.message == "Implementation underway."
    assert [(p.name, p.state) for p in run.phases] == [
        ("Design", PhaseState.done),
        ("Implement", PhaseState.active),
    ]
    assert run.panel is not None
    assert run.panel.summary == "Implementation underway."
    assert any(m.label == "Tools" and m.value == "2" for m in (run.panel.metrics or []))
    # TodoWrite must NOT be duplicated into panel.checklist (causes duplicate Mission Phases/Steps)
    assert run.panel.checklist is None
    # Retroactively completed TodoWrite item must not fabricate 0s duration
    assert run.phases[0].started_at is None
    assert run.phases[0].duration_seconds is None
    assert run.phases[1].started_at is not None
    assert run.panel.artifact_ops and run.panel.artifact_ops[0].label == "plan.md"
    # Subscription / local transcript hides estimated USD cost by default (Q3)
    assert run.cost_usd is None


async def test_transcript_summary_and_custom_title_beat_raw_prompt(tmp_path: Path):
    proj = tmp_path / "projects" / "demo-proj"
    proj.mkdir(parents=True)
    f = proj / "sess-title.jsonl"
    entries = [
        {
            "sessionId": "sess-title",
            "cwd": str(tmp_path),
            "type": "user",
            "timestamp": "2026-12-02T08:00:00Z",
            "message": {"role": "user", "content": "Long messy initial prompt with boilerplate..."},
        },
        {
            "sessionId": "sess-title",
            "type": "summary",
            "summary": "GPU shader pipeline refactor",
        },
    ]
    f.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

    conn = ClaudeCodeConnector(
        "claude_code",
        {"projects_dir": str(tmp_path / "projects"), "lookback_hours": 24 * 365 * 10},
        emit=_noop,
    )
    batch = await conn.poll()
    assert batch.runs[0].title == "GPU shader pipeline refactor"

    # Explicit custom-title (/rename) overrides summary
    with f.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "sessionId": "sess-title",
                    "type": "custom-title",
                    "customTitle": "Shader v2 launch",
                }
            )
            + "\n"
        )
    batch2 = await conn.poll()
    assert batch2.runs[0].title == "Shader v2 launch"


def test_subagent_hooks_and_noisy_tool_filtering(tmp_path: Path):
    c = make(tmp_path)
    base = {"session_id": SID, "cwd": "/home/alex/code/app"}

    # Noisy Yield tool should not overwrite message
    b0 = c.handle_hook({**base, "hook_event_name": "PreToolUse", "tool_name": "Yield"})
    assert b0.runs[0].message is None

    b1 = c.handle_hook(
        {
            **base,
            "hook_event_name": "SubagentStart",
            "agent_id": "sub-1",
            "agent_type": "Explore",
            "description": "Inspect GPU pipeline",
        }
    )
    assert b1.runs[0].panel and b1.runs[0].panel.subagent_ops
    assert b1.runs[0].panel.subagent_ops[0].state == "running"
    assert b1.events[0].text == "app · Explore subagent started: Inspect GPU pipeline"
    assert b1.events[0].data["project"] == "app"

    b2 = c.handle_hook(
        {
            **base,
            "hook_event_name": "SubagentStop",
            "agent_id": "sub-1",
            "agent_type": "Explore",
        }
    )
    assert b2.runs[0].panel and b2.runs[0].panel.subagent_ops
    assert b2.runs[0].panel.subagent_ops[0].state == "done"
    assert b2.events[0].text == "app · Explore subagent finished"
    assert b2.events[0].data["project"] == "app"

    # Missing or generic agent_type must never produce "Subagent subagent finished"
    b3 = c.handle_hook(
        {
            **base,
            "hook_event_name": "SubagentStop",
            "agent_id": "sub-untyped",
        }
    )
    assert b3.events[0].text == "app · Subagent finished"
    assert "subagent subagent" not in b3.events[0].text.lower()


def test_format_subagent_event_phrasing():
    assert format_subagent_event("finished", None) == "Subagent finished"
    assert format_subagent_event("finished", "subagent") == "Subagent finished"
    assert format_subagent_event("finished", "Subagent", project="app") == "app · Subagent finished"
    assert (
        format_subagent_event("finished", "general-purpose", project="katya")
        == "katya · general-purpose subagent finished"
    )
    assert (
        format_subagent_event("started", "Explore", "Audit auth flow", project="api")
        == "api · Explore subagent started: Audit auth flow"
    )
    assert (
        format_subagent_event("finished", "review-subagent", project="api")
        == "api · review-subagent finished"
    )
