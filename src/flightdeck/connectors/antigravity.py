"""Antigravity (CLI / 2.0 / IDE): lifecycle hooks (push) + optional Conversations API (pull).

Push: configure ``~/.gemini/config/hooks.json`` or ``.agents/hooks.json`` using
``flightdeck hooks antigravity``. Each hook runs ``flightdeck hook antigravity``,
which forwards the stdin payload to ``POST /api/hooks/antigravity/hook`` with a
strict 350 ms fail-open timeout. On ``SessionStart`` and ``PreInvocation``, any
pending Hub->Agent directives are returned via ``injectSteps.systemMessage``.

Pull (optional): when ``ls_address`` and ``csrf_token`` are configured (or
``ANTIGRAVITY_LS_ADDRESS`` / ``ANTIGRAVITY_CSRF_TOKEN`` are present), the
connector also polls ``ConversationService/ListConversations`` for live run
states.
"""

from __future__ import annotations

import os
import re
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from flightdeck.artifacts import format_directives_for_agent
from flightdeck.connectors.base import Connector, ConnectorError
from flightdeck.models import (
    ArtifactRef,
    Event,
    EventLevel,
    IngestBatch,
    Location,
    ModelUse,
    PanelPatch,
    Phase,
    PhaseState,
    RunPatch,
    RunState,
    SubagentRun,
    utcnow,
)
from flightdeck.providers import infer_provider
from flightdeck.quotas import parse_antigravity_statusline_quotas

HARNESS = "Antigravity"

_STEP_STATUS_MAP = {
    "pending": PhaseState.todo,
    "in_progress": PhaseState.active,
    "done": PhaseState.done,
    "failed": PhaseState.failed,
    "skipped": PhaseState.done,
}

_CONV_STATE_MAP = {
    "RUN_STATE_RUNNING": RunState.working,
    "RUN_STATE_CANCELLING": RunState.working,
    "RUN_STATE_IDLE": RunState.review,
}

_ARTIFACT_EXTS = {".html", ".htm", ".md", ".markdown"}


def _first_line(text: str, limit: int = 140) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "item"


