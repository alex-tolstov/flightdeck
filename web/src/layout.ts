export type PanelId = "annunciators" | "agents" | "usage" | "feed";
export type ContainerWidth = "1440" | "1920" | "full";
export type CardDensity = "compact" | "standard" | "wide";
export type SplitDirection = "row" | "col";
export type DropZone = "center" | "left" | "right" | "top" | "bottom";

export interface LeafNode {
  type: "leaf";
  id: string;
  tabs: PanelId[];
  activeTab: PanelId;
  collapsed?: boolean;
}

export interface SplitNode {
  type: "split";
  id: string;
  direction: SplitDirection;
  /** Fraction [0.15, 0.85] allocated to `first` (used for horizontal `row` splits). */
  ratio: number;
  first: LayoutNode;
  second: LayoutNode;
}

export type LayoutNode = LeafNode | SplitNode;

export interface WorkspaceLayout {
  tree: LayoutNode | null;
  containerWidth: ContainerWidth;
  cardDensity: CardDensity;
  inspectorDocked: boolean;
  inspectorWidth: number;
}

export interface SavedLayout {
  id: string;
  name: string;
  layout: WorkspaceLayout;
}

export interface LayoutPreset {
  id: string;
  name: string;
  description: string;
  layout: WorkspaceLayout;
}

export interface LayoutStore {
  activePresetId: string | null;
  current: WorkspaceLayout;
  saved: SavedLayout[];
}

export const ALL_PANELS: PanelId[] = ["annunciators", "agents", "usage", "feed"];

export const PANEL_LABELS: Record<PanelId, string> = {
  annunciators: "Annunciators",
  agents: "Agents",
  usage: "Usage · Providers",
  feed: "Event Feed",
};

const STORAGE_KEY = "flightdeck_layout_v1";

let idCounter = 0;
function nextNodeId(prefix: string): string {
  idCounter += 1;
  return `${prefix}-${Date.now().toString(36)}-${idCounter.toString(36)}`;
}

export function cloneLayout(layout: WorkspaceLayout): WorkspaceLayout {
  return JSON.parse(JSON.stringify(layout)) as WorkspaceLayout;
}

function leaf(id: string, tabs: PanelId[], activeTab?: PanelId): LeafNode {
  return {
    type: "leaf",
    id,
    tabs: [...tabs],
    activeTab: activeTab ?? tabs[0],
  };
}

function split(
  id: string,
  direction: SplitDirection,
  ratio: number,
  first: LayoutNode,
  second: LayoutNode,
): SplitNode {
  return { type: "split", id, direction, ratio, first, second };
}

