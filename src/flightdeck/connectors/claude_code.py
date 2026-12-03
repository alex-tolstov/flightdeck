"""Claude Code: local sessions from transcripts (pull) and hooks (push).

Pull: Claude Code writes every session as JSONL under ``~/.claude/projects``.
The connector tails those files and derives per-session token usage by model,
the working directory, git branch, title and a recent-activity log. Without
hooks the run state is a heuristic based on how recently the file changed.

Push: with HTTP hooks installed (``flightdeck hooks claude-code`` prints the
settings), Claude Code reports state changes the moment they happen: permission
prompts, end of turn, failures, session end, subagents and its task list,
which becomes the run's phases.

The transcript format is internal to Claude Code and may change between
versions, so the parser reads fields defensively and skips what it does not
understand.
"""

from __future__ import annotations

import json
import os
import re
import socket
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from flightdeck.artifacts import format_directives_for_agent
from flightdeck.connectors.base import Connector
from flightdeck.models import (
    ArtifactRef,
    ChartPoint,
    Event,
    EventLevel,
    IngestBatch,
    Location,
    ModelUse,
    PanelChart,
    PanelMetric,
    PanelPatch,
    PanelTone,
    Phase,
    PhaseOp,
    PhaseState,
    RunPatch,
    RunState,
    SubagentRun,
    Usage,
    utcnow,
)
from flightdeck.pricing import estimate_models_cost_usd, estimate_tokens_cost_usd
from flightdeck.providers import infer_provider
from flightdeck.quotas import parse_claude_cached_quotas, parse_claude_statusline_quotas

HARNESS = "Claude Code"
_SKIP_MODELS = {"<synthetic>", ""}
_ARTIFACT_EXTS = {".html", ".htm", ".md", ".markdown"}
_NOISY_TOOLS = {"Yield", "ToolSearch", "TodoWrite", "TaskCreate", "TaskUpdate"}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "item"


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _first_line(text: str, limit: int = 140) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= limit else line[: limit - 1] + "…"


def format_subagent_event(
    action: str,
    agent_type: str | None = None,
    description: str | None = None,
    project: str | None = None,
) -> str:
    """Build grammatical event text for a subagent lifecycle transition."""
    raw = (agent_type or "").strip()
    if not raw or raw.lower() == "subagent":
        subject = "Subagent"
    elif raw.lower().endswith("subagent"):
        subject = raw
    else:
        subject = f"{raw} subagent"
    desc = _first_line(description, 60) if description else ""
    body = f"{subject} {action}: {desc}" if desc else f"{subject} {action}"
    return f"{project} · {body}" if project else body


