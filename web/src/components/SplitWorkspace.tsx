import { useCallback, useRef, useState } from "react";
import type { DragEvent, MouseEvent as ReactMouseEvent, ReactNode } from "react";
import { PANEL_LABELS, clampRatio } from "../layout";
import type { DropZone, LayoutNode, LeafNode, PanelId, SplitNode } from "../layout";

interface SplitWorkspaceProps {
  tree: LayoutNode | null;
  maximizedPanel: PanelId | null;
  renderPanel: (id: PanelId) => ReactNode;
  renderTabBadge?: (id: PanelId) => ReactNode;
  onRatioChange: (splitId: string, ratio: number) => void;
  onSwapSplit: (splitId: string) => void;
  onSelectTab: (leafId: string, panelId: PanelId) => void;
  onToggleCollapse: (leafId: string) => void;
  onToggleMaximize: (panelId: PanelId) => void;
  onHidePanel: (panelId: PanelId) => void;
  onMovePanel: (panelId: PanelId, targetLeafId: string, zone: DropZone) => void;
  onShowAll: () => void;
}

const ZONE_LABELS: Record<DropZone, string> = {
  left: "Split Left",
  right: "Split Right",
  top: "Split Top",
  bottom: "Split Bottom",
  center: "Stack as Tab",
};

function computeDropZone(rect: DOMRect, clientX: number, clientY: number): DropZone {
  const rx = (clientX - rect.left) / Math.max(1, rect.width);
  const ry = (clientY - rect.top) / Math.max(1, rect.height);
  const margin = 0.27;
  const distLeft = rx;
  const distRight = 1 - rx;
  const distTop = ry;
  const distBottom = 1 - ry;
  const minDist = Math.min(distLeft, distRight, distTop, distBottom);
  if (minDist >= margin) return "center";
  if (minDist === distLeft) return "left";
  if (minDist === distRight) return "right";
  if (minDist === distTop) return "top";
  return "bottom";
}

interface DropTargetState {
  leafId: string;
  zone: DropZone;
}

export function SplitWorkspace({
  tree,
  maximizedPanel,
  renderPanel,
  renderTabBadge,
  onRatioChange,
  onSwapSplit,
  onSelectTab,
  onToggleCollapse,
  onToggleMaximize,
  onHidePanel,
  onMovePanel,
  onShowAll,
}: SplitWorkspaceProps) {
  const [dragPanel, setDragPanel] = useState<PanelId | null>(null);
  const [dropTarget, setDropTarget] = useState<DropTargetState | null>(null);
  const [draggingSplitId, setDraggingSplitId] = useState<string | null>(null);

  const handleDragStart = useCallback((panelId: PanelId, e: DragEvent) => {
    setDragPanel(panelId);
    e.dataTransfer.effectAllowed = "move";
    try {
      e.dataTransfer.setData("text/plain", panelId);
    } catch {
      // ignore restricted dataTransfer
    }
  }, []);

  const handleDragEnd = useCallback(() => {
    setDragPanel(null);
    setDropTarget(null);
  }, []);

  const handleLeafDragOver = useCallback(
    (leaf: LeafNode, e: DragEvent<HTMLDivElement>) => {
      if (!dragPanel) return;
      // Dropping the sole tab onto its own leaf is a no-op
      if (leaf.tabs.length === 1 && leaf.tabs[0] === dragPanel) return;

      const rect = e.currentTarget.getBoundingClientRect();
      const zone = computeDropZone(rect, e.clientX, e.clientY);

      // Dropping a tab onto center of its own multi-tab leaf is a no-op
      if (zone === "center" && leaf.tabs.includes(dragPanel)) {
        if (dropTarget?.leafId === leaf.id) setDropTarget(null);
        return;
      }

      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      if (!dropTarget || dropTarget.leafId !== leaf.id || dropTarget.zone !== zone) {
        setDropTarget({ leafId: leaf.id, zone });
      }
    },
    [dragPanel, dropTarget],
  );

  const handleLeafDrop = useCallback(
    (leaf: LeafNode, e: DragEvent<HTMLDivElement>) => {
      e.preventDefault();
      const dropped =
        dragPanel ??
        ((e.dataTransfer.getData("text/plain") || null) as PanelId | null);
      if (!dropped) {
        setDropTarget(null);
        return;
      }
      const rect = e.currentTarget.getBoundingClientRect();
      const zone = computeDropZone(rect, e.clientX, e.clientY);
      setDragPanel(null);
      setDropTarget(null);
      onMovePanel(dropped, leaf.id, zone);
    },
    [dragPanel, onMovePanel],
  );

  if (maximizedPanel) {
    return (
      <div className="workspace-root">
        <div className="pane pane-maximized">
          <div className="pane-bar">
            <div className="pane-tabs">
              <div className="pane-tab pane-tab-active">
                <span>{PANEL_LABELS[maximizedPanel]}</span>
                {renderTabBadge ? renderTabBadge(maximizedPanel) : null}
              </div>
            </div>
            <div className="pane-actions">
              <button
                type="button"
                className="pane-icon-btn pane-icon-btn-active"
                onClick={() => onToggleMaximize(maximizedPanel)}
                title="Restore split layout"
                aria-label="Restore split layout"
              >
                ⤡
              </button>
            </div>
          </div>
          <div className="pane-body">{renderPanel(maximizedPanel)}</div>
        </div>
      </div>
    );
  }

  if (!tree) {
    return (
      <div className="panel workspace-empty">
        <div className="label" style={{ marginBottom: 8 }}>
          All panels hidden
        </div>
        <p style={{ margin: "0 0 12px", color: "var(--muted)", fontSize: 13 }}>
          Restore panels from the Layout menu in the top bar, or reset all panels now.
        </p>
        <button type="button" className="btn btn-active" onClick={onShowAll}>
          Show all panels
        </button>
      </div>
    );
  }

  return (
    <div className={`workspace-root ${dragPanel ? "workspace-dragging" : ""}`}>
      <NodeRenderer
        node={tree}
        dragPanel={dragPanel}
        dropTarget={dropTarget}
        draggingSplitId={draggingSplitId}
        setDraggingSplitId={setDraggingSplitId}
        renderPanel={renderPanel}
        renderTabBadge={renderTabBadge}
        onRatioChange={onRatioChange}
        onSwapSplit={onSwapSplit}
        onSelectTab={onSelectTab}
        onToggleCollapse={onToggleCollapse}
        onToggleMaximize={onToggleMaximize}
        onHidePanel={onHidePanel}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
        onLeafDragOver={handleLeafDragOver}
        onLeafDrop={handleLeafDrop}
        onLeafDragLeave={(leafId) => {
          setDropTarget((cur) => (cur?.leafId === leafId ? null : cur));
        }}
      />
    </div>
  );
}

interface NodeRendererProps {
  node: LayoutNode;
  dragPanel: PanelId | null;
  dropTarget: DropTargetState | null;
  draggingSplitId: string | null;
  setDraggingSplitId: (id: string | null) => void;
  renderPanel: (id: PanelId) => ReactNode;
  renderTabBadge?: (id: PanelId) => ReactNode;
  onRatioChange: (splitId: string, ratio: number) => void;
  onSwapSplit: (splitId: string) => void;
  onSelectTab: (leafId: string, panelId: PanelId) => void;
  onToggleCollapse: (leafId: string) => void;
  onToggleMaximize: (panelId: PanelId) => void;
  onHidePanel: (panelId: PanelId) => void;
  onDragStart: (panelId: PanelId, e: DragEvent) => void;
  onDragEnd: () => void;
  onLeafDragOver: (leaf: LeafNode, e: DragEvent<HTMLDivElement>) => void;
  onLeafDrop: (leaf: LeafNode, e: DragEvent<HTMLDivElement>) => void;
  onLeafDragLeave: (leafId: string) => void;
}

function NodeRenderer(props: NodeRendererProps) {
  const { node } = props;
  if (node.type === "split") {
    return <SplitBranch {...props} node={node} />;
  }
  return <LeafPane {...props} node={node} />;
}

