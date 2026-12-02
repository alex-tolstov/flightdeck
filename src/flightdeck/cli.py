"""Command line: ``flightdeck serve | mcp | hooks | hook | setup-agents | purge``."""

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

    purge = sub.add_parser("purge", help="delete stored runs/usage/balances/events for a source")
    purge.add_argument("-c", "--config", help="config file (default: $FLIGHTDECK_CONFIG)")
    purge.add_argument("--source", help="connector source name to purge (e.g. demo)")
    purge.add_argument("--all", action="store_true", help="purge every source in the database")
    purge.set_defaults(func=_purge)

    args = parser.parse_args(argv)
    if args.command != "hook":
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
        )
    args.func(args)


if __name__ == "__main__":
    main()
