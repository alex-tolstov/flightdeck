from datetime import timedelta

from fastapi.testclient import TestClient

from flightdeck.api import create_app
from flightdeck.models import utcnow

from .conftest import make_settings

SID = "aaaa-bbbb"


def test_health(client):
    assert client.get("/api/health").json()["ok"] is True


def test_ingest_from_an_external_exporter(client):
    now = utcnow().isoformat()
    batch = {
        "runs": [{"id": "codex:42", "source": "codex", "harness": "Codex", "state": "working",
                  "title": "refactor", "models": [{"model": "gpt-x", "provider": "openai",
                                                   "input_tokens": 10, "output_tokens": 5}]}],
        "usage": [{"provider": "openai", "model": "gpt-x", "bucket_start": now,
                   "bucket_width": "1h", "source": "codex", "input_tokens": 10,
                   "output_tokens": 5}],
        "balances": [{"provider": "openai", "source": "codex", "kind": "limit",
                      "amount": 90, "limit": 100}],
    }
    r = client.post("/api/ingest", json=batch, headers={"X-Flightdeck-Source": "codex"})
    assert r.status_code == 200, r.text
    assert r.json()["runs"] == 1

    runs = client.get("/api/runs", params={"active": True}).json()
    assert [run["id"] for run in runs] == ["codex:42"]
    assert runs[0]["tokens"] == 15

    events = client.get("/api/events").json()
    assert events[0]["kind"] == "run.started"

    usage = client.get("/api/usage").json()
    assert usage["providers"][0]["provider"] == "openai"
    assert usage["providers"][0]["sources"][0]["total_tokens"] == 15

    alerts = client.get("/api/alerts").json()
    assert any(a["id"].startswith("limit:openai") for a in alerts)


def test_claude_code_hook_then_agent_report(client):
    hook = {"session_id": SID, "cwd": "/home/alex/code/app", "hook_event_name": "SessionStart",
            "source": "startup"}
    assert client.post("/api/hooks/claude-code/hook", json=hook).json() == {}
    # The same connector is also reachable under its own name.
    hook["hook_event_name"] = "UserPromptSubmit"
    hook["prompt"] = "Migrate events"
    assert client.post("/api/connectors/claude_code/hook", json=hook).status_code == 200

    # The MCP tool only knows the working directory; the hub finds the run.
    r = client.post("/api/report", json={"cwd": "/home/alex/code/app",
                                          "phases": ["Analyse", "Migrate", "Verify"],
                                          "phase": "Migrate", "eta_minutes": 20})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["id"] == f"claude_code:{SID}"
    assert run["phases_done"] == 1 and run["current_phase_name"] == "Migrate"
    assert run["eta_estimated"] is not None

    client.post("/api/hooks/claude-code/hook", json={
        "session_id": SID, "hook_event_name": "Notification",
        "notification_type": "permission_prompt", "message": "Claude needs your permission"})
    overview = client.get("/api/overview").json()
    assert overview["counts"]["waiting"] == 1
    assert overview["alerts"][0]["level"] == "caution"
    assert overview["sources"]["claude_code"]["mode"] == "pull+push"


def test_report_without_a_matching_run_creates_one(client):
    run = client.post("/api/report", json={"cwd": "/srv/job", "phases": ["One"],
                                           "harness": "OpenCode"}).json()
    assert run["id"] == "agent:srv-job" and run["harness"] == "OpenCode"


def test_usage_summary_prefers_finer_buckets(client):
    today = utcnow().replace(minute=0, second=0, microsecond=0)
    day = today.replace(hour=0)
    batch = {"usage": [
        {"provider": "anthropic", "model": "m", "bucket_start": day.isoformat(),
         "bucket_width": "1d", "source": "s", "input_tokens": 999},
        {"provider": "anthropic", "model": "m", "bucket_start": today.isoformat(),
         "bucket_width": "1h", "source": "s", "input_tokens": 100},
    ]}
    client.post("/api/ingest", json=batch)
    usage = client.get("/api/usage", params={"period": "7d"}).json()
    assert usage["providers"][0]["sources"][0]["total_tokens"] == 100


def test_usage_today_keeps_billing_source_with_zero_instead_of_dropping_to_local(client):
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    two_days_ago = (now - timedelta(days=2)).replace(hour=0)
    batch = {
        "usage": [
            {
                "provider": "anthropic",
                "model": "claude-sonnet-5-5",
                "bucket_start": two_days_ago.isoformat(),
                "bucket_width": "1d",
                "source": "anthropic",
                "input_tokens": 5000,
                "cost_usd": 0.42,
            },
            {
                "provider": "anthropic",
                "model": "claude-opus-5-5",
                "bucket_start": now.isoformat(),
                "bucket_width": "1h",
                "source": "claude_code",
                "input_tokens": 900_000,
            },
        ],
        "balances": [
            {
                "provider": "anthropic",
                "source": "anthropic",
                "kind": "limit",
                "amount": 0.42,
                "limit": 500.0,
            }
        ],
    }
    client.post("/api/ingest", json=batch)

    today_usage = client.get("/api/usage", params={"period": "today"}).json()
    sources = today_usage["providers"][0]["sources"]
    assert [s["source"] for s in sources] == ["anthropic", "claude_code"]
    assert sources[0]["total_tokens"] == 0
    assert sources[0]["cost_usd"] == 0.0
    assert sources[1]["total_tokens"] == 900_000
    assert sources[1]["cost_usd"] is None


def test_write_endpoints_need_the_token(tmp_path):
    settings = make_settings(tmp_path, ingest_token="s3cret")
    with TestClient(create_app(settings)) as c:
        assert c.post("/api/ingest", json={}).status_code == 401
        assert c.post("/api/hooks/claude-code/hook", json={}).status_code == 401
        ok = c.post("/api/ingest", json={}, headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 200
        assert c.get("/api/runs").status_code == 200  # reads stay open on purpose


def test_stale_working_run_raises_an_alert(client):
    old = (utcnow() - timedelta(hours=1)).isoformat()
    client.post("/api/ingest", json={"runs": [{"id": "x:1", "source": "x", "state": "working",
                                               "updated_at": old}]})
    alerts = client.get("/api/alerts").json()
    assert alerts[0]["id"] == "run-stale:x:1"
