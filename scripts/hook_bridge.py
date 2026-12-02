#!/usr/bin/env python3
"""Ultra-fast, stdlib-only, fail-open stdin->HTTP hook bridge for Flightdeck.

Avoids heavy third-party imports so synchronous harness hooks (Antigravity,
Codex CLI, Gemini CLI) complete in ~35-50 ms and never stall the agent even
when the Flightdeck hub is offline.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> None:
    harness = sys.argv[1] if len(sys.argv) > 1 else "antigravity"
    raw = sys.stdin.read()
    if not raw.strip():
        print("{}")
        return
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            print("{}")
            return
    except json.JSONDecodeError:
        print("{}")
        return

    base = os.environ.get("FLIGHTDECK_URL", "http://127.0.0.1:8787").rstrip("/")
    token = os.environ.get("FLIGHTDECK_INGEST_TOKEN")
    timeout = float(os.environ.get("FLIGHTDECK_HOOK_TIMEOUT", "0.35"))

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        f"{base}/api/hooks/{harness}/hook",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                body = json.loads(resp.read().decode("utf-8"))
                if isinstance(body, dict):
                    print(json.dumps(body))
                    return
    except Exception:
        pass
    print("{}")


if __name__ == "__main__":
    main()
