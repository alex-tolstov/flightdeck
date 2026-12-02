# Flightdeck Live Progress Reporting

When the `flightdeck` MCP server (`report_progress`, `ask_human`) is available:
- **Keep the 2-tier hierarchy crystal clear:**
  - `phases` = top-level **Mission Phases** for the overall task (e.g.
    `["Research", "Implement", "Verify", "Ship"]`). Send once at task start,
    then call `report_progress(phase="...")` as you enter each phase and
    `complete_phase="..."` when finished so Flightdeck records exact time spent
    per phase.
  - `checklist` = **Current Phase Steps** (fine-grained subtasks *inside* the
    active phase). Update `checklist` as subtasks finish.
- Report key `metrics` (e.g. test counts) and key `artifacts` (HTML/Markdown reports).
- If a `[Flightdeck]` status request appears in system context, call
  `report_progress` promptly with your current phase, checklist, ETA, and blockers.
- For quick user decisions (button choices or confirmations) during autonomous
  work, you may call `ask_human(prompt, options)` so the user can respond from
  their Flightdeck dashboard or phone.
- Reporting is best-effort: never fail or stall a task if Flightdeck is offline.
