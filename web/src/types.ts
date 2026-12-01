export type RunState = "working" | "waiting" | "review" | "failed" | "done";
export type PhaseState = "todo" | "active" | "waiting" | "done" | "failed";
export type Location = "local" | "cloud";
export type EventLevel = "info" | "success" | "warning" | "error";
export type AlertLevel = "caution" | "warning";
export type Period = "today" | "7d" | "30d";

export interface Phase {
  id: string;
  name: string;
  state: PhaseState;
  started_at: string | null;
  finished_at: string | null;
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
  extra: Record<string, unknown>;
  // Derived fields (present from REST /api/runs, computed client-side on SSE run.updated)
  tokens: number;
  phases_done: number;
  current_phase_name: string | null;
  eta_estimated: string | null;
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
  sources: Record<string, SourceHealth>;
}

export type StreamStatus = "connecting" | "live" | "reconnecting" | "offline";
