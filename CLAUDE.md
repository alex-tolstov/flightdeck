# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## What this is

Flightdeck is a self-hosted command center for AI agent sessions and model
provider usage: one screen showing every agent session (any harness, any
model, local or cloud), what needs the user's attention, progress (phases,
ETA), and tokens/cost per provider. Open source, MIT, working name.

Read first, in this order:

1. `docs/decisions.md`: why things are the way they are (ADR log). Do not
   reverse a decision silently; add a new entry that supersedes it.
2. `docs/architecture.md`: data flow, the model, merge rules.
3. `docs/design.md`: the UI spec derived from the approved mockup.
4. `docs/roadmap.md`: what is done, what is next, what is out of scope.
5. `docs/provider-apis.md`: verified facts about external APIs, with sources.

## Commands

```bash
uv sync --all-extras                       # install (Python 3.14, uv)
uv run pytest -q                           # tests (must stay green)
uv run ruff check src tests                # lint (must stay clean)
uv run flightdeck serve -c config.yaml     # run; API docs at /docs
uv run flightdeck hooks claude-code        # print Claude Code hook settings
uv run flightdeck mcp                      # MCP stdio server (report_progress)
```

For UI work without real sources, enable the `demo` connector in config.yaml.

## Layout

```
src/flightdeck/
  models.py        domain model: Run, RunPatch, Phase, ModelUse, Event, Usage, Balance, Alert
  merge.py         pure: apply_patch(run, patch) -> run
  hub.py           ingest (merge, store, publish), usage summary, overview, alerts
  alerts.py        pure: derive_alerts(...) + ConnectorStatus
  report.py        agent progress protocol: ProgressReport -> RunPatch
  views.py         RunView: API read model with derived fields (eta_estimated, ...)
  store.py         persistence (SQLAlchemy async)
  db.py            tables; UTCDateTime type
  bus.py           in-process pub/sub feeding SSE
  runner.py        builds connectors from config, runs pull loops with backoff
  config.py        YAML + ${ENV} expansion
  api/app.py       FastAPI app factory, all routes
  connectors/      base.py (interface), registry.py, claude_code.py, anthropic.py,
                   moonshot.py, demo.py
  mcp_server.py    report_progress MCP tool
  cli.py           serve | mcp | hooks
tests/             pytest; fixtures/projects/ holds a sample Claude Code transcript
docs/              see above; docs/design/mockup/ holds the mockup sources
```

## Invariants (tests cover most of these; keep them true)

* Sources send `RunPatch`es; only `merge.apply_patch` changes a stored run.
  Unset patch fields leave the run alone. `phases`/`models` replace lists;
  `phase_ops` change single phases.
* `Run.updated_at` never moves backwards (sources lag each other).
* Run ids are `<connector instance name>:<native id>`.
* Usage is never summed across sources (the same tokens can be seen by
  Anthropic billing and by local transcripts). Within one source the finest
  bucket width wins.
* Alerts are derived on read, never stored.
* A source discovering an old idle session must not flood the event feed.
* All datetimes are timezone-aware UTC (`UTCDateTime` handles SQLite).
* Write endpoints (`/api/ingest`, `/api/report`, connector routes) require the
  bearer `ingest_token` when one is configured; read endpoints stay open.
* Hook endpoints must answer fast with `{}` and never block the agent.
* The MCP tool must degrade gracefully when the hub is down (return a message,
  never raise).

## Conventions

* Python 3.14, full type hints, `from __future__ import annotations`.
* Code, API, logs, event texts: English. UI strings will be localized (the
  author's own UI language is Russian).
* Pure logic (merge, alerts, report, parsing) stays free of I/O so it is easy
  to unit test. Connectors take an injectable `httpx.AsyncClient`; tests use
  `httpx.MockTransport`, never the network.
* Connector failures raise `ConnectorError`; the runner handles backoff and
  marks the source unhealthy.
* New external API facts go into `docs/provider-apis.md` with a source URL
  and the date checked. Do not code against an undocumented field without a
  defensive default.
* Line length 100, ruff rules in pyproject.toml.

## Gotchas

* The Claude Code transcript format is internal and changes between versions.
  One API response is written as several JSONL lines that repeat the same
  `usage`: count each `message.id` once. Skip model `<synthetic>`.
* Hooks and transcript polling both update the same run. Once a session has
  sent a hook, polling stops guessing its state.
* Anthropic's analytics API refreshes within hours; the legacy usage endpoint
  within minutes. That is why tokens and cost come from different endpoints.
* MCP Python SDK 2.x renamed `FastMCP` to `MCPServer`; `mcp_server.py`
  supports both.
* The Dockerfile and docker-compose.yml have not been built or run yet.
* The Anthropic and Moonshot connectors are tested against mocks built from
  the docs, not against live keys yet.
