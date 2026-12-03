import { useEffect, useRef, useState } from "react";
import {
  ALL_PANELS,
  BUILTIN_PRESETS,
  PANEL_LABELS,
  collectVisiblePanels,
} from "../layout";
import type {
  CardDensity,
  ContainerWidth,
  LayoutStore,
  PanelId,
} from "../layout";

interface LayoutMenuProps {
  store: LayoutStore;
  onApplyPreset: (presetId: string) => void;
  onApplySaved: (savedId: string) => void;
  onSaveNamed: (name: string) => void;
  onDeleteSaved: (savedId: string) => void;
  onSetWidth: (w: ContainerWidth) => void;
  onSetDensity: (d: CardDensity) => void;
  onTogglePanel: (panelId: PanelId) => void;
  onReset: () => void;
}

const WIDTH_OPTIONS: Array<{ id: ContainerWidth; label: string }> = [
  { id: "1440", label: "1440px" },
  { id: "1920", label: "Wide" },
  { id: "full", label: "Full" },
];

const DENSITY_OPTIONS: Array<{ id: CardDensity; label: string }> = [
  { id: "compact", label: "Compact" },
  { id: "standard", label: "Standard" },
  { id: "wide", label: "Wide" },
];

export function LayoutMenu({
  store,
  onApplyPreset,
  onApplySaved,
  onSaveNamed,
  onDeleteSaved,
  onSetWidth,
  onSetDensity,
  onTogglePanel,
  onReset,
}: LayoutMenuProps) {
  const [open, setOpen] = useState(false);
  const [draftName, setDraftName] = useState("");
  const anchorRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (anchorRef.current && !anchorRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const visiblePanels = collectVisiblePanels(store.current.tree);
  const activeBuiltin = BUILTIN_PRESETS.find((p) => p.id === store.activePresetId);
  const activeSaved = store.saved.find((s) => s.id === store.activePresetId);
  const buttonLabel = activeBuiltin?.name ?? activeSaved?.name ?? "Custom";

  return (
    <div className="layout-menu-anchor" ref={anchorRef}>
      <button
        type="button"
        className={`btn layout-trigger-btn ${open ? "layout-trigger-open" : ""}`}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((v) => !v)}
        title="Configure workspace layout, presets, width, and visible panels"
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          aria-hidden="true"
        >
          <rect x="3" y="3" width="18" height="18" rx="2" />
          <path d="M12 3v18M12 12h9" />
        </svg>
        <span className="layout-trigger-label">{buttonLabel}</span>
      </button>

      {open ? (
        <div className="layout-popover" role="dialog" aria-label="Workspace layout settings">
          <div className="quota-popover-head">
            <span className="label">Workspace layout</span>
            <button
              type="button"
              className="quota-link-btn mono"
              onClick={() => {
                onReset();
              }}
            >
              Reset
            </button>
          </div>

          <div className="layout-section">
            <div className="layout-sec-label mono">Presets</div>
            <div className="layout-preset-grid">
              {BUILTIN_PRESETS.map((p) => {
                const active = store.activePresetId === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    className={`layout-preset-btn ${active ? "layout-preset-active" : ""}`}
                    onClick={() => onApplyPreset(p.id)}
                    title={p.description}
                  >
                    <span className="layout-preset-name">{p.name}</span>
                    {active ? <span className="mono" style={{ fontSize: 10 }}>✓</span> : null}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="layout-section">
            <div className="layout-sec-label mono">Saved layouts</div>
            {store.saved.length > 0 ? (
              <div className="layout-saved-list">
                {store.saved.map((s) => {
                  const active = store.activePresetId === s.id;
                  return (
                    <div key={s.id} className="layout-saved-row">
                      <button
                        type="button"
                        className={`layout-saved-btn ${active ? "layout-preset-active" : ""}`}
                        onClick={() => onApplySaved(s.id)}
                      >
                        <span className="layout-preset-name">{s.name}</span>
                        {active ? <span className="mono" style={{ fontSize: 10 }}>✓</span> : null}
                      </button>
                      <button
                        type="button"
                        className="layout-saved-del"
                        onClick={() => onDeleteSaved(s.id)}
                        title={`Delete "${s.name}"`}
                        aria-label={`Delete saved layout ${s.name}`}
                      >
                        ✕
                      </button>
                    </div>
                  );
                })}
              </div>
            ) : null}
            <form
              className="layout-save-form"
              onSubmit={(e) => {
                e.preventDefault();
                const name = draftName.trim();
                if (!name) return;
                onSaveNamed(name);
                setDraftName("");
              }}
            >
              <input
                type="text"
                className="layout-save-input"
                placeholder="Save current layout as…"
                maxLength={40}
                value={draftName}
                onChange={(e) => setDraftName(e.target.value)}
              />
              <button
                type="submit"
                className="btn layout-save-submit"
                disabled={!draftName.trim()}
              >
                Save
              </button>
            </form>
          </div>

          <div className="quota-mode-row">
            <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>
              Width
            </span>
            <div className="quota-mode-seg" role="group" aria-label="Container width">
              {WIDTH_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`quota-mode-btn mono ${
                    store.current.containerWidth === opt.id ? "active" : ""
                  }`}
                  onClick={() => onSetWidth(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="quota-mode-row">
            <span className="mono" style={{ fontSize: 11, color: "var(--muted)" }}>
              Agent cards
            </span>
            <div className="quota-mode-seg" role="group" aria-label="Agent card density">
              {DENSITY_OPTIONS.map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  className={`quota-mode-btn mono ${
                    store.current.cardDensity === opt.id ? "active" : ""
                  }`}
                  onClick={() => onSetDensity(opt.id)}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="layout-section">
            <div className="layout-sec-label mono">Panels</div>
            <div className="quota-popover-list">
              {ALL_PANELS.map((panelId) => {
                const on = visiblePanels.has(panelId);
                return (
                  <button
                    key={panelId}
                    type="button"
                    className="quota-popover-item"
                    aria-pressed={on}
                    onClick={() => onTogglePanel(panelId)}
                  >
                    <span className="quota-popover-name">{PANEL_LABELS[panelId]}</span>
                    <span className={`quota-switch ${on ? "on" : ""}`} aria-hidden="true" />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="quota-popover-foot">
            <span className="mono" style={{ fontSize: 10, color: "var(--faint)" }}>
              Drag any pane tab to split or stack
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
