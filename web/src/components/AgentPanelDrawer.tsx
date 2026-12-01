import { useEffect, useState } from "react";
import {
  PHASE_META,
  STATE_META,
  TONE_COLORS,
  TONE_FILLS,
  formatCurrency,
  formatDurationMs,
  formatEta,
  formatPhaseDuration,
  formatTimeHM,
  formatTokens,
  modelTotalTokens,
  phaseDurationMs,
  providerColor,
  providerLabel,
  runDisplayName,
} from "../format";
import type { ArtifactRef, DirectiveItem, PanelChart, RunView } from "../types";

interface AgentPanelDrawerProps {
  run: RunView;
  nowMs: number;
  directives: DirectiveItem[];
  onClose: () => void;
  onRequestStatus: (runId: string) => Promise<boolean>;
  onReply: (runId: string, text: string, dialogId?: string | null) => Promise<boolean>;
  onSendNote: (runId: string, text: string) => Promise<boolean>;
}

function artifactHref(runId: string, art: ArtifactRef): string {
  if (art.kind === "url") return art.target;
  return `/api/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(art.id)}`;
}

function MiniChart({ chart }: { chart: PanelChart }) {
  const max = Math.max(1e-6, ...chart.points.map((p) => p.value));
  const unit = chart.unit ? ` ${chart.unit}` : "";

  if (chart.kind === "sparkline" && chart.points.length >= 2) {
    const w = 280;
    const h = 54;
    const pad = 6;
    const min = Math.min(...chart.points.map((p) => p.value));
    const span = Math.max(1e-6, max - min);
    const coords = chart.points.map((p, i) => {
      const x = pad + (i / (chart.points.length - 1)) * (w - pad * 2);
      const y = h - pad - ((p.value - min) / span) * (h - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const last = chart.points[chart.points.length - 1];
    return (
      <div className="drawer-chart-card">
        <div className="drawer-chart-head mono">
          <span>{chart.title}</span>
          <span style={{ color: TONE_COLORS[last.tone] }}>
            {last.value}
            {unit}
          </span>
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="sparkline-svg" role="img" aria-label={chart.title}>
          <polyline
            fill="none"
            stroke="#4CC9F0"
            strokeWidth="2"
            strokeLinejoin="round"
            strokeLinecap="round"
            points={coords.join(" ")}
          />
        </svg>
      </div>
    );
  }

  return (
    <div className="drawer-chart-card">
      <div className="drawer-chart-head mono">
        <span>{chart.title}</span>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
        {chart.points.map((pt, idx) => {
          const pct =
            chart.kind === "progress"
              ? Math.max(2, Math.min(100, pt.value))
              : Math.max(4, Math.round((pt.value / max) * 100));
          return (
            <div key={`${pt.label}-${idx}`} className="drawer-bar-row mono">
              <span className="drawer-bar-label" title={pt.label}>
                {pt.label}
              </span>
              <div className="drawer-bar-track">
                <div
                  className="drawer-bar-fill"
                  style={{ width: `${pct}%`, background: TONE_FILLS[pt.tone] }}
                />
              </div>
              <span className="drawer-bar-val">
                {pt.value}
                {unit}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function AgentPanelDrawer({
  run,
  nowMs,
  directives,
  onClose,
  onRequestStatus,
  onReply,
  onSendNote,
}: AgentPanelDrawerProps) {
  const [replyText, setReplyText] = useState("");
  const [noteText, setNoteText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    setReplyText("");
    setNoteText("");
  }, [run.id]);

  const st = STATE_META[run.state] ?? STATE_META.working;
  const panel = run.panel;
  const dialog = panel?.dialog ?? null;
  const elapsedMs = Math.max(
    0,
    (run.ended_at ? Date.parse(run.ended_at) : nowMs) - Date.parse(run.started_at),
  );

  const phaseDurations = run.phases
    .map((p) => ({ phase: p, ms: phaseDurationMs(p, nowMs) }))
    .filter((x) => x.ms > 0);
  const maxPhaseMs = Math.max(1, ...phaseDurations.map((x) => x.ms));

  const totalIn = run.models.reduce((s, m) => s + m.input_tokens, 0);
  const totalCache = run.models.reduce(
    (s, m) => s + m.cache_read_tokens + m.cache_write_tokens,
    0,
  );
  const totalOut = run.models.reduce((s, m) => s + m.output_tokens, 0);
  const tokenDenom = Math.max(1, totalIn + totalCache + totalOut);

  const latestDirective = directives[0] ?? null;

  const processRows: Array<[string, string]> = [];
  if (run.pid !== null) processRows.push(["pid", String(run.pid)]);
  if (run.host) processRows.push(["host", `${run.host} · ${run.location}`]);
  if (run.cwd) processRows.push(["cwd", run.cwd]);
  if (run.branch) processRows.push(["branch", run.branch]);
  processRows.push(["started", formatTimeHM(run.started_at)]);
  if (run.cost_usd !== null) processRows.push(["cost", formatCurrency(run.cost_usd)]);
  processRows.push(["source", run.source]);
  processRows.push(["id", run.id]);

  const handleAskStatus = async () => {
    setBusy("status");
    await onRequestStatus(run.id);
    setBusy(null);
  };

  const handleSubmitReply = async (text: string) => {
    if (!text.trim()) return;
    setBusy("reply");
    const ok = await onReply(run.id, text, dialog?.id ?? null);
    if (ok) setReplyText("");
    setBusy(null);
  };

  const handleSubmitNote = async () => {
    if (!noteText.trim()) return;
    setBusy("note");
    const ok = await onSendNote(run.id, noteText);
    if (ok) setNoteText("");
    setBusy(null);
  };

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      <aside
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`Agent panel for ${runDisplayName(run)}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, flex: 1 }}>
            <span className="dot" style={{ background: st.dot }} />
            <div style={{ minWidth: 0 }}>
              <div className="drawer-title mono">{runDisplayName(run)}</div>
              <div className="drawer-sub mono">
                <span style={{ color: st.text }}>{st.label}</span>
                {run.harness ? ` · ${run.harness}` : ""}
                {` · ${formatDurationMs(elapsedMs)} · ETA ${formatEta(run, nowMs)}`}
              </div>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <button
              type="button"
              className="btn"
              disabled={busy === "status"}
              onClick={() => void handleAskStatus()}
              title="Queue a status request for the agent's next hook or MCP turn"
            >
              {busy === "status" ? "Sending…" : "↻ Ask status"}
            </button>
            <button type="button" className="btn" onClick={onClose} aria-label="Close panel">
              ✕
            </button>
          </div>
        </div>

        <div className="drawer-body">
          {latestDirective ? (
            <div className="directive-strip mono">
              <span>
                last directive: <strong>{latestDirective.kind.replace("_", " ")}</strong>
              </span>
              <span
                className="chip"
                style={{
                  borderColor:
                    latestDirective.status === "delivered"
                      ? "var(--done-border)"
                      : latestDirective.status === "pending"
                        ? "var(--waiting)"
                        : "var(--control-border)",
                  color:
                    latestDirective.status === "delivered"
                      ? "var(--done-text)"
                      : latestDirective.status === "pending"
                        ? "var(--waiting-text)"
                        : "var(--muted)",
                }}
              >
                {latestDirective.status}
              </span>
            </div>
          ) : null}

          {run.message ? (
            <div className="drawer-message" style={{ color: st.text, borderColor: st.border }}>
              {run.message}
            </div>
          ) : null}

          {dialog ? (
            <section
              className={`dialog-card ${dialog.answered_at ? "dialog-card-done" : "dialog-card-open"}`}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span
                  className="label"
                  style={{ color: dialog.answered_at ? "var(--done-text)" : "var(--waiting-text)" }}
                >
                  {dialog.answered_at ? "Dialog answered" : "Waiting for your response"}
                </span>
                <span className="chip">{dialog.kind}</span>
              </div>
              <div style={{ fontSize: 14, color: "var(--text)" }}>{dialog.prompt}</div>

              {dialog.answered_at ? (
                <div className="mono" style={{ fontSize: 12, color: "var(--done-text)" }}>
                  ✓ Sent: {dialog.answer}
                </div>
              ) : (
                <>
                  {dialog.options.length > 0 ? (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      {dialog.options.map((opt) => (
                        <button
                          key={opt}
                          type="button"
                          className="btn btn-amber"
                          disabled={busy === "reply"}
                          onClick={() => void handleSubmitReply(opt)}
                        >
                          {opt}
                        </button>
                      ))}
                    </div>
                  ) : null}
                  <form
                    className="inline-form"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void handleSubmitReply(replyText);
                    }}
                  >
                    <input
                      className="text-input"
                      placeholder={dialog.placeholder ?? "Type a short reply…"}
                      value={replyText}
                      onChange={(e) => setReplyText(e.target.value)}
                    />
                    <button
                      type="submit"
                      className="btn btn-amber"
                      disabled={busy === "reply" || !replyText.trim()}
                    >
                      Send
                    </button>
                  </form>
                </>
              )}
            </section>
          ) : null}

          {panel?.summary ? (
            <section className="drawer-section">
              <div className="label">Summary</div>
              <div className="summary-box">{panel.summary}</div>
            </section>
          ) : null}

          {(panel?.metrics && panel.metrics.length > 0) || run.subtasks_total > 0 ? (
            <section className="drawer-section">
              <div className="label">Metrics</div>
              <div className="drawer-metrics mono">
                {run.subtasks_total > 0 ? (
                  <div className="drawer-metric">
                    <div className="drawer-metric-k">Subtasks</div>
                    <div
                      className="drawer-metric-v"
                      style={{
                        color:
                          run.subtasks_done === run.subtasks_total
                            ? "var(--done-text)"
                            : "var(--text)",
                      }}
                    >
                      {run.subtasks_done}/{run.subtasks_total}
                    </div>
                  </div>
                ) : null}
                {(panel?.metrics ?? []).map((m, i) => (
                  <div key={`${m.label}-${i}`} className="drawer-metric" title={m.hint ?? undefined}>
                    <div className="drawer-metric-k">{m.label}</div>
                    <div className="drawer-metric-v" style={{ color: TONE_COLORS[m.tone] }}>
                      {m.value}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {panel?.artifacts && panel.artifacts.length > 0 ? (
            <section className="drawer-section">
              <div className="label">Artifacts &amp; links (new tab)</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {panel.artifacts.map((art) => (
                  <a
                    key={art.id}
                    href={artifactHref(run.id, art)}
                    target="_blank"
                    rel="noreferrer"
                    className="btn artifact-link"
                  >
                    ↗ {art.label}
                  </a>
                ))}
              </div>
            </section>
          ) : null}

          {panel?.checklist && panel.checklist.length > 0 ? (
            <section className="drawer-section">
              <div className="label">
                Subtasks ({run.subtasks_done}/{run.subtasks_total})
              </div>
              <div className="checklist">
                {panel.checklist.map((item) => (
                  <div key={item.id} className="checklist-row">
                    <span
                      className="mono"
                      style={{ color: item.done ? "var(--done)" : "var(--working)" }}
                    >
                      {item.done ? "✓" : "○"}
                    </span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ color: item.done ? "var(--muted)" : "var(--text)" }}>
                        {item.text}
                      </div>
                      {item.detail ? (
                        <div className="mono" style={{ fontSize: 11, color: "var(--faint)" }}>
                          {item.detail}
                        </div>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {run.phases.length > 0 ? (
            <section className="drawer-section">
              <div className="label">
                Phases ({run.phases_done}/{run.phases.length})
              </div>
              <div className="phase-bar">
                {run.phases.map((p) => (
                  <div
                    key={p.id}
                    className="phase-seg"
                    style={{ background: PHASE_META[p.state]?.color ?? "#1F2630" }}
                    title={`${p.name} (${PHASE_META[p.state]?.label ?? p.state})`}
                  />
                ))}
              </div>
              <div className="detail-list">
                {run.phases.map((p, idx) => {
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
                })}
              </div>
            </section>
          ) : null}

          {phaseDurations.length > 0 || run.tokens > 0 || (panel?.charts?.length ?? 0) > 0 ? (
            <section className="drawer-section">
              <div className="label">Graphs</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {phaseDurations.length > 0 ? (
                  <div className="drawer-chart-card">
                    <div className="drawer-chart-head mono">
                      <span>Phase durations</span>
                      <span>{formatDurationMs(elapsedMs)} total</span>
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                      {phaseDurations.map(({ phase, ms }) => (
                        <div key={phase.id} className="drawer-bar-row mono">
                          <span className="drawer-bar-label" title={phase.name}>
                            {phase.name}
                          </span>
                          <div className="drawer-bar-track">
                            <div
                              className="drawer-bar-fill"
                              style={{
                                width: `${Math.max(4, Math.round((ms / maxPhaseMs) * 100))}%`,
                                background: PHASE_META[phase.state]?.color ?? "#4CC9F0",
                              }}
                            />
                          </div>
                          <span className="drawer-bar-val">{formatDurationMs(ms)}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                {run.tokens > 0 ? (
                  <div className="drawer-chart-card">
                    <div className="drawer-chart-head mono">
                      <span>Token mix</span>
                      <span>{formatTokens(run.tokens)} tok</span>
                    </div>
                    <div className="token-mix-bar">
                      {totalIn > 0 ? (
                        <div
                          style={{
                            width: `${(totalIn / tokenDenom) * 100}%`,
                            background: "#4CC9F0",
                          }}
                          title={`Input: ${formatTokens(totalIn)}`}
                        />
                      ) : null}
                      {totalCache > 0 ? (
                        <div
                          style={{
                            width: `${(totalCache / tokenDenom) * 100}%`,
                            background: "#A78BFA",
                          }}
                          title={`Cache: ${formatTokens(totalCache)}`}
                        />
                      ) : null}
                      {totalOut > 0 ? (
                        <div
                          style={{
                            width: `${(totalOut / tokenDenom) * 100}%`,
                            background: "#3DD68C",
                          }}
                          title={`Output: ${formatTokens(totalOut)}`}
                        />
                      ) : null}
                    </div>
                    <div className="token-mix-legend mono">
                      <span>
                        <span className="dot-sq" style={{ background: "#4CC9F0" }} /> in{" "}
                        {formatTokens(totalIn)}
                      </span>
                      <span>
                        <span className="dot-sq" style={{ background: "#A78BFA" }} /> cache{" "}
                        {formatTokens(totalCache)}
                      </span>
                      <span>
                        <span className="dot-sq" style={{ background: "#3DD68C" }} /> out{" "}
                        {formatTokens(totalOut)}
                      </span>
                    </div>
                  </div>
                ) : null}

                {(panel?.charts ?? []).map((chart) => (
                  <MiniChart key={chart.id} chart={chart} />
                ))}
              </div>
            </section>
          ) : null}

          <section className="drawer-section">
            <div className="label">Send note to agent</div>
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                void handleSubmitNote();
              }}
            >
              <input
                className="text-input"
                placeholder="Queued for agent's next hook or MCP call…"
                value={noteText}
                onChange={(e) => setNoteText(e.target.value)}
              />
              <button
                type="submit"
                className="btn"
                disabled={busy === "note" || !noteText.trim()}
              >
                Send
              </button>
            </form>
          </section>

          {run.models.length > 0 ? (
            <section className="drawer-section">
              <div className="label">Models</div>
              <div className="detail-list">
                {run.models.map((m, idx) => (
                  <div key={`${m.model}-${m.role ?? idx}`} className="kv-row">
                    <span
                      className="dot-sq"
                      style={{
                        width: 6,
                        height: 6,
                        background: providerColor(m.provider),
                        marginTop: 6,
                      }}
                    />
                    <span style={{ flex: 1 }}>
                      {m.model}{" "}
                      <span style={{ color: "var(--faint)" }}>
                        ({m.role ?? "main"} · {m.provider ? providerLabel(m.provider) : "unknown"})
                      </span>
                    </span>
                    <span style={{ color: "var(--muted)" }}>
                      {formatTokens(modelTotalTokens(m))}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          <section className="drawer-section">
            <div className="label">Process</div>
            <div className="detail-list" style={{ gap: 4 }}>
              {processRows.map(([k, v]) => (
                <div key={k} className="kv-row">
                  <span className="proc-k">{k}</span>
                  <span className="proc-v">{v}</span>
                </div>
              ))}
            </div>
          </section>

          {run.log_tail.length > 0 ? (
            <section className="drawer-section">
              <div className="label">Last output</div>
              <div className="log-box mono">
                {run.log_tail.map((line, i) => (
                  <div key={i} className="log-line">
                    {line}
                  </div>
                ))}
              </div>
            </section>
          ) : null}
        </div>
      </aside>
    </div>
  );
}