export const BUILTIN_PRESETS: LayoutPreset[] = [
  {
    id: "classic",
    name: "Classic",
    description: "Annunciators → Agents → Usage (65%) + Event Feed (35%)",
    layout: {
      tree: split(
        "root-classic",
        "col",
        0.15,
        leaf("leaf-ann", ["annunciators"]),
        split(
          "mid-classic",
          "col",
          0.6,
          leaf("leaf-agents", ["agents"]),
          split(
            "bot-classic",
            "row",
            0.65,
            leaf("leaf-usage", ["usage"]),
            leaf("leaf-feed", ["feed"]),
          ),
        ),
      ),
      containerWidth: "1440",
      cardDensity: "standard",
      inspectorDocked: false,
      inspectorWidth: 440,
    },
  },
  {
    id: "operations",
    name: "Operations",
    description: "Agents (66%) on left · Event Feed over Usage (34%) on right",
    layout: {
      tree: split(
        "root-ops",
        "col",
        0.15,
        leaf("leaf-ann", ["annunciators"]),
        split(
          "body-ops",
          "row",
          0.66,
          leaf("leaf-agents", ["agents"]),
          split(
            "right-ops",
            "col",
            0.55,
            leaf("leaf-feed", ["feed"]),
            leaf("leaf-usage", ["usage"]),
          ),
        ),
      ),
      containerWidth: "1920",
      cardDensity: "standard",
      inspectorDocked: false,
      inspectorWidth: 440,
    },
  },
  {
    id: "sidecar",
    name: "Sidecar Tabbed",
    description: "Agents (68%) on left · Tabbed [Event Feed | Usage] on right",
    layout: {
      tree: split(
        "root-sidecar",
        "col",
        0.15,
        leaf("leaf-ann", ["annunciators"]),
        split(
          "body-sidecar",
          "row",
          0.68,
          leaf("leaf-agents", ["agents"]),
          leaf("leaf-sidecar", ["feed", "usage"], "feed"),
        ),
      ),
      containerWidth: "1920",
      cardDensity: "standard",
      inspectorDocked: false,
      inspectorWidth: 440,
    },
  },
  {
    id: "focus",
    name: "Focus",
    description: "Annunciators + full-width Agents (Usage & Feed hidden)",
    layout: {
      tree: split(
        "root-focus",
        "col",
        0.15,
        leaf("leaf-ann", ["annunciators"]),
        leaf("leaf-agents", ["agents"]),
      ),
      containerWidth: "1440",
      cardDensity: "standard",
      inspectorDocked: false,
      inspectorWidth: 440,
    },
  },
  {
    id: "wide3",
    name: "Wide 3-Up",
    description: "Full-bleed 3-column cockpit: Agents | Usage | Event Feed",
    layout: {
      tree: split(
        "root-wide3",
        "col",
        0.15,
        leaf("leaf-ann", ["annunciators"]),
        split(
          "body-wide3",
          "row",
          0.5,
          leaf("leaf-agents", ["agents"]),
          split(
            "right-wide3",
            "row",
            0.52,
            leaf("leaf-usage", ["usage"]),
            leaf("leaf-feed", ["feed"]),
          ),
        ),
      ),
      containerWidth: "full",
      cardDensity: "compact",
      inspectorDocked: false,
      inspectorWidth: 440,
    },
  },
];

export function defaultLayoutStore(): LayoutStore {
  return {
    activePresetId: "classic",
    current: cloneLayout(BUILTIN_PRESETS[0].layout),
    saved: [],
  };
}

export function collectVisiblePanels(node: LayoutNode | null): Set<PanelId> {
  const out = new Set<PanelId>();
  if (!node) return out;
  const walk = (n: LayoutNode) => {
    if (n.type === "leaf") {
      for (const t of n.tabs) out.add(t);
    } else {
      walk(n.first);
      walk(n.second);
    }
  };
  walk(node);
  return out;
}

export function clampRatio(r: number): number {
  if (!Number.isFinite(r)) return 0.5;
  return Math.max(0.18, Math.min(0.82, Math.round(r * 1000) / 1000));
}

export function clampInspectorWidth(w: number): number {
  if (!Number.isFinite(w)) return 440;
  return Math.max(340, Math.min(760, Math.round(w)));
}

export function setSplitRatio(
  node: LayoutNode | null,
  splitId: string,
  ratio: number,
): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") return node;
  if (node.id === splitId) {
    return { ...node, ratio: clampRatio(ratio) };
  }
  const first = setSplitRatio(node.first, splitId, ratio);
  const second = setSplitRatio(node.second, splitId, ratio);
  if (first === node.first && second === node.second) return node;
  if (!first) return second;
  if (!second) return first;
  return { ...node, first, second };
}

export function swapSplitChildren(
  node: LayoutNode | null,
  splitId: string,
): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") return node;
  if (node.id === splitId) {
    return {
      ...node,
      ratio: clampRatio(1 - node.ratio),
      first: node.second,
      second: node.first,
    };
  }
  const first = swapSplitChildren(node.first, splitId);
  const second = swapSplitChildren(node.second, splitId);
  if (first === node.first && second === node.second) return node;
  if (!first) return second;
  if (!second) return first;
  return { ...node, first, second };
}

export function setActiveTab(
  node: LayoutNode | null,
  leafId: string,
  panelId: PanelId,
): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") {
    if (node.id !== leafId || !node.tabs.includes(panelId)) return node;
    return { ...node, activeTab: panelId, collapsed: false };
  }
  const first = setActiveTab(node.first, leafId, panelId);
  const second = setActiveTab(node.second, leafId, panelId);
  if (first === node.first && second === node.second) return node;
  if (!first) return second;
  if (!second) return first;
  return { ...node, first, second };
}

