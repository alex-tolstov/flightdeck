from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from flightdeck.api import create_app
from flightdeck.config import ConnectorConfig, ServerConfig, Settings
from flightdeck.connectors.codex import CodexConnector
from flightdeck.connectors.codex import hooks_settings as codex_hooks
from flightdeck.connectors.gemini_cli import GeminiCLIConnector
from flightdeck.connectors.gemini_cli import hooks_settings as gemini_hooks
from flightdeck.models import RunState
from flightdeck.pricing import estimate_tokens_cost_usd


async def _noop(_):
    return None


async def test_codex_transcript_and_hooks(tmp_path: Path) -> None:
    day_dir = tmp_path / "sessions" / "2026" / "12" / "02"
    day_dir.mkdir(parents=True)
    rollout = day_dir / "rollout-2026-12-02T09-00-00-cdx1.jsonl"
    lines = [
        {
            "timestamp": "2026-12-02T09:00:00Z",
            "type": "session_meta",
            "payload": {
                "id": "cdx1",
                "cwd": "/Users/alex/code/app",
                "model": "gpt-5-codex",
                "git": {"branch": "main"},
            },
        },
        {
            "timestamp": "2026-12-02T09:00:05Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": "Fix flaky integration test"},
        },
        {
            "timestamp": "2026-12-02T09:00:10Z",
            "type": "response_item",
            "payload": {"type": "function_call", "name": "shell"},
        },
        {
            "timestamp": "2026-12-02T09:00:15Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 2000,
                        "cached_input_tokens": 500,
                        "output_tokens": 400,
                    }
                },
            },
        },
    ]
    rollout.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    conn = CodexConnector(
        "codex",
        {"sessions_dir": str(tmp_path / "sessions"), "lookback_hours": 24 * 365 * 10},
        emit=_noop,
    )
    batch = await conn.poll()
    assert len(batch.runs) == 1
    run = batch.runs[0]
    assert run.id == "codex:cdx1"
    assert run.harness == "Codex CLI"
    assert run.branch == "main"
    assert run.title == "Fix flaky integration test"
    assert run.message == "shell"
    assert run.models[0].provider == "openai"
    assert run.models[0].input_tokens == 1500
    assert run.models[0].cache_read_tokens == 500
    assert run.models[0].output_tokens == 400
    assert run.cost_usd is not None and run.cost_usd > 0
    assert len(batch.usage) == 1 and batch.usage[0].provider == "openai"
    assert "hooks" in codex_hooks()


async def test_gemini_cli_transcript_usage_and_hooks(tmp_path: Path) -> None:
    chats = tmp_path / "gemini_tmp" / "projhash123" / "chats"
    chats.mkdir(parents=True)
    chat_file = chats / "session-g1.json"
    chat_file.write_text(
        json.dumps(
            {
                "sessionId": "g1",
                "projectHash": "projhash123",
                "startTime": "2026-12-02T08:00:00Z",
                "lastUpdated": "2026-12-02T08:05:00Z",
                "messages": [
                    {
                        "type": "user",
                        "timestamp": "2026-12-02T08:00:00Z",
                        "content": "Audit auth middleware",
                    },
                    {
                        "type": "gemini",
                        "timestamp": "2026-12-02T08:05:00Z",
                        "model": "gemini-4-neon",
                        "content": "Auth middleware looks clean.",
                        "toolCalls": [{"name": "read_file"}],
                        "tokens": {"input": 5000, "output": 1000, "cached": 2000, "thoughts": 500},
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    conn = GeminiCLIConnector(
        "gemini_cli",
        {"tmp_dir": str(tmp_path / "gemini_tmp"), "lookback_hours": 24 * 365 * 10},
        emit=_noop,
    )
    batch = conn._scan(now=datetime(2026, 12, 2, 8, 5, 30, tzinfo=UTC))
    assert len(batch.runs) == 1
    run = batch.runs[0]
    assert run.id == "gemini_cli:g1"
    assert run.harness == "Gemini CLI"
    assert run.state == RunState.working
    assert run.message == "Auth middleware looks clean."
    assert run.models[0].provider == "google"
    assert run.models[0].output_tokens == 1500
    assert run.cost_usd is not None and run.cost_usd > 0
    assert len(batch.usage) == 1 and batch.usage[0].provider == "google"
    assert "hooks" in gemini_hooks()


def test_pricing_estimates_and_store_purge_endpoint(tmp_path: Path) -> None:
    cost = estimate_tokens_cost_usd("gemini-4-neon", input_tokens=1_000_000, output_tokens=100_000)
    assert cost == 4.5

    settings = Settings(
        server=ServerConfig(database_url=f"sqlite+aiosqlite:///{tmp_path / 'purge.db'}"),
        connectors=[
            ConnectorConfig(type="codex", sessions_dir=str(tmp_path / "none")),
            ConnectorConfig(type="gemini_cli", tmp_dir=str(tmp_path / "none2")),
        ],
    )
    with TestClient(create_app(settings)) as client:
        # Hook smoke for codex and gemini-cli
        assert (
            client.post(
                "/api/hooks/codex/hook",
                json={"session_id": "s1", "cwd": "/tmp", "hook_event_name": "SessionStart"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/hooks/gemini-cli/hook",
                json={"session_id": "g1", "cwd": "/tmp", "hook_event_name": "SessionStart"},
            ).status_code
            == 200
        )
        runs = client.get("/api/runs").json()
        assert {r["id"] for r in runs} == {"codex:s1", "gemini_cli:g1"}
