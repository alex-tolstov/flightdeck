import { useEffect, useMemo, useRef, useState } from "react";
import { STATE_META, runDisplayName } from "../format";
import type { Period, RunState, RunView } from "../types";

interface CommandPaletteProps {
  open: boolean;
  runs: RunView[];
  onClose: () => void;
  onSelectRun: (runId: string) => void;
  onFilterState: (state: RunState | null) => void;
  onChangePeriod: (period: Period) => void;
  onRefresh: () => void;
}

interface PaletteAction {
  id: string;
  label: string;
  meta: string;
  dot?: string;
  run: () => void;
}

export function CommandPalette({
  open,
  runs,
  onClose,
  onSelectRun,
  onFilterState,
  onChangePeriod,
  onRefresh,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [idx, setIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setIdx(0);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [open]);

  const actions = useMemo<PaletteAction[]>(() => {
    const runActions: PaletteAction[] = runs.map((r) => ({
      id: `run:${r.id}`,
      label: runDisplayName(r),
      meta: `${STATE_META[r.state].label}${r.message ? ` · ${r.message}` : ""}`,
      dot: STATE_META[r.state].dot,
      run: () => onSelectRun(r.id),
    }));

    const quick: PaletteAction[] = [
      { id: "filter:all", label: "Show all active agents", meta: "filter", run: () => onFilterState(null) },
      { id: "filter:waiting", label: "Filter: waiting for input", meta: "filter", dot: STATE_META.waiting.dot, run: () => onFilterState("waiting") },
      { id: "filter:failed", label: "Filter: errors", meta: "filter", dot: STATE_META.failed.dot, run: () => onFilterState("failed") },
      { id: "filter:working", label: "Filter: working", meta: "filter", dot: STATE_META.working.dot, run: () => onFilterState("working") },
      { id: "period:today", label: "Usage: Today", meta: "period", run: () => onChangePeriod("today") },
      { id: "period:7d", label: "Usage: 7 days", meta: "period", run: () => onChangePeriod("7d") },
      { id: "period:30d", label: "Usage: Month (30d)", meta: "period", run: () => onChangePeriod("30d") },
      { id: "refresh", label: "Refresh all data now", meta: "action", run: onRefresh },
    ];

    const all = [...runActions, ...quick];
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (a) => a.label.toLowerCase().includes(q) || a.meta.toLowerCase().includes(q),
    );
  }, [runs, query, onSelectRun, onFilterState, onChangePeriod, onRefresh]);

  if (!open) return null;

  const safeIdx = Math.min(idx, Math.max(0, actions.length - 1));

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
      onClick={onClose}
    >
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <input
          ref={inputRef}
          className="modal-input"
          placeholder="Jump to agent, filter state, or switch period…"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setIdx(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              onClose();
            } else if (e.key === "ArrowDown") {
              e.preventDefault();
              setIdx((v) => Math.min(actions.length - 1, v + 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setIdx((v) => Math.max(0, v - 1));
            } else if (e.key === "Enter" && actions[safeIdx]) {
              e.preventDefault();
              actions[safeIdx].run();
              onClose();
            }
          }}
        />
        <div className="modal-list">
          {actions.length === 0 ? (
            <div className="empty-state">No matches</div>
          ) : (
            actions.map((a, i) => (
              <button
                key={a.id}
                type="button"
                className={`modal-item ${i === safeIdx ? "modal-item-sel" : ""}`}
                onClick={() => {
                  a.run();
                  onClose();
                }}
              >
                {a.dot ? <span className="dot" style={{ background: a.dot }} /> : null}
                <span className="mono" style={{ fontWeight: 500 }}>
                  {a.label}
                </span>
                <span
                  className="mono"
                  style={{
                    marginLeft: "auto",
                    fontSize: 11,
                    color: "var(--muted)",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                    maxWidth: "50%",
                  }}
                >
                  {a.meta}
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
