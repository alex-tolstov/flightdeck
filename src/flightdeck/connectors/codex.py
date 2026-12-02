"""OpenAI Codex CLI: local rollout JSONL transcripts (pull) and hooks (push).

Pull: tails ``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`` defensively for
session metadata, model token usage, recent actions, and heuristic state.

Push: receives lifecycle hook events from ``~/.codex/hooks.json`` via
``scripts/hook_bridge.py codex`` (or ``flightdeck hook codex``) at
``POST /api/hooks/codex/hook``.
"""

from __future__ import annotations

import json
import os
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
    IngestBatch,
    Location,
    ModelUse,
    PanelMetric,
    PanelPatch,
    RunPatch,
    RunState,
    Usage,
    utcnow,
)
from flightdeck.pricing import estimate_models_cost_usd, estimate_tokens_cost_usd
from flightdeck.providers import infer_provider

HARNESS = "Codex CLI"


def _first_line(text: str, limit: int = 140) -> str:
    line = text.strip().splitlines()[0] if text.strip() else ""
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


@dataclass
class _CodexSession:
    session_id: str
    cwd: str | None = None
    branch: str | None = None
    title: str | None = None
    model: str | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    last_message: str | None = None
    turns: int = 0
    tool_calls: int = 0
    models: dict[str, ModelUse] = field(default_factory=dict)
    hourly: dict[tuple[str, datetime], list[int]] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)
    dirty: bool = True


@dataclass
class _FileCursor:
    offset: int = 0
    remainder: bytes = b""
    session_id: str | None = None


class CodexTranscriptParser:
    """Defensive incremental parser for Codex CLI rollout JSONL transcripts."""

    def __init__(self, model_providers: dict[str, str] | None = None) -> None:
        self.sessions: dict[str, _CodexSession] = {}
        self.dirty_hours: set[tuple[str, str, datetime]] = set()
        self._model_providers = model_providers

    def feed_line(self, raw: str, *, fallback_id: str) -> str:
        try:
            entry = json.loads(raw)
        except json.JSONDecodeError:
            return fallback_id
        if not isinstance(entry, dict):
            return fallback_id

        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else entry
        sid = (
            entry.get("session_id")
            or payload.get("session_id")
            or (payload.get("id") if entry.get("type") == "session_meta" else None)
            or fallback_id
        )
        if not isinstance(sid, str) or not sid:
            sid = fallback_id

        s = self.sessions.get(sid)
        if s is None:
            s = self.sessions[sid] = _CodexSession(session_id=sid)
        s.dirty = True

        ts = _parse_ts(entry.get("timestamp") or payload.get("timestamp"))
        if ts:
            s.first_ts = min(s.first_ts or ts, ts)
            s.last_ts = max(s.last_ts or ts, ts)

        cwd = payload.get("cwd") or entry.get("cwd")
        if isinstance(cwd, str) and cwd:
            s.cwd = cwd
        git = payload.get("git")
        if isinstance(git, dict) and isinstance(git.get("branch"), str):
            s.branch = git["branch"]

        model = payload.get("model") or entry.get("model")
        if isinstance(model, str) and model:
            s.model = model

        kind = str(entry.get("type") or "")
        p_type = str(payload.get("type") or "")

        # User / assistant messages
        if p_type == "user_message" or (kind == "response_item" and payload.get("role") == "user"):
            text = _extract_text(payload)
            if text:
                s.title = s.title or _first_line(text, 80)
                s.log.append(f"> {_first_line(text)}")
                s.turns += 1
        elif p_type == "agent_message" or (
            kind == "response_item" and payload.get("role") == "assistant"
        ):
            text = _extract_text(payload)
            if text:
                line = _first_line(text)
                s.last_message = line
                s.log.append(line)
        elif p_type in ("function_call", "local_shell_call", "custom_tool_call"):
            name = str(payload.get("name") or p_type)
            s.tool_calls += 1
            s.last_message = f"{name}"
            s.log.append(f"→ {name}")

        # Token usage events (token_count or usage dict)
        usage = None
        if p_type == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                usage = info.get("last_token_usage") or info.get("total_token_usage")
        elif isinstance(payload.get("usage"), dict):
            usage = payload["usage"]

        if isinstance(usage, dict):
            m_name = s.model or "codex"
            inp = int(usage.get("input_tokens") or 0)
            out = int(usage.get("output_tokens") or 0)
            cached = int(usage.get("cached_input_tokens") or usage.get("cache_read_tokens") or 0)
            if inp or out or cached:
                use = s.models.get(m_name)
                if use is None:
                    use = s.models[m_name] = ModelUse(
                        model=m_name,
                        role="main",
                        provider=infer_provider(m_name, self._model_providers) or "openai",
                    )
                use.input_tokens += max(inp - cached, 0)
                use.cache_read_tokens += cached
                use.output_tokens += out
                if ts:
                    hour = ts.replace(minute=0, second=0, microsecond=0)
                    bucket = s.hourly.setdefault((m_name, hour), [0, 0, 0, 0, 0])
                    bucket[0] += max(inp - cached, 0)
                    bucket[1] += out
                    bucket[2] += cached
                    bucket[4] += 1
                    self.dirty_hours.add((s.session_id, m_name, hour))

        s.log = s.log[-12:]
        return sid


