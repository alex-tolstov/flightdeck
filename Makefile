.PHONY: setup test lint web-install web-build web-dev check serve serve-tailscale hooks-claude

CONFIG ?= config.yaml

setup:
	uv sync --all-extras
	cd web && npm ci

test:
	uv run pytest -q

lint:
	uv run ruff check src tests

web-install:
	cd web && npm ci

web-build:
	cd web && npm run build

web-dev:
	cd web && npm run dev

check: lint test web-build

serve:
	@if [ ! -d web/dist ]; then $(MAKE) web-build; fi
	uv run flightdeck serve -c $(CONFIG)

serve-tailscale:
	@./scripts/serve-tailscale.sh $(CONFIG)

hooks-claude:
	uv run flightdeck hooks claude-code
