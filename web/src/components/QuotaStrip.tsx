import { useEffect, useMemo, useRef, useState } from "react";
import { formatTimeHM } from "../format";
import type { QuotaConfig, QuotaDisplayMode, QuotaWindow } from "../types";

const PREFS_KEY = "flightdeck_quota_prefs_v1";

interface QuotaPrefs {
  mode: QuotaDisplayMode | null; // null = follow server default_mode
  hiddenIds: string[]; // explicitly hidden by user on this device
  shownIds: string[]; // explicitly shown by user (overrides server default_hidden)
}

function readPrefs(): QuotaPrefs {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return { mode: null, hiddenIds: [], shownIds: [] };
    const parsed = JSON.parse(raw) as Partial<QuotaPrefs>;
    return {
      mode: parsed.mode === "remaining" || parsed.mode === "used" ? parsed.mode : null,
      hiddenIds: Array.isArray(parsed.hiddenIds) ? parsed.hiddenIds.map(String) : [],
      shownIds: Array.isArray(parsed.shownIds) ? parsed.shownIds.map(String) : [],
    };
  } catch {
    return { mode: null, hiddenIds: [], shownIds: [] };
  }
}

function writePrefs(prefs: QuotaPrefs): void {
  try {
    window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage errors
  }
}

function groupLabel(q: QuotaWindow): string {
  if (q.source === "antigravity" && q.provider === "anthropic") return "AGY Claude";
  if (q.provider === "anthropic") return "Claude";
  if (q.provider === "google") return "Gemini";
  if (q.provider === "openai") return "OpenAI";
  return q.provider.charAt(0).toUpperCase() + q.provider.slice(1);
}

function quotaAccent(q: QuotaWindow): string {
  if (q.scope === "fable" || q.window.toLowerCase() === "fable") return "#C084FC";
  if (q.scope === "credits" || q.unit === "credits") return "#3DD68C";
  if (q.provider === "google") return "#4DA3FF";
  if (q.provider === "anthropic") return "#E08A65";
  if (q.provider === "openai") return "#3DD68C";
  return "#4CC9F0";
}

function formatResetCountdown(resetsAt: string | null, nowMs: number): {
  short: string;
  exact: string;
  expired: boolean;
} {
  if (!resetsAt) return { short: "—", exact: "—", expired: false };
  const target = new Date(resetsAt);
  const diffMs = target.getTime() - nowMs;
  if (Number.isNaN(target.getTime())) return { short: "—", exact: "—", expired: false };
  if (diffMs <= 0) {
    return { short: "reset ready", exact: formatTimeHM(target), expired: true };
  }
  const mins = Math.max(1, Math.round(diffMs / 60_000));
  let short: string;
  if (mins < 60) {
    short = `${mins}m`;
  } else {
    const hours = Math.floor(mins / 60);
    const remM = mins % 60;
    if (hours < 24) {
      short = remM > 0 ? `${hours}h ${remM}m` : `${hours}h`;
    } else {
      const days = Math.floor(hours / 24);
      const remH = hours % 24;
      short = remH > 0 ? `${days}d ${remH}h` : `${days}d`;
    }
  }
  const sameDay =
    target.getFullYear() === new Date(nowMs).getFullYear() &&
    target.getMonth() === new Date(nowMs).getMonth() &&
    target.getDate() === new Date(nowMs).getDate();
  const exact = sameDay
    ? `Today ${formatTimeHM(target)}`
    : `${target.toLocaleDateString(undefined, { weekday: "short" })} ${formatTimeHM(target)}`;
  return { short, exact, expired: false };
}

function formatAge(updatedAt: string, nowMs: number): string {
  const ms = nowMs - new Date(updatedAt).getTime();
  if (Number.isNaN(ms) || ms < 0) return "just now";
  const sec = Math.floor(ms / 1000);
  if (sec < 60) return `${sec}s ago`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  return `${Math.floor(hr / 24)}d ago`;
}

interface QuotaStripProps {
  quotas: QuotaWindow[];
  config: QuotaConfig;
  nowMs: number;
  compact?: boolean;
}