export function toggleLeafCollapsed(
  node: LayoutNode | null,
  leafId: string,
): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") {
    if (node.id !== leafId) return node;
    return { ...node, collapsed: !node.collapsed };
  }
  const first = toggleLeafCollapsed(node.first, leafId);
  const second = toggleLeafCollapsed(node.second, leafId);
  if (first === node.first && second === node.second) return node;
  if (!first) return second;
  if (!second) return first;
  return { ...node, first, second };
}

export function removePanel(
  node: LayoutNode | null,
  panelId: PanelId,
): LayoutNode | null {
  if (!node) return null;
  if (node.type === "leaf") {
    if (!node.tabs.includes(panelId)) return node;
    const nextTabs = node.tabs.filter((t) => t !== panelId);
    if (nextTabs.length === 0) return null;
    const nextActive = nextTabs.includes(node.activeTab) ? node.activeTab : nextTabs[0];
    return { ...node, tabs: nextTabs, activeTab: nextActive };
  }
  const first = removePanel(node.first, panelId);
  const second = removePanel(node.second, panelId);
  if (!first && !second) return null;
  if (!first) return second;
  if (!second) return first;
  if (first === node.first && second === node.second) return node;
  return { ...node, first, second };
}

export function addPanel(node: LayoutNode | null, panelId: PanelId): LayoutNode {
  const existing = collectVisiblePanels(node);
  if (node && existing.has(panelId)) return node;
  const newLeaf = leaf(nextNodeId("leaf"), [panelId]);
  if (!node) return newLeaf;
  if (panelId === "annunciators") {
    return split(nextNodeId("split"), "col", 0.15, newLeaf, node);
  }
  if (panelId === "feed") {
    return split(nextNodeId("split"), "row", 0.68, node, newLeaf);
  }
  return split(nextNodeId("split"), "col", 0.65, node, newLeaf);
}

function findLeafById(node: LayoutNode | null, leafId: string): LeafNode | null {
  if (!node) return null;
  if (node.type === "leaf") return node.id === leafId ? node : null;
  return findLeafById(node.first, leafId) ?? findLeafById(node.second, leafId);
}

function insertIntoLeaf(
  node: LayoutNode,
  targetLeafId: string,
  panelId: PanelId,
  zone: DropZone,
): LayoutNode {
  if (node.type === "leaf") {
    if (node.id !== targetLeafId) return node;
    if (zone === "center") {
      const nextTabs = node.tabs.includes(panelId) ? node.tabs : [...node.tabs, panelId];
      return { ...node, tabs: nextTabs, activeTab: panelId, collapsed: false };
    }
    const newLeaf = leaf(nextNodeId("leaf"), [panelId]);
    const dir: SplitDirection = zone === "left" || zone === "right" ? "row" : "col";
    const ratio = dir === "row" ? (zone === "left" ? 0.35 : 0.65) : 0.5;
    if (zone === "left" || zone === "top") {
      return split(nextNodeId("split"), dir, ratio, newLeaf, node);
    }
    return split(nextNodeId("split"), dir, ratio, node, newLeaf);
  }
  const first = insertIntoLeaf(node.first, targetLeafId, panelId, zone);
  const second = insertIntoLeaf(node.second, targetLeafId, panelId, zone);
  if (first === node.first && second === node.second) return node;
  return { ...node, first, second };
}

/**
 * Move `panelId` onto `targetLeafId` at `zone`.
 * Supports docking into another pane as a tab or split, AND splitting a tab out
 * of a multi-tab pane onto its own left/right/top/bottom edge.
 */
export function movePanel(
  tree: LayoutNode | null,
  panelId: PanelId,
  targetLeafId: string,
  zone: DropZone,
): LayoutNode | null {
  if (!tree) return null;
  const target = findLeafById(tree, targetLeafId);
  if (!target) return tree;

  // No-op if dropping the sole tab onto its own leaf
  if (target.tabs.length === 1 && target.tabs[0] === panelId) {
    return tree;
  }
  // No-op if dropping a tab into center of the leaf it already belongs to (just focus it)
  if (zone === "center" && target.tabs.includes(panelId)) {
    return setActiveTab(tree, targetLeafId, panelId);
  }

  const pruned = removePanel(tree, panelId);
  if (!pruned) return leaf(nextNodeId("leaf"), [panelId]);

  // If the target leaf still exists in pruned tree, insert there
  if (findLeafById(pruned, targetLeafId)) {
    return insertIntoLeaf(pruned, targetLeafId, panelId, zone);
  }
  return addPanel(pruned, panelId);
}

