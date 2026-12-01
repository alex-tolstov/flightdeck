# Agent progress protocol

Harnesses do not report phases or an ETA by themselves. Flightdeck gets them
in three ways, from most to least automatic.

## 1. Claude Code task list (automatic)

With the hooks installed, Claude Code's own task list becomes the run's
phases: `TaskCreated` adds a phase, `TaskUpdate` to `in_progress` starts one,
`TaskCompleted` finishes it. `TodoWrite` lists are read too. Nothing for the
agent to do.

## 2. The `report_progress` MCP tool (any MCP-capable agent)

```bash
claude mcp add flightdeck -- uv --directory /path/to/flightdeck run flightdeck mcp
```

The server tells the agent to send its plan once and update it as it goes.
Arguments, all optional:

| argument | meaning |
|---|---|
| `phases` | the full plan, as short names, in order |
| `phase` | the phase starting now; earlier phases count as done |
| `complete_phase` | a phase that just finished |
| `failed_phase` | a phase that failed; marks the run failed |
| `eta_minutes` | minutes left for the whole task |
| `message` | one short line on what is happening |

The MCP server does not know which run it belongs to. It sends its working
directory and the hub attaches the report to the most recently updated active
run in that directory. Set `FLIGHTDECK_RUN_ID` in the server's environment to
pin it to one run. If no run matches, the hub creates one.

Environment: `FLIGHTDECK_URL` (default `http://127.0.0.1:8787`),
`FLIGHTDECK_INGEST_TOKEN`, `FLIGHTDECK_RUN_ID`, `FLIGHTDECK_HARNESS`,
`FLIGHTDECK_CWD`.

## 3. HTTP: POST /api/report

The same document as the MCP tool, plus `run_id`, `cwd`, `harness`, `title`,
`state` and `eta` (an absolute time). Useful from scripts, CI jobs and
harnesses without MCP.

```json
{"cwd": "/home/me/code/app",
 "phases": ["Analyse", "Migrate", "Verify"],
 "phase": "Migrate",
 "eta_minutes": 25,
 "message": "Moving partition 3 of 8"}
```

## When there is no ETA

If a run has phases with timestamps but no ETA, the API returns
`eta_estimated`: the average duration of finished phases times the phases
left, minus the time already spent on the current one.

## 4. Rich Per-Agent Panels (ADR 018)

In addition to phases and ETA, agents can populate their slide-over Per-Agent
Panel by including a `panel` patch in `POST /api/report` or `report_progress`.
Fields omitted from `panel` are left untouched on the stored run:

| block | purpose |
|---|---|
| `summary` | compact status recap (a few lines) |
| `metrics` | KPI strip (`label`, `value`, `tone`: `neutral` / `ok` / `caution` / `warning`) |
| `checklist` | subtasks (`id`, `text`, `done`, optional `detail`), drives `subtasks_done` / `subtasks_total` |
| `charts` | lightweight SVG series (`bar` / `sparkline` / `progress`) in addition to automatic phase-duration and token-mix graphs |
| `artifacts` | clickable `url` or local `file` references opened in a separate browser tab via `/api/runs/{id}/artifacts/{aid}` |
| `dialog` | structured confirm / choice / free-text question rendered when waiting on the human |

## 5. Interactive Dialogs (`ask_human` MCP tool)

For simple decisions that can be answered with a button click or a short text
reply (including from a phone over Tailscale), `flightdeck mcp` exposes
`ask_human(prompt, kind, options, timeout_seconds)`. It marks the run
`waiting`, attaches `panel.dialog`, lights up the annunciator panel, and
long-polls until the user responds via `POST /api/runs/{id}/reply` (or times
out gracefully).

## 6. Hub → Agent Directives ("Ask for status")

When the user clicks **Ask status** or sends a note/reply from the UI, the hub
enqueues a directive (`POST /api/runs/{id}/directives`) with a short TTL. The
directive is atomically claimed via `POST /api/runs/{id}/directives/claim` and
delivered to the running agent through:

* **Antigravity hooks** (`PreInvocation` / `SessionStart`): returned as
  `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}`.
* **Claude Code hooks** (`PostToolUse` / `UserPromptSubmit` / `SessionStart`):
  returned as `{"hookSpecificOutput": {"hookEventName": "...", "additionalContext": "..."}}`.
* **MCP responses**: appended to the return text of `report_progress`.
