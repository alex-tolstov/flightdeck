# Flightdeck Live Progress Reporting

When the `flightdeck` MCP server (`report_progress`, `ask_human`) is available:
- **Orchestrator only (subagents must NOT report):** Only the top-level main
  session should call `report_progress` or `ask_human`. Spawned subagents /
  workers are already tracked automatically via hooks — calling
  `report_progress` from a subagent corrupts the parent session's mission
  phases and run state.
- **Summarize the session name:** Always include a concise 3–6 word `title`
  describing the current goal (e.g. `"GPU develop pipeline Phase 2"`) and
  update `title` whenever the session moves to a new major goal.
- **Keep the 2-tier hierarchy distinct (never duplicate):**
  - `phases` = top-level **Mission Phases** for the overall task (e.g.
    `["Research", "Implement", "Verify", "Ship"]`). Send once at task start,
    then call `report_progress(phase="...")` as you enter each phase and
    `complete_phase="..."` when finished so Flightdeck records exact time spent
    per phase.
  - `checklist` = **Current Phase Steps** (fine-grained subtasks *inside* the
    active phase only — never copy `phases` into `checklist`).
- Only set `eta_minutes` when you have a realistic estimate; otherwise omit it.
- Report key `metrics` (e.g. test counts) and key `artifacts` (HTML/Markdown reports).
- If a `[Flightdeck]` status request appears in system context, call
  `report_progress` promptly with a fresh `title`, current phase, checklist,
  ETA, and blockers.
- For quick user decisions (button choices or confirmations) during autonomous
  work, you may call `ask_human(prompt, options)` so the user can respond from
  their Flightdeck dashboard or phone.
- Reporting is best-effort: never fail or stall a task if Flightdeck is offline.