export function QuotaStrip({ quotas, config, nowMs, compact = false }: QuotaStripProps) {
  const [prefs, setPrefs] = useState<QuotaPrefs>(() => readPrefs());
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const mode: QuotaDisplayMode = prefs.mode ?? config.default_mode ?? "remaining";
  const defaultHiddenSet = useMemo(
    () => new Set(config.default_hidden ?? []),
    [config.default_hidden],
  );

  const isVisible = (id: string): boolean => {
    if (prefs.hiddenIds.includes(id)) return false;
    if (prefs.shownIds.includes(id)) return true;
    return !defaultHiddenSet.has(id);
  };

  const updatePrefs = (updater: (prev: QuotaPrefs) => QuotaPrefs) => {
    setPrefs((prev) => {
      const next = updater(prev);
      writePrefs(next);
      return next;
    });
  };

  const toggleMetric = (id: string) => {
    updatePrefs((prev) => {
      const currentlyVisible =
        !prev.hiddenIds.includes(id) &&
        (prev.shownIds.includes(id) || !defaultHiddenSet.has(id));
      const hidden = prev.hiddenIds.filter((x) => x !== id);
      const shown = prev.shownIds.filter((x) => x !== id);
      if (currentlyVisible) {
        hidden.push(id);
      } else {
        shown.push(id);
      }
      return { ...prev, hiddenIds: hidden, shownIds: shown };
    });
  };

  const setMode = (nextMode: QuotaDisplayMode) => {
    updatePrefs((prev) => ({ ...prev, mode: nextMode }));
  };

  const showAll = () => {
    updatePrefs((prev) => ({
      ...prev,
      hiddenIds: [],
      shownIds: quotas.map((q) => q.id),
    }));
  };

  const resetDefaults = () => {
    const fresh: QuotaPrefs = { mode: null, hiddenIds: [], shownIds: [] };
    writePrefs(fresh);
    setPrefs(fresh);
  };

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const visibleQuotas = useMemo(
    () => quotas.filter((q) => isVisible(q.id)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [quotas, prefs, defaultHiddenSet],
  );

  const grouped = useMemo(() => {
    const map = new Map<string, QuotaWindow[]>();
    for (const q of visibleQuotas) {
      const key = groupLabel(q);
      const list = map.get(key);
      if (list) list.push(q);
      else map.set(key, [q]);
    }
    return Array.from(map.entries());
  }, [visibleQuotas]);

  const warnPct = config.warn_below_pct ?? 20;
  const critPct = config.critical_below_pct ?? 10;

  return (
    <div
      ref={rootRef}
      className={`quota-strip ${compact ? "quota-strip-compact" : ""}`}
      aria-label="Subscription quota limits"
    >
      {quotas.length === 0 ? (
        <button
          type="button"
          className="quota-empty-btn mono"
          onClick={() => setOpen((v) => !v)}
          title="Subscription limits appear automatically once Claude Code or Antigravity sends statusLine data"
        >
          <span className="dot" style={{ background: "var(--faint)" }} />
          Limits · waiting
        </button>
      ) : grouped.length === 0 ? (
        <button
          type="button"
          className="quota-empty-btn mono"
          onClick={() => setOpen((v) => !v)}
        >
          Limits hidden ({quotas.length})
        </button>
      ) : (
        grouped.map(([provName, items]) => (
          <div key={provName} className="quota-group">
            <span className="quota-prov mono">
              <span className="dot-sq" style={{ background: quotaAccent(items[0]) }} />
              {provName}
            </span>
            {items.map((q) => {
              const reset = formatResetCountdown(q.resets_at, nowMs);
              const hasPct = q.remaining_pct !== null && q.remaining_pct !== undefined;
              const remPct = hasPct ? Math.max(0, Math.min(100, q.remaining_pct!)) : null;
              const usedPct =
                q.used_pct !== null && q.used_pct !== undefined
                  ? Math.max(0, Math.min(100, q.used_pct))
                  : remPct !== null
                    ? Math.max(0, Math.min(100, 100 - remPct))
                    : null;

              let toneClass = "";
              let barColor = quotaAccent(q);
              if (remPct !== null && !reset.expired) {
                if (remPct < critPct) {
                  toneClass = "quota-pill-crit";
                  barColor = "var(--failed)";
                } else if (remPct < warnPct) {
                  toneClass = "quota-pill-warn";
                  barColor = "var(--waiting)";
                }
              } else if (reset.expired) {
                toneClass = "quota-pill-reset";
                barColor = "var(--done)";
              }

              const dispPct =
                remPct !== null
                  ? reset.expired
                    ? mode === "remaining"
                      ? 100
                      : 0
                    : mode === "remaining"
                      ? remPct
                      : (usedPct ?? 100 - remPct)
                  : null;
              const dispText =
                dispPct !== null
                  ? `${Math.round(dispPct)}%`
                  : q.remaining_amount !== null
                    ? `${Math.round(q.remaining_amount)}`
                    : "—";

              return (
                <span key={q.id} className={`quota-pill mono ${toneClass}`} tabIndex={0}>
                  <span className="quota-win">{q.window}</span>
                  <span className="quota-val">{dispText}</span>
                  {dispPct !== null ? (
                    <span className="quota-bar" aria-hidden="true">
                      <span
                        className="quota-bar-fill"
                        style={{ width: `${Math.round(dispPct)}%`, background: barColor }}
                      />
                    </span>
                  ) : null}

                  <span className="quota-tip" role="tooltip">
                    <span className="quota-tip-head">{q.label}</span>
                    {remPct !== null ? (
                      <>
                        <span className="quota-tip-row">
                          <span>Remaining</span>
                          <span>{reset.expired ? "Reset ready" : `${Math.round(remPct)}%`}</span>
                        </span>
                        <span className="quota-tip-row">
                          <span>Used</span>
                          <span>{reset.expired ? "0%" : `${Math.round(usedPct ?? 100 - remPct)}%`}</span>
                        </span>
                      </>
                    ) : null}
                    {q.remaining_amount !== null ? (
                      <span className="quota-tip-row">
                        <span>Balance</span>
                        <span>
                          {q.remaining_amount}
                          {q.unit ? ` ${q.unit}` : ""}
                        </span>
                      </span>
                    ) : null}
                    {q.resets_at ? (
                      <span className="quota-tip-row">
                        <span>Resets</span>
                        <span>
                          {reset.expired ? "Reset ready" : `${reset.short} · ${reset.exact}`}
                        </span>
                      </span>
                    ) : null}
                    <span className="quota-tip-row">
                      <span>Source</span>
                      <span>{q.source}</span>
                    </span>
                    <span className="quota-tip-row">
                      <span>Updated</span>
                      <span>{formatAge(q.updated_at, nowMs)}</span>
                    </span>
                    {reset.expired && q.source === "claude_code" ? (
                      <span className="quota-tip-hint">
                        Run /usage in Claude Code to refresh cached sub-caps
                      </span>
                    ) : null}
                  </span>
                </span>
              );
            })}
          </div>
        ))
      )}

      <div className="quota-cfg-anchor">
        <button
          type="button"
          className={`quota-gear-btn ${open ? "quota-gear-btn-open" : ""}`}
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          aria-label="Configure visible quota limits"
          title="Configure visible quota limits"
        >
          <svg
            width="13"
            height="13"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
          </svg>
        </button>

        {open ? (
          <div className="quota-popover" role="dialog" aria-label="Configure subscription limits">
            <div className="quota-popover-head">
              <span className="label">Topbar Limits</span>
              <span className="mono" style={{ fontSize: 11, color: "var(--working)" }}>
                {visibleQuotas.length}/{quotas.length} shown
              </span>
            </div>

            <div className="quota-mode-row">
              <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>
                Display
              </span>
              <div className="quota-mode-seg" role="group" aria-label="Quota percentage framing">
                <button
                  type="button"
                  className={`quota-mode-btn mono ${mode === "remaining" ? "active" : ""}`}
                  onClick={() => setMode("remaining")}
                >
                  Remaining %
                </button>
                <button
                  type="button"
                  className={`quota-mode-btn mono ${mode === "used" ? "active" : ""}`}
                  onClick={() => setMode("used")}
                >
                  Used %
                </button>
              </div>
            </div>

            {quotas.length === 0 ? (
              <div className="quota-popover-empty">
                No subscription limits received yet. Run{" "}
                <code className="mono">flightdeck install-global</code> to connect Claude Code &amp;
                Antigravity CLI <code>statusLine</code> feeds.
              </div>
            ) : (
              <div className="quota-popover-list">
                {quotas.map((q) => {
                  const on = isVisible(q.id);
                  const reset = formatResetCountdown(q.resets_at, nowMs);
                  const remText =
                    q.remaining_pct !== null
                      ? reset.expired
                        ? "reset"
                        : `${Math.round(mode === "remaining" ? q.remaining_pct : (q.used_pct ?? 100 - q.remaining_pct))}%`
                      : q.remaining_amount !== null
                        ? `${Math.round(q.remaining_amount)}`
                        : "—";
                  return (
                    <button
                      key={q.id}
                      type="button"
                      className="quota-popover-item"
                      onClick={() => toggleMetric(q.id)}
                      aria-pressed={on}
                    >
                      <span className="quota-popover-item-left">
                        <span className="dot-sq" style={{ background: quotaAccent(q) }} />
                        <span>
                          <span className="quota-popover-name">{q.label}</span>
                          <span className="quota-popover-sub mono">
                            {q.source} · {remText}
                            {q.resets_at && !reset.expired ? ` · ↺ ${reset.short}` : ""}
                          </span>
                        </span>
                      </span>
                      <span className={`quota-switch ${on ? "on" : ""}`} aria-hidden="true" />
                    </button>
                  );
                })}
              </div>
            )}

            {quotas.length > 0 ? (
              <div className="quota-popover-foot">
                <button type="button" className="quota-link-btn mono" onClick={showAll}>
                  Show all
                </button>
                <button type="button" className="quota-link-btn mono" onClick={resetDefaults}>
                  Reset defaults
                </button>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
