from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from flightdeck.api import create_app
from flightdeck.config import ConnectorConfig, ServerConfig, Settings
from flightdeck.connectors.antigravity import AntigravityConnector, hooks_settings
from flightdeck.models import PhaseState, RunState


def test_antigravity_hooks_steps_artifacts_and_directive_injection(tmp_path: Path) -> None:
    settings = Settings(
        server=ServerConfig(database_url=f"sqlite+aiosqlite:///{tmp_path / 'agy.db'}"),
        connectors=[ConnectorConfig(type="antigravity")],
    )
    with TestClient(create_app(settings)) as client:
        cid = "conv-1234"
        run_id = f"antigravity:{cid}"

        # 1. SessionStart
        r1 = client.post(
            "/api/hooks/antigravity/hook",
            json={
                "conversationId": cid,
                "cwd": str(tmp_path),
                "modelName": "gemini-4-neon",
                "lastUserInput": "Build ADR 018",
                "hookEventName": "SessionStart",
            },
        )
        assert r1.status_code == 200
        assert r1.json() == {}

        # 2. PreToolUse with update_steps -> becomes Run.phases
        client.post(
            "/api/hooks/antigravity/hook",
            json={
                "conversationId": cid,
                "cwd": str(tmp_path),
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "name": "update_steps",
                    "args": {
                        "steps": [
                            {"title": "Design schema", "status": "done"},
                            {"title": "Build UI", "status": "in_progress"},
                        ]
                    },
                },
            },
        )

        # 3. PostToolUse write_file into /scratch/ -> auto-registers artifact
        client.post(
            "/api/hooks/antigravity/hook",
            json={
                "conversationId": cid,
                "cwd": str(tmp_path),
                "hookEventName": "PostToolUse",
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": "/tmp/scratch/briefing.html"},
                },
            },
        )

        run = client.get(f"/api/runs/{run_id}").json()
        assert run["harness"] == "Antigravity"
        assert run["models"][0]["provider"] == "google"
        assert [(p["name"], p["state"]) for p in run["phases"]] == [
            ("Design schema", PhaseState.done.value),
            ("Build UI", PhaseState.active.value),
        ]
        assert run["panel"]["artifacts"][0]["label"] == "briefing.html"

        # 4. Enqueue status directive -> delivered via PreInvocation injectSteps.systemMessage
        client.post(f"/api/runs/{run_id}/directives", json={"kind": "request_status"})
        r_inject = client.post(
            "/api/hooks/antigravity/hook",
            json={"conversationId": cid, "cwd": str(tmp_path), "hookEventName": "PreInvocation"},
        ).json()
        assert "injectSteps" in r_inject
        msg = r_inject["injectSteps"][0]["systemMessage"]["systemMessage"]
        assert "[Flightdeck]" in msg

        # 5. Stop hook -> review state
        client.post(
            "/api/hooks/antigravity/hook",
            json={
                "conversationId": cid,
                "cwd": str(tmp_path),
                "hookEventName": "Stop",
                "terminationReason": "NO_TOOL_CALL",
            },
        )
        run_after = client.get(f"/api/runs/{run_id}").json()
        assert run_after["state"] == RunState.review.value


@pytest.mark.asyncio
async def test_antigravity_conversation_service_poll() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/product.v1.ConversationService/ListConversations")
        assert request.headers["x-antigravity-csrf-token"] == "csrf-secret"
        return httpx.Response(
            200,
            json={
                "conversations": [
                    {
                        "id": "conv-abc",
                        "annotations": {"title": "Flightdeck sprint"},
                        "state": {
                            "runState": "RUN_STATE_RUNNING",
                            "updateTime": "2026-12-01T18:00:00Z",
                        },
                    }
                ]
            },
        )

    async def noop_emit(_):
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        conn = AntigravityConnector(
            "antigravity",
            {"ls_address": "127.0.0.1:4321", "csrf_token": "csrf-secret"},
            emit=noop_emit,
            http=http,
        )
        batch = await conn.poll()
    assert len(batch.runs) == 1
    assert batch.runs[0].id == "antigravity:conv-abc"
    assert batch.runs[0].state == RunState.working
    assert batch.runs[0].title == "Flightdeck sprint"


def test_antigravity_hooks_settings_shape() -> None:
    cfg = hooks_settings("uv run flightdeck hook antigravity")
    assert "flightdeck" in cfg
    assert set(cfg["flightdeck"].keys()) == {
        "SessionStart",
        "PreInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }
