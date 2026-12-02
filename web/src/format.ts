import type {
  ChecklistItem,
  ModelUse,
  PanelTone,
  Phase,
  PhaseState,
  RunState,
  RunView,
} from "./types";

export const TONE_COLORS: Record<PanelTone, string> = {
  neutral: "#E6EAF0",
  ok: "#7EE2B0",
  caution: "#FFC861",
  warning: "#FF9A9A",
};

export const TONE_FILLS: Record<PanelTone, string> = {
  neutral: "#4CC9F0",
  ok: "#3DD68C",
  caution: "#F5A524",
  warning: "#F26D6D",
};

export const STATE_META: Record<
  RunState,
  {
    label: string;
    shortLabel: string;
    dot: string;
    text: string;
    bg: string;
    border: string;
    order: number;
  }
> = {
  waiting: {
    label: "waiting for input",
    shortLabel: "waiting",
    dot: "#F5A524",
    text: "#FFC861",
    bg: "#17140C",
    border: "#F5A524",
    order: 0,
  },
  failed: {
    label: "error",
    shortLabel: "error",
    dot: "#F26D6D",
    text: "#FF9A9A",
    bg: "#160F11",
    border: "#5A2226",
    order: 1,
  },
  working: {
    label: "working",
    shortLabel: "working",
    dot: "#4CC9F0",
    text: "#E6EAF0",
    bg: "#0F1318",
    border: "#1F2630",
    order: 2,
  },
  review: {
    label: "ready for review",
    shortLabel: "review",
    dot: "#3DD68C",
    text: "#7EE2B0",
    bg: "#0E1612",
    border: "#1E4A34",
    order: 3,
  },
  done: {
    label: "finished",
    shortLabel: "done",
    dot: "#3DD68C",
    text: "#7EE2B0",
    bg: "#0E1612",
    border: "#1E4A34",
    order: 4,
  },
};

export const PHASE_META: Record<
  PhaseState,
  { label: string; color: string; labelColor: string; textColor: string }
> = {
  todo: {
    label: "queued",
    color: "#1F2630",
    labelColor: "#7D8794",
    textColor: "#8A94A3",
  },
  active: {
    label: "active",
    color: "#4CC9F0",
    labelColor: "#4CC9F0",
    textColor: "#E6EAF0",
  },
  waiting: {
    label: "waiting",
    color: "#F5A524",
    labelColor: "#F5A524",
    textColor: "#E6EAF0",
  },
  done: {
    label: "done",
    color: "#3DD68C",
    labelColor: "#3DD68C",
    textColor: "#E6EAF0",
  },
  failed: {
    label: "failed",
    color: "#F26D6D",
    labelColor: "#F26D6D",
    textColor: "#E6EAF0",
  },
};

const PROVIDER_COLORS: Record<string, string> = {
  anthropic: "#E08A65",
  moonshot: "#A78BFA",
  openai: "#52C49A",
  google: "#60A5FA",
  gemini: "#60A5FA",
  openrouter: "#F472B6",
  ollama: "#94A3B8",
};

const PROVIDER_DOMAINS: Record<string, string> = {
  anthropic: "platform.claude.com",
  moonshot: "platform.kimi.ai",
  openai: "platform.openai.com",
  google: "ai.google.dev",
  gemini: "ai.google.dev",
};

export function providerColor(provider: string | null | undefined): string {
  if (!provider) return "#8A94A3";
  return PROVIDER_COLORS[provider.toLowerCase()] ?? "#64748B";
}

export function providerLabel(provider: string): string {
  const map: Record<string, string> = {
    anthropic: "Anthropic",
    moonshot: "Moonshot",
    openai: "OpenAI",
    google: "Google",
    gemini: "Gemini",
    openrouter: "OpenRouter",
    ollama: "Ollama",
  };
  return map[provider.toLowerCase()] ?? provider.charAt(0).toUpperCase() + provider.slice(1);
}

export function providerDomain(provider: string): string | null {
  return PROVIDER_DOMAINS[provider.toLowerCase()] ?? null;
}

export function modelTotalTokens(m: ModelUse): number {
  return (
    (m.input_tokens || 0) +
    (m.output_tokens || 0) +
    (m.cache_read_tokens || 0) +
    (m.cache_write_tokens || 0)
  );
}

export function normalizeRun(raw: Partial<RunView> & { id: string }): RunView {
  const models = raw.models ?? [];
  const phases = raw.phases ?? [];
  const tokens =
    typeof raw.tokens === "number"
      ? raw.tokens
      : models.reduce((acc, m) => acc + modelTotalTokens(m), 0);
  const phasesDone =
    typeof raw.phases_done === "number"
      ? raw.phases_done
      : phases.filter((p) => p.state === "done").length;

  let currentPhaseName = raw.current_phase_name ?? null;
  if (currentPhaseName === null && phases.length > 0) {
    const active = phases.find((p) => p.state !== "done") ?? phases[phases.length - 1];
    currentPhaseName = active?.name ?? null;
  }

  const phaseStarts = phases
    .map((p) => (p.started_at ? Date.parse(p.started_at) : Number.NaN))
    .filter((ms) => Number.isFinite(ms));
  const missionStartMs = phaseStarts.length > 0 ? Math.min(...phaseStarts) : null;
  const validRawEta =
    raw.eta && (missionStartMs === null || Date.parse(raw.eta) >= missionStartMs)
      ? raw.eta
      : null;

  let etaEstimated = raw.eta_estimated ?? validRawEta;
  if (!etaEstimated && (raw.state === "working" || raw.state === "waiting") && phases.length > 0) {
    const durations = phases
      .filter((p) => p.state === "done")
      .map((p) => {
        if (typeof p.duration_seconds === "number" && p.duration_seconds >= 15) {
          return p.duration_seconds * 1000;
        }
        if (p.started_at && p.finished_at) {
          const d = Date.parse(p.finished_at) - Date.parse(p.started_at);
          return d >= 15_000 ? d : 0;
        }
        return 0;
      })
      .filter((d) => d > 0);
    const remaining = phases.filter((p) => p.state !== "done");
    if (durations.length > 0 && remaining.length > 0) {
      const avgMs = durations.reduce((sum, d) => sum + d, 0) / durations.length;
      const nowMs = Date.now();
      let etaMs = nowMs + avgMs * (remaining.length - 1);
      const cur = remaining[0];
      if (cur.started_at) {
        etaMs += Math.max(avgMs - (nowMs - Date.parse(cur.started_at)), 0);
      } else {
        etaMs += avgMs;
      }
      etaEstimated = etaMs > nowMs ? new Date(etaMs).toISOString() : null;
    }
  }

  const panel = raw.panel ?? null;
  const checklist = panel?.checklist ?? [];
  const mirrors = checklistMirrorsPhases(checklist, phases);
  const subagents = panel?.subagents ?? [];
  const subtasksDone = mirrors
    ? 0
    : typeof raw.subtasks_done === "number"
      ? raw.subtasks_done
      : checklist.filter((c) => c.done).length;
  const subtasksTotal = mirrors
    ? 0
    : typeof raw.subtasks_total === "number"
      ? raw.subtasks_total
      : checklist.length;
  const hasOpenDialog =
    typeof raw.has_open_dialog === "boolean"
      ? raw.has_open_dialog
      : Boolean(panel?.dialog && !panel.dialog.answered_at && !panel.dialog.dismissed_at);
  const activeSubagents =
    typeof raw.active_subagents === "number"
      ? raw.active_subagents
      : subagents.filter((s) => s.state === "running").length;
  const completedSubagents =
    typeof raw.completed_subagents === "number"
      ? raw.completed_subagents
      : subagents.filter((s) => s.state !== "running").length;

  return {
    id: raw.id,
    source: raw.source ?? "unknown",
    harness: raw.harness ?? null,
    harness_version: raw.harness_version ?? null,
    title: raw.title ?? null,
    project: raw.project ?? null,
    location: raw.location ?? "local",
    host: raw.host ?? null,
    cwd: raw.cwd ?? null,
    branch: raw.branch ?? null,
    pid: raw.pid ?? null,
    state: raw.state ?? "working",
    message: raw.message ?? null,
    started_at: raw.started_at ?? new Date().toISOString(),
    updated_at: raw.updated_at ?? new Date().toISOString(),
    ended_at: raw.ended_at ?? null,
    eta: raw.eta ?? null,
    phases,
    models,
    cost_usd: raw.cost_usd ?? null,
    log_tail: raw.log_tail ?? [],
    url: raw.url ?? null,
    panel: panel ? { ...panel, subagents } : null,
    extra: raw.extra ?? {},
    tokens,
    phases_done: phasesDone,
    current_phase_name: currentPhaseName,
    eta_estimated: etaEstimated,
    subtasks_done: subtasksDone,
    subtasks_total: subtasksTotal,
    has_open_dialog: hasOpenDialog,
    active_subagents: activeSubagents,
    completed_subagents: completedSubagents,
  };
}

export function sortRuns(runs: RunView[]): RunView[] {
  return [...runs].sort((a, b) => {
    const ao = STATE_META[a.state]?.order ?? 9;
    const bo = STATE_META[b.state]?.order ?? 9;
    if (ao !== bo) return ao - bo;
    return Date.parse(b.updated_at) - Date.parse(a.updated_at);
  });
}

