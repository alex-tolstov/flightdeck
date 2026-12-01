#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

CONFIG="${FLIGHTDECK_CONFIG:-config.yaml}"

if [[ ! -d .venv ]]; then
  echo "Installing Python dependencies with uv..."
  uv sync --all-extras
fi

if [[ ! -f "${CONFIG}" && -f config.example.yaml ]]; then
  echo "Creating ${CONFIG} from config.example.yaml..."
  cp config.example.yaml "${CONFIG}"
fi

if [[ ! -d web/dist && -d web ]]; then
  echo "Building frontend bundle (web/dist)..."
  (cd web && ([[ -d node_modules ]] || npm ci) && npm run build)
fi

echo "Starting Flightdeck backend with ${CONFIG}..."
exec uv run flightdeck serve -c "${CONFIG}" "$@"
