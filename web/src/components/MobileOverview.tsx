import {
  PHASE_META,
  STATE_META,
  formatEta,
  formatTokens,
  providerColor,
  providerLabel,
  runDisplayName,
} from "../format";
import type { OverviewResponse, RunState, RunView, UsageSummary } from "../types";
import { Annunciators } from "./Annunciators";

interface MobileOverviewProps {
  overview: OverviewResponse | null;
  runs: RunView[];
  usage: UsageSummary | null;
  nowMs: number;
  onInspectRun: (runId: string) => void;
  onJumpFilter: (state: RunState | null) => void;
}

export function MobileOverview({
  overview,
  runs,
  usage,
  nowMs,
  onInspectRun,
  onJumpFilter,
}: MobileOverviewProps) {
  const waitingRuns = runs.filter((r) => r.state === "waiting");
  const activeRuns = runs.filter((r) => r.state === "working" || r.state === "failed");

  const providerTotals = (usage?.providers ?? []).map((p) => {
    const src = p.sources.find((s) => s.source === p.provider) ?? p.sources[0];
    return {
      provider: p.provider,
      tokens: src?.total_tokens ?? 0,
    };
  });
  const totalDayTokens = Math.max(
    1,
    providerTotals.reduce((acc, p) => acc + p.tokens, 0),
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <Annunciators
        overview={overview}
        nowMs={nowMs}
        activeFilter={null}
        onSelectFilter={onJumpFilter}
        compact
      />

      {waitingRuns.length > 0 ? (
        <section style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <h2 className="label">Waiting for you</h2>
          {waitingRuns.map((run) => {
            const activeIdx = run.phases.findIndex((p) => p.state !== "done");
            const cur = activeIdx === -1 ? run.phases.length : activeIdx + 1;
            const modelsText = run.models.map((m) => m.model).join(" · ");
            return (
              <article
                key={run.id}
                style={{
                  border: "1px solid var(--waiting)",
                  background: "var(--waiting-bg)",
                  borderRadius: 10,
                  padding: 12,
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="dot" style={{ background: "var(--waiting)" }} />
                  <span className="mono" style={{ fontWeight: 500 }}>
                    {runDisplayName(run)}
                  </span>
                  {modelsText ? (
                    <span
                      className="mono"
                      style={{
                        marginLeft: "auto",
                        fontSize: 11,
                        color: "var(--muted)",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        maxWidth: "45%",
                      }}
                    >
                      {modelsText}
                    </span>
                  ) : null}
                </div>
                {run.message ? (
                  <div style={{ color: "var(--waiting-text)" }}>{run.message}</div>
                ) : null}
                {run.phases.length > 0 ? (
                  <>
                    <div className="phase-bar">
                      {run.phases.map((p) => (
                        <div
                          key={p.id}
                          className="phase-seg"
                          style={{
                            height: 5,
                            background: PHASE_META[p.state]?.color ?? "#1F2630",
                          }}
                        />
                      ))}
                    </div>
                    <div className="mono" style={{ fontSize: 12, color: "var(--muted)" }}>
                      phase {cur}/{run.phases.length} · ETA {formatEta(run, nowMs)}
                    </div>
                  </>
                ) : null}
                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    className="btn"
                    style={{ flex: 1 }}
                    onClick={() => onInspectRun(run.id)}
                  >
                    Details
                  </button>
                  <button
                    type="button"
                    className="btn btn-amber"
                    style={{ flex: 1 }}
                    disabled={!run.url}
                    onClick={() => {
                      if (run.url) window.open(run.url, "_blank", "noopener,noreferrer");
                    }}
                    title={run.url ? "Open session" : "Interactive reply coming soon"}
                  >
                    Reply
                  </button>
                </div>
              </article>
            );
          })}
        </section>
      ) : null}

      <section style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <h2 className="label">Active sessions</h2>
        {activeRuns.length === 0 ? (
          <div style={{ color: "var(--muted)", fontSize: 13 }}>No running or failed sessions.</div>
        ) : (
          activeRuns.map((run) => {
            const st = STATE_META[run.state];
            const activeIdx = run.phases.findIndex((p) => p.state !== "done");
            const phaseFraction =
              run.phases.length > 0
                ? `${activeIdx === -1 ? run.phases.length : activeIdx + 1}/${run.phases.length}`
                : "";
            return (
              <button
                key={run.id}
                type="button"
                onClick={() => onInspectRun(run.id)}
                className="mono"
                style={{
                  all: "unset",
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  fontSize: 13,
                  minHeight: 36,
                }}
              >
                <span className="dot" style={{ background: st.dot }} />
                <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {runDisplayName(run)}
                </span>
                <span
                  style={{
                    color: run.state === "failed" ? "var(--failed-text)" : "var(--muted)",
                  }}
                >
                  {run.state === "failed"
                    ? "error"
                    : [phaseFraction, formatEta(run, nowMs)].filter(Boolean).join(" · ")}
                </span>
              </button>
            );
          })
        )}
      </section>

      {providerTotals.length > 0 ? (
        <section style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <h2 className="label">Tokens today</h2>
          {providerTotals.map((p) => {
            const pct = Math.max(4, Math.round((p.tokens / totalDayTokens) * 100));
            return (
              <div
                key={p.provider}
                className="mono"
                style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}
              >
                <span
                  className="dot-sq"
                  style={{ background: providerColor(p.provider) }}
                />
                <span style={{ width: 92 }}>{providerLabel(p.provider)}</span>
                <div className="model-track">
                  <div
                    style={{
                      width: `${pct}%`,
                      height: "100%",
                      background: providerColor(p.provider),
                    }}
                  />
                </div>
                <span style={{ width: 44, textAlign: "right" }}>{formatTokens(p.tokens)}</span>
              </div>
            );
          })}
        </section>
      ) : null}
    </div>
  );
}
