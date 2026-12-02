"""Safe, idempotent global setup patcher for AI coding harnesses.

Patches existing user config files (with automatic ``.flightdeck.bak`` backups,
``--dry-run`` preview, and ``--uninstall``) so Flightdeck hooks, MCP server
(``report_progress`` + ``ask_human``), and reporting rules cover every project
on the machine automatically without touching existing user entries.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flightdeck.connectors.antigravity import agent_rule_markdown
from flightdeck.connectors.antigravity import hooks_settings as agy_hooks
from flightdeck.connectors.claude_code import hooks_settings as claude_hooks
from flightdeck.connectors.codex import hooks_settings as codex_hooks
from flightdeck.connectors.gemini_cli import hooks_settings as gemini_hooks

RULE_START = "<!-- flightdeck:start -->"
RULE_END = "<!-- flightdeck:end -->"
_RULE_BLOCK_RE = re.compile(
    rf"\n?{re.escape(RULE_START)}.*?{re.escape(RULE_END)}\n?",
    re.DOTALL,
)

SUPPORTED_TARGETS = ("claude-code", "antigravity", "codex", "gemini-cli")


@dataclass
class PatchAction:
    target: str
    path: Path
    status: str  # "created", "updated", "removed", "unchanged", "would-create", "would-update", ...
    detail: str
    backup: Path | None = None


def _is_flightdeck_hook(entry: Any) -> bool:
    """Identify Flightdeck-owned hook matcher groups inside Claude/Codex/Gemini JSON."""
    if not isinstance(entry, dict):
        return False
    inner = entry.get("hooks")
    if isinstance(inner, list):
        return any(_is_flightdeck_handler(h) for h in inner)
    return _is_flightdeck_handler(entry)


def _is_flightdeck_handler(handler: Any) -> bool:
    if not isinstance(handler, dict):
        return False
    url = str(handler.get("url") or "")
    cmd = str(handler.get("command") or "")
    return (
        "/api/hooks/" in url
        or "hook_bridge.py" in cmd
        or "flightdeck hook " in cmd
    )


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return data


def _backup_if_needed(path: Path) -> Path | None:
    if not path.is_file():
        return None
    bak = path.with_name(path.name + ".flightdeck.bak")
    if not bak.exists():
        shutil.copy2(path, bak)
    return bak


def _write_json_patch(
    target: str,
    path: Path,
    new_data: dict[str, Any],
    *,
    dry_run: bool,
    detail: str,
) -> PatchAction:
    existed = path.is_file()
    old_text = path.read_text(encoding="utf-8") if existed else None
    new_text = json.dumps(new_data, indent=2) + "\n"
    if old_text == new_text:
        return PatchAction(target=target, path=path, status="unchanged", detail=detail)
    if dry_run:
        return PatchAction(
            target=target,
            path=path,
            status="would-update" if existed else "would-create",
            detail=detail,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = _backup_if_needed(path) if existed else None
    path.write_text(new_text, encoding="utf-8")
    return PatchAction(
        target=target,
        path=path,
        status="updated" if existed else "created",
        detail=detail,
        backup=backup,
    )


def _merge_event_hooks(
    existing_hooks: dict[str, Any],
    desired_hooks: dict[str, list[dict[str, Any]]],
    *,
    uninstall: bool,
) -> dict[str, Any]:
    """Merge or remove Flightdeck hook groups under ``hooks.<EventName>``."""
    out = dict(existing_hooks)
    events = set(out.keys()) | set(desired_hooks.keys())
    for event in sorted(events):
        current = out.get(event)
        groups = list(current) if isinstance(current, list) else []
        cleaned = [g for g in groups if not _is_flightdeck_hook(g)]
        if uninstall:
            if cleaned:
                out[event] = cleaned
            else:
                out.pop(event, None)
        elif event in desired_hooks:
            out[event] = cleaned + list(desired_hooks[event])
    return out


def _upsert_fenced_markdown(
    target: str,
    path: Path,
    block_body: str,
    *,
    dry_run: bool,
    uninstall: bool,
    detail: str,
) -> PatchAction:
    existed = path.is_file()
    old_text = path.read_text(encoding="utf-8") if existed else ""
    stripped = _RULE_BLOCK_RE.sub("\n", old_text).strip()

    if uninstall:
        if old_text == stripped or not existed:
            return PatchAction(target=target, path=path, status="unchanged", detail=detail)
        new_text = (stripped + "\n") if stripped else ""
    else:
        fenced = f"{RULE_START}\n{block_body.strip()}\n{RULE_END}\n"
        new_text = f"{stripped}\n\n{fenced}" if stripped else fenced

    if existed and old_text == new_text:
        return PatchAction(target=target, path=path, status="unchanged", detail=detail)
    if dry_run:
        return PatchAction(
            target=target,
            path=path,
            status="would-update" if existed else "would-create",
            detail=detail,
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = _backup_if_needed(path) if existed else None
    path.write_text(new_text, encoding="utf-8")
    return PatchAction(
        target=target,
        path=path,
        status="updated" if existed else "created",
        detail=detail,
        backup=backup,
    )


def _flightdeck_mcp_entry(flightdeck_bin: str, url: str, *, include_type: bool) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "command": flightdeck_bin,
        "args": ["mcp"],
        "env": {"FLIGHTDECK_URL": url.rstrip("/")},
    }
    if include_type:
        entry["type"] = "stdio"
    return entry


def _is_flightdeck_statusline(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    return "statusline_bridge.py" in str(entry.get("command") or "")


def _extract_wrapped_statusline(command: str) -> str | None:
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    if "--wrap-b64" not in tokens:
        return None
    idx = tokens.index("--wrap-b64")
    if idx + 1 >= len(tokens):
        return None
    try:
        return base64.b64decode(tokens[idx + 1]).decode("utf-8")
    except Exception:
        return None


def _patch_statusline(
    data: dict[str, Any],
    *,
    harness: str,
    bridge_path: Path,
    py_exe: str,
    uninstall: bool,
    extra_fields: dict[str, Any] | None = None,
) -> None:
    """Install, update, or cleanly unwrap a Flightdeck statusLine command."""
    existing = data.get("statusLine")
    prior_cmd: str | None = None
    if isinstance(existing, dict):
        raw_cmd = str(existing.get("command") or "").strip()
        if _is_flightdeck_statusline(existing):
            prior_cmd = _extract_wrapped_statusline(raw_cmd)
        elif raw_cmd:
            prior_cmd = raw_cmd

    if uninstall:
        if not _is_flightdeck_statusline(existing):
            return
        if prior_cmd:
            restored = {
                k: v
                for k, v in existing.items()
                if k not in ("enabled", "stack_with_default")
            }
            restored["type"] = "command"
            restored["command"] = prior_cmd
            data["statusLine"] = restored
        else:
            data.pop("statusLine", None)
        return

    cmd = f"{py_exe} {bridge_path} {harness}"
    if prior_cmd:
        encoded = base64.b64encode(prior_cmd.encode("utf-8")).decode("ascii")
        cmd = f"{cmd} --wrap-b64 {encoded}"
    entry: dict[str, Any] = {"type": "command", "command": cmd}
    if extra_fields:
        entry.update(extra_fields)
    data["statusLine"] = entry


def detect_default_targets(home: Path) -> list[str]:
    """Always include claude-code & antigravity; include codex/gemini-cli if present."""
    targets = ["claude-code", "antigravity"]
    if (home / ".codex").is_dir():
        targets.append("codex")
    if (home / ".gemini" / "settings.json").is_file():
        targets.append("gemini-cli")
    return targets


def install_global(
    *,
    targets: list[str] | None = None,
    home: Path | None = None,
    repo_root: Path | None = None,
    url: str = "http://127.0.0.1:8787",
    with_token: bool = False,
    dry_run: bool = False,
    uninstall: bool = False,
) -> list[PatchAction]:
    """Patch (or uninstall) global hooks, MCP server, and reporting rules."""
    home_dir = (home or Path.home()).expanduser().resolve()
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    bridge = root / "scripts" / "hook_bridge.py"
    statusline_bridge = root / "scripts" / "statusline_bridge.py"
    venv_bin = root / ".venv" / "bin" / "flightdeck"
    flightdeck_bin = str(venv_bin) if venv_bin.is_file() else (
        shutil.which("flightdeck") or f"{sys.executable} -m flightdeck"
    )
    py_exe = "python3"
    selected = targets if targets else detect_default_targets(home_dir)
    rule_md = agent_rule_markdown()
    actions: list[PatchAction] = []

    if "claude-code" in selected:
        # 1. ~/.claude/settings.json (HTTP hooks + statusLine quota bridge)
        settings_path = home_dir / ".claude" / "settings.json"
        data = _load_json(settings_path)
        desired = claude_hooks(
            url.rstrip("/") + "/api/hooks/claude-code/hook", with_token=with_token
        )["hooks"]
        existing_hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
        merged_hooks = _merge_event_hooks(existing_hooks, desired, uninstall=uninstall)
        if merged_hooks:
            data["hooks"] = merged_hooks
        else:
            data.pop("hooks", None)
        if statusline_bridge.is_file() or uninstall:
            _patch_statusline(
                data,
                harness="claude-code",
                bridge_path=statusline_bridge,
                py_exe=py_exe,
                uninstall=uninstall,
            )
        actions.append(
            _write_json_patch(
                "claude-code",
                settings_path,
                data,
                dry_run=dry_run,
                detail="HTTP lifecycle hooks + statusLine quota bridge",
            )
        )

        # 2. ~/.claude.json (user-scope MCP server)
        claude_json = home_dir / ".claude.json"
        cdata = _load_json(claude_json)
        mcps = dict(cdata.get("mcpServers")) if isinstance(cdata.get("mcpServers"), dict) else {}
        if uninstall:
            mcps.pop("flightdeck", None)
        else:
            mcps["flightdeck"] = _flightdeck_mcp_entry(flightdeck_bin, url, include_type=True)
        if mcps:
            cdata["mcpServers"] = mcps
        else:
            cdata.pop("mcpServers", None)
        actions.append(
            _write_json_patch(
                "claude-code",
                claude_json,
                cdata,
                dry_run=dry_run,
                detail="MCP server (report_progress + ask_human)",
            )
        )

        # 3. ~/.claude/CLAUDE.md (fenced reporting rule)
        actions.append(
            _upsert_fenced_markdown(
                "claude-code",
                home_dir / ".claude" / "CLAUDE.md",
                rule_md,
                dry_run=dry_run,
                uninstall=uninstall,
                detail="Global reporting rule",
            )
        )

    if "antigravity" in selected:
        agy_dir = home_dir / ".gemini" / "config"
        cmd = (
            f"{py_exe} {bridge} antigravity"
            if bridge.is_file()
            else f"{flightdeck_bin} hook antigravity"
        )

        # 1. ~/.gemini/config/hooks.json (named 'flightdeck' hook, omitting PreToolUse)
        hooks_path = agy_dir / "hooks.json"
        hdata = _load_json(hooks_path)
        if uninstall:
            hdata.pop("flightdeck", None)
        else:
            hdata["flightdeck"] = agy_hooks(cmd)["flightdeck"]
        actions.append(
            _write_json_patch(
                "antigravity",
                hooks_path,
                hdata,
                dry_run=dry_run,
                detail="Lifecycle hooks (SessionStart, PreInvocation, PostToolUse, Stop)",
            )
        )

        # 2. ~/.gemini/config/mcp_config.json
        mcp_path = agy_dir / "mcp_config.json"
        mdata = _load_json(mcp_path)
        mcps = dict(mdata.get("mcpServers")) if isinstance(mdata.get("mcpServers"), dict) else {}
        if uninstall:
            mcps.pop("flightdeck", None)
        else:
            mcps["flightdeck"] = _flightdeck_mcp_entry(flightdeck_bin, url, include_type=False)
        if mcps:
            mdata["mcpServers"] = mcps
        else:
            mdata.pop("mcpServers", None)
        actions.append(
            _write_json_patch(
                "antigravity",
                mcp_path,
                mdata,
                dry_run=dry_run,
                detail="MCP server (report_progress + ask_human)",
            )
        )

        # 3. ~/.gemini/config/rules/flightdeck.md
        rule_path = agy_dir / "rules" / "flightdeck.md"
        if uninstall:
            if not rule_path.is_file():
                actions.append(
                    PatchAction("antigravity", rule_path, "unchanged", "Global reporting rule")
                )
            elif dry_run:
                actions.append(
                    PatchAction("antigravity", rule_path, "would-remove", "Global reporting rule")
                )
            else:
                rule_path.unlink()
                actions.append(
                    PatchAction("antigravity", rule_path, "removed", "Global reporting rule")
                )
        else:
            existed = rule_path.is_file()
            old = rule_path.read_text(encoding="utf-8") if existed else None
            if old == rule_md:
                actions.append(
                    PatchAction("antigravity", rule_path, "unchanged", "Global reporting rule")
                )
            elif dry_run:
                actions.append(
                    PatchAction(
                        "antigravity",
                        rule_path,
                        "would-update" if existed else "would-create",
                        "Global reporting rule",
                    )
                )
            else:
                rule_path.parent.mkdir(parents=True, exist_ok=True)
                backup = _backup_if_needed(rule_path) if existed else None
                rule_path.write_text(rule_md, encoding="utf-8")
                actions.append(
                    PatchAction(
                        "antigravity",
                        rule_path,
                        "updated" if existed else "created",
                        "Global reporting rule",
                        backup=backup,
                    )
                )

        # 4. ~/.gemini/antigravity-cli/settings.json (statusLine quota bridge, stacked with default)
        if statusline_bridge.is_file() or uninstall:
            agy_cli_settings = home_dir / ".gemini" / "antigravity-cli" / "settings.json"
            sdata = _load_json(agy_cli_settings)
            _patch_statusline(
                sdata,
                harness="antigravity",
                bridge_path=statusline_bridge,
                py_exe=py_exe,
                uninstall=uninstall,
                extra_fields={"enabled": True, "stack_with_default": True},
            )
            actions.append(
                _write_json_patch(
                    "antigravity",
                    agy_cli_settings,
                    sdata,
                    dry_run=dry_run,
                    detail="Antigravity CLI statusLine quota bridge",
                )
            )

    if "codex" in selected:
        codex_dir = home_dir / ".codex"
        cmd = (
            f"{py_exe} {bridge} codex"
            if bridge.is_file()
            else f"{flightdeck_bin} hook codex"
        )
        hooks_path = codex_dir / "hooks.json"
        cdata = _load_json(hooks_path)
        existing_hooks = cdata.get("hooks") if isinstance(cdata.get("hooks"), dict) else {}
        merged = _merge_event_hooks(existing_hooks, codex_hooks(cmd)["hooks"], uninstall=uninstall)
        if merged:
            cdata["hooks"] = merged
        else:
            cdata.pop("hooks", None)
        actions.append(
            _write_json_patch(
                "codex",
                hooks_path,
                cdata,
                dry_run=dry_run,
                detail="Codex CLI lifecycle hooks",
            )
        )
        actions.append(
            _upsert_fenced_markdown(
                "codex",
                codex_dir / "AGENTS.md",
                rule_md,
                dry_run=dry_run,
                uninstall=uninstall,
                detail="Global reporting rule",
            )
        )

    if "gemini-cli" in selected:
        gsettings = home_dir / ".gemini" / "settings.json"
        cmd = (
            f"{py_exe} {bridge} gemini-cli"
            if bridge.is_file()
            else f"{flightdeck_bin} hook gemini-cli"
        )
        gdata = _load_json(gsettings)
        existing_hooks = gdata.get("hooks") if isinstance(gdata.get("hooks"), dict) else {}
        merged = _merge_event_hooks(
            existing_hooks, gemini_hooks(cmd)["hooks"], uninstall=uninstall
        )
        if merged:
            gdata["hooks"] = merged
        else:
            gdata.pop("hooks", None)
        actions.append(
            _write_json_patch(
                "gemini-cli",
                gsettings,
                gdata,
                dry_run=dry_run,
                detail="Gemini CLI lifecycle hooks",
            )
        )

    return actions
