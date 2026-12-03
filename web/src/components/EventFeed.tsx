import { useMemo } from "react";
import { formatTimeHM } from "../format";
import type { EventItem, EventLevel, RunView, StreamStatus } from "../types";

interface EventFeedProps {
  events: EventItem[];
  runs: RunView[];
  streamStatus: StreamStatus;
  onSelectRun?: (runId: string) => void;
  embedded?: boolean;
}

const LEVEL_COLOR: Record<EventLevel, string> = {
  info: "var(--text)",
  success: "var(--done-text)",
  warning: "var(--waiting-text)",
  error: "var(--failed-text)",
};

function normalizeLegacyText(text: string): string {
  const deduped = text.replace(/^Subagent\s+subagent\s+(started|finished)\b/i, "Subagent $1");
  return deduped.replace(
    /^Subagent\s+([A-Za-z0-9._-]+)\s+(started|finished)\b/,
    "$1 subagent $2",
  );
}

function formatEventText(rawText: string, badge: string | null): string {
  let text = normalizeLegacyText(rawText);
  if (!badge) return text;
  const lower = text.toLowerCase();
  const badgeLower = badge.toLowerCase();
  if (lower.startsWith(`${badgeLower} · `)) {
    text = text.slice(badge.length + 3);
  } else if (lower.startsWith(`${badgeLower}: `)) {
    text = text.slice(badge.length + 2);
  } else if (lower.startsWith(`${badgeLower} `)) {
    const rest = text.slice(badge.length + 1);
    if (/^(is |started\b|finished\b|failed\b)/i.test(rest)) {
      text = rest;
    }
  }
  return normalizeLegacyText(text);
}

export function EventFeed({
  events,
  runs,
  streamStatus,
  onSelectRun,
  embedded = false,
}: EventFeedProps) {
  const runsById = useMemo(() => new Map(runs.map((r) => [r.id, r])), [runs]);

  const statusLabel =
    streamStatus === "live"
      ? "● live"
      : streamStatus === "reconnecting"
        ? "● reconnecting"
        : streamStatus === "connecting"
          ? "● connecting"
          : "● offline";
  const statusColor =
    streamStatus === "live"
      ? "var(--done)"
      : streamStatus === "offline"
        ? "var(--failed)"
        : "var(--waiting)";

  return (
    <section className={embedded ? "feed-panel feed-panel-embedded" : "panel feed-panel"}>
      {embedded ? null : (
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
          <h2 className="label">Event feed</h2>
          <span className="mono" style={{ fontSize: 12, color: statusColor }}>
            {statusLabel}
          </span>
        </div>
      )}

      {events.length === 0 ? (
        <div className="empty-state">No events yet. Waiting for agent activity…</div>
      ) : (
        <div className="feed-list">
          {events.map((ev, idx) => {
            const run = ev.run_id ? runsById.get(ev.run_id) : undefined;
            const dataProject =
              typeof ev.data?.project === "string" && ev.data.project ? ev.data.project : null;
            const dataTitle =
              typeof ev.data?.run_title === "string" && ev.data.run_title
                ? ev.data.run_title
                : null;
            const project = dataProject ?? run?.project ?? null;
            const runTitle = dataTitle ?? run?.title ?? null;
            const badge = project ?? runTitle;
            const tooltipParts: string[] = [];
            if (project) tooltipParts.push(project);
            if (runTitle && runTitle !== project) tooltipParts.push(runTitle);
            if (run?.harness) tooltipParts.push(`(${run.harness})`);
            const badgeTitle =
              tooltipParts.length > 0
                ? `${tooltipParts.join(" · ")}${run && onSelectRun ? " — click to inspect" : ""}`
                : undefined;
            const displayText = formatEventText(ev.text, badge);

            return (
              <div key={`${ev.ts}-${ev.kind}-${idx}`} className="feed-row">
                <span className="feed-ts">{formatTimeHM(ev.ts)}</span>
                {badge ? (
                  ev.run_id && onSelectRun ? (
                    <button
                      type="button"
                      className="feed-project feed-project-btn"
                      onClick={() => onSelectRun(ev.run_id!)}
                      title={badgeTitle}
                    >
                      {badge}
                    </button>
                  ) : (
                    <span className="feed-project" title={badgeTitle}>
                      {badge}
                    </span>
                  )
                ) : null}
                <span
                  className="feed-text"
                  style={{ color: LEVEL_COLOR[ev.level] ?? "var(--text)" }}
                >
                  {displayText}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
