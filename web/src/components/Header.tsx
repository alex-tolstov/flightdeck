import type { ReactNode } from "react";
import { formatShortDate, formatTimeHM, formatTimeHMS, formatUtcHM } from "../format";
import type { QuotaConfig, QuotaWindow, StreamStatus, SystemMetrics } from "../types";
import { QuotaStrip } from "./QuotaStrip";

interface HeaderProps {
  now: Date;
  lastSync: Date | null;
  sourceCount: number;
  providerCount: number;
  streamStatus: StreamStatus;
  quotas: QuotaWindow[];
  quotaConfig: QuotaConfig;
  system: SystemMetrics | null;
  layoutControl?: ReactNode;
  onOpenPalette: () => void;
}

export function Header({
  now,
  lastSync,
  sourceCount,
  providerCount,
  streamStatus,
  quotas,
  quotaConfig,
  system,
  layoutControl,
  onOpenPalette,
}: HeaderProps) {
  const nowMs = now.getTime();
  const syncText = lastSync ? formatTimeHMS(lastSync) : "--:--:--";
  const syncShort = lastSync ? formatTimeHM(lastSync) : "--:--";
  const statusColor =
    streamStatus === "live"
      ? "#3DD68C"
      : streamStatus === "reconnecting" || streamStatus === "connecting"
        ? "#F5A524"
        : "#F26D6D";

  return (
    <>
      <header className="header desktop-only">
        <div className="header-brand">
          <svg
            width="28"
            height="28"
            viewBox="0 0 28 28"
            fill="none"
            stroke="#E6EAF0"
            strokeWidth="1.5"
            aria-hidden="true"
          >
            <circle cx="14" cy="14" r="11" />
            <circle cx="14" cy="14" r="4" stroke={statusColor} />
            <path d="M14 1v6M14 21v6M1 14h6M21 14h6" />
          </svg>
          <div>
            <div className="brand-title">Flightdeck</div>
            <div className="brand-sub mono">
              {sourceCount} {sourceCount === 1 ? "source" : "sources"} · {providerCount}{" "}
              {providerCount === 1 ? "provider" : "providers"} · sync {syncText}
            </div>
          </div>
        </div>

        <QuotaStrip quotas={quotas} config={quotaConfig} system={system} nowMs={nowMs} />

        <div className="header-right">
          <div className="clock-utc mono">UTC {formatUtcHM(now)}</div>
          <div className="clock-local mono">
            {formatTimeHM(now)}
            <span className="clock-date">{formatShortDate(now)}</span>
          </div>
          {layoutControl}
          <button type="button" className="btn cmd-btn" onClick={onOpenPalette}>
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="7" />
              <path d="M20 20l-3.5-3.5" />
            </svg>
            <span className="cmd-label">Command or search</span> <span className="mono">⌘K</span>
          </button>
        </div>
      </header>

      <header className="header mobile-only">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%" }}>
          <div>
            <div className="brand-title">Flightdeck</div>
            <div className="brand-sub mono">
              {formatShortDate(now)} · sync {syncShort}
            </div>
          </div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 500 }}>
            {formatTimeHM(now)}
          </div>
        </div>
        {quotas.length > 0 || system ? (
          <QuotaStrip quotas={quotas} config={quotaConfig} system={system} nowMs={nowMs} compact />
        ) : null}
      </header>
    </>
  );
}
