#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BRIDGE="${ROOT_DIR}/scripts/hook_bridge.py"

cat <<EOF
=== Flightdeck Global Live Agent Setup (Covers ALL Projects on This Mac) ===

1) Remove old demo data (one-time):
   ${ROOT_DIR}/.venv/bin/flightdeck purge -c ${ROOT_DIR}/config.yaml --source demo

2) Claude Code — Global HTTP hooks (merge into ~/.claude/settings.json):
   ${ROOT_DIR}/.venv/bin/flightdeck hooks claude-code

3) Claude Code — Global MCP server (available in every repo, including via 'claude --resume'):
   claude mcp add -s user flightdeck -- ${ROOT_DIR}/.venv/bin/flightdeck mcp

4) Antigravity — Global hooks (merge into ~/.gemini/config/hooks.json):
   ${ROOT_DIR}/.venv/bin/flightdeck hooks antigravity --command "python3 ${BRIDGE} antigravity"

5) Antigravity — Global reporting rule (applies to every workspace):
   mkdir -p ~/.gemini/config/rules
   ${ROOT_DIR}/.venv/bin/flightdeck setup-agents > ~/.gemini/config/rules/flightdeck.md

6) Codex CLI — Global hooks (~/.codex/hooks.json):
   ${ROOT_DIR}/.venv/bin/flightdeck hooks codex --command "python3 ${BRIDGE} codex"

7) Gemini CLI — Global hooks (~/.gemini/settings.json):
   ${ROOT_DIR}/.venv/bin/flightdeck hooks gemini-cli --command "python3 ${BRIDGE} gemini-cli"

8) Start Flightdeck:
   ${ROOT_DIR}/scripts/run_backend.sh
EOF
