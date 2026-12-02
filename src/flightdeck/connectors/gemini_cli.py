"""Google Gemini CLI: local chat transcripts (pull) and hooks (push).

Pull: scans ``~/.gemini/tmp/<projectHash>/chats/*.json`` for active/recent
sessions and per-turn token counts (input, output, cached, thoughts, tool),
producing both agent runs and hourly ``google`` provider usage + estimated USD
cost.

Push: receives lifecycle hook events from ``~/.gemini/settings.json`` via
``scripts/hook_bridge.py gemini-cli`` (or ``flightdeck hook gemini-cli``) at
``POST /api/hooks/gemini-cli/hook``.
"""

from __future__ import annotations

import json
import os
import socket
from collections import defaultdict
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

HARNESS = "Gemini CLI"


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


def _extract_content(msg: dict[str, Any]) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts).strip()
    return ""


class GeminiCLIConnector(Connector):
    """Options:

    ``tmp_dir``         Gemini CLI session root (default ``~/.gemini/tmp``)
    ``lookback_hours``  read chat JSONs modified within this window (default 48)
    ``active_seconds``  recently updated counts as working (default 90)
    ``idle_hours``      idle beyond this counts as done (default 6)
    ``emit_usage``      emit hourly ``google`` usage buckets (default true)
    ``host``            machine label (default: hostname)
    """

    type = "gemini_cli"
    default_interval = 10.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.tmp_dir = Path(os.path.expanduser(self.option("tmp_dir", "~/.gemini/tmp")))
        self.lookback = timedelta(hours=float(self.option("lookback_hours", 48)))
        self.active_window = timedelta(seconds=float(self.option("active_seconds", 90)))
        self.idle_window = timedelta(hours=float(self.option("idle_hours", 6)))
        self.emit_usage = bool(self.option("emit_usage", True))
        self.estimate_cost = bool(self.option("estimate_cost", False))
        self.host = self.option("host") or socket.gethostname()
        self._mtimes: dict[Path, float] = {}
        self._hook_seen: dict[str, datetime] = {}

    def run_id(self, session_id: str) -> str:
        return f"{self.name}:{session_id}"

    async def poll(self) -> IngestBatch:
        return self._scan(now=utcnow())

    def _scan(self, *, now: datetime) -> IngestBatch:
        batch = IngestBatch()
        if not self.tmp_dir.is_dir():
            return batch
        cutoff = (now - self.lookback).timestamp()
        hourly_totals: dict[tuple[str, datetime], list[int]] = defaultdict(lambda: [0] * 5)

        for path in self.tmp_dir.glob("*/chats/*.json"):
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_mtime < cutoff:
                continue
            if self._mtimes.get(path) == stat.st_mtime:
                continue
            self._mtimes[path] = stat.st_mtime
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(data, dict):
                continue

            sid = str(data.get("sessionId") or path.stem)
            messages = data.get("messages")
            if not isinstance(messages, list):
                continue

            first_ts = _parse_ts(data.get("startTime"))
            last_ts = _parse_ts(data.get("lastUpdated")) or datetime.fromtimestamp(
                stat.st_mtime, tz=UTC
            )
            title: str | None = None
            last_message: str | None = None
            turns = 0
            tool_calls = 0
            log: list[str] = []
            models: dict[str, ModelUse] = {}

            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                mts = _parse_ts(msg.get("timestamp")) or last_ts
                if mts:
                    first_ts = min(first_ts or mts, mts)
                    last_ts = max(last_ts, mts)
                mtype = str(msg.get("type") or "")
                text = _extract_content(msg)
                if mtype == "user":
                    if text:
                        title = title or _first_line(text, 80)
                        log.append(f"> {_first_line(text)}")
                        turns += 1
                elif mtype in ("gemini", "assistant", "model"):
                    if text:
                        last_message = _first_line(text)
                        log.append(last_message)
                    tcalls = msg.get("toolCalls")
                    if isinstance(tcalls, list):
                        tool_calls += len(tcalls)
                        for tc in tcalls[-3:]:
                            if isinstance(tc, dict) and tc.get("name"):
                                log.append(f"→ {tc['name']}")
                    tokens = msg.get("tokens")
                    model_name = str(msg.get("model") or data.get("model") or "gemini")
                    if isinstance(tokens, dict):
                        inp = int(tokens.get("input") or 0)
                        out = int(tokens.get("output") or 0) + int(tokens.get("thoughts") or 0)
                        cached = int(tokens.get("cached") or 0)
                        if inp or out or cached:
                            use = models.get(model_name)
                            if use is None:
                                use = models[model_name] = ModelUse(
                                    model=model_name,
                                    role="main",
                                    provider=infer_provider(
                                        model_name, self.option("model_providers")
                                    )
                                    or "google",
                                )
                            use.input_tokens += inp
                            use.output_tokens += out
                            use.cache_read_tokens += cached
                            if self.emit_usage and mts:
                                hour = mts.replace(minute=0, second=0, microsecond=0)
                                acc = hourly_totals[(model_name, hour)]
                                acc[0] += inp
                                acc[1] += out
                                acc[2] += cached
                                acc[4] += 1

            hooked = sid in self._hook_seen
            age = now - last_ts
            state = None
            if not hooked:
                if age <= self.active_window:
                    state = RunState.working
                elif age >= self.idle_window:
                    state = RunState.done
                else:
                    state = RunState.review

            model_list = list(models.values())
            metrics = [
                m
                for m in (
                    PanelMetric(label="Turns", value=str(turns)) if turns else None,
                    PanelMetric(label="Tools", value=str(tool_calls)) if tool_calls else None,
                )
                if m is not None
            ]
            patch: dict[str, Any] = {
                "id": self.run_id(sid),
                "source": self.name,
                "harness": HARNESS,
                "title": title or sid[:16],
                "project": str(data.get("projectHash") or path.parent.parent.name)[:16],
                "location": Location.local,
                "host": self.host,
                "models": model_list,
                "cost_usd": estimate_models_cost_usd(model_list) if self.estimate_cost else None,
                "log_tail": log[-8:],
                "updated_at": last_ts,
            }
            if first_ts:
                patch["started_at"] = first_ts
            if state is not None:
                patch["state"] = state
            if not hooked and last_message:
                patch["message"] = last_message
            if metrics:
                patch["panel"] = PanelPatch(metrics=metrics)
            batch.runs.append(RunPatch(**patch))

        for (model, hour), (inp, out, cr, cw, req) in hourly_totals.items():
            batch.usage.append(
                Usage(
                    provider=infer_provider(model, self.option("model_providers")) or "google",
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

        @router.post("/hook", summary="Gemini CLI lifecycle hook receiver")
        async def hook(request: Request) -> dict[str, Any]:
            payload = await request.json()
            batch = self.handle_hook(payload)
            if batch:
                await self.emit(batch)
            sid = payload.get("session_id")
            event = payload.get("hook_event_name")
            hub = getattr(request.app.state, "hub", None)
            if hub and isinstance(sid, str) and event in ("SessionStart", "AfterTool"):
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
                patch["message"] = "Gemini CLI session started"
            case "BeforeTool" | "AfterTool":
                patch["state"] = RunState.working
                tool = str(payload.get("tool_name") or "tool")
                patch["message"] = f"Running {tool}"
            case "SessionEnd":
                patch["state"] = RunState.done
                patch["message"] = "Gemini CLI session ended"
                self._hook_seen.pop(sid, None)
            case _:
                patch["state"] = RunState.working
        return IngestBatch(runs=[RunPatch(**patch)])


def hooks_settings(command: str = "flightdeck hook gemini-cli") -> dict[str, Any]:
    """Generate the ``hooks`` block for Gemini CLI (~/.gemini/settings.json)."""
    handler = {"type": "command", "command": command, "timeout": 5}
    return {
        "hooks": {
            "SessionStart": [{"hooks": [dict(handler)]}],
            "BeforeTool": [{"matcher": "*", "hooks": [dict(handler)]}],
            "AfterTool": [{"matcher": "*", "hooks": [dict(handler)]}],
            "SessionEnd": [{"hooks": [dict(handler)]}],
        }
    }
