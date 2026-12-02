"""Flightdeck CLI: serve, mcp, hooks, hook, setup-agents, install-global, purge."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from typing import Any

import httpx

ALL_HARNESSES = ["claude-code", "antigravity", "codex", "gemini-cli"]


def _serve(args: argparse.Namespace) -> None:
    import uvicorn

    from flightdeck.api import create_app
    from flightdeck.config import Settings

    settings = Settings.load(args.config)
    host = args.host or settings.server.host
    port = args.port or settings.server.port
    if host not in ("127.0.0.1", "localhost", "::1") and not settings.server.ingest_token:
        logging.getLogger("flightdeck").warning(
            "listening on %s without an ingest_token: anyone who can reach this port can "
            "write to the dashboard", host)
    uvicorn.run(create_app(settings), host=host, port=port, log_level=args.log_level)


def _mcp(_: argparse.Namespace) -> None:
    from flightdeck.mcp_server import run

    run()


def _hooks(args: argparse.Namespace) -> None:
    if args.harness == "claude-code":
        from flightdeck.connectors.claude_code import hooks_settings

        url = args.url.rstrip("/") + "/api/hooks/claude-code/hook"
        json.dump(hooks_settings(url, with_token=args.token), sys.stdout, indent=2)
    elif args.harness == "antigravity":
        from flightdeck.connectors.antigravity import hooks_settings as agy_hooks

        cmd = args.command or "flightdeck hook antigravity"
        json.dump(agy_hooks(cmd), sys.stdout, indent=2)
    elif args.harness == "codex":
        from flightdeck.connectors.codex import hooks_settings as codex_hooks

        cmd = args.command or "flightdeck hook codex"
        json.dump(codex_hooks(cmd), sys.stdout, indent=2)
    else:
        from flightdeck.connectors.gemini_cli import hooks_settings as gemini_hooks

        cmd = args.command or "flightdeck hook gemini-cli"
        json.dump(gemini_hooks(cmd), sys.stdout, indent=2)
    sys.stdout.write("\n")


def forward_hook_stdin(
    harness: str,
    raw_stdin: str,
    *,
    url: str,
    token: str | None = None,
    timeout: float = 0.35,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Forward a harness hook JSON payload to the local hub (fail-open, <=350ms)."""
    try:
        payload = json.loads(raw_stdin) if raw_stdin.strip() else {}
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, dict):
        return {}

    endpoint = f"{url.rstrip('/')}/api/hooks/{harness}/hook"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    own_client = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=min(0.1, timeout)))
    try:
        resp = http.post(endpoint, json=payload, headers=headers)
        if resp.status_code == 200:
            body = resp.json()
            if isinstance(body, dict):
                return body
    except Exception:
        return {}
    finally:
        if own_client:
            http.close()
    return {}


def _hook(args: argparse.Namespace) -> None:
    raw = sys.stdin.read()
    url = args.url or os.environ.get("FLIGHTDECK_URL", "http://127.0.0.1:8787")
    token = os.environ.get("FLIGHTDECK_INGEST_TOKEN")
    result = forward_hook_stdin(args.harness, raw, url=url, token=token, timeout=args.timeout)
    json.dump(result, sys.stdout)
    sys.stdout.write("\n")


def _setup_agents(_: argparse.Namespace) -> None:
    from flightdeck.connectors.antigravity import agent_rule_markdown

    sys.stdout.write(agent_rule_markdown())


def _install_global(args: argparse.Namespace) -> None:
    from pathlib import Path

    from flightdeck.installer import SUPPORTED_TARGETS, install_global

    targets = list(SUPPORTED_TARGETS) if args.all else (args.targets or None)
    actions = install_global(
        targets=targets,
        home=Path(args.home) if args.home else None,
        url=args.url,
        with_token=args.token,
        dry_run=args.dry_run,
        uninstall=args.uninstall,
    )
    mode = "DRY RUN" if args.dry_run else ("UNINSTALL" if args.uninstall else "APPLIED")
    print(f"Flightdeck global setup ({mode}):")
    for act in actions:
        bak = f" (backup: {act.backup.name})" if act.backup else ""
        print(f"  [{act.status:12s}] {act.target:11s} {act.path} — {act.detail}{bak}")
    if not args.dry_run and not args.uninstall:
        print("\nTip: For an already-running Claude Code session, run `claude --resume` to load "
              "the new hooks and MCP server while keeping your conversation history.")


def _purge(args: argparse.Namespace) -> None:
    from flightdeck.config import Settings
    from flightdeck.db import create_schema, make_engine, make_sessionmaker
    from flightdeck.store import Store

    if not args.all and not args.source:
        raise SystemExit("specify --source <name> (e.g. --source demo) or --all")

    settings = Settings.load(args.config)

    async def _run() -> dict[str, int]:
        engine = make_engine(settings.server.database_url)
        try:
            await create_schema(engine)
            store = Store(engine, make_sessionmaker(engine))
            return await store.purge(source=None if args.all else args.source)
        finally:
            await engine.dispose()

    counts = asyncio.run(_run())
    target = "all sources" if args.all else f"source {args.source!r}"
    summary = ", ".join(f"{k}={v}" for k, v in counts.items())
    print(f"Purged {target}: {summary}")


