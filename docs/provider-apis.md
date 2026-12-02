# External API notes

What the connectors rely on, where it was read, and when. Checked 2026-11-25
against the public docs only; none of it has been exercised with live keys yet.

## Anthropic (platform.claude.com)

Source: https://platform.claude.com/docs/en/manage-claude/usage-cost-api and
https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api

* Auth: Admin API key (`sk-ant-admin01-...`) in `x-api-key`, plus
  `anthropic-version`. Workspace keys (`sk-ant-api...`) and personal Console
  user keys (`sk-ant-usr-...`) are refused with HTTP 403. Individual Console
  accounts must create an organization first. **Live-verified 2026-12-02**
  against both `/v1/organizations/usage_report/messages` and
  `/v1/organizations/analytics/cost` using `anthropic-version: 2023-06-01`.
* Legacy usage: `GET /v1/organizations/usage_report/messages`, params
  `starting_at`, `ending_at` (RFC 3339), `bucket_width` (`1m`/`1h`/`1d`;
  max 1440/168/31 buckets), `group_by[]=model`, `limit`, `page`. Response
  `data[].starting_at`, `data[].results[]` with `model`,
  `uncached_input_tokens`, `output_tokens`, `cache_read_input_tokens`,
  `cache_creation.{ephemeral_1h_input_tokens,ephemeral_5m_input_tokens}`;
  `has_more`, `next_page`. Data appears within about 5 minutes; poll at most
  once a minute.
* Analytics (beta, recommended for new integrations): header
  `anthropic-beta: analytics-usage-cost-2026-08-24`.
  `GET /v1/organizations/analytics/usage` and `/analytics/cost`, params
  `starting_at`, `ending_at`, `time_bucket_width`, `group_by[]`, `order_by`,
  `limit`, `page`. Rows have `starting_at`, `ending_at`, `group` (dimensions),
  `usage` or `cost`. `cost.amount` is a decimal string in cents with six
  decimals (`"41280.000000"` = $412.80). `data_refreshed_at`: data refreshes
  within about 4 hours, up to 24, and can be revised until ~7 days after month
  end. 365-day lookback, 31-day span per query.
* There is also a Claude Code analytics endpoint
  (`/v1/organizations/usage_report/claude_code`) and a Spend Limits API; not
  used yet.

## Moonshot / Kimi Open Platform

Sources: https://platform.kimi.ai/docs/api/balance,
https://platform.kimi.ai/docs/admin-api/usage.md,
https://platform.kimi.ai/docs/llms.txt

* Regions are separate platforms with separate keys: platform.kimi.ai
  (`https://api.moonshot.ai`, USD) and the China platform
  (`https://api.moonshot.cn`, CNY).
* Balance: `GET /v1/users/me/balance`, `Authorization: Bearer <api key>`.
  Response `{"code": 0, "data": {"available_balance", "voucher_balance",
  "cash_balance"}, "scode", "status"}`.
* Usage (Admin API): `GET /v1/admin/organizations/usage/completions`,
  `Authorization: Bearer sk-admin-...` with scope `billing:read`. Params
  `start`, `end` (epoch ms), `granularity` (`1m` ≤ 24 h, `1h` ≤ 31 d,
  `1d` ≤ 93 d), `limit` (≤ 1000), `cursor`, filters `project_id`, `key`,
  `uid`. Rows: `bucket_time`, `model_id`, `project_id`, `key`,
  `prompt_tokens` (includes cached), `completion_tokens`, `cached_tokens`,
  optional `cache_write_5m_tokens`, `cache_write_1h_tokens`, `request_count`.
  Paging via `has_more` and `next`. Buckets aligned to Asia/Shanghai. Five
  concurrent requests per organization. No money fields; billing endpoints
  report amounts in milli-cents (1 USD = 100,000).
* Billing data for day T is available at 07:00 UTC+8 on T+1 (daily bills;
  usage aggregation may be fresher).

## Claude Code

Source: https://code.claude.com/docs/en/hooks and
https://code.claude.com/docs/en/agent-view

* HTTP hooks exist: `{"type": "http", "url": ..., "headers": ...,
  "allowedEnvVars": [...], "timeout": ...}`; the event JSON is the POST body.
  Non-2xx and connection failures do not block Claude Code.
* Common hook input: `session_id`, `transcript_path`, `cwd`,
  `permission_mode`, `hook_event_name`, and more.
* Events used: `SessionStart` (`source`, optional `model`, `session_title`),
  `UserPromptSubmit` (`prompt`), `PreToolUse`/`PostToolUse` (`tool_name`,
  `tool_input`), `PermissionRequest`, `Notification` (`message`, `title`,
  `notification_type`: `permission_prompt`, `idle_prompt`, ...), `Elicitation`,
  `Stop` (`last_assistant_message`), `StopFailure`, `SubagentStart`/`Stop`
  (`agent_id`, `agent_type`), `TaskCreated`/`TaskCompleted` (`task_id`,
  `task_subject`, optional `task_description`), `SessionEnd` (reason).
* Transcripts: `~/.claude/projects/<slug>/<session>.jsonl`, internal format.
  Fields read: `sessionId`, `type`, `timestamp`, `cwd`, `gitBranch`,
  `version`, `isSidechain`, `message.{id,model,usage,content,stop_reason}`,
  `summary`. The parser is defensive; check it after Claude Code upgrades.
* Agent view (`claude agents`) is Claude Code's own terminal dashboard of
  background sessions; it is complementary, not a data source.
