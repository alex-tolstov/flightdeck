import {
  PHASE_META,
  STATE_META,
  formatDurationMs,
  formatEta,
  formatTokens,
  phaseDurationMs,
  providerColor,
  runDisplayName,
} from "../format";
import type { RunView } from "../types";

interface AgentCardProps {
  run: RunView;
  selected: boolean;
  nowMs: number;
  onSelect: () => void;
}

export function AgentCard({ run, selected, nowMs, onSelect }: AgentCardProps) {
  const st = STATE_META[run.state] ?? STATE_META.working;
  const runActive = run.state === "working";
  const frozenAtMs = Date.parse(run.ended_at || run.updated_at);
  const elapsedMs = Math.max(
    0,
    (runActive ? nowMs : frozenAtMs) - Date.parse(run.started_at),
  );

  const activePhaseIdx = run.phases.findIndex((p) => p.state !== "done");
  const activePhase =
    activePhaseIdx === -1 ? run.phases[run.phases.length - 1] ?? null : run.phases[activePhaseIdx];
  const activePhaseDur = activePhase
    ? phaseDurationMs(activePhase, nowMs, runActive ? undefined : frozenAtMs)
    : 0;

  const phaseSummary =
    run.phases.length > 0
      ? `phase ${activePhaseIdx === -1 ? run.phases_done : activePhaseIdx + 1}/${run.phases.length}${
          run.current_phase_name ? ` · ${run.current_phase_name}` : ""
        }${activePhaseDur > 0 ? ` (${formatDurationMs(activePhaseDur)})` : ""}`
      : "no mission phases";

  const artifactCount = run.panel?.artifacts?.length ?? 0;

  return (
    <article
      className={`agent-card ${selected ? "agent-card-selected" : ""}`}
      style={{
        borderColor: selected ? "var(--working)" : st.border,
        background: st.bg,
      }}
    >
      <button
        type="button"
        className="agent-head"
        onClick={onSelect}
        aria-pressed={selected}
        title="Open per-agent panel"
      >
        <span className="dot" style={{ background: st.dot }} />
        <span className="agent-name mono">{runDisplayName(run)}</span>
        {run.harness ? <span className="chip">{run.harness}</span> : null}
        {run.active_subagents > 0 ? (
          <span className="chip chip-subagent">
            {run.active_subagents} {run.active_subagents === 1 ? "subagent" : "subagents"}
          </span>
        ) : null}
        {run.has_open_dialog ? (
          <span className="chip chip-dialog">reply needed</span>
        ) : null}
        <span className="agent-state mono" style={{ color: st.text }}>
          {st.label}
        </span>
        <span className="agent-chev mono" aria-hidden="true">
          ▸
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
          <span>
            {phaseSummary}
            {run.subtasks_total > 0 ? ` · ${run.subtasks_done}/${run.subtasks_total} steps` : ""}
            {artifactCount > 0 ? ` · ${artifactCount} ${artifactCount === 1 ? "file" : "files"}` : ""}
          </span>
          <span>
            {run.state === "working" || run.state === "waiting" ? "ETA " : ""}
            <span style={{ color: "var(--text)" }}>{formatEta(run, nowMs)}</span>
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
    </article>
  );
}