export function formatTokens(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0";
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K`;
  return String(Math.round(n));
}

export function formatCurrency(amount: number | null | undefined, currency = "USD"): string {
  if (amount == null || !Number.isFinite(amount)) return "—";
  const symbol = currency === "USD" ? "$" : currency === "CNY" ? "¥" : currency === "EUR" ? "€" : `${currency} `;
  return `${symbol}${amount >= 100 ? amount.toFixed(0) : amount.toFixed(2)}`;
}

export function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "0m";
  const totalSec = Math.floor(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const totalMin = Math.floor(totalSec / 60);
  if (totalMin < 60) return `${totalMin}m`;
  const hrs = Math.floor(totalMin / 60);
  const mins = totalMin % 60;
  return `${hrs}h${String(mins).padStart(2, "0")}m`;
}

function wordTokens(text: string): Set<string> {
  return new Set(text.toLowerCase().match(/[a-z0-9]+/g) ?? []);
}

export function checklistMirrorsPhases(
  checklist: ChecklistItem[],
  phases: Phase[],
): boolean {
  if (checklist.length === 0 || phases.length === 0) return false;
  const phaseNorms = phases.map((p) => p.name.trim().toLowerCase());
  const phaseToks = phases.map((p) => wordTokens(p.name));

  const matches = (text: string, idx: number): boolean => {
    const norm = text.trim().toLowerCase();
    if (!norm) return false;
    const toks = wordTokens(norm);
    const order: number[] = [];
    if (idx < phases.length) order.push(idx);
    for (let i = 0; i < phases.length; i += 1) {
      if (i !== idx) order.push(i);
    }
    for (const pi of order) {
      const pn = phaseNorms[pi];
      if (!pn) continue;
      if (norm === pn || (pn.length >= 4 && norm.includes(pn)) || (norm.length >= 4 && pn.includes(norm))) {
        return true;
      }
      const pt = phaseToks[pi];
      const smaller = Math.min(toks.size, pt.size);
      if (smaller >= 2) {
        let overlap = 0;
        toks.forEach((t) => {
          if (pt.has(t)) overlap += 1;
        });
        if (overlap / smaller >= 0.6) return true;
      }
    }
    return false;
  };

  let matched = 0;
  for (let i = 0; i < checklist.length; i += 1) {
    if (matches(checklist[i].text, i)) matched += 1;
  }
  if (checklist.length === 1) return matched === 1;
  return matched / checklist.length >= 0.6 && matched / phases.length >= 0.5;
}

export function phaseDurationMs(phase: Phase, nowMs: number, frozenAtMs?: number): number {
  if (phase.state === "active" || phase.state === "waiting") {
    if (!phase.started_at) return 0;
    const start = Date.parse(phase.started_at);
    return Math.max(0, (frozenAtMs ?? nowMs) - start);
  }
  if (phase.state === "todo") return 0;
  if (typeof phase.duration_seconds === "number" && Number.isFinite(phase.duration_seconds)) {
    return Math.max(0, phase.duration_seconds * 1000);
  }
  if (!phase.started_at || !phase.finished_at) return 0;
  return Math.max(0, Date.parse(phase.finished_at) - Date.parse(phase.started_at));
}

export function formatPhaseDuration(
  phase: Phase,
  nowMs: number,
  runActive = true,
  frozenAtMs?: number,
): string {
  const diff = phaseDurationMs(phase, nowMs, runActive ? undefined : frozenAtMs);
  if (diff > 0) {
    return (phase.state === "active" || phase.state === "waiting") && runActive
      ? `${formatDurationMs(diff)} …`
      : formatDurationMs(diff);
  }
  if (phase.state === "done") return "prior";
  if (phase.state === "active" && phase.started_at) return runActive ? "0s …" : "0s";
  return "";
}

export function formatEta(run: RunView, nowMs: number): string {
  if (run.state === "failed") {
    const t = run.ended_at || run.updated_at;
    return `stopped ${formatTimeHM(t)}`;
  }
  if (run.state === "done") {
    const t = run.ended_at || run.updated_at;
    return `done ${formatTimeHM(t)}`;
  }
  if (run.state === "review") {
    return `paused ${formatTimeHM(run.updated_at)}`;
  }
  const target = run.eta_estimated || run.eta;
  if (!target) return run.state === "waiting" ? "awaiting reply" : "—";
  const diff = Date.parse(target) - nowMs;
  if (diff <= 0) {
    const lateMs = -diff;
    if (lateMs < 60_000) return "<1m";
    if (lateMs < 2 * 3600_000) return `overdue ${formatDurationMs(lateMs)}`;
    return "—";
  }
  const dur = formatDurationMs(diff);
  if (run.state === "waiting") return `~${dur} after reply`;
  return run.eta ? dur : `~${dur}`;
}

export function formatStatusEtaLabel(run: RunView, nowMs: number): string {
  const value = formatEta(run, nowMs);
  if (run.state === "working" || run.state === "waiting") {
    return `ETA ${value}`;
  }
  return value;
}

export function formatTimeHM(iso: string | Date): string {
  const d = typeof iso === "string" ? new Date(iso) : iso;
  if (Number.isNaN(d.getTime())) return "--:--";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function formatTimeHMS(iso: string | Date): string {
  const d = typeof iso === "string" ? new Date(iso) : iso;
  if (Number.isNaN(d.getTime())) return "--:--:--";
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function formatUtcHM(d: Date): string {
  const h = String(d.getUTCHours()).padStart(2, "0");
  const m = String(d.getUTCMinutes()).padStart(2, "0");
  return `${h}:${m}`;
}

export function formatShortDate(d: Date): string {
  return d.toLocaleDateString("en-US", { weekday: "short", day: "numeric", month: "short" });
}

export function formatDayLabel(dayIso: string): string {
  const d = new Date(`${dayIso}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return dayIso;
  return d.toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
}

export function runDisplayName(run: RunView): string {
  return run.title || run.project || run.id;
}