def _summarize_tool(tool_call: Any) -> str:
    if not isinstance(tool_call, dict):
        return "tool"
    name = str(tool_call.get("name") or "tool")
    args = tool_call.get("args")
    if isinstance(args, dict):
        for key in ("toolSummary", "CommandLine", "Path", "query", "Description", "Role"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return f"{name}: {_first_line(val, 100)}"
    return name


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


class AntigravityConnector(Connector):
    """Options:

    ``host``            machine label (default: hostname)
    ``ls_address``      optional ConversationService host:port (or $ANTIGRAVITY_LS_ADDRESS)
    ``csrf_token``      optional CSRF token (or $ANTIGRAVITY_CSRF_TOKEN)
    ``model_providers`` extra ``{model prefix: provider}`` mappings
    """

    type = "antigravity"
    default_interval = 10.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.host = self.option("host") or socket.gethostname()
        self._hook_seen: dict[str, datetime] = {}
        self._titled: set[str] = set()

    def run_id(self, conversation_id: str) -> str:
        return f"{self.name}:{conversation_id}"

    # -- pull (optional ConversationService) --------------------------------

    async def poll(self) -> IngestBatch:
        ls_addr = self.option("ls_address") or os.environ.get("ANTIGRAVITY_LS_ADDRESS")
        csrf = self.option("csrf_token") or os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
        if not ls_addr or not csrf:
            return IngestBatch()

        url = f"http://{ls_addr.removeprefix('http://').rstrip('/')}"
        endpoint = f"{url}/product.v1.ConversationService/ListConversations"
        try:
            resp = await self.http.post(
                endpoint,
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
                json={"pageSize": 30, "includeArchived": False},
                timeout=3.0,
            )
        except Exception as exc:
            raise ConnectorError(f"ConversationService unreachable: {exc}") from exc

        if resp.status_code >= 400:
            raise ConnectorError(f"ListConversations HTTP {resp.status_code}: {resp.text[:200]}")

        body = resp.json()
        now = utcnow()
        batch = IngestBatch()
        for conv in body.get("conversations") or []:
            if not isinstance(conv, dict) or not isinstance(conv.get("id"), str):
                continue
            cid = conv["id"]
            annotations = conv.get("annotations") or {}
            state_obj = conv.get("state") or {}
            title = annotations.get("title") or state_obj.get("summary") or cid[:12]
            raw_state = state_obj.get("runState") or ""
            updated = _parse_ts(state_obj.get("updateTime")) or now
            patch: dict[str, Any] = {
                "id": self.run_id(cid),
                "source": self.name,
                "harness": HARNESS,
                "title": _first_line(str(title), 80),
                "location": Location.local,
                "host": self.host,
                "updated_at": updated,
                "extra": {
                    "conversation_id": cid,
                    "title_source": "summary"
                    if (annotations.get("title") or state_obj.get("summary"))
                    else "prompt",
                },
            }
            if cid not in self._hook_seen and raw_state in _CONV_STATE_MAP:
                patch["state"] = _CONV_STATE_MAP[raw_state]
            batch.runs.append(RunPatch(**patch))
        return batch

    # -- push (hooks.json via `flightdeck hook antigravity`) ----------------

    def router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/hook", summary="Antigravity lifecycle hook receiver")
        async def hook(request: Request) -> dict[str, Any]:
            payload = await request.json()
            batch = self.handle_hook(payload)
            if batch:
                await self.emit(batch)
            cid = payload.get("conversationId")
            event = payload.get("hookEventName")
            hub = getattr(request.app.state, "hub", None)
            if hub and isinstance(cid, str) and event in ("SessionStart", "PreInvocation"):
                directives = await hub.claim_directives(self.run_id(cid))
                if directives:
                    return {
                        "injectSteps": [
                            {
                                "systemMessage": {
                                    "systemMessage": format_directives_for_agent(directives)
                                }
                            }
                        ]
                    }
            return {}

        @router.post("/statusline", summary="Antigravity CLI statusLine quota receiver")
        async def statusline(request: Request) -> dict[str, Any]:
            payload = await request.json()
            if isinstance(payload, dict):
                batch = self.handle_statusline(payload)
                if batch:
                    await self.emit(batch)
            return {}

        return router

    def handle_statusline(
        self, payload: dict[str, Any], now: datetime | None = None
    ) -> IngestBatch:
        quotas = parse_antigravity_statusline_quotas(payload, source=self.name, now=now)
        return IngestBatch(quotas=quotas) if quotas else IngestBatch()

    def handle_hook(self, payload: dict[str, Any], now: datetime | None = None) -> IngestBatch:
        now = now or utcnow()
        cid = payload.get("conversationId")
        event = payload.get("hookEventName")
        if not isinstance(cid, str) or not isinstance(event, str):
            return IngestBatch()

        self._hook_seen[cid] = now
        run_id = self.run_id(cid)
        cwd = payload.get("cwd")
        if not cwd:
            ws = payload.get("workspacePaths")
            if isinstance(ws, list) and ws and isinstance(ws[0], str):
                cwd = ws[0]

        extra: dict[str, Any] = {"conversation_id": cid}
        if isinstance(payload.get("transcriptPath"), str):
            extra["transcript_path"] = payload["transcriptPath"]
        if isinstance(payload.get("artifactDirectoryPath"), str):
            extra["artifact_dir"] = payload["artifactDirectoryPath"]

        patch: dict[str, Any] = {
            "id": run_id,
            "source": self.name,
            "harness": HARNESS,
            "location": Location.local,
            "host": self.host,
            "updated_at": now,
            "extra": extra,
        }
        if isinstance(cwd, str) and cwd:
            patch["cwd"] = cwd
            patch["project"] = Path(cwd).name

        last_input = payload.get("lastUserInput")
        if (
            isinstance(last_input, str)
            and last_input.strip()
            and (event == "SessionStart" or cid not in self._titled)
        ):
            patch["title"] = _first_line(last_input, 80)
            extra["title_source"] = "prompt"
            self._titled.add(cid)

        model_name = payload.get("modelName")
        if isinstance(model_name, str) and model_name and model_name.lower() != "auto":
            extra["model"] = model_name
            patch["models"] = [
                ModelUse(
                    model=model_name,
                    role="main",
                    provider=infer_provider(model_name, self.option("model_providers")) or "google",
                )
            ]

        events: list[Event] = []
        tool_call = payload.get("toolCall")
        tool_name = tool_call.get("name") if isinstance(tool_call, dict) else ""
        tool_args = tool_call.get("args") if isinstance(tool_call, dict) else None

        match event:
            case "SessionStart":
                patch["state"] = RunState.working
                patch["message"] = "Session started"
            case "PreInvocation":
                patch["state"] = RunState.working
                if isinstance(last_input, str) and last_input.strip():
                    patch["message"] = _first_line(last_input, 120)
            case "PreToolUse":
                if tool_name == "ask_question":
                    patch["state"] = RunState.waiting
                    patch["message"] = _extract_question(tool_args) or "Waiting for your answer"
                else:
                    patch["state"] = RunState.working
                    patch["message"] = _summarize_tool(tool_call)
                    phases = _phases_from_tool(tool_name, tool_args)
                    if phases is not None:
                        patch["phases"] = phases
            case "PostToolUse":
                err = payload.get("error")
                if isinstance(err, str) and err:
                    patch["state"] = RunState.working
                    patch["message"] = f"{tool_name} error: {_first_line(err, 100)}"
                    project = patch.get("project")
                    err_text = f"{tool_name} failed: {_first_line(err, 90)}"
                    events.append(
                        Event(
                            source=self.name,
                            kind="antigravity.tool_error",
                            level=EventLevel.warning,
                            text=f"{project} · {err_text}" if project else err_text,
                            run_id=run_id,
                            ts=now,
                            data={"project": project} if project else {},
                        )
                    )
                else:
                    patch["state"] = RunState.working
                    patch["message"] = _summarize_tool(tool_call)
                    phases = _phases_from_tool(tool_name, tool_args)
                    if phases is not None:
                        patch["phases"] = phases
                    panel_fields: dict[str, Any] = {}
                    art = _artifact_from_write_tool(tool_name, tool_args)
                    if art is not None:
                        panel_fields["artifact_ops"] = [art]
                    sub = _subagent_from_tool(tool_name, tool_args, now)
                    if sub is not None:
                        panel_fields["subagent_ops"] = [sub]
                    if panel_fields:
                        patch["panel"] = PanelPatch(**panel_fields)
            case "PostInvocation":
                patch["state"] = RunState.working
            case "Stop":
                reason = str(payload.get("terminationReason") or "")
                err = payload.get("error")
                if reason == "ERROR" or (isinstance(err, str) and err):
                    patch["state"] = RunState.failed
                    patch["message"] = _first_line(str(err or reason), 140)
                else:
                    patch["state"] = RunState.review
                    patch["message"] = "Turn finished — ready for review"
            case _:
                patch["state"] = RunState.working

        return IngestBatch(runs=[RunPatch(**patch)], events=events)


def _phases_from_tool(tool_name: str, args: Any) -> list[Phase] | None:
    if tool_name != "update_steps" or not isinstance(args, dict):
        return None
    steps = args.get("steps")
    if not isinstance(steps, list):
        return None
    phases: list[Phase] = []
    for idx, item in enumerate(steps):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or f"Step {idx + 1}")
        state = _STEP_STATUS_MAP.get(str(item.get("status") or ""), PhaseState.todo)
        phases.append(Phase(id=f"step-{idx + 1}-{_slug(title)}", name=title, state=state))
    return phases or None


