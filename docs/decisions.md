# Decisions

A log of the decisions made while starting the project, with the reasoning
and the alternatives considered. Newest last. To change one, add a new entry
that supersedes it instead of editing history.

Status: **accepted** (in force), **planned** (agreed direction, not built),
**superseded**.

---

## 001. Build our own, on top of existing tools where they fit (accepted)

**Context.** The goal is one "command center" screen: agent session status,
what needs attention, progress, and provider usage. Existing tools cover
slices: Claude Code's built-in agent view (`claude agents`, terminal only,
Claude Code only), community dashboards for Claude Code sessions (claudectl,
ccboard, CCDash and similar, all Claude Code only), Vibe Kanban (an agent
kanban board, whose company shut down in April 2026; community maintained
since), homelab dashboards (Homepage, Glance, Homarr; no agent awareness).
None combines multi-harness agent status, provider billing and a web/mobile UI.

**Decision.** Build a small hub with pluggable connectors. Reuse what exists
where it already solves a slice (Claude Code hooks, provider usage APIs, MCP)
instead of re-implementing it.

## 002. Architecture: agents/connectors feed a hub (accepted)

**Context.** Priority 1 is running locally and viewing in a browser. It must
later be hostable with a web UI reachable from a phone, and pull data from
many places, including cloud agent sessions.

**Decision.** Copy the Datadog agent model. Connectors collect where the data
lives and send normalised batches; the hub merges, stores, derives alerts and
serves REST + SSE. Locally everything is one process. Hosted, the hub moves to
a server and local collection pushes to it over HTTP (`/api/ingest`), with the
same code and a different transport.

**Consequence.** The ingest JSON schema (`IngestBatch`) is a public contract.

## 003. Backend: Python 3.14 + FastAPI (accepted)

**Alternatives.** TypeScript (Bun/Node + Hono, one language with the
frontend); Rust.

**Why Python.** The author's preference. The workload is I/O-bound with one
user and a few events per second, so raw speed is irrelevant. Connectors are
the main extension point of an open source project, and Python lowers the bar
for contributors. Official SDKs exist for Anthropic and MCP; Moonshot is
OpenAI-compatible; Google APIs (phase 2) are most mature in Python. The data
model will keep changing, which is cheap in Python.

**Why not Rust.** Speed is not needed, plugins are harder (dylib/WASM/rebuild),
iteration is slower while the shape changes, and some SDKs are unofficial.
Rust's real advantage, a single static binary, matters for a future
standalone collector, not for the hub. Because the hub/collector protocol is
plain HTTP + JSON, a Rust collector can be written later without touching the
hub.

## 004. One normalised model, sources send patches (accepted)

**Decision.** Four stored entities: `Run`, `Event`, `Usage`, `Balance`;
`Alert` is derived. Sources send `RunPatch`es with only the fields they know;
the hub merges them (`merge.py`).

**Why.** Several sources describe the same run: the Claude Code transcript
scanner knows tokens and branch, the hooks know state, an agent's
`report_progress` knows the plan. Patches let each stay small and
independent. A new source maps into these entities and the UI does not change.

## 005. Storage: SQLAlchemy async; SQLite locally, PostgreSQL hosted (accepted)

**Decision.** Runs stored as JSON documents plus a few indexed columns
(source, state, updated_at). Usage and events as normal rows. Schema is
created on start; Alembic is added once the schema settles.

**Why.** Zero setup locally; a URL change to go hosted. Document storage keeps
run-shape changes migration-free while the model is young. ClickHouse
was considered and rejected as overkill for this volume.

## 006. Live updates: REST + Server-Sent Events (accepted)

**Why not WebSocket.** Updates flow one way (hub to browser). SSE is simpler,
works through proxies, reconnects by itself and behaves well on mobile. Each
subscriber has a bounded queue; slow clients lose old messages rather than
slowing the hub, and the UI refetches REST state after reconnecting.

## 007. Security: no user accounts; bind localhost; token for writes (accepted)