function SplitBranch(props: Omit<NodeRendererProps, "node"> & { node: SplitNode }) {
  const { node, draggingSplitId, setDraggingSplitId, onRatioChange, onSwapSplit } = props;
  const rowRef = useRef<HTMLDivElement>(null);

  const startResize = (e: ReactMouseEvent<HTMLDivElement>) => {
    if (node.direction !== "row") return;
    e.preventDefault();
    const container = rowRef.current;
    if (!container) return;
    setDraggingSplitId(node.id);
    const rect = container.getBoundingClientRect();

    const onMove = (ev: MouseEvent) => {
      const ratio = clampRatio((ev.clientX - rect.left) / Math.max(1, rect.width));
      onRatioChange(node.id, ratio);
    };
    const onUp = () => {
      setDraggingSplitId(null);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
    };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  if (node.direction === "col") {
    return (
      <div className="split-col">
        <div className="split-col-child">
          <NodeRenderer {...props} node={node.first} />
        </div>
        <div className="split-col-sep">
          <button
            type="button"
            className="split-swap-btn mono"
            onClick={() => onSwapSplit(node.id)}
            title="Swap top and bottom sections"
            aria-label="Swap top and bottom sections"
          >
            ⇅
          </button>
        </div>
        <div className="split-col-child">
          <NodeRenderer {...props} node={node.second} />
        </div>
      </div>
    );
  }

  const pct = (node.ratio * 100).toFixed(2);
  const isResizing = draggingSplitId === node.id;

  return (
    <div ref={rowRef} className="split-row">
      <div className="split-row-first" style={{ flexBasis: `calc(${pct}% - 6px)` }}>
        <NodeRenderer {...props} node={node.first} />
      </div>
      <div
        className={`split-gutter-v ${isResizing ? "split-gutter-v-active" : ""}`}
        role="separator"
        aria-orientation="vertical"
        title="Drag to resize · Double-click for 50/50"
        onMouseDown={startResize}
        onDoubleClick={() => onRatioChange(node.id, 0.5)}
      >
        <div className="split-gutter-line" />
        <button
          type="button"
          className="split-swap-btn split-swap-btn-v mono"
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => {
            e.stopPropagation();
            onSwapSplit(node.id);
          }}
          title="Swap left and right"
          aria-label="Swap left and right"
        >
          ⇄
        </button>
      </div>
      <div className="split-row-second">
        <NodeRenderer {...props} node={node.second} />
      </div>
    </div>
  );
}

function LeafPane(props: Omit<NodeRendererProps, "node"> & { node: LeafNode }) {
  const {
    node,
    dragPanel,
    dropTarget,
    renderPanel,
    renderTabBadge,
    onSelectTab,
    onToggleCollapse,
    onToggleMaximize,
    onHidePanel,
    onDragStart,
    onDragEnd,
    onLeafDragOver,
    onLeafDrop,
    onLeafDragLeave,
  } = props;

  const active = node.tabs.includes(node.activeTab) ? node.activeTab : node.tabs[0];
  const isDropHere = dropTarget?.leafId === node.id;

  return (
    <div
      className={`pane ${node.collapsed ? "pane-collapsed" : ""} ${
        isDropHere ? "pane-drop-active" : ""
      }`}
      onDragOver={(e) => onLeafDragOver(node, e)}
      onDrop={(e) => onLeafDrop(node, e)}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          onLeafDragLeave(node.id);
        }
      }}
    >
      <div className="pane-bar">
        <div className="pane-tabs" role="tablist" aria-label="Pane panels">
          {node.tabs.map((panelId) => {
            const isActive = panelId === active;
            const isDragged = dragPanel === panelId;
            return (
              <button
                key={panelId}
                type="button"
                role="tab"
                aria-selected={isActive}
                draggable
                className={`pane-tab ${isActive ? "pane-tab-active" : ""} ${
                  isDragged ? "pane-tab-dragging" : ""
                }`}
                onClick={() => onSelectTab(node.id, panelId)}
                onDragStart={(e) => onDragStart(panelId, e)}
                onDragEnd={onDragEnd}
                title={`Drag ${PANEL_LABELS[panelId]} onto any pane to split or stack as tabs`}
              >
                <span className="pane-grip" aria-hidden="true">
                  ⋮⋮
                </span>
                <span>{PANEL_LABELS[panelId]}</span>
                {renderTabBadge ? renderTabBadge(panelId) : null}
              </button>
            );
          })}
        </div>

        <div className="pane-actions">
          <button
            type="button"
            className="pane-icon-btn"
            onClick={() => onToggleCollapse(node.id)}
            title={node.collapsed ? "Expand pane" : "Collapse pane"}
            aria-label={node.collapsed ? "Expand pane" : "Collapse pane"}
          >
            {node.collapsed ? "+" : "−"}
          </button>
          <button
            type="button"
            className="pane-icon-btn"
            onClick={() => onToggleMaximize(active)}
            title={`Maximize ${PANEL_LABELS[active]}`}
            aria-label={`Maximize ${PANEL_LABELS[active]}`}
          >
            ⤢
          </button>
          <button
            type="button"
            className="pane-icon-btn pane-icon-btn-close"
            onClick={() => onHidePanel(active)}
            title={`Hide ${PANEL_LABELS[active]}`}
            aria-label={`Hide ${PANEL_LABELS[active]}`}
          >
            ✕
          </button>
        </div>
      </div>

      {!node.collapsed ? <div className="pane-body">{renderPanel(active)}</div> : null}

      {isDropHere && dropTarget ? (
        <div className="pane-drop-overlay" aria-hidden="true">
          <div className={`pane-drop-zone pane-drop-${dropTarget.zone}`}>
            <span className="pane-drop-label mono">{ZONE_LABELS[dropTarget.zone]}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
