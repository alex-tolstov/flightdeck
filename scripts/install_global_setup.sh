#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

if [[ ! -d .venv ]]; then
  echo "Installing Python dependencies with uv..."
  uv sync --all-extras
fi

# Safely patches global configs (~/.claude, ~/.gemini/config, plus ~/.codex & ~/.gemini if present)
# with automatic .flightdeck.bak backups. Pass --dry-run to preview or --uninstall to revert.
exec "${ROOT_DIR}/.venv/bin/flightdeck" install-global "$@"
