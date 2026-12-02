from __future__ import annotations

import json
from pathlib import Path

from flightdeck.installer import RULE_START, install_global


def test_install_global_preserves_existing_configs_and_is_idempotent(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)

    # Pre-existing user configs that MUST NOT be clobbered
    (home / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "theme": "dark",
                "hooks": {
                    "PostToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi"}]}
                    ]
                },
            }
        ),
        encoding="utf-8",
    )
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"my-other-mcp": {"command": "other"}}}),
        encoding="utf-8",
    )
    (home / ".claude" / "CLAUDE.md").write_text("# My Personal Rules\nAlways test.\n")
    (home / ".gemini" / "config" / "hooks.json").write_text(
        json.dumps({"user-linter": {"PostToolUse": []}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"existing": {"command": "foo"}}}),
        encoding="utf-8",
    )
    (home / ".gemini" / "settings.json").write_text(
        json.dumps({"telemetry": {"enabled": True}}),
        encoding="utf-8",
    )

    # 1. Dry-run must not modify anything
    dry = install_global(home=home, dry_run=True)
    assert any(a.status.startswith("would-") for a in dry)
    assert not (home / ".claude" / "settings.json.flightdeck.bak").exists()

    # 2. Apply for all detected targets (claude-code, antigravity, codex, gemini-cli)
    applied = install_global(home=home)
    assert {a.target for a in applied} == {"claude-code", "antigravity", "codex", "gemini-cli"}
    assert (home / ".claude" / "settings.json.flightdeck.bak").is_file()

    # Verify Claude Code preserved user hook + theme + other MCP + CLAUDE.md
    cc_settings = json.loads((home / ".claude" / "settings.json").read_text())
    assert cc_settings["theme"] == "dark"
    assert len(cc_settings["hooks"]["PostToolUse"]) == 2
    assert cc_settings["hooks"]["PostToolUse"][0]["matcher"] == "Bash"

    cc_mcp = json.loads((home / ".claude.json").read_text())
    assert set(cc_mcp["mcpServers"].keys()) == {"my-other-mcp", "flightdeck"}

    cc_md = (home / ".claude" / "CLAUDE.md").read_text()
    assert "# My Personal Rules" in cc_md and RULE_START in cc_md

    # Verify Antigravity preserved user-linter & existing MCP and NEVER wrote PreToolUse
    agy_hooks = json.loads((home / ".gemini" / "config" / "hooks.json").read_text())
    assert set(agy_hooks.keys()) == {"user-linter", "flightdeck"}
    assert "PreToolUse" not in agy_hooks["flightdeck"]
    agy_mcp = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text())
    assert set(agy_mcp["mcpServers"].keys()) == {"existing", "flightdeck"}
    assert (home / ".gemini" / "config" / "rules" / "flightdeck.md").is_file()

    # Verify Gemini CLI preserved telemetry
    gem_settings = json.loads((home / ".gemini" / "settings.json").read_text())
    assert gem_settings["telemetry"] == {"enabled": True}
    assert "SessionStart" in gem_settings["hooks"]

    # 3. Re-running is strictly idempotent (zero changes, zero duplicates)
    second = install_global(home=home)
    assert all(a.status == "unchanged" for a in second)

    # 4. Uninstall removes ONLY Flightdeck entries
    install_global(home=home, uninstall=True)
    cc_after = json.loads((home / ".claude" / "settings.json").read_text())
    assert cc_after["theme"] == "dark"
    assert len(cc_after["hooks"]["PostToolUse"]) == 1
    assert cc_after["hooks"]["PostToolUse"][0]["matcher"] == "Bash"
    assert "SessionStart" not in cc_after["hooks"]

    cc_mcp_after = json.loads((home / ".claude.json").read_text())
    assert list(cc_mcp_after["mcpServers"].keys()) == ["my-other-mcp"]

    cc_md_after = (home / ".claude" / "CLAUDE.md").read_text()
    assert cc_md_after == "# My Personal Rules\nAlways test.\n"

    agy_after = json.loads((home / ".gemini" / "config" / "hooks.json").read_text())
    assert list(agy_after.keys()) == ["user-linter"]
    assert not (home / ".gemini" / "config" / "rules" / "flightdeck.md").exists()