def _check_providers(args: argparse.Namespace) -> None:
    import httpx

    from flightdeck.config import Settings
    from flightdeck.connectors import ConnectorError
    from flightdeck.connectors.registry import available_connectors

    settings = Settings.load(args.config)
    registry = available_connectors()

    async def _noop(_: Any) -> None:
        return None

    async def _run() -> int:
        failures = 0
        checked = 0
        for cfg in settings.connectors:
            if not cfg.enabled or cfg.type not in ("anthropic", "moonshot"):
                continue
            cls = registry.get(cfg.type)
            if cls is None:
                continue
            checked += 1
            conn = cls(cfg.instance_name, cfg.options, emit=_noop)
            try:
                batch = await conn.poll()
                print(
                    f"  [OK]   {cfg.instance_name} ({cfg.type}): "
                    f"usage={len(batch.usage)} balances={len(batch.balances)}"
                )
            except (ConnectorError, httpx.HTTPError) as exc:
                failures += 1
                print(f"  [FAIL] {cfg.instance_name} ({cfg.type}): {exc}")
            finally:
                await conn.stop()
        if checked == 0:
            print("No enabled billing provider connectors (anthropic/moonshot) in config.")
        return failures

    failures = asyncio.run(_run())
    if failures:
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="flightdeck", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the hub and the dashboard")
    serve.add_argument("-c", "--config", help="config file (default: $FLIGHTDECK_CONFIG)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--log-level", default="info")
    serve.set_defaults(func=_serve)

    mcp = sub.add_parser("mcp", help="run the report_progress / ask_human MCP server over stdio")
    mcp.set_defaults(func=_mcp)

    hooks = sub.add_parser("hooks", help="print hook settings for an agent harness")
    hooks.add_argument("harness", choices=ALL_HARNESSES)
    hooks.add_argument("--url", default="http://127.0.0.1:8787", help="the hub's base URL")
    hooks.add_argument("--token", action="store_true",
                       help="send $FLIGHTDECK_INGEST_TOKEN as a bearer token")
    hooks.add_argument("--command", help="override command path for command-based hooks")
    hooks.set_defaults(func=_hooks)

    hook = sub.add_parser("hook", help="fail-open stdin->HTTP hook bridge for local harnesses")
    hook.add_argument("harness", choices=ALL_HARNESSES)
    hook.add_argument("--url", help="hub base URL (default: $FLIGHTDECK_URL or 127.0.0.1:8787)")
    hook.add_argument("--timeout", type=float, default=0.35, help="max seconds before fail-open")
    hook.set_defaults(func=_hook)

    setup = sub.add_parser("setup-agents", help="print universal reporting rule for agent configs")
    setup.set_defaults(func=_setup_agents)

    install = sub.add_parser(
        "install-global",
        help="safely patch global hooks, MCP config, and reporting rules (with backups)",
    )
    install.add_argument(
        "--targets",
        nargs="+",
        choices=ALL_HARNESSES,
        help="harnesses to patch (default: claude-code + antigravity, plus detected CLIs)",
    )
    install.add_argument("--all", action="store_true", help="patch all 4 harnesses")
    install.add_argument("--url", default="http://127.0.0.1:8787", help="hub base URL")
    install.add_argument("--token", action="store_true",
                         help="send $FLIGHTDECK_INGEST_TOKEN on Claude Code HTTP hooks")
    install.add_argument("--dry-run", action="store_true",
                         help="preview changes without modifying any files")
    install.add_argument("--uninstall", action="store_true",
                         help="remove only Flightdeck entries from global configs")
    install.add_argument("--home", help="override home directory (useful for testing)")
    install.set_defaults(func=_install_global)

    purge = sub.add_parser("purge", help="delete stored runs/usage/balances/events for a source")
    purge.add_argument("-c", "--config", help="config file (default: $FLIGHTDECK_CONFIG)")
    purge.add_argument("--source", help="connector source name to purge (e.g. demo)")
    purge.add_argument("--all", action="store_true", help="purge every source in the database")
    purge.set_defaults(func=_purge)

    check = sub.add_parser(
        "check-providers", help="poll enabled billing providers (anthropic/moonshot) once"
    )
    check.add_argument("-c", "--config", help="config file (default: $FLIGHTDECK_CONFIG)")
    check.set_defaults(func=_check_providers)

    args = parser.parse_args(argv)
    if args.command != "hook":
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
        )
    args.func(args)


if __name__ == "__main__":
    main()
