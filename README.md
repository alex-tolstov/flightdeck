# Flightdeck

A self-hosted command center for AI coding agents. One screen shows every agent
session you run, wherever it runs and whatever model it uses: what each one is
doing, which ones are waiting for you, how far along they are, and what your
model providers are costing you.

> Status: active alpha. The hub, connectors, REST/SSE API, MCP server, and
> React/Vite PWA cockpit UI all run locally; Antigravity/Codex/Gemini CLI
> connectors and ADR 018 per-agent panels are underway.

## What it shows

* **Agent sessions** from any harness: Claude Code today (Antigravity, Codex
  CLI, and Gemini CLI next), plus anything else through `/api/ingest` or MCP.
  Per session: state (working, waiting for you, ready for review, failed, done),
  the current question or action, phases and progress, ETA, the models in use
  and their tokens, process details, the last lines of output.
* **An annunciator panel**: only what needs you lights up. A session waiting for
  a permission, a failed run, a run that went quiet, a spend limit nearly used, a
  low prepaid balance, a source that stopped answering.
* **Provider usage**: tokens and cost per provider and model. Built-in: Anthropic
  (platform.claude.com) and Moonshot / Kimi. Not tied to one vendor: a run can mix
  models from several providers, and adding a provider is one small class.
* **A live event feed** over server-sent events.

## Quick start

Requires Python 3.12+ (3.14 recommended), [uv](https://docs.astral.sh/uv/), and
Node.js 20+ (to build the web UI).

```bash
git clone https://github.com/alex-tolstov/flightdeck.git && cd flightdeck
uv sync --all-extras
make web-build                          # builds web/dist
cp config.example.yaml config.yaml      # enable claude_code, anthropic, moonshot
uv run flightdeck serve -c config.yaml  # UI at http://127.0.0.1:8787 · API at /docs
```

For phone access over Tailscale (without hosting anything), set
`FLIGHTDECK_INGEST_TOKEN` and run `make serve-tailscale` (or bind your Tailscale
IP in `config.yaml`).

To try the UI without real sources, enable the `demo` connector in `config.yaml`.

### One-command global agent setup (Claude Code, Antigravity, Codex, Gemini CLI)

To wire hooks, the MCP server (`report_progress` + `ask_human`), and the
reporting rule globally across **all** projects on your machine (with automatic
`.flightdeck.bak` backups):

```bash
./scripts/install_global_setup.sh --dry-run   # preview changes first
./scripts/install_global_setup.sh             # apply globally
./scripts/install_global_setup.sh --uninstall # revert Flightdeck entries cleanly
```

For an already-running Claude Code session, run `claude --resume` after
installing so it picks up the new hooks and MCP server without losing context.

### Live Claude Code status (manual)

Transcripts alone give tokens, models and a rough state. For exact state
(permission prompts, end of turn, failures) and for phases taken from Claude
Code's own task list, install the HTTP hooks:

```bash
uv run flightdeck hooks claude-code > /tmp/flightdeck-hooks.json
# merge the "hooks" block into ~/.claude/settings.json
```

### Phases and ETA from any agent

Register the MCP server with your agent; it adds one tool, `report_progress`:

```bash
claude mcp add flightdeck -- uv --directory /path/to/flightdeck run flightdeck mcp
```

Or call the HTTP API directly from a script or another harness:

```bash
curl -X POST localhost:8787/api/report -H 'content-type: application/json' \
  -d '{"cwd": "'$PWD'", "phases": ["Plan", "Build", "Test"], "phase": "Build", "eta_minutes": 20}'
```

See [docs/agent-protocol.md](docs/agent-protocol.md).

## Running it elsewhere

The hub is a single process with SQLite by default. Everything that differs
between "on my laptop" and "on a server" is configuration:

| | Local | Hosted |
|---|---|---|
| Bind | `127.0.0.1` | `0.0.0.0` behind a proxy, Tailscale or Cloudflare Access |
| Database | SQLite file | PostgreSQL (`pip install 'flightdeck[postgres]'`) |
| Writes | open on localhost | `ingest_token` required |
| Local sources | read directly | an exporter on each machine pushes to `/api/ingest` |

`docker compose up` runs the hosted shape with PostgreSQL. Reaching a hub on
your laptop from your phone only needs Tailscale; no hosting at all.

## Architecture

Sources → connectors → one normalised model (`Run`, `Event`, `Usage`,
`Balance`) → hub (merge, store, derive alerts) → REST + SSE → web UI.
See [docs/architecture.md](docs/architecture.md).

Connectors are plugins: Python classes registered through an entry point, or
any process in any language that POSTs JSON to `/api/ingest`. See
[docs/connectors.md](docs/connectors.md).

## Documentation

* [docs/decisions.md](docs/decisions.md): decisions and why (start here)
* [docs/architecture.md](docs/architecture.md): data flow and the model
* [docs/design.md](docs/design.md): UI spec from the approved mockup
* [docs/roadmap.md](docs/roadmap.md): done, next, later
* [docs/connectors.md](docs/connectors.md): writing a connector or exporter
* [docs/agent-protocol.md](docs/agent-protocol.md): phases and ETA from agents
* [docs/provider-apis.md](docs/provider-apis.md): external API facts, with sources
* [CLAUDE.md](CLAUDE.md): working on the code with Claude Code

## Development

```bash
uv sync --all-extras
uv run pytest
uv run ruff check src tests
```

## License

MIT
