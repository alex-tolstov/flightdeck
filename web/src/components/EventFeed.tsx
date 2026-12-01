import { formatTimeHM } from "../format";
import type { EventItem, EventLevel, StreamStatus } from "../types";

interface EventFeedProps {
  events: EventItem[];
  streamStatus: StreamStatus;
}

const LEVEL_COLOR: Record<EventLevel, string> = {
  info: "var(--text)",
  success: "var(--done-text)",
  warning: "var(--waiting-text)",
  error: "var(--failed-text)",
};

export function EventFeed({ events, streamStatus }: EventFeedProps) {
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
    <section className="panel feed-panel">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <h2 className="label">Event feed</h2>
        <span className="mono" style={{ fontSize: 12, color: statusColor }}>
          {statusLabel}
        </span>
      </div>

      {events.length === 0 ? (
        <div className="empty-state">No events yet. Waiting for agent activity…</div>
      ) : (
        <div className="feed-list">
          {events.map((ev, idx) => (
            <div key={`${ev.ts}-${ev.kind}-${idx}`} className="feed-row">
              <span className="feed-ts">{formatTimeHM(ev.ts)}</span>
              <span
                className="feed-text"
                style={{ color: LEVEL_COLOR[ev.level] ?? "var(--text)" }}
              >
                {ev.text}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
