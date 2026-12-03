import { useEffect, useState } from "react";
import {
  PHASE_META,
  STATE_META,
  TONE_COLORS,
  TONE_FILLS,
  checklistMirrorsPhases,
  formatCurrency,
  formatDurationMs,
  formatPhaseDuration,
  formatStatusEtaLabel,
  formatTimeHM,
  formatTokens,
  modelTotalTokens,
  phaseDurationMs,
  providerColor,
  providerLabel,
  runDisplayName,
} from "../format";
import type { ArtifactRef, DirectiveItem, PanelChart, RunView, SubagentRun } from "../types";

interface AgentPanelDrawerProps {
  run: RunView;
  nowMs: number;
  directives: DirectiveItem[];
  docked?: boolean;
  onToggleDock?: () => void;
  onClose: () => void;
  onRequestStatus: (runId: string) => Promise<boolean>;
  onReply: (runId: string, text: string, dialogId?: string | null) => Promise<boolean>;
  onDismissDialog: (runId: string, dialogId?: string | null) => Promise<boolean>;
  onRename: (runId: string, title: string) => Promise<boolean>;
  onSendNote: (runId: string, text: string) => Promise<boolean>;
}

function artifactHref(runId: string, art: ArtifactRef): string {
  if (art.kind === "url") return art.target;
  return `/api/runs/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(art.id)}`;
}