def _extract_question(args: Any) -> str | None:
    if not isinstance(args, dict):
        return None
    questions = args.get("questions")
    if isinstance(questions, list) and questions and isinstance(questions[0], dict):
        q = questions[0].get("question")
        if isinstance(q, str) and q.strip():
            return _first_line(q, 140)
    return None


def _artifact_from_write_tool(tool_name: str, args: Any) -> ArtifactRef | None:
    if tool_name != "write_file" or not isinstance(args, dict):
        return None
    path_str = args.get("Path")
    if not isinstance(path_str, str) or not path_str:
        return None
    p = Path(path_str)
    if p.suffix.lower() not in _ARTIFACT_EXTS:
        return None
    is_artifact = bool(args.get("ArtifactMetadata")) or "/scratch/" in path_str
    if not is_artifact:
        return None
    return ArtifactRef(
        id=f"file-{_slug(p.name)}",
        label=p.name,
        kind="file",
        target=path_str,
    )


def _subagent_from_tool(tool_name: str, args: Any, now: datetime) -> SubagentRun | None:
    if tool_name != "invoke_subagent" or not isinstance(args, dict):
        return None
    role = str(args.get("Role") or args.get("TypeName") or "subagent")
    prompt = args.get("Prompt")
    return SubagentRun(
        id=f"agy-{_slug(role)}-{int(now.timestamp())}",
        agent_type=role,
        description=_first_line(str(prompt), 90) if isinstance(prompt, str) and prompt else None,
        state="running",
        started_at=now,
    )


