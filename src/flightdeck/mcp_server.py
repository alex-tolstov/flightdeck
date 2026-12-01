"""An MCP server that lets any MCP-capable agent report its progress.

Register it with the agent (Claude Code, OpenCode, Codex, ...) as a stdio
server running ``flightdeck mcp``. It exposes one tool, ``report_progress``,
which forwards to the hub's ``POST /api/report``.

The agent does not need to know its run id: the hub matches the report to the
active run in the same working directory. Set ``FLIGHTDECK_RUN_ID`` to pin it.

Environment: ``FLIGHTDECK_URL`` (default http://127.0.0.1:8787),
``FLIGHTDECK_INGEST_TOKEN``, ``FLIGHTDECK_RUN_ID``, ``FLIGHTDECK_HARNESS``.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

INSTRUCTIONS = (
    "Flightdeck shows the user a live dashboard of agent sessions. When you start "
    "a multi-step task, call report_progress with your plan as `phases`. Call it "
    "again whenever you move to the next phase (`phase`), finish one "
    "(`complete_phase`), or can estimate how long is left (`eta_minutes`). Keep "
    "`message` to one short line. Reporting is best-effort: never retry on failure."
)


def build_server() -> Any:
    try:  # MCP Python SDK 2.x renamed FastMCP to MCPServer
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise SystemExit("the MCP server needs the 'mcp' extra: "
                             "pip install 'flightdeck[mcp]'") from exc

    url = os.environ.get("FLIGHTDECK_URL", "http://127.0.0.1:8787").rstrip("/")
    token = os.environ.get("FLIGHTDECK_INGEST_TOKEN")
    server = Server("flightdeck", instructions=INSTRUCTIONS)

    @server.tool()
    async def report_progress(
        phases: list[str] | None = None,
        phase: str | None = None,
        complete_phase: str | None = None,
        failed_phase: str | None = None,
        eta_minutes: float | None = None,
        message: str | None = None,
    ) -> str:
        """Report task progress to the user's Flightdeck dashboard.

        Args:
            phases: Your full plan as short phase names, in order. Send it once at
                the start and again only if the plan changes.
            phase: The phase you are starting now. Earlier phases count as done.
            complete_phase: A phase you just finished.
            failed_phase: A phase that failed.
            eta_minutes: Your estimate of minutes left for the whole task.
            message: One short line on what you are doing right now.
        """
        body: dict[str, Any] = {
            "cwd": os.environ.get("FLIGHTDECK_CWD") or os.getcwd(),
            "run_id": os.environ.get("FLIGHTDECK_RUN_ID"),
            "harness": os.environ.get("FLIGHTDECK_HARNESS"),
            "phases": phases, "phase": phase, "complete_phase": complete_phase,
            "failed_phase": failed_phase, "eta_minutes": eta_minutes, "message": message,
        }
        body = {k: v for k, v in body.items() if v is not None}
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.post(f"{url}/api/report", json=body, headers=headers)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            return f"Dashboard unavailable ({exc}); continue with the task."
        run = resp.json()
        done, total = run.get("phases_done", 0), len(run.get("phases") or [])
        return f"Reported. {done}/{total} phases done."

    return server


def run() -> None:
    build_server().run()