// ---------- Persistence & validation ----------

const VALID_PANELS = new Set<string>(ALL_PANELS);
const VALID_WIDTHS = new Set<string>(["1440", "1920", "full"]);
const VALID_DENSITIES = new Set<string>(["compact", "standard", "wide"]);

function sanitizeNode(raw: unknown, seen: Set<PanelId>): LayoutNode | null {
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  if (obj.type === "leaf") {
    const rawTabs = Array.isArray(obj.tabs) ? obj.tabs : [];
    const tabs: PanelId[] = [];
    for (const t of rawTabs) {
      if (typeof t === "string" && VALID_PANELS.has(t)) {
        const pid = t as PanelId;
        if (!seen.has(pid)) {
          seen.add(pid);
          tabs.push(pid);
        }
      }
    }
    if (tabs.length === 0) return null;
    const activeTab =
      typeof obj.activeTab === "string" && tabs.includes(obj.activeTab as PanelId)
        ? (obj.activeTab as PanelId)
        : tabs[0];
    return {
      type: "leaf",
      id: typeof obj.id === "string" && obj.id ? obj.id : nextNodeId("leaf"),
      tabs,
      activeTab,
      collapsed: Boolean(obj.collapsed),
    };
  }
  if (obj.type === "split") {
    const dir: SplitDirection = obj.direction === "row" ? "row" : "col";
    const first = sanitizeNode(obj.first, seen);
    const second = sanitizeNode(obj.second, seen);
    if (!first && !second) return null;
    if (!first) return second;
    if (!second) return first;
    return {
      type: "split",
      id: typeof obj.id === "string" && obj.id ? obj.id : nextNodeId("split"),
      direction: dir,
      ratio: clampRatio(typeof obj.ratio === "number" ? obj.ratio : 0.5),
      first,
      second,
    };
  }
  return null;
}

function sanitizeWorkspaceLayout(raw: unknown): WorkspaceLayout {
  const fallback = cloneLayout(BUILTIN_PRESETS[0].layout);
  if (!raw || typeof raw !== "object") return fallback;
  const obj = raw as Record<string, unknown>;
  const seen = new Set<PanelId>();
  const tree = obj.tree === null ? null : sanitizeNode(obj.tree, seen);
  return {
    tree,
    containerWidth:
      typeof obj.containerWidth === "string" && VALID_WIDTHS.has(obj.containerWidth)
        ? (obj.containerWidth as ContainerWidth)
        : fallback.containerWidth,
    cardDensity:
      typeof obj.cardDensity === "string" && VALID_DENSITIES.has(obj.cardDensity)
        ? (obj.cardDensity as CardDensity)
        : fallback.cardDensity,
    inspectorDocked: Boolean(obj.inspectorDocked),
    inspectorWidth: clampInspectorWidth(
      typeof obj.inspectorWidth === "number" ? obj.inspectorWidth : fallback.inspectorWidth,
    ),
  };
}

export function loadLayoutStore(): LayoutStore {
  const fallback = defaultLayoutStore();
  if (typeof window === "undefined") return fallback;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const savedRaw = Array.isArray(parsed.saved) ? parsed.saved : [];
    const saved: SavedLayout[] = [];
    for (const item of savedRaw) {
      if (!item || typeof item !== "object") continue;
      const rec = item as Record<string, unknown>;
      if (typeof rec.id !== "string" || !rec.id || typeof rec.name !== "string" || !rec.name.trim()) {
        continue;
      }
      saved.push({
        id: rec.id,
        name: rec.name.trim().slice(0, 40),
        layout: sanitizeWorkspaceLayout(rec.layout),
      });
    }
    const activePresetId =
      typeof parsed.activePresetId === "string" ? parsed.activePresetId : null;
    return {
      activePresetId,
      current: sanitizeWorkspaceLayout(parsed.current),
      saved,
    };
  } catch {
    return fallback;
  }
}

export function saveLayoutStore(store: LayoutStore): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
  } catch {
    // ignore storage quota errors
  }
}
