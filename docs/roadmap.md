# Roadmap

## Phase 1: agents and providers

### Done

- [x] Domain model, patch merge, alerts, usage summary
- [x] Storage on SQLAlchemy async (SQLite; PostgreSQL via URL)
- [x] REST API, SSE stream, ingest and report endpoints, bearer token for writes
- [x] Connector interface, entry-point registry, pull runner with backoff
- [x] Claude Code connector: transcripts + HTTP hooks, phases from the task list
- [x] Anthropic usage and cost connector
- [x] Moonshot balance and usage connector
- [x] Demo connector
- [x] MCP server with `report_progress`
- [x] CLI: `serve`, `mcp`, `hooks claude-code`
- [x] Frontend v1 per `docs/design.md`: React 19 + TypeScript + Vite 6, PWA
      manifest, SSE live updates, agent cards, provider panel, event feed,
      command palette, mobile layout
- [x] Tests (24), ruff, full-stack CI workflow (Python + Web), multi-stage
      Dockerfile, docker-compose, ADR 018 spec

### Next (Daily-Driver Real Agents — Iteration 2)

- [ ] Implement ADR 018: typed `RunPanel` / `PanelPatch`, slide-over Per-Agent
      Panel drawer with graphs, subtasks, interactive dialog reply & new-tab
      artifact serving (`/api/runs/{id}/artifacts/{aid}`)
- [ ] Bidirectional agent communication: `directives` queue, hook context
      injection (Antigravity + Claude Code), upgraded MCP (`report_progress` +
      `ask_human`), unified `flightdeck hook <harness>` CLI bridge & rule
      installer
- [ ] Real harnesses: **Antigravity (`agy`)**, **Codex CLI**, **Gemini CLI**
- [ ] **Google Gemini** provider usage/cost (hybrid local transcripts + pricing
      / optional Cloud Monitoring)
- [ ] Generate TypeScript types from `/openapi.json` & add frontend tests
- [ ] Verify Anthropic and Moonshot connectors against live keys & verify local
      laptop + Tailscale mobile PWA experience

### Later in phase 1

- [ ] Exporter / forward mode: run local connectors and push to a remote hub
- [ ] Build and verify the multi-stage Docker image and compose stack
- [ ] Alembic migrations once the schema settles
- [ ] Cloud Claude Code sessions (claude.ai/code)
- [ ] More harnesses & providers: OpenCode, OpenAI, OpenRouter, Ollama
- [ ] UI localization (Russian, etc. — deferred per ADR 017)
- [ ] Notifications (web push) for waiting/failed runs
- [ ] A Rust single-binary collector, if distributing the Python one is a pain

## Phase 2: personal planning

- [ ] Calendar and today's plan (Google Calendar)
- [ ] Personal checklists and TODO
- [ ] Training tracking
- [ ] Job-search pipeline
