from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from flightdeck.api import create_app
from flightdeck.cli import forward_hook_stdin
from flightdeck.config import ConnectorConfig, ServerConfig, Settings
from flightdeck.merge import apply_patch
from flightdeck.models import (
    ArtifactRef,
    ChecklistItem,
    DialogPrompt,
    DirectiveKind,
    PanelMetric,
    PanelPatch,
    PanelTone,
    RunPatch,
    RunState,
)


def _make_client(tmp_path: Path, *, token: str | None = None) -> TestClient:
    settings = Settings(
        server=ServerConfig(
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
            ingest_token=token,
            artifact_roots=[str(tmp_path)],
        ),
        connectors=[
            ConnectorConfig(type="claude_code", projects_dir=str(tmp_path / "projects")),
            ConnectorConfig(type="antigravity"),
        ],
    )
    return TestClient(create_app(settings))


def test_panel_patch_partial_merge_and_artifact_upsert() -> None:
    r0 = apply_patch(
        None,
        RunPatch(
            id="antigravity:c1",
            source="antigravity",
            panel=PanelPatch(
                summary="Initial summary",
                metrics=[PanelMetric(label="Tests", value="10/10", tone=PanelTone.ok)],
                checklist=[ChecklistItem(id="t1", text="Build", done=True)],
                artifacts=[ArtifactRef(id="a1", label="Briefing", target="/tmp/b.html")],
            ),
        ),
    )
    # Updating metrics alone must NOT wipe summary, checklist, or artifacts.
    r1 = apply_patch(
        r0,
        RunPatch(
            id="antigravity:c1",
            panel=PanelPatch(
                metrics=[PanelMetric(label="Tests", value="25/25", tone=PanelTone.ok)],
                artifact_ops=[
                    ArtifactRef(id="a2", label="Recap", target="/tmp/r.html"),
                    ArtifactRef(id="a1", label="Briefing v2", target="/tmp/b2.html"),
                ],
            ),
        ),
    )
    assert r1.panel is not None
    assert r1.panel.summary == "Initial summary"
    assert len(r1.panel.checklist) == 1
    assert r1.panel.metrics[0].value == "25/25"
    assert [(a.id, a.label) for a in r1.panel.artifacts] == [
        ("a1", "Briefing v2"),
        ("a2", "Recap"),
    ]