def _extract_text(payload: dict[str, Any]) -> str:
    for key in ("message", "text"):
        if isinstance(payload.get(key), str) and payload[key].strip():
            return payload[key].strip()
    content = payload.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("text")
        ]
        return "\n".join(parts).strip()
    return ""


class CodexConnector(Connector):
    """Options:

    ``sessions_dir``    where rollout JSONL files live (default ``~/.codex/sessions``)
    ``lookback_hours``  read files modified within this window (default 48)
    ``active_seconds``  recently written counts as working (default 90)
    ``idle_hours``      idle beyond this counts as done (default 6)
    ``emit_usage``      report hourly OpenAI/Codex token usage (default true)
    ``host``            machine label (default: hostname)
    """

    type = "codex"
    default_interval = 5.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.sessions_dir = Path(
            os.path.expanduser(self.option("sessions_dir", "~/.codex/sessions"))
        )
        self.lookback = timedelta(hours=float(self.option("lookback_hours", 48)))
        self.active_window = timedelta(seconds=float(self.option("active_seconds", 90)))
        self.idle_window = timedelta(hours=float(self.option("idle_hours", 6)))
        self.emit_usage = bool(self.option("emit_usage", True))
        self.estimate_cost = bool(self.option("estimate_cost", False))
        self.host = self.option("host") or socket.gethostname()
        self.parser = CodexTranscriptParser(self.option("model_providers"))
        self._cursors: dict[Path, _FileCursor] = {}
        self._hook_seen: dict[str, datetime] = {}
        self._last_state: dict[str, RunState] = {}

    def run_id(self, session_id: str) -> str:
        return f"{self.name}:{session_id}"

    async def poll(self) -> IngestBatch:
        self._read_new_lines()
        return self._collect(now=utcnow())

    def _read_new_lines(self) -> None:
        if not self.sessions_dir.is_dir():
            return
        cutoff = (utcnow() - self.lookback).timestamp()
        for path in self.sessions_dir.rglob("rollout-*.jsonl"):
            try:
                stat = path.stat()
            except OSError:
                continue
            cursor = self._cursors.get(path)
            if cursor is None:
                if stat.st_mtime < cutoff:
                    continue
                cursor = self._cursors[path] = _FileCursor()
            if stat.st_size < cursor.offset:
                cursor.offset, cursor.remainder = 0, b""
            if stat.st_size == cursor.offset:
                continue
            with path.open("rb") as fh:
                fh.seek(cursor.offset)
                chunk = fh.read()
            cursor.offset += len(chunk)
            data = cursor.remainder + chunk
            lines = data.split(b"\n")
            cursor.remainder = lines.pop()
            fallback_id = cursor.session_id or path.stem
            for line in lines:
                if line.strip():
                    resolved_sid = self.parser.feed_line(
                        line.decode("utf-8", errors="replace"), fallback_id=fallback_id
                    )
                    if resolved_sid != path.stem:
                        cursor.session_id = fallback_id = resolved_sid

    def _heuristic_state(self, s: _CodexSession, now: datetime) -> RunState:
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
            metrics = [
                m
                for m in (
                    PanelMetric(label="Turns", value=str(s.turns)) if s.turns else None,
                    PanelMetric(label="Tools", value=str(s.tool_calls)) if s.tool_calls else None,
                )
                if m is not None
            ]
            patch: dict[str, Any] = {
                "id": self.run_id(s.session_id),
                "source": self.name,
                "harness": HARNESS,
                "title": s.title or s.session_id[:16],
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
            if s.first_ts:
                patch["started_at"] = s.first_ts
            if state is not None:
                patch["state"] = state
                self._last_state[s.session_id] = state
            if not hooked and s.last_message:
                patch["message"] = s.last_message
            if metrics:
                patch["panel"] = PanelPatch(metrics=metrics)
            batch.runs.append(RunPatch(**patch))

        if self.emit_usage and self.parser.dirty_hours:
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
                batch.usage.append(
                    Usage(
                        provider=infer_provider(model, self.option("model_providers")) or "openai",
                        model=model,
                        bucket_start=hour,
                        bucket_width="1h",
                        source=self.name,
                        input_tokens=inp,
                        output_tokens=out,
                        cache_read_tokens=cr,
                        cache_write_tokens=cw,
                        requests=req,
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
                        ),
                    )
                )
        return batch

    def router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/hook", summary="Codex CLI lifecycle hook receiver")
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
                    return {"additionalContext": format_directives_for_agent(directives)}
            return {}

        return router

    def handle_hook(self, payload: dict[str, Any], now: datetime | None = None) -> IngestBatch:
        now = now or utcnow()
        sid = payload.get("session_id")
        event = payload.get("hook_event_name")
        if not isinstance(sid, str) or not isinstance(event, str):
            return IngestBatch()
        self._hook_seen[sid] = now
        cwd = payload.get("cwd")
        patch: dict[str, Any] = {
            "id": self.run_id(sid),
            "source": self.name,
            "harness": HARNESS,
            "location": Location.local,
            "host": self.host,
            "updated_at": now,
        }
        if isinstance(cwd, str) and cwd:
            patch["cwd"] = cwd
            patch["project"] = Path(cwd).name
        match event:
            case "SessionStart":
                patch["state"] = RunState.working
                patch["message"] = "Codex session started"
            case "UserPromptSubmit":
                patch["state"] = RunState.working
                if isinstance(payload.get("prompt"), str):
                    patch["message"] = _first_line(payload["prompt"])
            case "PreToolUse" | "PostToolUse":
                patch["state"] = RunState.working
                tool = str(payload.get("tool_name") or "tool")
                patch["message"] = f"Running {tool}"
            case "Stop":
                patch["state"] = RunState.review
                patch["message"] = "Turn finished — ready for review"
            case "SessionEnd":
                patch["state"] = RunState.done
                patch["message"] = "Codex session ended"
                self._hook_seen.pop(sid, None)
            case _:
                patch["state"] = RunState.working
        return IngestBatch(runs=[RunPatch(**patch)])


def hooks_settings(command: str = "flightdeck hook codex") -> dict[str, Any]:
    """Generate the ``hooks`` block for Codex CLI (~/.codex/hooks.json)."""
    handler = {"type": "command", "command": command, "timeout": 5}
    events = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd")
    return {"hooks": {ev: [{"hooks": [dict(handler)]}] for ev in events}}
