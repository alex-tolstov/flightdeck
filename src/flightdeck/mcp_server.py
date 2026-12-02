"""An MCP server letting any MCP-capable agent report rich progress and ask the user.

Exposes two tools:
1. ``report_progress`` — sends phases, ETA, message, and typed Per-Agent Panel
   blocks (summary, metrics, checklist, charts, artifacts) to ``POST /api/report``,
   and piggybacks any pending Hub->Agent directives in the tool response.
2. ``ask_human`` — sets ``state="waiting"`` with a structured dialog card in the
   panel and long-polls until the user clicks a button or types a reply in the
   Flightdeck dashboard (desktop or phone).

Environment: ``FLIGHTDECK_URL`` (default http://127.0.0.1:8787),
``FLIGHTDECK_INGEST_TOKEN``, ``FLIGHTDECK_RUN_ID``, ``FLIGHTDECK_HARNESS``,
``FLIGHTDECK_CWD``, and automatic ``ANTIGRAVITY_CONVERSATION_ID`` detection.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import httpx

from flightdeck.artifacts import format_directives_for_agent
from flightdeck.models import Directive

INSTRUCTIONS = (
    "Flightdeck shows the user a live dashboard of agent sessions. "
    "ORCHESTRATOR ONLY: if you are a spawned subagent / worker agent (e.g. via "
    "Agent, Task, or invoke_subagent), DO NOT call `report_progress` or "
    "`ask_human` — hooks track subagents automatically, and calling "
    "`report_progress` from a subagent overwrites the parent session's mission "
    "phases. Top-level sessions: always pass a concise 3-6 word `title` "
    "summarizing the current goal (and update it when pivoting to a new "
    "milestone). Keep progress split into two DISTINCT levels: `phases` = "
    "top-level Mission Phases for the overall task (send once at start, then "
    "call `phase` when entering each phase and `complete_phase` when done so "
    "Flightdeck tracks exact phase durations); `checklist` = Current Phase Steps "
    "inside the active phase (NEVER repeat `phases` inside `checklist`). Only "
    "pass `eta_minutes` when you have a real estimate. Use `ask_human` for "
    "simple confirm/choice/short-text questions. Never fail a task if the "
    "dashboard is offline."
)


def _resolve_identity() -> dict[str, str]:
    ident: dict[str, str] = {
        "cwd": os.environ.get("FLIGHTDECK_CWD") or os.getcwd(),
    }
    run_id = os.environ.get("FLIGHTDECK_RUN_ID")
    harness = os.environ.get("FLIGHTDECK_HARNESS")
    agy_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
    if not run_id and agy_cid:
        run_id = f"antigravity:{agy_cid}"
        harness = harness or "Antigravity"
    if run_id:
        ident["run_id"] = run_id
    if harness:
        ident["harness"] = harness
    if agy_cid:
        ident["session_id"] = agy_cid
    return ident


def build_server() -> Any:
    try:  # MCP Python SDK 2.x renamed FastMCP to MCPServer
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as Server
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise SystemExit(
                "the MCP server needs the 'mcp' extra: pip install 'flightdeck[mcp]'"
            ) from exc

    url = os.environ.get("FLIGHTDECK_URL", "http://127.0.0.1:8787").rstrip("/")
    token = os.environ.get("FLIGHTDECK_INGEST_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    server = Server("flightdeck", instructions=INSTRUCTIONS)

    @server.tool()
    async def report_progress(
        phases: list[str] | None = None,
        phase: str | None = None,
        complete_phase: str | None = None,
        failed_phase: str | None = None,
        eta_minutes: float | None = None,
        message: str | None = None,
        title: str | None = None,
        state: str | None = None,
        summary: str | None = None,
        metrics: list[dict[str, Any]] | None = None,
        checklist: list[dict[str, Any]] | None = None,
        charts: list[dict[str, Any]] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> str:
        """Report task progress and structured Per-Agent Panel blocks to Flightdeck.

        ORCHESTRATOR ONLY: Only the top-level main session should call this tool.
        Spawned subagents/workers must NOT call ``report_progress`` (hooks track
        subagents automatically; calling this from a subagent clobbers the parent
        session's mission phases and run state).

        Args:
            phases: Full ordered plan as short phase names.
            phase: Phase starting now (earlier phases count as done).
            complete_phase: Phase just finished.
            failed_phase: Phase that failed.
            eta_minutes: Estimated minutes left for the whole task.
            message: One short line on current activity.
            title: Optional session title.
            state: Optional run state override (working/waiting/review/failed/done).
            summary: Compact multi-line status recap for the Per-Agent Panel.
            metrics: KPI strip items: ``[{"label": "Tests", "value": "25/25", "tone": "ok"}]``.
            checklist: Subtasks: ``[{"id": "t1", "text": "Build API", "done": true}]``.
            charts: Mini charts: ``[{"id": "c1", "title": "...", "kind": "bar", "points": [...]}]``.
            artifacts: Links/files:
                ``[{"id": "a1", "label": "Report", "kind": "file", "target": "..."}]``.
        """
        body: dict[str, Any] = {
            **_resolve_identity(),
            "phases": phases,
            "phase": phase,
            "complete_phase": complete_phase,
            "failed_phase": failed_phase,
            "eta_minutes": eta_minutes,
            "message": message,
            "title": title,
            "state": state,
        }
        panel: dict[str, Any] = {}
        if summary is not None:
            panel["summary"] = summary
        if metrics is not None:
            panel["metrics"] = metrics
        if checklist is not None:
            panel["checklist"] = checklist
        if charts is not None:
            panel["charts"] = charts
        if artifacts is not None:
            panel["artifact_ops"] = artifacts
        if panel:
            body["panel"] = panel
        body = {k: v for k, v in body.items() if v is not None}

        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.post(f"{url}/api/report", json=body, headers=headers)
                resp.raise_for_status()
                run = resp.json()
                run_id = run.get("id")
                directive_note = ""
                if isinstance(run_id, str):
                    d_resp = await client.post(
                        f"{url}/api/runs/{run_id}/directives/claim", headers=headers
                    )
                    if d_resp.status_code == 200:
                        raw_dirs = d_resp.json()
                        if raw_dirs:
                            parsed = [Directive.model_validate(d) for d in raw_dirs]
                            directive_note = "\n" + format_directives_for_agent(parsed)
        except httpx.HTTPError as exc:
            return f"Dashboard unavailable ({exc}); continue with the task."

        done, total = run.get("phases_done", 0), len(run.get("phases") or [])
        sub_done, sub_tot = run.get("subtasks_done", 0), run.get("subtasks_total", 0)
        parts = [f"Reported. {done}/{total} phases done"]
        if sub_tot:
            parts.append(f"{sub_done}/{sub_tot} subtasks done")
        return ", ".join(parts) + "." + directive_note

    @server.tool()
    async def ask_human(
        prompt: str,
        kind: str = "choice",
        options: list[str] | None = None,
        placeholder: str | None = None,
        timeout_seconds: float = 180.0,
    ) -> str:
        """Ask the user a simple question via the Flightdeck Per-Agent Panel and wait.

        Args:
            prompt: Clear question for the user.
            kind: ``"confirm"``, ``"choice"``, or ``"text"``.
            options: Clickable button options (used for confirm/choice).
            placeholder: Optional input placeholder for free-text replies.
            timeout_seconds: How long to wait before returning gracefully (max 300).
        """
        dialog_id = f"dlg-{uuid.uuid4().hex[:10]}"
        opts = list(options) if options else (["Approve", "Reject"] if kind == "confirm" else [])
        clamped_timeout = max(1.0, min(float(timeout_seconds), 300.0))
        body: dict[str, Any] = {
            **_resolve_identity(),
            "state": "waiting",
            "message": prompt[:140],
            "panel": {
                "dialog": {
                    "id": dialog_id,
                    "prompt": prompt,
                    "kind": kind if kind in ("confirm", "choice", "text") else "choice",
                    "options": opts,
                    "placeholder": placeholder,
                }
            },
        }
        try:
            async with httpx.AsyncClient(timeout=clamped_timeout + 10.0) as client:
                resp = await client.post(f"{url}/api/report", json=body, headers=headers)
                resp.raise_for_status()
                run_id = resp.json()["id"]
                wait_resp = await client.get(
                    f"{url}/api/runs/{run_id}/dialogs/{dialog_id}/wait",
                    params={"timeout": clamped_timeout},
                    headers=headers,
                )
                wait_resp.raise_for_status()
                data = wait_resp.json()
                if not data.get("answered"):
                    await client.post(
                        f"{url}/api/runs/{run_id}/dialogs/dismiss",
                        json={"reason": "timeout", "dialog_id": dialog_id},
                        headers=headers,
                    )
        except httpx.HTTPError as exc:
            return f"Dashboard unavailable ({exc}); ask the user directly in chat."

        if data.get("answered") and data.get("answer") is not None:
            return f"User answered: {data['answer']}"
        return "No response received on Flightdeck before timeout; continue or ask in chat."

    return server


def run() -> None:
    build_server().run()
