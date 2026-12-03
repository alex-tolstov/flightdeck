import { useEffect, useMemo, useRef, useState } from "react";
import { STATE_META, runDisplayName } from "../format";
import { BUILTIN_PRESETS } from "../layout";
import type { CardDensity, ContainerWidth, SavedLayout } from "../layout";
import type { Period, RunState, RunView } from "../types";

interface CommandPaletteProps {
  open: boolean;
  runs: RunView[];
  savedLayouts?: SavedLayout[];
  inspectorDocked?: boolean;
  onClose: () => void;
  onSelectRun: (runId: string) => void;
  onFilterState: (state: RunState | null) => void;
  onChangePeriod: (period: Period) => void;
  onApplyPreset?: (presetId: string) => void;
  onApplySavedLayout?: (savedId: string) => void;
  onSetContainerWidth?: (w: ContainerWidth) => void;
  onSetCardDensity?: (d: CardDensity) => void;
  onToggleDockInspector?: () => void;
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
  savedLayouts = [],
  inspectorDocked = false,
  onClose,
  onSelectRun,
  onFilterState,
  onChangePeriod,
  onApplyPreset,
  onApplySavedLayout,
  onSetContainerWidth,
  onSetCardDensity,
  onToggleDockInspector,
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

    const layoutActions: PaletteAction[] = [];
    if (onApplyPreset) {
      for (const p of BUILTIN_PRESETS) {
        layoutActions.push({
          id: `layout:preset:${p.id}`,
          label: `Layout: ${p.name}`,
          meta: p.description,
          run: () => onApplyPreset(p.id),
        });
      }
    }
    if (onApplySavedLayout) {
      for (const s of savedLayouts) {
        layoutActions.push({
          id: `layout:saved:${s.id}`,
          label: `Layout: ${s.name}`,
          meta: "saved layout",
          run: () => onApplySavedLayout(s.id),
        });
      }
    }
    if (onSetContainerWidth) {
      layoutActions.push(
        { id: "width:1440", label: "Width: Standard (1440px)", meta: "layout", run: () => onSetContainerWidth("1440") },
        { id: "width:1920", label: "Width: Wide (1920px)", meta: "layout", run: () => onSetContainerWidth("1920") },
        { id: "width:full", label: "Width: Full screen (100%)", meta: "layout", run: () => onSetContainerWidth("full") },
      );
    }
    if (onSetCardDensity) {
      layoutActions.push(
        { id: "density:compact", label: "Agent cards: Compact", meta: "layout", run: () => onSetCardDensity("compact") },
        { id: "density:standard", label: "Agent cards: Standard", meta: "layout", run: () => onSetCardDensity("standard") },
        { id: "density:wide", label: "Agent cards: Wide", meta: "layout", run: () => onSetCardDensity("wide") },
      );
    }
    if (onToggleDockInspector) {
      layoutActions.push({
        id: "inspector:dock",
        label: inspectorDocked
          ? "Inspector: Float as slide-over drawer"
          : "Inspector: Dock as side pane",
        meta: "layout",
        run: onToggleDockInspector,
      });
    }

    const all = [...runActions, ...quick, ...layoutActions];
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (a) => a.label.toLowerCase().includes(q) || a.meta.toLowerCase().includes(q),
    );
  }, [
    runs,
    savedLayouts,
    inspectorDocked,
    query,
    onSelectRun,
    onFilterState,
    onChangePeriod,
    onApplyPreset,
    onApplySavedLayout,
    onSetContainerWidth,
    onSetCardDensity,
    onToggleDockInspector,
    onRefresh,
  ]);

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
          placeholder="Jump to agent, switch layout, filter state, or change period…"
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