* Context injection from hooks (checked 2026-12-01, Claude Code hooks docs):
  hooks on `SessionStart`, `UserPromptSubmit`, and `PostToolUse` may return
  `{"hookSpecificOutput": {"hookEventName": "<Event>", "additionalContext": "..."}}`
  (must be nested under `hookSpecificOutput`; top-level `additionalContext` is
  ignored).
* Subscription rate limits via `statusLine` & cache (checked 2026-12-02):
  Claude Code passes a live JSON payload on stdin to any configured `statusLine`
  command (`~/.claude/settings.json`) containing `rate_limits.five_hour` and
  `rate_limits.seven_day` (`used_percentage`, `resets_at` Unix epoch), and
  caches utilization in `~/.claude.json` under `cachedUsageUtilization`
  (including model-scoped weekly buckets such as Fable when cached). Direct
  external polling of `/api/oauth/usage` is avoided because Anthropic
  aggressively rate-limits it with HTTP 429.

## Antigravity (CLI / 2.0 / IDE)

Checked 2026-12-01 against built-in Antigravity customization & Conversations
API docs.

* Lifecycle hooks: configured in `.agents/hooks.json` or
  `~/.gemini/config/hooks.json`. Supports `"type": "command"` only (synchronous;
  keep handlers fast and fail-open). Events: `SessionStart`, `PreToolUse`,
  `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop`.
  **Gotcha (verified live 2026-12-02):** `PreToolUse` is a permission gate
  requiring an explicit `"decision"` (`allow`/`deny`/`ask`); returning `{}`
  denies the tool call. Passive observability hooks must omit `PreToolUse` and
  use `PostToolUse` instead.
* Input JSON (stdin, camelCase): `conversationId`, `workspacePaths`,
  `transcriptPath`, `artifactDirectoryPath`, `modelName`, `lastUserInput`,
  `hookEventName`, `cwd`, plus `toolCall` on tool hooks.
* Context injection: `SessionStart` and `PreInvocation` hooks can return
  `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}` on stdout.
* Local Conversations API: Connect HTTP+JSON service at
  `http://$ANTIGRAVITY_LS_ADDRESS/product.v1.ConversationService/<Method>` with
  `Connect-Protocol-Version: 1` and `x-antigravity-csrf-token`. `ListConversations`
  and `GetConversation` expose `id`, `annotations.title`, `state.summary`,
  `state.runState` (`RUN_STATE_IDLE`, `RUN_STATE_RUNNING`, `RUN_STATE_CANCELLING`),
  and `state.updateTime`.
* Subscription quota via `statusLine` (checked 2026-12-02, Antigravity CLI docs):
  `~/.gemini/antigravity-cli/settings.json` supports a `statusLine` command
  (`enabled: true`, `stack_with_default: true`) receiving live JSON on stdin
  with a `quota` map keyed by bucket id (e.g. `gemini-5h`, `gemini-weekly`,
  `claude-5h`) holding `remaining_fraction`, `remaining_amount`, `reset_time`,
  `reset_in_seconds`, and optional `disabled`. Note: proto3 JSON omits zero
  floats, so an active bucket with `reset_in_seconds`/`reset_time` and missing
  `remaining_fraction` means 0% remaining.

## Gemini CLI

Checked 2026-12-01 against geminicli.com docs.

* Config & hooks: `~/.gemini/settings.json` (or `.gemini/settings.json`),
  command hooks for `SessionStart`, `BeforeTool`, `AfterTool`, `SessionEnd`
  receiving `session_id`, `transcript_path`, `cwd`, `hook_event_name`,
  `timestamp` on stdin.
* Session transcripts: JSON files under `~/.gemini/tmp/<projectHash>/chats/`
  containing per-turn input, output, cached, and tool token counts.
* Native OpenTelemetry export is available (`telemetry.enabled: true`).

## OpenAI Codex CLI

Checked 2026-12-01 against Codex CLI docs & session layout references.

* Session transcripts: JSONL files under
  `~/.codex/sessions/YYYY/MM/DD/rollout-<UTC-timestamp>-<session-id>.jsonl`,
  plus `~/.codex/sessions/session_index.jsonl`.
* Lifecycle hooks: `~/.codex/hooks.json` (or `.codex/hooks.json`), command
  hooks receiving JSON on stdin for `SessionStart`, `UserPromptSubmit`,
  `PreToolUse`, `PostToolUse`, `PreModelRequest`, `PostModelRequest`, `Stop`,
  `SessionEnd`.

## Google Gemini API (AI Studio / Vertex AI)

Checked 2026-12-01 against Google AI Studio & Cloud Monitoring docs.

* Service domain: `generativelanguage.googleapis.com` (AI Studio Developer API)
  and `{region}-aiplatform.googleapis.com` (Vertex AI).
* Monitoring caveat: unlike Anthropic's org usage endpoint, Google AI Studio
  does not expose a per-model token billing API directly on `GEMINI_API_KEY`;
  Google Cloud Monitoring (`monitoring.googleapis.com`) exposes request counts,
  latencies, and quota metrics (`serviceruntime.googleapis.com/api/request_count`,
  quota limits). Granular token usage therefore comes best from local harness
  transcripts (Gemini CLI / Antigravity) or Vertex AI / GCP Cloud Billing
  export, paired with model pricing estimates.

## MCP Python SDK

* Version 2.x renamed `mcp.server.fastmcp.FastMCP` to
  `mcp.server.mcpserver.MCPServer` (seen with mcp 2.3.0). `mcp_server.py`
  tries 2.x first, then 1.x.
