"""Tests for subscription quota parsing, alerts, endpoints, and installer statusLine support."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flightdeck.alerts import derive_alerts
from flightdeck.api.app import create_app
from flightdeck.config import AlertsConfig, ConnectorConfig, ServerConfig, Settings
from flightdeck.connectors.claude_code import ClaudeCodeConnector
from flightdeck.installer import install_global
from flightdeck.models import AlertLevel, QuotaWindow
from flightdeck.quotas import (
    parse_antigravity_statusline_quotas,
    parse_claude_cached_quotas,
    parse_claude_statusline_quotas,
)


def test_parse_claude_statusline_quotas_all_windows() -> None:
    now = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
    reset_ts = int((now + timedelta(hours=2)).timestamp())
    payload = {
        "model": {"display_name": "Claude Opus 5.5"},
        "rate_limits": {
            "five_hour": {"used_percentage": 26.0, "resets_at": reset_ts},
            "seven_day": {"used_percentage": 39.5, "resets_at": "2026-12-06T04:00:00Z"},
            "seven_day_fable": {"used_percentage": 12.0, "resets_at": "2026-12-06T04:00:00Z"},
            "extra_usage": {"used_percentage": 5.0},
        },
    }
    parsed = parse_claude_statusline_quotas(payload, source="claude_code", now=now)
    quotas = {q.id: q for q in parsed}
    assert set(quotas) == {"claude_code:five_hour", "claude_code:seven_day", "claude_code:fable"}
    assert quotas["claude_code:five_hour"].remaining_pct == 74.0
    assert quotas["claude_code:five_hour"].used_pct == 26.0
    assert quotas["claude_code:five_hour"].resets_at == now + timedelta(hours=2)
    assert quotas["claude_code:seven_day"].remaining_pct == 60.5
    assert quotas["claude_code:fable"].window == "Fable"
    assert quotas["claude_code:fable"].scope == "fable"
    assert quotas["claude_code:fable"].remaining_pct == 88.0


def test_parse_claude_cached_quotas_map_and_limits_array() -> None:
    now = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
    fetched_ms = int((now - timedelta(minutes=2)).timestamp() * 1000)
    claude_json = {
        "cachedUsageUtilization": {
            "fetchedAtMs": fetched_ms,
            "utilization": {
                "five_hour": 0.34,
                "seven_day": 0.61,
            },
            "limits": [
                {
                    "kind": "weekly_scoped",
                    "model": "fable",
                    "utilization": 0.25,
                    "resetsAt": "2026-12-06T00:00:00Z",
                }
            ],
        }
    }
    parsed = parse_claude_cached_quotas(claude_json, source="claude_code", now=now)
    quotas = {q.id: q for q in parsed}
    assert quotas["claude_code:five_hour"].remaining_pct == 66.0
    assert quotas["claude_code:seven_day"].remaining_pct == 39.0
    assert quotas["claude_code:fable"].remaining_pct == 75.0
    assert quotas["claude_code:fable"].updated_at == now - timedelta(minutes=2)


def test_parse_claude_cached_quotas_real_nested_limits_and_skips_spend() -> None:
    """Regression test for real ~/.claude.json schema with nested utilization.limits[] Fable."""
    now = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
    claude_json = {
        "cachedUsageUtilization": {
            "fetchedAtMs": int((now - timedelta(hours=1)).timestamp() * 1000),
            "utilization": {
                "five_hour": None,
                "seven_day": {
                    "utilization": 66,
                    "resets_at": "2026-12-05T13:00:00+00:00",
                },
                "extra_usage": {"is_enabled": False, "utilization": None},
                "spend": {"percent": 0, "enabled": False},
                "limits": [
                    {
                        "kind": "weekly_all",
                        "group": "weekly",
                        "percent": 66,
                        "resets_at": "2026-12-05T13:00:00+00:00",
                        "scope": None,
                    },
                    {
                        "kind": "weekly_scoped",
                        "group": "weekly",
                        "percent": 51,
                        "resets_at": "2026-12-05T13:00:00+00:00",
                        "scope": {
                            "model": {"id": None, "display_name": "Fable"},
                            "surface": None,
                        },
                    },
                ],
            },
        }
    }
    parsed = parse_claude_cached_quotas(claude_json, source="claude_code", now=now)
    quotas = {q.id: q for q in parsed}
    assert set(quotas) == {"claude_code:seven_day", "claude_code:fable"}
    assert quotas["claude_code:seven_day"].remaining_pct == 34.0
    assert quotas["claude_code:fable"].label == "Claude Fable"
    assert quotas["claude_code:fable"].window == "Fable"
    assert quotas["claude_code:fable"].remaining_pct == 49.0
    assert quotas["claude_code:fable"].used_pct == 51.0


def test_parse_antigravity_statusline_handles_proto3_zero_omission() -> None:
    now = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
    payload = {
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.91, "reset_in_seconds": 3600},
            # Exhausted bucket: proto3 drops remaining_fraction=0.0
            "gemini-weekly": {"reset_in_seconds": 86400},
            "claude-5h": {"remaining_fraction": 0.45, "reset_time": "2026-12-03T05:00:00Z"},
            "disabled-bucket": {"disabled": True, "remaining_fraction": 0.1},
        },
        "ai_credits": 250,
    }
    quotas = {
        q.id: q for q in parse_antigravity_statusline_quotas(payload, source="antigravity", now=now)
    }
    assert "antigravity:disabled_bucket" not in quotas
    assert quotas["antigravity:gemini_5h"].provider == "google"
    assert quotas["antigravity:gemini_5h"].remaining_pct == 91.0
    assert quotas["antigravity:gemini_5h"].resets_at == now + timedelta(seconds=3600)
    assert quotas["antigravity:gemini_weekly"].remaining_pct == 0.0
    assert quotas["antigravity:gemini_weekly"].used_pct == 100.0
    assert quotas["antigravity:claude_5h"].provider == "anthropic"
    assert quotas["antigravity:claude_5h"].label == "AGY Claude 5h"
    assert quotas["antigravity:credits"].remaining_amount == 250.0
    assert quotas["antigravity:credits"].unit == "credits"


def test_quota_alerts_only_fire_below_critical_and_not_when_expired() -> None:
    now = datetime(2026, 12, 3, 0, 0, tzinfo=UTC)
    cfg = AlertsConfig(quota_warn_pct=20.0, quota_critical_pct=10.0)
    quotas = [
        # < 10%, active -> warning alert
        QuotaWindow(
            id="claude_code:five_hour", provider="anthropic", source="claude_code",
            label="Claude 5h", window="5h", remaining_pct=4.0, used_pct=96.0,
            resets_at=now + timedelta(hours=1, minutes=20), updated_at=now,
        ),
        # 15% (between 10% and 20%) -> amber pill only, no annunciator alert
        QuotaWindow(
            id="claude_code:seven_day", provider="anthropic", source="claude_code",
            label="Claude Weekly", window="7d", remaining_pct=15.0, used_pct=85.0,
            resets_at=now + timedelta(days=2), updated_at=now,
        ),
        # < 10% but resets_at already passed -> no stale alert
        QuotaWindow(
            id="antigravity:gemini_5h", provider="google", source="antigravity",
            label="Gemini 5h", window="5h", remaining_pct=2.0, used_pct=98.0,
            resets_at=now - timedelta(minutes=5), updated_at=now - timedelta(hours=1),
        ),
        # Estimated -> no alert
        QuotaWindow(
            id="gemini_cli:daily", provider="google", source="gemini_cli",
            label="Gemini Daily", window="24h", remaining_pct=3.0, used_pct=97.0,
            updated_at=now, is_estimated=True,
        ),
    ]
    alerts = derive_alerts([], [], {}, cfg, now=now, quotas=quotas)
    assert len(alerts) == 1
    assert alerts[0].id == "quota:claude_code:five_hour"
    assert alerts[0].level == AlertLevel.warning
    assert "4% remaining" in alerts[0].title
    assert alerts[0].detail == "Resets in 1h 20m"


def test_statusline_endpoints_overview_and_alerts(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    settings = Settings(
        server=ServerConfig(database_url=db_url, web_dir=None),
        connectors=[
            ConnectorConfig(
                type="claude_code",
                projects_dir=str(tmp_path / "projects"),
            ),
            ConnectorConfig(type="antigravity"),
        ],
    )
    app = create_app(settings)
    with TestClient(app) as client:
        r1 = client.post(
            "/api/hooks/claude-code/statusline",
            json={
                "rate_limits": {
                    "five_hour": {"used_percentage": 94, "resets_at": 4102444800},
                    "seven_day": {"used_percentage": 40, "resets_at": 4102444800},
                    "seven_day_fable": {"used_percentage": 20, "resets_at": 4102444800},
                }
            },
        )
        assert r1.status_code == 200
        assert r1.json() == {}

        r2 = client.post(
            "/api/hooks/antigravity/statusline",
            json={
                "quota": {
                    "gemini-5h": {"remaining_fraction": 0.85, "reset_in_seconds": 7200},
                    "gemini-weekly": {"remaining_fraction": 0.55, "reset_in_seconds": 200000},
                }
            },
        )
        assert r2.status_code == 200

        quotas = client.get("/api/quotas").json()
        ids = {q["id"] for q in quotas}
        assert {
            "claude_code:five_hour",
            "claude_code:seven_day",
            "claude_code:fable",
            "antigravity:gemini_5h",
            "antigravity:gemini_weekly",
        } <= ids

        ov = client.get("/api/overview").json()
        assert len(ov["quotas"]) == 5
        assert ov["quota_config"]["warn_below_pct"] == 20.0
        assert ov["quota_config"]["critical_below_pct"] == 10.0
        alert_ids = {a["id"] for a in ov["alerts"]}
        assert "quota:claude_code:five_hour" in alert_ids


@pytest.mark.asyncio
async def test_claude_connector_polls_cached_quotas_when_configured(tmp_path: Path) -> None:
    cfg_path = tmp_path / ".claude.json"
    cfg_path.write_text(
        json.dumps(
            {
                "cachedUsageUtilization": {
                    "utilization": {"five_hour": 0.25, "seven_day_fable": 0.15}
                }
            }
        ),
        encoding="utf-8",
    )
    conn = ClaudeCodeConnector(
        "claude_code",
        {"projects_dir": str(tmp_path / "projects"), "claude_config_path": str(cfg_path)},
        emit=lambda _: None,  # type: ignore[arg-type]
    )
    batch = await conn.poll()
    by_id = {q.id: q for q in batch.quotas}
    assert by_id["claude_code:five_hour"].remaining_pct == 75.0
    assert by_id["claude_code:fable"].remaining_pct == 85.0
    # Second poll without file mtime change emits nothing duplicate.
    batch2 = await conn.poll()
    assert batch2.quotas == []


def test_installer_patches_wraps_and_unwraps_statusline(tmp_path: Path) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "hook_bridge.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (repo / "scripts" / "statusline_bridge.py").write_text(
        "#!/usr/bin/env python3\n", encoding="utf-8"
    )

    # Pre-existing custom Claude statusLine should be preserved via --wrap-b64.
    claude_settings = home / ".claude" / "settings.json"
    claude_settings.parent.mkdir(parents=True)
    claude_settings.write_text(
        json.dumps({"statusLine": {"type": "command", "command": "~/.claude/my-bar.sh"}}),
        encoding="utf-8",
    )

    install_global(targets=["claude-code", "antigravity"], home=home, repo_root=repo)
    c_after = json.loads(claude_settings.read_text(encoding="utf-8"))
    cmd = c_after["statusLine"]["command"]
    assert "statusline_bridge.py claude-code --wrap-b64 " in cmd

    agy_cli_settings = home / ".gemini" / "antigravity-cli" / "settings.json"
    a_after = json.loads(agy_cli_settings.read_text(encoding="utf-8"))
    assert "statusline_bridge.py antigravity" in a_after["statusLine"]["command"]
    assert a_after["statusLine"]["stack_with_default"] is True
    assert a_after["statusLine"]["enabled"] is True

    # Running a second time is idempotent (no double-wrapping).
    install_global(targets=["claude-code", "antigravity"], home=home, repo_root=repo)
    c_again = json.loads(claude_settings.read_text(encoding="utf-8"))
    assert c_again["statusLine"]["command"] == cmd

    # Uninstalling restores the user's original Claude statusLine and removes Antigravity's.
    install_global(
        targets=["claude-code", "antigravity"], home=home, repo_root=repo, uninstall=True
    )
    c_un = json.loads(claude_settings.read_text(encoding="utf-8"))
    assert c_un["statusLine"]["command"] == "~/.claude/my-bar.sh"
    a_un = json.loads(agy_cli_settings.read_text(encoding="utf-8"))
    assert "statusLine" not in a_un