def test_directives_coalesce_claim_and_claude_code_additional_context(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        sid = "sess-ctx-1"
        run_id = f"claude_code:{sid}"
        # Seed session via SessionStart hook
        resp = client.post(
            "/api/hooks/claude-code/hook",
            json={"session_id": sid, "cwd": str(tmp_path), "hook_event_name": "SessionStart"},
        )
        assert resp.json() == {}

        # Request status twice -> coalesced into one pending directive
        d1 = client.post(f"/api/runs/{run_id}/directives", json={"kind": "request_status"}).json()
        d2 = client.post(f"/api/runs/{run_id}/directives", json={"kind": "request_status"}).json()
        assert d1["id"] == d2["id"]
        assert d1["status"] == "pending"

        # Next PostToolUse hook atomically claims and returns hookSpecificOutput.additionalContext
        hook_resp = client.post(
            "/api/hooks/claude-code/hook",
            json={
                "session_id": sid,
                "cwd": str(tmp_path),
                "hook_event_name": "PostToolUse",
                "tool_name": "Bash",
            },
        ).json()
        assert "hookSpecificOutput" in hook_resp
        assert hook_resp["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
        assert "[Flightdeck]" in hook_resp["hookSpecificOutput"]["additionalContext"]

        # Subsequent hook sees no remaining pending directives
        hook_resp2 = client.post(
            "/api/hooks/claude-code/hook",
            json={
                "session_id": sid,
                "cwd": str(tmp_path),
                "hook_event_name": "PostToolUse",
                "tool_name": "Read",
            },
        ).json()
        assert hook_resp2 == {}


def test_harness_scoped_report_matching_avoids_cwd_collision(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        cwd = str(tmp_path / "repo")
        client.post(
            "/api/hooks/claude-code/hook",
            json={"session_id": "cc-1", "cwd": cwd, "hook_event_name": "SessionStart"},
        )
        client.post(
            "/api/hooks/antigravity/hook",
            json={"conversationId": "agy-1", "cwd": cwd, "hookEventName": "SessionStart"},
        )

        # Report tagged with Antigravity harness attaches to Antigravity run, not Claude Code
        rep = client.post(
            "/api/report",
            json={
                "cwd": cwd,
                "harness": "Antigravity",
                "message": "Antigravity update",
                "panel": {"checklist": [{"id": "s1", "text": "Design", "done": True}]},
            },
        ).json()
        assert rep["id"] == "antigravity:agy-1"
        assert rep["subtasks_done"] == 1
        assert rep["subtasks_total"] == 1


def test_artifact_tab_serving_allowlist_and_markdown_render(tmp_path: Path) -> None:
    allowed_dir = tmp_path / "work"
    allowed_dir.mkdir()
    html_file = allowed_dir / "briefing.html"
    html_file.write_text("<h1>Hello Cockpit</h1>", encoding="utf-8")
    md_file = allowed_dir / "notes.md"
    md_file.write_text("# Notes\n- item 1", encoding="utf-8")
    bad_ext = allowed_dir / "secret.env"
    bad_ext.write_text("SECRET=1", encoding="utf-8")

    with _make_client(tmp_path) as client:
        client.post(
            "/api/report",
            json={
                "run_id": "antigravity:art-1",
                "cwd": str(allowed_dir),
                "panel": {
                    "artifacts": [
                        {"id": "html1", "label": "Briefing", "kind": "file",
                         "target": str(html_file)},
                        {"id": "md1", "label": "Notes", "kind": "file", "target": str(md_file)},
                        {"id": "bad1", "label": "Env", "kind": "file", "target": str(bad_ext)},
                        {"id": "ext1", "label": "Outside", "kind": "file",
                         "target": "/etc/hosts"},
                        {"id": "url1", "label": "Repo", "kind": "url",
                         "target": "https://github.com/alex-tolstov/flightdeck"},
                    ]
                },
            },
        )

        r_html = client.get("/api/runs/antigravity:art-1/artifacts/html1")
        assert r_html.status_code == 200
        assert "<h1>Hello Cockpit</h1>" in r_html.text

        r_md = client.get("/api/runs/antigravity:art-1/artifacts/md1")
        assert r_md.status_code == 200
        assert "Flightdeck Artifact" in r_md.text
        assert "# Notes" in r_md.text

        assert client.get("/api/runs/antigravity:art-1/artifacts/bad1").status_code == 403
        assert client.get("/api/runs/antigravity:art-1/artifacts/ext1").status_code == 403

        r_url = client.get("/api/runs/antigravity:art-1/artifacts/url1", follow_redirects=False)
        assert r_url.status_code == 302
        assert r_url.headers["location"] == "https://github.com/alex-tolstov/flightdeck"


@pytest.mark.asyncio
async def test_interactive_dialog_reply_wakes_waiter(tmp_path: Path) -> None:
    settings = Settings(
        server=ServerConfig(database_url=f"sqlite+aiosqlite:///{tmp_path / 'wait.db'}")
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        hub = app.state.hub
        run_id = "antigravity:dlg-run"
        dialog_id = "dlg-42"
        await hub.ingest(
            batch=apply_patch_batch(run_id, dialog_id),
            origin="agent",
        )

        async def answer_soon() -> None:
            await asyncio.sleep(0.05)
            await hub.reply_to_run(run_id, "Push now", dialog_id=dialog_id)

        task = asyncio.create_task(answer_soon())
        answer = await hub.wait_for_dialog_reply(run_id, dialog_id, wait_seconds=2.0)
        await task
        assert answer == "Push now"
        run = await hub.store.get_run(run_id)
        assert run is not None
        assert run.state == RunState.working
        assert run.panel and run.panel.dialog and run.panel.dialog.answer == "Push now"
        directives = await hub.claim_directives(run_id)
        assert len(directives) == 1
        assert directives[0].kind == DirectiveKind.reply
        assert directives[0].text == "Push now"


def apply_patch_batch(run_id: str, dialog_id: str):
    from flightdeck.models import IngestBatch

    return IngestBatch(
        runs=[
            RunPatch(
                id=run_id,
                source="agent",
                state=RunState.waiting,
                panel=PanelPatch(
                    dialog=DialogPrompt(
                        id=dialog_id,
                        prompt="Push commit?",
                        kind="choice",
                        options=["Push now", "Wait"],
                    )
                ),
            )
        ]
    )


def test_forward_hook_stdin_is_fail_open_on_connection_error() -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("hub offline")

    with httpx.Client(transport=httpx.MockTransport(boom)) as client:
        out = forward_hook_stdin(
            "antigravity",
            '{"conversationId":"c1","hookEventName":"SessionStart"}',
            url="http://127.0.0.1:8787",
            client=client,
        )
    assert out == {}


def test_stale_dialog_auto_dismisses_when_agent_resumes_and_manual_dismiss(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from flightdeck.models import Phase, PhaseState
    from flightdeck.views import RunView

    t0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    r0 = apply_patch(
        None,
        RunPatch(
            id="claude_code:s-dlg",
            source="claude_code",
            state=RunState.waiting,
            updated_at=t0,
            phases=[Phase(id="p1", name="Research", state=PhaseState.active, started_at=t0)],
            panel=PanelPatch(
                dialog=DialogPrompt(
                    id="d1", prompt="Proceed?", kind="confirm", options=["Yes", "No"], created_at=t0
                )
            ),
        ),
    )
    assert RunView.of(r0).has_open_dialog is True

    # Agent moves on 10 minutes later (state=working, p1 done -> p2 active) without user reply
    t1 = t0 + timedelta(minutes=10)
    r1 = apply_patch(
        r0,
        RunPatch(
            id="claude_code:s-dlg",
            state=RunState.working,
            updated_at=t1,
            phases=[
                Phase(id="p1", name="Research", state=PhaseState.done),
                Phase(id="p2", name="Build", state=PhaseState.active),
            ],
        ),
    )
    view = RunView.of(r1)
    assert view.has_open_dialog is False
    assert r1.panel and r1.panel.dialog and r1.panel.dialog.dismissed_reason == "agent_resumed"
    # Phase 1 preserved started_at=t0 and computed 600s duration!
    assert r1.phases[0].started_at == t0
    assert r1.phases[0].duration_seconds == 600.0
    assert r1.phases[1].started_at == t1

    # Also test REST POST /api/runs/{id}/dialogs/dismiss endpoint
    with _make_client(tmp_path) as client:
        client.post(
            "/api/report",
            json={
                "run_id": "antigravity:d-test",
                "panel": {
                    "dialog": {
                        "id": "dlg-9",
                        "prompt": "Continue?",
                        "kind": "confirm",
                        "options": ["Go"],
                    }
                },
            },
        )
        res = client.post(
            "/api/runs/antigravity:d-test/dialogs/dismiss",
            json={"reason": "timeout", "dialog_id": "dlg-9"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["state"] == "working"
        assert body["has_open_dialog"] is False
        assert body["panel"]["dialog"]["dismissed_reason"] == "timeout"


def test_eta_ignores_instant_phases_and_protects_agent_and_user_titles(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from flightdeck.models import Phase, PhaseState
    from flightdeck.views import RunView

    t0 = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    # Completed phase with 0s duration (retroactive) must NOT yield a bogus <1m ETA
    r_bogus = apply_patch(
        None,
        RunPatch(
            id="claude_code:eta-1",
            source="claude_code",
            state=RunState.working,
            updated_at=t0,
            phases=[
                Phase(
                    id="p1",
                    name="Instant",
                    state=PhaseState.done,
                    started_at=t0,
                    finished_at=t0,
                    duration_seconds=0.0,
                ),
                Phase(id="p2", name="Real work", state=PhaseState.active, started_at=t0),
            ],
        ),
    )
    assert RunView.of(r_bogus).eta_estimated is None

    # Real completed phase (>= 15s) yields a sensible ETA (~20m from now)
    now = datetime.now(UTC)
    t_start = now - timedelta(minutes=20)
    r_real = apply_patch(
        None,
        RunPatch(
            id="claude_code:eta-2",
            source="claude_code",
            state=RunState.working,
            updated_at=now,
            phases=[
                Phase(
                    id="p1",
                    name="Plan",
                    state=PhaseState.done,
                    started_at=t_start,
                    finished_at=now,
                    duration_seconds=1200.0,
                ),
                Phase(
                    id="p2",
                    name="Build",
                    state=PhaseState.active,
                    started_at=now,
                ),
            ],
        ),
    )
    est = RunView.of(r_real).eta_estimated
    assert est is not None
    assert abs((est - (now + timedelta(minutes=20))).total_seconds()) < 5.0

    # Title & mission phases precedence via API: user > agent > passive
    with _make_client(tmp_path) as client:
        rid = "claude_code:prec-1"
        r0 = client.post(
            "/api/report",
            json={
                "run_id": rid,
                "title": "Job scraper pipeline",
                "phases": ["Collect", "Rank"],
                "phase": "Rank",
            },
        )
        assert r0.status_code == 200
        # Passive TodoWrite hook must NOT clobber agent mission phases
        client.post(
            "/api/hooks/claude-code/hook",
            json={
                "session_id": "prec-1",
                "cwd": str(tmp_path),
                "hook_event_name": "PreToolUse",
                "tool_name": "TodoWrite",
                "tool_input": {"todos": [{"content": "Tiny local todo", "status": "in_progress"}]},
            },
        )
        r_after_hook = client.get(f"/api/runs/{rid}").json()
        assert r_after_hook["title"] == "Job scraper pipeline"
        assert [p["name"] for p in r_after_hook["phases"]] == ["Collect", "Rank"]

        # User inline rename via POST /api/runs/{id}/title locks title even against agent updates
        renamed_resp = client.post(
            f"/api/runs/{rid}/title", json={"title": "Katya Job Search"}
        )
        assert renamed_resp.status_code == 200
        assert renamed_resp.json()["title"] == "Katya Job Search"

        r_agent = client.post(
            "/api/report",
            json={"run_id": rid, "title": "Agent trying to rename"},
        )
        assert r_agent.status_code == 200
        r_final = client.get(f"/api/runs/{rid}").json()
        assert r_final["title"] == "Katya Job Search"
