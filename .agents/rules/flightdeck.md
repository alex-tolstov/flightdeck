# Flightdeck Live Progress Reporting

When the `flightdeck` MCP server (`report_progress`, `ask_human`) is available:
- On multi-step tasks, call `report_progress` once with your `phases`, `checklist`
  (subtasks), and `eta_minutes`, then update it when phases/subtasks change or
  when you produce key `metrics` or HTML/Markdown `artifacts`.
- If a `[Flightdeck]` status request appears in system context, call
  `report_progress` promptly with your current progress, checklist, metrics,
  and blockers.
- For quick user decisions (button choices or confirmations) during autonomous
  work, you may call `ask_human(prompt, options)` so the user can respond from
  their Flightdeck dashboard or phone.
- Reporting is best-effort: never fail or stall a task if Flightdeck is offline.