function subagentDuration(sub: SubagentRun, nowMs: number): string {
  if (typeof sub.duration_seconds === "number" && Number.isFinite(sub.duration_seconds)) {
    return formatDurationMs(sub.duration_seconds * 1000);
  }
  const start = Date.parse(sub.started_at);
  const end = sub.finished_at
    ? Date.parse(sub.finished_at)
    : sub.state === "running"
      ? nowMs
      : start;
  const diff = Math.max(0, end - start);
  return sub.state === "running" ? `${formatDurationMs(diff)} …` : formatDurationMs(diff);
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
  docked = false,
  onToggleDock,
  onClose,
  onRequestStatus,
  onReply,
  onDismissDialog,
  onRename,
  onSendNote,
}: AgentPanelDrawerProps) {
  const [replyText, setReplyText] = useState("");
  const [noteText, setNoteText] = useState("");
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [showAllArtifacts, setShowAllArtifacts] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (editingTitle) setEditingTitle(false);
        else if (!docked) onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, editingTitle, docked]);

  useEffect(() => {
    setReplyText("");
    setNoteText("");
    setEditingTitle(false);
    setShowAllArtifacts(false);
  }, [run.id]);

  const st = STATE_META[run.state] ?? STATE_META.working;
  const panel = run.panel;
  const dialog = panel?.dialog ?? null;
  const runActive = run.state === "working";
  const frozenAtMs = Date.parse(run.ended_at || run.updated_at);
  const elapsedMs = Math.max(
    0,
    (runActive ? nowMs : frozenAtMs) - Date.parse(run.started_at),
  );

  const phaseMsList = run.phases.map((p) =>
    phaseDurationMs(p, nowMs, runActive ? undefined : frozenAtMs),
  );
  const maxPhaseMs = Math.max(1, ...phaseMsList);

  const subagents = panel?.subagents ?? [];
  const runningSubagents = subagents.filter((s) => s.state === "running");
  const finishedSubagents = subagents.filter((s) => s.state !== "running").reverse();

  const artifacts = panel?.artifacts ?? [];
  const visibleArtifacts = showAllArtifacts ? artifacts : artifacts.slice(0, 6);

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

  const handleDismiss = async () => {
    setBusy("dismiss");
    await onDismissDialog(run.id, dialog?.id ?? null);
    setBusy(null);
  };

  const handleSubmitNote = async () => {
    if (!noteText.trim()) return;
    setBusy("note");
    const ok = await onSendNote(run.id, noteText);
    if (ok) setNoteText("");
    setBusy(null);
  };

  const isDialogOpen = Boolean(dialog && !dialog.answered_at && !dialog.dismissed_at);
  const isDialogExpired = Boolean(dialog && !dialog.answered_at && dialog.dismissed_at);

  const rawChecklist = panel?.checklist ?? [];
  const distinctChecklist = checklistMirrorsPhases(rawChecklist, run.phases) ? [] : rawChecklist;

  const handleSaveTitle = async () => {
    if (!titleDraft.trim()) return;
    setBusy("rename");
    const ok = await onRename(run.id, titleDraft);
    setBusy(null);
    if (ok) setEditingTitle(false);
  };

  const content = (
      <aside
        className={`drawer ${docked ? "drawer-docked" : ""}`}
        role={docked ? "complementary" : "dialog"}
        aria-modal={docked ? undefined : true}
        aria-label={`Agent panel for ${runDisplayName(run)}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-header">
          <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, flex: 1 }}>
            <span className="dot" style={{ background: st.dot }} />
            <div style={{ minWidth: 0, flex: 1 }}>
              {editingTitle ? (
                <form
                  className="inline-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleSaveTitle();
                  }}
                >
                  <input
                    className="text-input"
                    style={{ padding: "4px 8px", fontSize: 13 }}
                    value={titleDraft}
                    onChange={(e) => setTitleDraft(e.target.value)}
                    autoFocus
                  />
                  <button
                    type="submit"
                    className="btn btn-amber"
                    style={{ minHeight: 28, padding: "2px 8px", fontSize: 11 }}
                    disabled={busy === "rename" || !titleDraft.trim()}
                  >
                    Save
                  </button>
                </form>
              ) : (
                <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                  <div className="drawer-title mono">{runDisplayName(run)}</div>
                  <button
                    type="button"
                    className="btn"
                    style={{ minHeight: 22, padding: "1px 6px", fontSize: 11 }}
                    title="Rename session"
                    onClick={() => {
                      setTitleDraft(runDisplayName(run));
                      setEditingTitle(true);
                    }}
                  >
                    ✎
                  </button>
                </div>
              )}
              <div className="drawer-sub mono">
                <span style={{ color: st.text }}>{st.label}</span>
                {run.harness ? ` · ${run.harness}` : ""}
                {` · span ${formatDurationMs(elapsedMs)} · ${formatStatusEtaLabel(run, nowMs)}`}
              </div>
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            {onToggleDock ? (
              <button
                type="button"
                className={`btn desktop-only ${docked ? "btn-docked" : ""}`}
                onClick={onToggleDock}
                title={
                  docked
                    ? "Undock inspector back to slide-over drawer"
                    : "Pin inspector as a persistent side pane"
                }
              >
                {docked ? "◫ Float" : "◫ Dock"}
              </button>
            ) : null}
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

          {/* Dialog states: Open -> Answered -> Auto-expired (dim collapsed note per Q2) */}
          {isDialogOpen && dialog ? (
            <section className="dialog-card dialog-card-open">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="label" style={{ color: "var(--waiting-text)" }}>
                  Waiting for your response
                </span>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <span className="chip">{dialog.kind}</span>
                  <button
                    type="button"
                    className="btn"
                    style={{ minHeight: 24, padding: "2px 8px", fontSize: 11 }}
                    disabled={busy === "dismiss"}
                    onClick={() => void handleDismiss()}
                    title="Dismiss this question if the agent already proceeded"
                  >
                    Dismiss
                  </button>
                </div>
              </div>
              <div style={{ fontSize: 14, color: "var(--text)" }}>{dialog.prompt}</div>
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
            </section>
          ) : dialog && dialog.answered_at ? (
            <section className="dialog-card dialog-card-done">
              <div className="label" style={{ color: "var(--done-text)" }}>
                Dialog answered
              </div>
              <div style={{ fontSize: 13, color: "var(--muted)" }}>{dialog.prompt}</div>
              <div className="mono" style={{ fontSize: 12, color: "var(--done-text)" }}>
                ✓ Sent: {dialog.answer}
              </div>
            </section>
          ) : isDialogExpired && dialog ? (
            <details className="expired-dialog">
              <summary className="mono">
                Expired question (
                {dialog.dismissed_reason === "timeout"
                  ? "timed out"
                  : dialog.dismissed_reason === "user_dismissed"
                    ? "dismissed"
                    : "agent resumed on its own"}
                )
              </summary>
              <div style={{ marginTop: 6, color: "var(--faint)", fontSize: 12 }}>
                {dialog.prompt}
              </div>
            </details>
          ) : null}

          {/* 1 · MISSION PHASES + 2 · CURRENT PHASE STEPS (2-Tier Hierarchy) */}
          {run.phases.length > 0 || distinctChecklist.length > 0 ? (
            <section className="tier-box">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="label">
                  1 · Mission phases ({run.phases_done}/{run.phases.length} done)
                </span>
                <span className="mono" style={{ fontSize: 11, color: "var(--faint)" }}>
                  time spent per phase
                </span>
              </div>

              {run.phases.length > 0 ? (
                <>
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
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {run.phases.map((p, idx) => {
                      const pm = PHASE_META[p.state] ?? PHASE_META.todo;
                      const ms = phaseMsList[idx] ?? 0;
                      const pct = ms > 0 ? Math.max(5, Math.round((ms / maxPhaseMs) * 100)) : 0;
                      const icon =
                        p.state === "done"
                          ? "✓"
                          : p.state === "active"
                            ? "▸"
                            : p.state === "waiting"
                              ? "◷"
                              : p.state === "failed"
                                ? "✗"
                                : "○";
                      return (
                        <div key={p.id} className="phase-timing-row mono">
                          <span style={{ color: pm.labelColor, width: 14 }}>{icon}</span>
                          <span
                            className="phase-timing-name"
                            style={{
                              color: p.state === "active" ? "var(--text)" : pm.textColor,
                              fontWeight: p.state === "active" ? 600 : 400,
                            }}
                            title={p.name}
                          >
                            {idx + 1}. {p.name}
                          </span>
                          <div className="drawer-bar-track">
                            {pct > 0 ? (
                              <div
                                className="drawer-bar-fill"
                                style={{ width: `${pct}%`, background: pm.color }}
                              />
                            ) : null}
                          </div>
                          <span
                            className="phase-timing-dur"
                            style={{
                              color:
                                p.state === "active"
                                  ? "var(--working)"
                                  : p.state === "done" && ms > 0
                                    ? "var(--done-text)"
                                    : "var(--faint)",
                            }}
                          >
                            {formatPhaseDuration(p, nowMs, runActive, frozenAtMs) || "—"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </>
              ) : (
                <div className="hint mono">No top-level mission phases reported yet.</div>
              )}

              {/* Tier 2 nested right inside Mission Phases (only when distinct from phases) */}
              {distinctChecklist.length > 0 ? (
                <div className="subtier-box">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                    <span className="label" style={{ color: "var(--working)" }}>
                      2 · Current phase steps
                      {run.current_phase_name ? ` · ${run.current_phase_name}` : ""}
                    </span>
                    <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>
                      {distinctChecklist.filter((c) => c.done).length}/{distinctChecklist.length} done
                    </span>
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
                    {distinctChecklist.map((item) => (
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
                </div>
              ) : null}
            </section>
          ) : null}

          {/* 3 · ORCHESTRATOR SUBAGENTS */}
          {subagents.length > 0 ? (
            <section className="tier-box">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span className="label">
                  3 · Subagents ({runningSubagents.length} running · {finishedSubagents.length} done)
                </span>
                {runningSubagents.length > 0 ? (
                  <span className="chip chip-subagent">active</span>
                ) : null}
              </div>

              {runningSubagents.map((sub) => (
                <div key={sub.id} className="subagent-row mono">
                  <span className="dot" style={{ background: "var(--working)" }} />
                  <strong>{sub.agent_type}</strong>
                  <span className="subagent-desc" title={sub.description ?? undefined}>
                    {sub.description ?? "running"}
                  </span>
                  <span style={{ color: "var(--working)", flex: "none" }}>
                    {subagentDuration(sub, nowMs)}
                  </span>
                </div>
              ))}

              {finishedSubagents.length > 0 ? (
                <details className="subagent-history" open={runningSubagents.length === 0}>
                  <summary className="mono">
                    Completed subagents ({finishedSubagents.length})
                  </summary>
                  <div style={{ display: "flex", flexDirection: "column", gap: 5, marginTop: 6 }}>
                    {finishedSubagents.slice(0, 10).map((sub) => (
                      <div key={sub.id} className="subagent-row subagent-row-done mono">
                        <span
                          className="dot"
                          style={{
                            background: sub.state === "failed" ? "var(--failed)" : "var(--done)",
                          }}
                        />
                        <span>{sub.agent_type}</span>
                        <span className="subagent-desc" title={sub.description ?? undefined}>
                          {sub.description ?? sub.state}
                        </span>
                        <span style={{ color: "var(--faint)", flex: "none" }}>
                          {subagentDuration(sub, nowMs)}
                        </span>
                      </div>
                    ))}
                  </div>
                </details>
              ) : null}
            </section>
          ) : null}

          {panel?.summary ? (
            <section className="drawer-section">
              <div className="label">Latest summary</div>
              <div className="summary-box">{panel.summary}</div>
            </section>
          ) : null}

          {panel?.metrics && panel.metrics.length > 0 ? (
            <section className="drawer-section">
              <div className="label">Metrics</div>
              <div className="drawer-metrics mono">
                {panel.metrics.map((m, i) => (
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

          {artifacts.length > 0 ? (
            <section className="drawer-section">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <div className="label">Artifacts &amp; links ({artifacts.length})</div>
                {artifacts.length > 6 ? (
                  <button
                    type="button"
                    className="btn"
                    style={{ minHeight: 24, padding: "2px 8px", fontSize: 11 }}
                    onClick={() => setShowAllArtifacts((v) => !v)}
                  >
                    {showAllArtifacts ? "Show top 6" : `Show all (${artifacts.length})`}
                  </button>
                ) : null}
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {visibleArtifacts.map((art) => (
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

          {run.tokens > 0 || (panel?.charts?.length ?? 0) > 0 ? (
            <section className="drawer-section">
              <div className="label">Token &amp; activity graphs</div>
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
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
  );

  if (docked) return content;

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      {content}
    </div>
  );
}
