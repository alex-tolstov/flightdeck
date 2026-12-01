import {
  PHASE_META,
  STATE_META,
  formatCurrency,
  formatDurationMs,
  formatEta,
  formatPhaseDuration,
  formatTimeHM,
  formatTokens,
  modelTotalTokens,
  providerColor,
  providerLabel,
  runDisplayName,
} from "../format";
import type { RunView } from "../types";

interface AgentCardProps {
  run: RunView;
  open: boolean;
  nowMs: number;
  onToggle: () => void;
}

export function AgentCard({ run, open, nowMs, onToggle }: AgentCardProps) {
  const st = STATE_META[run.state] ?? STATE_META.working;
  const elapsedMs = Math.max(
    0,
    (run.ended_at ? Date.parse(run.ended_at) : nowMs) - Date.parse(run.started_at),
  );

  const activePhaseIdx = run.phases.findIndex((p) => p.state !== "done");
  const curIdx = activePhaseIdx === -1 ? run.phases.length - 1 : activePhaseIdx;
  const phaseSummary =
    run.phases.length > 0
      ? `phase ${activePhaseIdx === -1 ? run.phases_done : curIdx + 1}/${run.phases.length}${
          run.current_phase_name ? ` · ${run.current_phase_name}` : ""
        } · ${run.phases_done} done`
      : "no phases reported";

  const totalIn = run.models.reduce(
    (s, m) => s + m.input_tokens + m.cache_read_tokens + m.cache_write_tokens,
    0,
  );
  const totalOut = run.models.reduce((s, m) => s + m.output_tokens, 0);

  const processRows: Array<[string, string]> = [];
  if (run.pid !== null) processRows.push(["pid", String(run.pid)]);
  if (run.host) processRows.push(["host", `${run.host} · ${run.location}`]);
  else processRows.push(["location", run.location]);
  if (run.cwd) processRows.push(["cwd", run.cwd]);
  if (run.branch) processRows.push(["branch", run.branch]);
  processRows.push(["started", formatTimeHM(run.started_at)]);
  if (totalIn > 0 || totalOut > 0) {
    processRows.push(["in / out", `${formatTokens(totalIn)} / ${formatTokens(totalOut)}`]);
  }
  if (run.cost_usd !== null) {
    processRows.push(["cost", formatCurrency(run.cost_usd)]);
  }
  processRows.push(["source", run.source]);

  return (
    <article
      className={`agent-card ${open ? "agent-card-open" : ""}`}
      style={{ borderColor: st.border, background: st.bg }}
    >
      <button
        type="button"
        className="agent-head"
        onClick={onToggle}
        aria-expanded={open}
      >
        <span className="dot" style={{ background: st.dot }} />
        <span className="agent-name mono">{runDisplayName(run)}</span>
        {run.harness ? <span className="chip">{run.harness}</span> : null}
        <span className="chip">{run.location}</span>
        <span className="agent-state mono" style={{ color: st.text }}>
          {st.label}
        </span>
        <span className="agent-chev mono" aria-hidden="true">
          {open ? "▴" : "▾"}
        </span>
      </button>

      {run.message ? (
        <div className="agent-msg" style={{ color: st.text }}>
          {run.message}
        </div>
      ) : null}

      <div className="phase-wrap">
        {run.phases.length > 0 ? (
          <div className="phase-bar" role="img" aria-label={phaseSummary}>
            {run.phases.map((p) => (
              <div
                key={p.id}
                className="phase-seg"
                style={{ background: PHASE_META[p.state]?.color ?? "#1F2630" }}
                title={`${p.name} (${PHASE_META[p.state]?.label ?? p.state})`}
              />
            ))}
          </div>
        ) : null}
        <div className="phase-meta mono">
          <span>{phaseSummary}</span>
          <span>
            ETA <span style={{ color: "var(--text)" }}>{formatEta(run, nowMs)}</span>
          </span>
        </div>
      </div>

      <div className="agent-foot">
        {run.models.map((m, i) => (
          <span key={`${m.model}-${m.role ?? i}`} className="chip">
            <span
              className="dot-sq"
              style={{ width: 6, height: 6, background: providerColor(m.provider) }}
            />
            {m.model}
          </span>
        ))}
        <span className="agent-stats mono">
          {formatDurationMs(elapsedMs)} · {formatTokens(run.tokens)} tok
        </span>
      </div>

      {open ? (
        <div className="agent-details">
          <div className="detail-col">
            <div className="label">Phases</div>
            <div className="detail-list">
              {run.phases.length > 0 ? (
                run.phases.map((p, idx) => {
                  const pm = PHASE_META[p.state] ?? PHASE_META.todo;
                  return (
                    <div key={p.id} className="kv-row">
                      <span className="phase-st" style={{ color: pm.labelColor }}>
                        {pm.label}
                      </span>
                      <span style={{ flex: 1, color: pm.textColor }}>
                        {idx + 1}. {p.name}
                      </span>
                      <span style={{ color: "var(--faint)" }}>
                        {formatPhaseDuration(p, nowMs)}
                      </span>
                    </div>
                  );
                })
              ) : (
                <div className="kv-row" style={{ color: "var(--faint)" }}>
                  No phase breakdown yet
                </div>
              )}
            </div>
          </div>

          <div className="detail-col">
            <div className="label">Models</div>
            <div className="detail-list">
              {run.models.length > 0 ? (
                run.models.map((m, idx) => (
                  <div
                    key={`${m.model}-${m.role ?? idx}`}
                    style={{ display: "flex", flexDirection: "column", gap: 2 }}
                  >
                    <div className="kv-row">
                      <span
                        className="dot-sq"
                        style={{
                          width: 6,
                          height: 6,
                          background: providerColor(m.provider),
                          marginTop: 6,
                        }}
                      />
                      <span style={{ flex: 1 }}>{m.model}</span>
                      <span style={{ color: "var(--muted)" }}>
                        {formatTokens(modelTotalTokens(m))}
                      </span>
                    </div>
                    <div className="kv-row" style={{ color: "var(--faint)", paddingLeft: 16 }}>
                      {m.role ?? "agent"} · {m.provider ? providerLabel(m.provider) : "unknown"}
                    </div>
                  </div>
                ))
              ) : (
                <div className="kv-row" style={{ color: "var(--faint)" }}>
                  No model usage reported
                </div>
              )}
            </div>
          </div>

          <div className="detail-col">
            <div className="label">Process</div>
            <div className="detail-list" style={{ gap: 4 }}>
              {processRows.map(([k, v]) => (
                <div key={k} className="kv-row">
                  <span className="proc-k">{k}</span>
                  <span className="proc-v">{v}</span>
                </div>
              ))}
            </div>
          </div>

          {run.log_tail.length > 0 ? (
            <div style={{ flex: "1 1 100%", minWidth: 0 }}>
              <div className="label">Last output</div>
              <div className="log-box mono">
                {run.log_tail.map((line, i) => (
                  <div key={i} className="log-line">
                    {line}
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          <div className="agent-actions">
            {run.url ? (
              <a
                href={run.url}
                target="_blank"
                rel="noreferrer"
                className="btn btn-amber"
              >
                Open session ↗
              </a>
            ) : (
              <button
                type="button"
                className={`btn ${run.state === "waiting" ? "btn-amber" : ""}`}
                disabled
                title="Interactive reply requires backend action support (see roadmap)"
              >
                Reply to agent
              </button>
            )}
            <button
              type="button"
              className="btn"
              disabled
              title="Open terminal requires backend action support (see roadmap)"
            >
              Open terminal
            </button>
            <button
              type="button"
              className="btn"
              disabled
              title="Full log viewer is planned on the roadmap"
            >
              Full log
            </button>
            <button
              type="button"
              className="btn btn-danger"
              style={{ marginLeft: "auto" }}
              disabled
              title="Stopping sessions requires backend action support (see roadmap)"
            >
              Stop
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}
