import { formatCurrency, formatDurationMs, providerLabel } from "../format";
import type { Alert, Balance, OverviewResponse, RunState } from "../types";

interface AnnunciatorsProps {
  overview: OverviewResponse | null;
  nowMs: number;
  activeFilter: RunState | null;
  onSelectFilter: (state: RunState | null) => void;
  compact?: boolean;
}

function balanceHasAlert(balance: Balance, alerts: Alert[]): Alert | undefined {
  return alerts.find(
    (a) =>
      a.provider &&
      a.provider.toLowerCase() === balance.provider.toLowerCase(),
  );
}

export function Annunciators({
  overview,
  nowMs,
  activeFilter,
  onSelectFilter,
  compact = false,
}: AnnunciatorsProps) {
  const counts = overview?.counts;
  const waiting = counts?.waiting ?? 0;
  const failed = counts?.failed ?? 0;
  const alerts = overview?.alerts ?? [];
  const balances = overview?.balances ?? [];
  const sources = Object.entries(overview?.sources ?? {});
  const unhealthySources = sources.filter(([, s]) => !s.healthy);

  const nextFinish = overview?.next_finish ?? null;
  const nextFinishDur = nextFinish
    ? formatDurationMs(Math.max(0, Date.parse(nextFinish.eta) - nowMs))
    : null;

  if (compact) {
    const primaryLimit = balances.find((b) => b.kind === "limit" && b.limit);
    const limitPct =
      primaryLimit && primaryLimit.limit
        ? Math.round((primaryLimit.amount / primaryLimit.limit) * 100)
        : null;
    const limitAlert = primaryLimit ? balanceHasAlert(primaryLimit, alerts) : undefined;

    return (
      <section aria-label="Annunciator panel" className="annunciators-mobile">
        <button
          type="button"
          className={`tile tile-clickable ${waiting > 0 ? "tile-caution" : ""}`}
          onClick={() => onSelectFilter(activeFilter === "waiting" ? null : "waiting")}
        >
          <div className="label">Waiting</div>
          <div className="tile-val mono">{waiting}</div>
        </button>
        <button
          type="button"
          className={`tile tile-clickable ${failed > 0 ? "tile-warning" : ""}`}
          onClick={() => onSelectFilter(activeFilter === "failed" ? null : "failed")}
        >
          <div className="label">Error</div>
          <div className="tile-val mono">{failed}</div>
        </button>
        <div
          className={`tile ${
            limitAlert?.level === "warning"
              ? "tile-warning"
              : limitAlert?.level === "caution"
                ? "tile-caution"
                : unhealthySources.length > 0
                  ? "tile-warning"
                  : ""
          }`}
        >
          <div className="label">{limitPct !== null ? "Limit" : "Sources"}</div>
          <div className="tile-val mono">
            {limitPct !== null
              ? `${limitPct}%`
              : unhealthySources.length > 0
                ? `${unhealthySources.length} err`
                : "ok"}
          </div>
        </div>
      </section>
    );
  }

  return (
    <section aria-label="Annunciator panel" className="annunciators">
      <button
        type="button"
        className={`tile tile-clickable ${waiting > 0 ? "tile-caution" : ""}`}
        onClick={() => onSelectFilter(activeFilter === "waiting" ? null : "waiting")}
        title="Filter waiting sessions"
      >
        <div className="label">Waiting for input</div>
        <div className="tile-val mono">
          {waiting}
          <span className="tile-sub">{waiting === 1 ? "agent" : "agents"}</span>
        </div>
      </button>

      <button
        type="button"
        className={`tile tile-clickable ${failed > 0 ? "tile-warning" : ""}`}
        onClick={() => onSelectFilter(activeFilter === "failed" ? null : "failed")}
        title="Filter failed sessions"
      >
        <div className="label">Error</div>
        <div className="tile-val mono">
          {failed}
          <span className="tile-sub">{failed === 1 ? "session" : "sessions"}</span>
        </div>
      </button>

      <div className="tile">
        <div className="label">Next finish</div>
        <div className="tile-val mono">
          {nextFinish && nextFinishDur ? (
            <>
              {nextFinishDur}
              {nextFinish.title ? <span className="tile-sub">{nextFinish.title}</span> : null}
            </>
          ) : (
            <span style={{ color: "var(--faint)" }}>—</span>
          )}
        </div>
      </div>

      {balances.map((b) => {
        const alert = balanceHasAlert(b, alerts);
        const cls =
          alert?.level === "warning"
            ? "tile-warning"
            : alert?.level === "caution"
              ? "tile-caution"
              : "";
        if (b.kind === "limit" && b.limit && b.limit > 0) {
          const pct = Math.round((b.amount / b.limit) * 100);
          return (
            <div key={`${b.provider}:${b.source}`} className={`tile ${cls}`}>
              <div className="label">{providerLabel(b.provider)} · month</div>
              <div className="tile-val mono">
                {pct}%<span className="tile-sub">of limit</span>
              </div>
            </div>
          );
        }
        return (
          <div key={`${b.provider}:${b.source}`} className={`tile ${cls}`}>
            <div className="label">{providerLabel(b.provider)} · balance</div>
            <div className="tile-val mono">{formatCurrency(b.amount, b.currency)}</div>
          </div>
        );
      })}

      <div className={`tile ${unhealthySources.length > 0 ? "tile-warning" : ""}`}>
        <div className="label">Sources</div>
        <div
          className="tile-val mono"
          style={{
            color:
              unhealthySources.length > 0
                ? "var(--failed-text)"
                : sources.length > 0
                  ? "var(--done)"
                  : "var(--muted)",
          }}
        >
          {unhealthySources.length > 0
            ? unhealthySources[0][0]
            : sources.length > 0
              ? "ok"
              : "none"}
        </div>
      </div>
    </section>
  );
}