**Decision.** Default bind 127.0.0.1. Writes require a bearer `ingest_token`
when set. Reads are open. Remote access goes through Tailscale (phone to
laptop without any hosting) or, when hosted, Cloudflare Access / Tailscale
Funnel / a reverse proxy with auth.

**Why.** A single-user tool should not grow its own auth system. Revisit if
multi-user use appears.

## 008. Connectors as plugins, plus a language-neutral exporter protocol (accepted)

**Decision.** In-process connectors are Python classes registered under the
`flightdeck.connectors` entry point group (pull: `poll()`, push: `router()`).
Out-of-process sources in any language POST `IngestBatch` JSON to
`/api/ingest`, like Prometheus exporters.

**Why.** Python plugins are easiest for most contributors; the HTTP protocol
removes any language lock-in and covers remote machines.

## 009. Not tied to one model vendor (accepted)

**Decision.** Runs record the harness (Claude Code, OpenCode, Codex, ...) and a
list of models with role and provider. The provider is inferred from the model
id (`providers.py`), overridable per connector. A run may mix providers.

**Why.** Requirement from the start: open source, so not only Anthropic
models; the author uses Anthropic and Moonshot.

## 010. Agent phases and ETA: automatic first, protocol second (accepted)

**Context.** Harnesses do not report phases or ETA.

**Decision.** Three sources, most automatic first:
1. Claude Code hooks: its task list (`TaskCreated`, `TaskUpdate`,
   `TaskCompleted`, `TodoWrite`) becomes the run's phases.
2. An MCP server with one tool, `report_progress`, for any MCP-capable agent.
3. `POST /api/report` for scripts and other harnesses.

The MCP server cannot know its run id, so it sends its working directory and
the hub attaches the report to the most recent active run there
(`FLIGHTDECK_RUN_ID` pins it). Without an agent ETA, the API estimates one
from finished phase durations (`eta_estimated`).

## 011. Claude Code: transcripts and HTTP hooks together (accepted)

**Decision.** Pull: tail `~/.claude/projects/**/*.jsonl` (tokens per model and
role, cwd, branch, version, title, log tail; state by file age). Push: Claude
Code's `"type": "http"` hooks for exact state. Once a session sends a hook,
polling stops guessing its state.

**Why both.** Transcripts work with zero setup and give tokens; hooks give
correct state instantly. Either alone is incomplete.

## 012. Provider usage: per source, never summed (accepted)

**Decision.** The usage summary groups by provider, then source. A source
reporting several bucket widths for the same day contributes only its finest.

**Why.** Anthropic billing and local transcripts can count the same tokens. A
subscription-based Claude Code user has no API billing at all, so transcripts
are their only source; an API user has both.

## 013. Anthropic: tokens from the legacy endpoint, cost from analytics (accepted)

**Decision.** Tokens from `GET /v1/organizations/usage_report/messages`
(legacy, data within ~5 minutes). Cost from the beta
`GET /v1/organizations/analytics/cost` (refreshes within hours). Optional
`monthly_limit_usd` in config produces a spend gauge from month-to-date cost.

**Why.** A live dashboard needs fresh tokens; the newer analytics API is
recommended for new integrations but lags hours. Revisit when the legacy
endpoint is retired.

## 014. Moonshot: balance always, usage with an admin key (accepted)

Balance from `GET /v1/users/me/balance` (user key). Usage from the Admin API
`GET /v1/admin/organizations/usage/completions` (admin key, `billing:read`).
Default base URL `https://api.moonshot.ai` (platform.kimi.ai); the China
platform uses `.cn` and CNY.

## 015. Frontend: React + Vite, PWA from day one (accepted)

**Decision.** A separate `web/` app (React 19 + TypeScript + Vite 6) built to
static files that the hub serves (`server.web_dir`). PWA manifest so the phone
can install it. Zero external UI or charting library dependencies — custom dark
cockpit CSS and lightweight SVG charts keep the bundle small (~80 KB gzipped)
and faithful to `docs/design.md`. Types will be generated from the hub's OpenAPI
schema.

## 016. Scope: phase 1 is agents and providers; personal planning is phase 2 (accepted)

