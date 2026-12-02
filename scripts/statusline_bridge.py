#!/usr/bin/env python3
"""Ultra-fast, stdlib-only, fail-open statusLine -> Flightdeck quota bridge.

Claude Code and Antigravity CLI pipe live session + rate-limit JSON to a
configured ``statusLine`` command on stdin. This bridge tees that payload to
``POST /api/hooks/<harness>/statusline`` (strict 250 ms timeout, fail-open)
and either forwards stdin to a wrapped user statusline command or emits a
compact default line.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.request
from typing import Any


def _post_statusline(harness: str, payload: dict[str, Any]) -> None:
    base = os.environ.get("FLIGHTDECK_URL", "http://127.0.0.1:8787").rstrip("/")
    token = os.environ.get("FLIGHTDECK_INGEST_TOKEN")
    timeout = float(os.environ.get("FLIGHTDECK_STATUSLINE_TIMEOUT", "0.25"))
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base}/api/hooks/{harness}/statusline",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            pass
    except Exception:
        pass


def _format_claude_default(payload: dict[str, Any]) -> str:
    parts: list[str] = []
    model = payload.get("model")
    if isinstance(model, dict) and isinstance(model.get("display_name"), str):
        parts.append(model["display_name"])
    ctx = payload.get("context_window")
    if isinstance(ctx, dict) and isinstance(ctx.get("used_percentage"), (int, float)):
        parts.append(f"ctx {ctx['used_percentage']:.0f}%")
    rl = payload.get("rate_limits")
    if isinstance(rl, dict):
        for key, label in (("five_hour", "5h"), ("seven_day", "7d"), ("seven_day_fable", "fable")):
            bucket = rl.get(key)
            if isinstance(bucket, dict) and isinstance(bucket.get("used_percentage"), (int, float)):
                rem = max(0.0, min(100.0, 100.0 - float(bucket["used_percentage"])))
                parts.append(f"{label} {rem:.0f}% left")
    return " · ".join(parts)


def main() -> None:
    args = sys.argv[1:]
    harness = args[0] if args else "claude-code"
    wrap_cmd: str | None = None
    if "--wrap-b64" in args:
        idx = args.index("--wrap-b64")
        if idx + 1 < len(args):
            try:
                wrap_cmd = base64.b64decode(args[idx + 1]).decode("utf-8")
            except Exception:
                wrap_cmd = None

    raw = sys.stdin.read()
    payload: dict[str, Any] | None = None
    if raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = None

    if payload is not None:
        _post_statusline(harness, payload)

    if wrap_cmd:
        try:
            res = subprocess.run(wrap_cmd, shell=True, input=raw, text=True, check=False)
            sys.exit(res.returncode)
        except Exception:
            return

    if harness == "claude-code" and payload is not None:
        line = _format_claude_default(payload)
        if line:
            print(line)


if __name__ == "__main__":
    main()