def _summarize_tool(name: str, tool_input: Any) -> str:
    if not isinstance(tool_input, dict):
        return name
    for key in ("command", "file_path", "path", "pattern", "url", "description", "prompt"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return f"{name}: {_first_line(value, 100)}"
    return name


@dataclass
class _Session:
    session_id: str
    cwd: str | None = None
    branch: str | None = None
    version: str | None = None
    custom_title: str | None = None
    first_prompt: str | None = None
    summary: str | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    last_kind: str | None = None  # "user", "assistant", "tool_result"
    last_stop_reason: str | None = None
    last_message: str | None = None
    last_assistant_text: str | None = None
    turns: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    phases: list[Phase] = field(default_factory=list)
    artifacts: dict[str, ArtifactRef] = field(default_factory=dict)
    subagents: dict[str, SubagentRun] = field(default_factory=dict)
    models: dict[tuple[str, str], ModelUse] = field(default_factory=dict)
    seen_messages: set[str] = field(default_factory=set)
    hourly: dict[tuple[str, datetime], list[int]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    dirty: bool = True


@dataclass
class _FileCursor:
    offset: int = 0
    remainder: bytes = b""
    mtime: float = 0.0


class TranscriptParser:
    """Incrementally folds transcript lines into per-session state."""

    def __init__(self, model_providers: dict[str, str] | None = None) -> None:
        self.sessions: dict[str, _Session] = {}
        self.dirty_hours: set[tuple[str, str, datetime]] = set()  # (session, model, hour)
        self._model_providers = model_providers

    def feed_line(self, raw: str) -> None:
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(entry, dict):
            return
        sid = entry.get("sessionId")
        if not isinstance(sid, str):
            return
        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = _Session(session_id=sid)
        s.dirty = True

        ts = _parse_ts(entry.get("timestamp"))
        if ts:
            s.first_ts = min(s.first_ts or ts, ts)
            s.last_ts = max(s.last_ts or ts, ts)
        s.cwd = entry.get("cwd") or s.cwd
        s.branch = entry.get("gitBranch") or s.branch
        s.version = entry.get("version") or s.version

        kind = entry.get("type")
        if kind == "summary" and isinstance(entry.get("summary"), str):
            s.summary = entry["summary"]
        elif kind in ("custom-title", "title"):
            ct = entry.get("customTitle") or entry.get("title")
            if isinstance(ct, str) and ct.strip():
                s.custom_title = ct.strip()
        elif isinstance(entry.get("customTitle"), str) and entry["customTitle"].strip():
            s.custom_title = entry["customTitle"].strip()
        elif kind == "user":
            self._on_user(s, entry)
        elif kind == "assistant":
            self._on_assistant(s, entry, ts)

    def _on_user(self, s: _Session, entry: dict[str, Any]) -> None:
        message = entry.get("message") or {}
        content = message.get("content")
        if entry.get("isMeta"):
            return
        if isinstance(content, str):
            if not entry.get("isSidechain") and not content.startswith("<"):
                s.first_prompt = s.first_prompt or _first_line(content, 80)
                s.log.append(f"> {_first_line(content)}")
                s.turns += 1
            s.last_kind = "user"
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_result":
                    s.last_kind = "tool_result"
                    if block.get("is_error"):
                        s.tool_errors += 1
                        s.log.append("✗ tool error")
                elif block.get("type") == "text" and not entry.get("isSidechain"):
                    text = block.get("text") or ""
                    if text and not text.startswith("<"):
                        s.first_prompt = s.first_prompt or _first_line(text, 80)
                        s.log.append(f"> {_first_line(text)}")
                        s.turns += 1
                    s.last_kind = "user"

    def _on_assistant(self, s: _Session, entry: dict[str, Any], ts: datetime | None) -> None:
        message = entry.get("message") or {}
        model = message.get("model")
        is_synthetic = isinstance(model, str) and model in _SKIP_MODELS
        s.last_kind = "assistant"
        s.last_stop_reason = message.get("stop_reason") or s.last_stop_reason
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text"):
                line = _first_line(block["text"])
                s.log.append(line)
                if not is_synthetic and not entry.get("isSidechain") and line:
                    s.last_message = line
                    s.last_assistant_text = block["text"].strip()[:420]
            elif block.get("type") == "tool_use":
                tool_name = str(block.get("name") or "tool")
                tool_input = block.get("input")
                summary = _summarize_tool(tool_name, tool_input)
                s.log.append(f"→ {summary}")
                s.tool_calls += 1
                if (
                    not is_synthetic
                    and not entry.get("isSidechain")
                    and tool_name not in _NOISY_TOOLS
                ):
                    s.last_message = summary
                self._extract_tool_panel_data(
                    s, tool_name, tool_input, ts, tool_id=str(block.get("id") or "")
                )
        s.log = s.log[-12:]

        usage = message.get("usage")
        if not isinstance(model, str) or is_synthetic or not isinstance(usage, dict):
            return
        # One API response is written as several lines (one per content block),
        # each repeating the same usage, so count each message id once.
        msg_id = message.get("id") or entry.get("requestId") or entry.get("uuid")
        if msg_id in s.seen_messages:
            return
        if msg_id:
            s.seen_messages.add(msg_id)

        role = "subagent" if entry.get("isSidechain") else "main"
        use = s.models.get((model, role))
        if use is None:
            use = s.models[(model, role)] = ModelUse(
                model=model, role=role, provider=infer_provider(model, self._model_providers))
        numbers = (
            int(usage.get("input_tokens") or 0),
            int(usage.get("output_tokens") or 0),
            int(usage.get("cache_read_input_tokens") or 0),
            int(usage.get("cache_creation_input_tokens") or 0),
        )
        use.input_tokens += numbers[0]
        use.output_tokens += numbers[1]
        use.cache_read_tokens += numbers[2]
        use.cache_write_tokens += numbers[3]

        if ts:
            hour = ts.replace(minute=0, second=0, microsecond=0)
            bucket = s.hourly.setdefault((model, hour), [0, 0, 0, 0, 0])
            for i, n in enumerate(numbers):
                bucket[i] += n
            bucket[4] += 1
            self.dirty_hours.add((s.session_id, model, hour))

    @staticmethod
    def _extract_tool_panel_data(
        s: _Session,
        tool_name: str,
        tool_input: Any,
        ts: datetime | None,
        *,
        tool_id: str = "",
    ) -> None:
        if not isinstance(tool_input, dict):
            return
        now = ts or utcnow()
        if tool_name in ("Agent", "Task"):
            sid = tool_id or f"sub-{len(s.subagents) + 1}"
            atype = str(tool_input.get("subagent_type") or tool_input.get("type") or "subagent")
            desc = tool_input.get("description") or tool_input.get("prompt")
            s.subagents[sid] = SubagentRun(
                id=sid,
                agent_type=atype,
                description=_first_line(str(desc), 90) if isinstance(desc, str) and desc else None,
                state="done",
                started_at=now,
                finished_at=now,
            )
            return
        if tool_name == "TodoWrite" and isinstance(tool_input.get("todos"), list):
            status_map = {
                "in_progress": PhaseState.active,
                "completed": PhaseState.done,
                "pending": PhaseState.todo,
            }
            prev_by_name = {p.name: p for p in s.phases}
            phases: list[Phase] = []
            for i, item in enumerate(tool_input["todos"]):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("content") or f"Step {i + 1}")
                state = status_map.get(str(item.get("status") or ""), PhaseState.todo)
                prev = prev_by_name.get(name)
                started = prev.started_at if prev else (
                    now if state == PhaseState.active else None
                )
                finished = (
                    (prev.finished_at or now) if (prev and state == PhaseState.done)
                    else (now if state == PhaseState.done else None)
                )
                duration = (
                    round((finished - started).total_seconds(), 1)
                    if (started and finished and finished > started)
                    else (prev.duration_seconds if prev else None)
                )
                phases.append(
                    Phase(
                        id=str(item.get("id") or _slug(name)),
                        name=name,
                        state=state,
                        started_at=started,
                        finished_at=finished,
                        duration_seconds=duration,
                    )
                )
            if phases:
                s.phases = phases
        elif tool_name == "TaskCreate":
            subject = tool_input.get("subject")
            if isinstance(subject, str) and subject.strip():
                pid = str(tool_input.get("taskId") or len(s.phases) + 1)
                s.phases.append(Phase(id=pid, name=subject.strip(), state=PhaseState.todo))
        elif tool_name == "TaskUpdate":
            tid = str(
                tool_input.get("taskId") or tool_input.get("task_id") or tool_input.get("id") or ""
            )
            status = {
                "in_progress": PhaseState.active,
                "completed": PhaseState.done,
                "pending": PhaseState.todo,
            }.get(str(tool_input.get("status") or ""))
            if tid and status:
                for p in s.phases:
                    if p.id == tid:
                        if status == PhaseState.active and p.started_at is None:
                            p.started_at = now
                        if status == PhaseState.done:
                            p.started_at = p.started_at or now
                            p.finished_at = now
                        p.state = status
                        break
        elif tool_name == "Write":
            fp = tool_input.get("file_path")
            if isinstance(fp, str) and Path(fp).suffix.lower() in _ARTIFACT_EXTS:
                p = Path(fp)
                aid = f"file-{_slug(p.name)}"
                s.artifacts[aid] = ArtifactRef(id=aid, label=p.name, kind="file", target=fp)


class ClaudeCodeConnector(Connector):
    """Options:

    ``projects_dir``   where transcripts live (default ``~/.claude/projects``)
    ``lookback_hours`` only read files changed within this window (default 48)
    ``active_seconds`` a transcript written to this recently counts as working (90)
    ``idle_hours``     after this long without writes a session counts as done (6)
    ``emit_usage``     also report token usage per model and hour (default true)
    ``host``           name to show for this machine (default: hostname)
    ``model_providers`` extra ``{model prefix: provider}`` mappings
    """

    type = "claude_code"
    default_interval = 5.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.projects_dir = Path(os.path.expanduser(
            self.option("projects_dir", "~/.claude/projects")))
        explicit_cfg = self.option("claude_config_path")
        if explicit_cfg:
            self.claude_config_path: Path | None = Path(os.path.expanduser(str(explicit_cfg)))
        elif self.option("projects_dir") is None:
            self.claude_config_path = Path.home() / ".claude.json"
        else:
            self.claude_config_path = None
        self.lookback = timedelta(hours=float(self.option("lookback_hours", 48)))
        self.active_window = timedelta(seconds=float(self.option("active_seconds", 90)))
        self.idle_window = timedelta(hours=float(self.option("idle_hours", 6)))
        self.emit_usage = bool(self.option("emit_usage", True))
        self.estimate_cost = bool(self.option("estimate_cost", False))
        self.host = self.option("host") or socket.gethostname()
        self.parser = TranscriptParser(self.option("model_providers"))
        self._cursors: dict[Path, _FileCursor] = {}
        self._hook_seen: dict[str, datetime] = {}  # session id -> last hook time
        self._last_state: dict[str, RunState] = {}
        self._claude_config_mtime: float = 0.0

    def run_id(self, session_id: str) -> str:
        return f"{self.name}:{session_id}"

    # -- pull ---------------------------------------------------------------

    async def poll(self) -> IngestBatch:
        self._read_new_lines()
        now = utcnow()
        batch = self._collect(now=now)
        cached_quotas = self._read_cached_quotas(now=now)
        if cached_quotas:
            batch.quotas.extend(cached_quotas)
        return batch

    def _read_cached_quotas(self, *, now: datetime) -> list[Any]:
        """Passively read ``cachedUsageUtilization`` from ``~/.claude.json`` when modified."""
        path = self.claude_config_path
        if path is None or not path.is_file():
            return []
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return []
        if mtime <= self._claude_config_mtime:
            return []
        self._claude_config_mtime = mtime
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(data, dict):
            return []
        return parse_claude_cached_quotas(data, source=self.name, now=now)

    def _read_new_lines(self) -> None:
        if not self.projects_dir.is_dir():
            return
        cutoff = (utcnow() - self.lookback).timestamp()
        for path in self.projects_dir.rglob("*.jsonl"):
            try:
                stat = path.stat()
            except OSError:
                continue
            cursor = self._cursors.get(path)
            if cursor is None:
                if stat.st_mtime < cutoff:
                    continue
                cursor = self._cursors[path] = _FileCursor()
            if stat.st_size < cursor.offset:  # rewritten or truncated
                cursor.offset, cursor.remainder = 0, b""
            if stat.st_size == cursor.offset:
                continue
            with path.open("rb") as fh:
                fh.seek(cursor.offset)
                chunk = fh.read()
            cursor.offset += len(chunk)
            cursor.mtime = stat.st_mtime
            data = cursor.remainder + chunk
            lines = data.split(b"\n")
            cursor.remainder = lines.pop()  # an incomplete last line waits for the next poll
            for line in lines:
                if line.strip():
                    self.parser.feed_line(line.decode("utf-8", errors="replace"))

    def _heuristic_state(self, s: _Session, now: datetime) -> RunState:
        age = now - (s.last_ts or now)
        if age <= self.active_window:
            return RunState.working
        if age >= self.idle_window:
            return RunState.done
        return RunState.review

    def _collect(self, now: datetime) -> IngestBatch:
        batch = IngestBatch()
        for s in self.parser.sessions.values():
            hooked = s.session_id in self._hook_seen
            state = None if hooked else self._heuristic_state(s, now)
            if not s.dirty and (state is None or self._last_state.get(s.session_id) == state):
                continue
            s.dirty = False
            models = list(s.models.values())
            title_source = (
                "custom"
                if s.custom_title
                else "summary"
                if s.summary
                else "prompt"
                if s.first_prompt
                else None
            )
            patch: dict[str, Any] = {
                "id": self.run_id(s.session_id),
                "source": self.name,
                "harness": HARNESS,
                "harness_version": s.version,
                "title": s.custom_title or s.summary or s.first_prompt,
                "project": Path(s.cwd).name if s.cwd else None,
                "location": Location.local,
                "host": self.host,
                "cwd": s.cwd,
                "branch": s.branch,
                "models": models,
                "cost_usd": estimate_models_cost_usd(models) if self.estimate_cost else None,
                "log_tail": s.log[-8:],
                "updated_at": s.last_ts or now,
            }
            if title_source:
                patch["extra"] = {"title_source": title_source}
            if s.first_ts:
                patch["started_at"] = s.first_ts
            if state is not None:
                patch["state"] = state
                self._last_state[s.session_id] = state
            if not hooked and s.last_message:
                patch["message"] = s.last_message
            if not hooked and s.phases:
                patch["phases"] = s.phases
            panel = self._build_transcript_panel(s)
            if panel is not None:
                patch["panel"] = panel
            batch.runs.append(RunPatch(**patch))

        if self.emit_usage:
            # Several sessions can share a model and hour, so sum them up.
            totals: dict[tuple[str, datetime], list[int]] = defaultdict(lambda: [0] * 5)
            touched = {(model, hour) for _, model, hour in self.parser.dirty_hours}
            for s in self.parser.sessions.values():
                for (model, hour), nums in s.hourly.items():
                    if (model, hour) in touched:
                        acc = totals[(model, hour)]
                        for i, n in enumerate(nums):
                            acc[i] += n
            self.parser.dirty_hours.clear()
            for (model, hour), (inp, out, cr, cw, req) in totals.items():
                batch.usage.append(Usage(
                    provider=infer_provider(model, self.option("model_providers")) or "unknown",
                    model=model, bucket_start=hour, bucket_width="1h", source=self.name,
                    input_tokens=inp, output_tokens=out, cache_read_tokens=cr,
                    cache_write_tokens=cw, requests=req,
                    cost_usd=(
                        estimate_tokens_cost_usd(
                            model,
                            input_tokens=inp,
                            output_tokens=out,
                            cache_read_tokens=cr,
                            cache_write_tokens=cw,
                        )
                        if self.estimate_cost
                        else None
                    )))
        return batch

    @staticmethod
    def _build_transcript_panel(s: _Session) -> PanelPatch | None:
        metrics: list[PanelMetric] = []
        if s.turns:
            metrics.append(PanelMetric(label="Turns", value=str(s.turns)))
        if s.tool_calls:
            metrics.append(PanelMetric(label="Tools", value=str(s.tool_calls)))
        if s.tool_errors:
            metrics.append(
                PanelMetric(label="Tool errors", value=str(s.tool_errors), tone=PanelTone.caution)
            )

        fields: dict[str, Any] = {}
        if metrics:
            fields["metrics"] = metrics
        if s.last_assistant_text:
            fields["summary"] = s.last_assistant_text
        if s.artifacts:
            # Cap passive auto-detected artifacts to the 8 most recent (prioritizing HTML).
            arts = list(s.artifacts.values())
            htmls = [a for a in arts if a.target.lower().endswith((".html", ".htm"))]
            others = [a for a in arts if a not in htmls]
            picked = (htmls[-4:] + others[-8:])[-8:]
            fields["artifact_ops"] = picked
        if s.subagents:
            fields["subagent_ops"] = list(s.subagents.values())[-12:]

        by_hour: dict[datetime, int] = defaultdict(int)
        for (_, hour), nums in s.hourly.items():
            by_hour[hour] += nums[0] + nums[1] + nums[2] + nums[3]
        if len(by_hour) >= 2:
            points = [
                ChartPoint(label=hour.strftime("%H:%M"), value=round(tok / 1000.0, 1))
                for hour, tok in sorted(by_hour.items())[-8:]
            ]
            fields["charts"] = [
                PanelChart(
                    id="transcript-hourly-tokens",
                    title="Token activity (UTC)",
                    kind="sparkline",
                    unit="K",
                    points=points,
                )
            ]
        return PanelPatch(**fields) if fields else None

    # -- push ---------------------------------------------------------------

    def router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/hook", summary="Claude Code HTTP hook receiver")
        async def hook(request: Request) -> dict[str, Any]:
            payload = await request.json()
            batch = self.handle_hook(payload)
            if batch:
                await self.emit(batch)
            sid = payload.get("session_id")
            event = payload.get("hook_event_name")
            hub = getattr(request.app.state, "hub", None)
            if hub and isinstance(sid, str) and event in (
                "SessionStart",
                "UserPromptSubmit",
                "PostToolUse",
            ):
                directives = await hub.claim_directives(self.run_id(sid))
                if directives:
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": event,
                            "additionalContext": format_directives_for_agent(directives),
                        }
                    }
            return {}  # an empty hook response never blocks Claude Code

        @router.post("/statusline", summary="Claude Code statusLine quota receiver")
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
        quotas = parse_claude_statusline_quotas(payload, source=self.name, now=now)
        return IngestBatch(quotas=quotas) if quotas else IngestBatch()

    def handle_hook(self, payload: dict[str, Any], now: datetime | None = None) -> IngestBatch:
        now = now or utcnow()
        sid = payload.get("session_id")
        event = payload.get("hook_event_name")
        if not isinstance(sid, str) or not isinstance(event, str):
            return IngestBatch()
        self._hook_seen[sid] = now
        run_id = self.run_id(sid)
        cwd = payload.get("cwd")
        patch: dict[str, Any] = {
            "id": run_id, "source": self.name, "harness": HARNESS, "location": Location.local,
            "host": self.host, "updated_at": now,
        }
        project = Path(cwd).name if isinstance(cwd, str) and cwd else None
        if cwd:
            patch["cwd"] = cwd
            patch["project"] = project
        events: list[Event] = []

        def note(
            text: str,
            level: EventLevel = EventLevel.info,
            kind: str | None = None,
            data: dict[str, Any] | None = None,
        ) -> None:
            ev_data = dict(data) if data else {}
            if project and "project" not in ev_data:
                ev_data["project"] = project
            events.append(
                Event(
                    source=self.name,
                    kind=kind or f"claude_code.{event}",
                    level=level,
                    text=text,
                    run_id=run_id,
                    ts=now,
                    data=ev_data,
                )
            )

        tool = payload.get("tool_name") or ""
        tool_input = payload.get("tool_input")
        match event:
            case "SessionStart":
                patch["state"] = RunState.working
                patch["message"] = f"Session {payload.get('source', 'started')}"
                if payload.get("session_title"):
                    patch["title"] = payload["session_title"]
                if payload.get("model"):
                    patch["extra"] = {"model": payload["model"]}
            case "UserPromptSubmit":
                patch["state"] = RunState.working
                if isinstance(payload.get("prompt"), str):
                    patch["message"] = _first_line(payload["prompt"])
            case "PreToolUse":
                patch["state"] = RunState.working
                if tool not in _NOISY_TOOLS:
                    patch["message"] = _summarize_tool(tool, tool_input)
                ops = self._phase_ops_from_tool(tool, tool_input)
                if isinstance(ops, list):
                    patch["phase_ops"] = ops
                elif ops is not None:
                    patch["phases"] = ops.phases
            case "PostToolUse" | "PostToolBatch" | "PreCompact" | "PostCompact":
                patch["state"] = RunState.working
            case "SubagentStart":
                patch["state"] = RunState.working
                raw_type = str(payload.get("agent_type") or "").strip()
                atype = raw_type or "subagent"
                aid = str(payload.get("agent_id") or f"{atype}-{int(now.timestamp())}")
                desc_raw = payload.get("description") or payload.get("prompt")
                desc = (
                    _first_line(str(desc_raw), 90)
                    if isinstance(desc_raw, str) and desc_raw
                    else None
                )
                patch["panel"] = PanelPatch(
                    subagent_ops=[
                        SubagentRun(
                            id=aid,
                            agent_type=atype,
                            description=desc,
                            state="running",
                            started_at=now,
                        )
                    ]
                )
                note(
                    format_subagent_event("started", raw_type, desc, project=project),
                    data={"agent_id": aid, "agent_type": raw_type or None, "description": desc},
                )
            case "SubagentStop":
                raw_type = str(payload.get("agent_type") or "").strip()
                atype = raw_type or "subagent"
                aid = str(payload.get("agent_id") or atype)
                patch["panel"] = PanelPatch(
                    subagent_ops=[
                        SubagentRun(
                            id=aid,
                            agent_type=atype,
                            state="done",
                            finished_at=now,
                        )
                    ]
                )
                note(
                    format_subagent_event("finished", raw_type, project=project),
                    EventLevel.success,
                    data={"agent_id": aid, "agent_type": raw_type or None},
                )
            case "PermissionRequest":
                patch["state"] = RunState.waiting
                patch["message"] = f"Allow {_summarize_tool(tool, tool_input)}?"
            case "Notification":
                ntype = payload.get("notification_type")
                text = payload.get("message") or payload.get("title") or "Notification"
                if ntype in ("permission_prompt", "elicitation_dialog"):
                    patch["state"] = RunState.waiting
                    patch["message"] = text
                elif ntype == "idle_prompt":
                    patch["state"] = RunState.review
                    patch["message"] = text
                else:
                    note(f"{project} · {text}" if project else text)
            case "Elicitation":
                patch["state"] = RunState.waiting
                patch["message"] = payload.get("message") or "Waiting for your answer"
            case "Stop":
                patch["state"] = RunState.review
                last = payload.get("last_assistant_message")
                if isinstance(last, str) and last:
                    patch["message"] = _first_line(last)
            case "StopFailure":
                patch["state"] = RunState.failed
                patch["message"] = payload.get("error") or payload.get("message") or "Turn failed"
            case "TaskCreated":
                task_id = payload.get("task_id")
                if task_id:
                    patch["phase_ops"] = [PhaseOp(id=str(task_id),
                                                  name=payload.get("task_subject") or str(task_id),
                                                  state=PhaseState.todo)]
            case "TaskCompleted":
                task_id = payload.get("task_id")
                if task_id:
                    patch["phase_ops"] = [PhaseOp(id=str(task_id), name=payload.get("task_subject"),
                                                  state=PhaseState.done)]
            case "SessionEnd":
                patch["state"] = RunState.done
                patch["message"] = f"Session ended ({payload.get('reason', 'other')})"
                self._hook_seen.pop(sid, None)
            case _:
                patch["state"] = RunState.working

        return IngestBatch(runs=[RunPatch(**patch)], events=events)

    @staticmethod
    def _phase_ops_from_tool(tool: str, tool_input: Any) -> list[PhaseOp] | _Phases | None:
        """Read task-list tool calls: they are the agent's own plan."""
        if not isinstance(tool_input, dict):
            return None
        if tool == "TaskUpdate":
            task_id = tool_input.get("taskId") or tool_input.get("task_id") or tool_input.get("id")
            status = {"in_progress": PhaseState.active, "completed": PhaseState.done,
                      "pending": PhaseState.todo}.get(tool_input.get("status"))
            if task_id and status:
                return [PhaseOp(id=str(task_id), name=tool_input.get("subject"), state=status)]
        if tool == "TodoWrite" and isinstance(tool_input.get("todos"), list):
            status_map = {"in_progress": PhaseState.active, "completed": PhaseState.done,
                          "pending": PhaseState.todo}
            phases = [
                Phase(id=str(item.get("id") or i), name=str(item.get("content") or f"Step {i + 1}"),
                      state=status_map.get(item.get("status"), PhaseState.todo))
                for i, item in enumerate(tool_input["todos"]) if isinstance(item, dict)
            ]
            return _Phases(phases)
        return None


@dataclass(slots=True)
class _Phases:
    phases: list[Phase]


HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest",
    "Notification", "Elicitation", "Stop", "StopFailure", "SubagentStart", "SubagentStop",
    "TaskCreated", "TaskCompleted", "SessionEnd",
)


def hooks_settings(url: str, *, with_token: bool) -> dict[str, Any]:
    """The ``hooks`` block for Claude Code's settings.json."""
    handler: dict[str, Any] = {"type": "http", "url": url, "timeout": 5}
    if with_token:
        handler["headers"] = {"Authorization": "Bearer $FLIGHTDECK_INGEST_TOKEN"}
        handler["allowedEnvVars"] = ["FLIGHTDECK_INGEST_TOKEN"]
    return {"hooks": {event: [{"hooks": [dict(handler)]}] for event in HOOK_EVENTS}}