**Decision.** Calendar, daily plan, personal checklists/TODO, training and
job-search tracking were in the first mockup and moved to phase 2.

**Why.** Keep the first delivery focused on what the author uses daily: agent
sessions and provider usage.

## 017. Language and naming (accepted)

Code, API, docs and event texts are English (open source). UI strings are
English-first; localization (Russian, etc.) is deferred until core daily-driver
workflows settle. "Flightdeck" is the project name and MIT the license.

## 018. Per-agent panels, bidirectional communication, and artifact tabs (accepted)

**Context.** Passive transcripts and hooks show basic telemetry (state, tokens,
tool calls), while cooperative agents can report rich structured progress
(subtasks, test metrics, graphs, artifact links, and questions waiting on the
human). Users also need a way to ask a running agent for a fresh status update
and answer simple agent prompts directly from the dashboard (desktop or phone
over Tailscale).

**Decision.**

1. **Layout & grouping.** Keep the cockpit grid visible alongside a slide-over
   Per-Agent Panel drawer (full-screen sheet on mobile). Default grid ordering
   is by urgency (`waiting`/`failed` first), with a toggle to group by project
   or harness.
2. **Typed `RunPanel` & partial `PanelPatch`.** Extend `Run` (stored as JSON in
   `RunRow.doc`, requiring zero migration) with an optional `panel: RunPanel`
   containing strictly typed cockpit blocks: `summary`, `metrics` (KPI strip),
   `checklist` (feeding derived `subtasks_done`/`subtasks_total`), `charts`
   (pure SVG bar/sparkline/progress series alongside automatic phase-duration
   and token-mix graphs), `artifacts` (`url` or local `file` refs), and
   `dialog` (structured confirm/choice/text prompt). `PanelPatch` merges at the
   field level (`model_fields_set`) so independent sources never clobber each
   other's panel blocks. `run.updated` SSE frames publish `RunView` for full
   REST/SSE parity.
3. **Three-layer communication channel.**
   - *Layer 1 (Passive):* Transcript tailers plus a unified, fail-open CLI hook
     bridge (`flightdeck hook <harness>`, hard 350 ms timeout) for Antigravity,
     Gemini CLI, and Codex CLI alongside Claude Code's native HTTP hooks.
   - *Layer 2 (Cooperative):* Upgraded `flightdeck mcp` server (`report_progress`
     with `panel` blocks, plus a blocking `ask_human` tool that sets
     `state=waiting`, populates `panel.dialog`, and long-polls until the user
     clicks an option or types a reply) and an auto-installed reporting rule/skill.
   - *Layer 3 (Hub → Agent directives):* A persisted `directives` queue
     (`request_status`, `reply`, `note`) with TTL and coalescing, claimed
     atomically via `POST /api/runs/{id}/directives/claim` and delivered via
     native hook context injection (Antigravity `PreInvocation`
     `injectSteps.systemMessage`; Claude Code `hookSpecificOutput.additionalContext`)
     as well as piggybacked on MCP tool responses.
4. **Harness-scoped run matching.** Resolve progress reports by explicit
   `run_id` first (e.g. `antigravity:$ANTIGRAVITY_CONVERSATION_ID`), then
   `(cwd, harness)`, falling back to `cwd` alone only when `harness` is unset,
   preventing cross-contamination when running multiple harnesses in one repo.
5. **Local artifact tab serving.** Because browsers block `file://` links from
   HTTP pages (and phones over Tailscale cannot read laptop paths), serve
   registered `ArtifactRef(kind="file")` entries at
   `GET /api/runs/{run_id}/artifacts/{artifact_id}` so they open in a separate
   browser tab. Only files explicitly registered on a stored run, matching an
   extension allowlist and allowed root directories (`cwd`, Antigravity brain
   dir, configured `artifact_roots`), are served. Interactive scripts in
   registered local HTML artifacts are permitted so briefings/charts remain
   functional.
6. **UI write auth over Tailscale.** Interactive write actions from the browser
   (`Ask status`, `Reply`) send `Authorization: Bearer <ingest_token>` when
   configured; the UI prompts once for the token and stores it in
   `localStorage`.