def hooks_settings(command: str = "flightdeck hook antigravity") -> dict[str, Any]:
    """Generate the ``hooks.json`` block for Antigravity (~/.gemini/config/hooks.json).

    Intentionally omits ``PreToolUse`` because Antigravity treats ``PreToolUse``
    as a permission gate requiring an explicit ``decision`` field; passive
    observability hooks use ``PostToolUse`` instead so they never block tools
    or bypass permission prompts.
    """
    handler = {"type": "command", "command": command, "timeout": 5}
    return {
        "flightdeck": {
            "SessionStart": [dict(handler)],
            "PreInvocation": [dict(handler)],
            "PostToolUse": [{"matcher": "*", "hooks": [dict(handler)]}],
            "Stop": [dict(handler)],
        }
    }


def agent_rule_markdown() -> str:
    """Concise universal reporting rule for Claude Code / Antigravity / Codex agents."""
    return (
        "# Flightdeck Live Progress Reporting\n\n"
        "You have access to the `flightdeck` MCP server (`report_progress` and `ask_human`).\n"
        "- **Orchestrator only (subagents must NOT report):** Only the top-level main session "
        "should call `report_progress` or `ask_human`. Spawned subagents/workers are already "
        "tracked automatically via hooks — calling `report_progress` from a subagent corrupts "
        "the parent session's mission phases and state.\n"
        "- **Summarize the session name:** Always include a concise 3–6 word `title` describing "
        "the current goal (e.g. `\"GPU develop pipeline Phase 2\"`) and update `title` whenever "
        "the session moves to a new major goal.\n"
        "- **Keep the 2-tier hierarchy distinct (never duplicate):**\n"
        "  - `phases` = top-level **Mission Phases** for the overall task (e.g. "
        "`[\"Research\", \"Implement\", \"Verify\", \"Ship\"]`). Send once at task start, then "
        "call `report_progress(phase=\"...\")` as you enter each phase and "
        "`complete_phase=\"...\"` when finished so Flightdeck records exact time spent per phase.\n"
        "  - `checklist` = **Current Phase Steps** (fine-grained subtasks *inside* the active "
        "phase only — never copy `phases` into `checklist`).\n"
        "- Only set `eta_minutes` when you have a realistic estimate; otherwise omit it.\n"
        "- Report key `metrics` (e.g. test counts) and key `artifacts` (HTML/Markdown reports).\n"
        "- If you receive a `[Flightdeck]` status request in context, immediately call "
        "`report_progress` with a fresh `title`, current phase, checklist, ETA, and blockers.\n"
        "- For simple human decisions (button choice or short confirmation) while working "
        "autonomously, you may call `ask_human(prompt, options)` so the user can reply from "
        "their Flightdeck cockpit or phone.\n"
        "- Reporting is best-effort: never fail or stall a task if the dashboard is offline.\n"
    )
