#!/usr/bin/env bash
set -euo pipefail

CONFIG="${1:-config.yaml}"

if ! command -v tailscale >/dev/null 2>&1; then
  echo "error: tailscale CLI not found in PATH" >&2
  exit 1
fi

TS_IP="$(tailscale ip -4 | head -n 1)"
if [[ -z "${TS_IP}" ]]; then
  echo "error: could not determine Tailscale IPv4 address (is Tailscale connected?)" >&2
  exit 1
fi

if [[ ! -d web/dist ]]; then
  echo "Building web frontend..."
  (cd web && npm run build)
fi

if [[ -z "${FLIGHTDECK_INGEST_TOKEN:-}" ]]; then
  echo "warning: FLIGHTDECK_INGEST_TOKEN is not set; set it before exposing write endpoints on Tailscale" >&2
fi

echo "Starting Flightdeck on Tailscale: http://${TS_IP}:8787"
exec uv run flightdeck serve -c "${CONFIG}" --host "${TS_IP}"
