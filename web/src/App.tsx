import { useEffect, useMemo, useState } from "react";
import { AgentCard } from "./components/AgentCard";
import { AgentPanelDrawer } from "./components/AgentPanelDrawer";
import { Annunciators } from "./components/Annunciators";
import { CommandPalette } from "./components/CommandPalette";
import { EventFeed } from "./components/EventFeed";
import { Header } from "./components/Header";
import { MobileOverview } from "./components/MobileOverview";
import { UsagePanel } from "./components/UsagePanel";
import { STATE_META, providerColor, providerLabel, sortRuns } from "./format";
import { useFlightdeck } from "./hooks/useFlightdeck";
import type { GroupMode, RunState, RunView } from "./types";

type MobileTab = "overview" | "agents" | "usage" | "feed";

const LEGEND_STATES: RunState[] = ["waiting", "working", "review", "failed"];
const GROUP_MODES: Array<{ id: GroupMode; label: string }> = [
  { id: "urgency", label: "Urgency" },
  { id: "project", label: "Project" },
  { id: "harness", label: "Harness" },
];

export function App() {
  const {
    overview,
    runs,
    events,
    usage,
    chartUsage,
    balances,
    quotas,
    quotaConfig,
    system,
    directivesByRun,
    period,
    setPeriod,
    streamStatus,
    lastSync,
    loading,
    error,
    authPromptOpen,
    hasToken,
    saveToken,
    clearToken,
    closeAuthPrompt,
    refreshAll,
    loadDirectives,
    requestStatus,
    replyToRun,
    dismissDialog,
    renameRun,
    sendNote,
  } = useFlightdeck();

  const [now, setNow] = useState(() => new Date());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [stateFilter, setStateFilter] = useState<RunState | null>(null);
  const [groupMode, setGroupMode] = useState<GroupMode>("urgency");
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [tokenInput, setTokenInput] = useState("");
  const [mobileTab, setMobileTab] = useState<MobileTab>("overview");
  const [isMobile, setIsMobile] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(max-width: 680px)").matches : false,
  );

  // Tick live clock & relative durations every second
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);

  // Track mobile viewport breakpoint
  useEffect(() => {
    const mq = window.matchMedia("(max-width: 680px)");
    const onChange = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    setIsMobile(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Global Cmd/Ctrl+K shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Load recent directives when opening an agent panel
  useEffect(() => {
    if (selectedId) {
      void loadDirectives(selectedId);
    }
  }, [selectedId, loadDirectives]);

  const sortedRuns = useMemo(() => sortRuns(runs), [runs]);
  const visibleRuns = useMemo(
    () => (stateFilter ? sortedRuns.filter((r) => r.state === stateFilter) : sortedRuns),
    [sortedRuns, stateFilter],
  );

  const groupedRuns = useMemo<Array<{ key: string; label: string | null; items: RunView[] }>>(() => {
    if (groupMode === "urgency") {
      return [{ key: "all", label: null, items: visibleRuns }];
    }
    const groups = new Map<string, RunView[]>();
    for (const run of visibleRuns) {
      const k =
        groupMode === "project"
          ? run.project || run.cwd || "Other"
          : run.harness || run.source || "Other";
      const list = groups.get(k);
      if (list) list.push(run);
      else groups.set(k, [run]);
    }
    return Array.from(groups.entries()).map(([k, items]) => ({ key: k, label: k, items }));
  }, [visibleRuns, groupMode]);

  const selectedRun = useMemo(
    () => (selectedId ? runs.find((r) => r.id === selectedId) ?? null : null),
    [runs, selectedId],
  );

  const stateCounts = useMemo(() => {
    const counts: Record<RunState, number> = {
      working: 0,
      waiting: 0,
      review: 0,
      failed: 0,
      done: 0,
    };
    for (const r of runs) counts[r.state] = (counts[r.state] ?? 0) + 1;
    return counts;
  }, [runs]);

  const activeProviders = useMemo(() => {
    const set = new Set<string>();
    for (const r of runs) {
      for (const m of r.models) {
        if (m.provider) set.add(m.provider);
      }
    }
    for (const p of usage?.providers ?? []) set.add(p.provider);
    for (const b of balances) set.add(b.provider);
    return Array.from(set).sort();
  }, [runs, usage, balances]);

  const sourceCount = Object.keys(overview?.sources ?? {}).length;
  const nowMs = now.getTime();

  const handleInspectRun = (runId: string) => {
    setStateFilter(null);
    setSelectedId(runId);
  };

  const handleJumpFilter = (st: RunState | null) => {
    setStateFilter(st);
    if (isMobile) setMobileTab("agents");
  };

  const agentsSection = (
    <section className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="panel-head">
        <div className="panel-head-left" style={{ flexWrap: "wrap" }}>
          <h2 className="label">Agents</h2>
          <div className="group-tabs" role="tablist" aria-label="Group agents">
            {GROUP_MODES.map((g) => (
              <button
                key={g.id}
                type="button"
                role="tab"
                aria-selected={groupMode === g.id}
                className={`group-tab mono ${groupMode === g.id ? "group-tab-active" : ""}`}
                onClick={() => setGroupMode(g.id)}
              >
                {g.label}
              </button>
            ))}
          </div>
          {stateFilter ? (
            <button
              type="button"
              className="btn"
              style={{ minHeight: 24, padding: "2px 8px", fontSize: 11 }}
              onClick={() => setStateFilter(null)}
            >
              Clear: {STATE_META[stateFilter].shortLabel}
            </button>
          ) : null}
        </div>
        <div className="legend mono">
          {LEGEND_STATES.map((st) => {
            const meta = STATE_META[st];
            const active = stateFilter === st;
            return (
              <button
                key={st}
                type="button"
                className={`legend-item ${active ? "legend-item-active" : ""}`}
                onClick={() => setStateFilter(active ? null : st)}
                title={`Filter by ${meta.label}`}
              >
                <span className="dot" style={{ background: meta.dot }} />
                {meta.shortLabel} {stateCounts[st]}
              </button>
            );
          })}
          {activeProviders.length > 0 ? <span className="legend-sep" /> : null}
          {activeProviders.map((prov) => (
            <span key={prov} className="legend-static">
              <span className="dot-sq" style={{ background: providerColor(prov) }} />
              {providerLabel(prov)}
            </span>
          ))}
        </div>
      </div>

      {loading && runs.length === 0 ? (
        <div className="empty-state">Connecting to Flightdeck hub…</div>
      ) : visibleRuns.length === 0 ? (
        <div className="empty-state">
          {stateFilter
            ? `No sessions in "${STATE_META[stateFilter].label}" state.`
            : "No active agent sessions yet. Start Claude Code or Antigravity with hooks enabled."}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {groupedRuns.map((grp) => (
            <div key={grp.key} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {grp.label ? (
                <div className="group-heading mono">
                  <span>{grp.label}</span>
                  <span style={{ color: "var(--faint)" }}>{grp.items.length}</span>
                </div>
              ) : null}
              <div className="agents-grid">
                {grp.items.map((run) => (
                  <AgentCard
                    key={run.id}
                    run={run}
                    selected={selectedId === run.id}
                    nowMs={nowMs}
                    onSelect={() => setSelectedId((cur) => (cur === run.id ? null : run.id))}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );

  return (
    <div className="shell">
      <div className="container">
        <Header
          now={now}
          lastSync={lastSync}
          sourceCount={sourceCount}
          providerCount={activeProviders.length}
          streamStatus={streamStatus}
          quotas={quotas}
          quotaConfig={quotaConfig}
          system={system}
          onOpenPalette={() => setPaletteOpen(true)}
        />

        {error ? (
          <div className="banner" role="alert">
            <span>Cannot reach hub API: {error}</span>
            <button type="button" className="btn" onClick={() => void refreshAll()}>
              Retry
            </button>
          </div>
        ) : null}

        {isMobile ? (
          <>
            {mobileTab === "overview" ? (
              <MobileOverview
                overview={overview}
                runs={sortedRuns}
                usage={usage}
                nowMs={nowMs}
                onInspectRun={handleInspectRun}
                onJumpFilter={handleJumpFilter}
              />
            ) : null}
            {mobileTab === "agents" ? agentsSection : null}
            {mobileTab === "usage" ? (
              <UsagePanel
                usage={usage}
                chartUsage={chartUsage}
                balances={balances}
                period={period}
                onPeriodChange={setPeriod}
              />
            ) : null}
            {mobileTab === "feed" ? (
              <EventFeed
                events={events}
                runs={runs}
                streamStatus={streamStatus}
                onSelectRun={handleInspectRun}
              />
            ) : null}
          </>
        ) : (
          <>
            <Annunciators
              overview={overview}
              nowMs={nowMs}
              activeFilter={stateFilter}
              onSelectFilter={setStateFilter}
            />
            {agentsSection}
            <div className="bottom-row">
              <UsagePanel
                usage={usage}
                chartUsage={chartUsage}
                balances={balances}
                period={period}
                onPeriodChange={setPeriod}
              />
              <EventFeed
                events={events}
                runs={runs}
                streamStatus={streamStatus}
                onSelectRun={handleInspectRun}
              />
            </div>
          </>
        )}
      </div>

      <nav className="mobile-nav" aria-label="Sections">
        <button
          type="button"
          className={`mobile-tab ${mobileTab === "overview" ? "mobile-tab-active" : ""}`}
          onClick={() => setMobileTab("overview")}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
            <rect x="3" y="3" width="7" height="7" rx="1" />
            <rect x="14" y="3" width="7" height="7" rx="1" />
            <rect x="3" y="14" width="7" height="7" rx="1" />
            <rect x="14" y="14" width="7" height="7" rx="1" />
          </svg>
          Overview
        </button>
        <button
          type="button"
          className={`mobile-tab ${mobileTab === "agents" ? "mobile-tab-active" : ""}`}
          onClick={() => setMobileTab("agents")}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
            <circle cx="12" cy="12" r="8" />
            <path d="M12 8v4l3 2" />
          </svg>
          Agents
        </button>
        <button
          type="button"
          className={`mobile-tab ${mobileTab === "usage" ? "mobile-tab-active" : ""}`}
          onClick={() => setMobileTab("usage")}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
            <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
          </svg>
          Usage
        </button>
        <button
          type="button"
          className={`mobile-tab ${mobileTab === "feed" ? "mobile-tab-active" : ""}`}
          onClick={() => setMobileTab("feed")}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
            <path d="M4 6h16M4 12h16M4 18h10" />
          </svg>
          Feed
        </button>
      </nav>

      {selectedRun ? (
        <AgentPanelDrawer
          run={selectedRun}
          nowMs={nowMs}
          directives={directivesByRun[selectedRun.id] ?? []}
          onClose={() => setSelectedId(null)}
          onRequestStatus={requestStatus}
          onReply={replyToRun}
          onDismissDialog={dismissDialog}
          onRename={renameRun}
          onSendNote={sendNote}
        />
      ) : null}

      {authPromptOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Enter ingest token"
          onClick={closeAuthPrompt}
        >
          <div className="modal" style={{ padding: 18 }} onClick={(e) => e.stopPropagation()}>
            <div className="label" style={{ marginBottom: 8 }}>
              Write token required
            </div>
            <p style={{ margin: "0 0 12px", fontSize: 13, color: "var(--muted)" }}>
              This hub requires an <code>ingest_token</code> for interactive actions (Ask status,
              Reply, Notes). Enter it once to save in this browser&apos;s <code>localStorage</code>.
            </p>
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                saveToken(tokenInput);
                setTokenInput("");
              }}
            >
              <input
                type="password"
                className="text-input"
                placeholder="Paste FLIGHTDECK_INGEST_TOKEN…"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                autoFocus
              />
              <button type="submit" className="btn btn-amber" disabled={!tokenInput.trim()}>
                Save
              </button>
            </form>
            {hasToken ? (
              <button
                type="button"
                className="btn"
                style={{ marginTop: 10 }}
                onClick={clearToken}
              >
                Clear saved token
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      <CommandPalette
        open={paletteOpen}
        runs={sortedRuns}
        onClose={() => setPaletteOpen(false)}
        onSelectRun={handleInspectRun}
        onFilterState={handleJumpFilter}
        onChangePeriod={setPeriod}
        onRefresh={() => void refreshAll()}
      />
    </div>
  );
}
