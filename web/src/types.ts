export type RunState = "working" | "waiting" | "review" | "failed" | "done";
export type PhaseState = "todo" | "active" | "waiting" | "done" | "failed";
export type Location = "local" | "cloud";
export type EventLevel = "info" | "success" | "warning" | "error";
export type AlertLevel = "caution" | "warning";
export type Period = "today" | "7d" | "30d";
export type PanelTone = "neutral" | "ok" | "caution" | "warning";
export type DirectiveKind = "request_status" | "reply" | "note";
export type DirectiveStatus = "pending" | "delivered" | "answered" | "expired";
export type GroupMode = "urgency" | "project" | "harness";

export interface PanelMetric {
  label: string;
  value: string;
  tone: PanelTone;
  hint: string | null;
}

export interface ChecklistItem {
  id: string;
  text: string;
  done: boolean;
  detail: string | null;
}

export interface ChartPoint {
  label: string;
  value: number;
  tone: PanelTone;
}

export interface PanelChart {
  id: string;
  title: string;
  kind: "bar" | "sparkline" | "progress";
  unit: string | null;
  points: ChartPoint[];
}

export interface ArtifactRef {
  id: string;
  label: string;
  kind: "url" | "file";
  target: string;
  media_type: string | null;
}

export interface DialogPrompt {
  id: string;
  prompt: string;
  kind: "confirm" | "choice" | "text";
  options: string[];
  placeholder: string | null;
  created_at: string;
  answer: string | null;
  answered_at: string | null;
  dismissed_at: string | null;
  dismissed_reason: string | null;
}

export interface SubagentRun {
  id: string;
  agent_type: string;
  description: string | null;
  state: "running" | "done" | "failed";
  started_at: string;
  finished_at: string | null;
  duration_seconds: number | null;
}

export interface RunPanel {
  summary: string | null;
  metrics: PanelMetric[];
  checklist: ChecklistItem[];
  charts: PanelChart[];
  artifacts: ArtifactRef[];
  subagents: SubagentRun[];
  dialog: DialogPrompt | null;
}

export interface DirectiveItem {
  id: string;
  run_id: string;
  kind: DirectiveKind;
  text: string;
  dialog_id: string | null;
  status: DirectiveStatus;
  created_at: string;
  delivered_at: string | null;
  expires_at: string | null;
}

export interface Phase {
  id: string;
  name: string;
  state: PhaseState;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
}

export interface ModelUse {
  model: string;
  provider: string | null;
  role: string | null;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
}

export interface RunView {
  id: string;
  source: string;
  harness: string | null;
  harness_version: string | null;
  title: string | null;
  project: string | null;
  location: Location;
  host: string | null;
  cwd: string | null;
  branch: string | null;
  pid: number | null;
  state: RunState;
  message: string | null;
  started_at: string;
  updated_at: string;
  ended_at: string | null;
  eta: string | null;
  phases: Phase[];
  models: ModelUse[];
  cost_usd: number | null;
  log_tail: string[];
  url: string | null;
  panel: RunPanel | null;
  extra: Record<string, unknown>;
  // Derived fields (present from REST /api/runs and SSE run.updated)
  tokens: number;
  phases_done: number;
  current_phase_name: string | null;
  eta_estimated: string | null;
  subtasks_done: number;
  subtasks_total: number;
  has_open_dialog: boolean;
  active_subagents: number;
  completed_subagents: number;
}

export interface EventItem {
  ts: string;
  source: string;
  kind: string;
  level: EventLevel;
  text: string;
  run_id: string | null;
  data: Record<string, unknown>;
}

export interface ModelTotals {
  model: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  total_tokens: number;
  cost_usd: number | null;
}

export interface SourceTotals {
  source: string;
  total_tokens: number;
  cost_usd: number | null;
  models: ModelTotals[];
}

export interface ProviderUsage {
  provider: string;
  sources: SourceTotals[];
}

export interface UsagePoint {
  day: string;
  provider: string;
  source: string;
  total_tokens: number;
}

export interface UsageSummary {
  period: Period;
  since: string;
  providers: ProviderUsage[];
  daily: UsagePoint[];
}

export interface Balance {
  provider: string;
  source: string;
  ts: string;
  kind: "prepaid" | "limit" | string;
  amount: number;
  limit: number | null;
  currency: string;
}

export type QuotaDisplayMode = "remaining" | "used";

export interface QuotaWindow {
  id: string;
  provider: string;
  source: string;
  label: string;
  window: string;
  scope: string | null;
  remaining_pct: number | null;
  used_pct: number | null;
  remaining_amount: number | null;
  limit_amount: number | null;
  unit: string | null;
  resets_at: string | null;
  updated_at: string;
  is_estimated: boolean;
}

export interface QuotaConfig {
  warn_below_pct: number;
  critical_below_pct: number;
  default_hidden: string[];
  default_mode: QuotaDisplayMode;
}

export interface SystemMetrics {
  cpu_pct: number | null;
  load_1m: number | null;
  load_5m: number | null;
  load_15m: number | null;
  cpu_count: number | null;
  mem_pct: number | null;
  mem_used_bytes: number | null;
  mem_total_bytes: number | null;
  host: string | null;
  sampled_at: string;
}

export interface Alert {
  id: string;
  level: AlertLevel;
  title: string;
  detail: string | null;
  run_id: string | null;
  provider: string | null;
  since: string | null;
}

export interface SourceHealth {
  type: string;
  mode: string;
  healthy: boolean;
  last_ok: string | null;
  last_error: string | null;
}

export interface NextFinish {
  run_id: string;
  title: string | null;
  eta: string;
}

export interface OverviewResponse {
  counts: Record<RunState, number>;
  next_finish: NextFinish | null;
  alerts: Alert[];
  balances: Balance[];
  quotas?: QuotaWindow[];
  quota_config?: QuotaConfig;
  system?: SystemMetrics | null;
  sources: Record<string, SourceHealth>;
}

export type StreamStatus = "connecting" | "live" | "reconnecting" | "offline";
