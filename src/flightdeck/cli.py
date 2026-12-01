"""Command line: ``flightdeck serve | mcp | hooks``."""

from __future__ import annotations

import argparse
import json
import logging
import sys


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
    from flightdeck.connectors.claude_code import hooks_settings

    url = args.url.rstrip("/") + "/api/hooks/claude-code/hook"
    json.dump(hooks_settings(url, with_token=args.token), sys.stdout, indent=2)
    sys.stdout.write("\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="flightdeck", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the hub and the dashboard")
    serve.add_argument("-c", "--config", help="config file (default: $FLIGHTDECK_CONFIG)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--log-level", default="info")
    serve.set_defaults(func=_serve)

    mcp = sub.add_parser("mcp", help="run the report_progress MCP server over stdio")
    mcp.set_defaults(func=_mcp)

    hooks = sub.add_parser("hooks", help="print hook settings for an agent harness")
    hooks.add_argument("harness", choices=["claude-code"])
    hooks.add_argument("--url", default="http://127.0.0.1:8787", help="the hub's base URL")
    hooks.add_argument("--token", action="store_true",
                       help="send $FLIGHTDECK_INGEST_TOKEN as a bearer token")
    hooks.set_defaults(func=_hooks)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args.func(args)


if __name__ == "__main__":
    main()
