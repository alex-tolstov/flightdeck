import { useMemo, useState } from "react";
import {
  formatCurrency,
  formatDayLabel,
  formatTokens,
  providerColor,
  providerDomain,
  providerLabel,
} from "../format";
import type { Balance, Period, ProviderUsage, SourceTotals, UsageSummary } from "../types";

interface UsagePanelProps {
  usage: UsageSummary | null;
  chartUsage: UsageSummary | null;
  balances: Balance[];
  period: Period;
  onPeriodChange: (p: Period) => void;
  embedded?: boolean;
}

const PERIOD_LABELS: Array<{ id: Period; label: string }> = [
  { id: "today", label: "Today" },
  { id: "7d", label: "7 days" },
  { id: "30d", label: "Month" },
];

function sourceDisplayName(source: string, provider: string): string {
  if (source.toLowerCase() === provider.toLowerCase()) {
    const domain = providerDomain(provider);
    return domain ? `${source} · API (${domain})` : `${source} · API`;
  }
  return `${source} · local`;
}

function pickSource(p: ProviderUsage, selected: Record<string, string>): SourceTotals | null {
  if (p.sources.length === 0) return null;
  const chosen = selected[p.provider];
  if (chosen) {
    const found = p.sources.find((s) => s.source === chosen);
    if (found) return found;
  }
  // Prefer dedicated provider billing source over local transcript/other sources
  const exact = p.sources.find((s) => s.source === p.provider);
  return exact ?? p.sources[0];
}

export function UsagePanel({
  usage,
  chartUsage,
  balances,
  period,
  onPeriodChange,
  embedded = false,
}: UsagePanelProps) {
  const [selectedSource, setSelectedSource] = useState<Record<string, string>>({});
  const [showConnectTip, setShowConnectTip] = useState(false);

  const providers = usage?.providers ?? [];

  // Build daily stacked bar data using one chosen source per provider (ADR 012: never sum across sources)
  const chartData = useMemo(() => {
    const srcUsage = chartUsage ?? usage;
    if (!srcUsage) return { days: [] as string[], byDay: new Map<string, Map<string, number>>(), max: 0, providers: [] as string[] };

    const preferredSource = new Map<string, string>();
    for (const p of srcUsage.providers) {
      const picked = pickSource(p, selectedSource);
      if (picked) preferredSource.set(p.provider, picked.source);
    }

    const byDay = new Map<string, Map<string, number>>();
    const providerSet = new Set<string>();
    for (const pt of srcUsage.daily) {
      const want = preferredSource.get(pt.provider);
      if (want && pt.source !== want) continue;
      providerSet.add(pt.provider);
      let row = byDay.get(pt.day);
      if (!row) {
        row = new Map<string, number>();
        byDay.set(pt.day, row);
      }
      row.set(pt.provider, (row.get(pt.provider) ?? 0) + pt.total_tokens);
    }

    const days = Array.from(byDay.keys()).sort();
    let max = 0;
    for (const d of days) {
      const row = byDay.get(d)!;
      let sum = 0;
      for (const v of row.values()) sum += v;
      if (sum > max) max = sum;
    }

    return {
      days,
      byDay,
      max,
      providers: Array.from(providerSet).sort(),
    };
  }, [chartUsage, usage, selectedSource]);

  const tokensLabel =
    period === "today" ? "Tokens today" : period === "7d" ? "Tokens (7d)" : "Tokens (30d)";

  return (
    <section className={embedded ? "usage-panel usage-panel-embedded" : "panel usage-panel"}>
      <div className="panel-head">
        {embedded ? <span /> : <h2 className="label">Usage · providers</h2>}
        <div className="period-tabs" role="tablist" aria-label="Usage period">
          {PERIOD_LABELS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={period === item.id}
              className={`btn ${period === item.id ? "btn-active" : ""}`}
              onClick={() => onPeriodChange(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div className="providers-grid">
        {providers.map((p) => {
          const src = pickSource(p, selectedSource);
          if (!src) return null;
          const color = providerColor(p.provider);
          const domain = providerDomain(p.provider);
          const bal = balances.find(
            (b) =>
              b.provider.toLowerCase() === p.provider.toLowerCase() &&
              b.source.toLowerCase() === src.source.toLowerCase(),
          );
          const maxModelTokens = Math.max(1, ...src.models.map((m) => m.total_tokens));

          return (
            <div key={p.provider} className="provider-card">
              <div className="provider-head">
                <span className="dot-sq" style={{ background: color }} />
                <span style={{ fontWeight: 500 }}>{providerLabel(p.provider)}</span>
                <span className="provider-source mono">
                  {p.sources.length > 1 ? (
                    <select
                      aria-label={`Source for ${p.provider}`}
                      value={src.source}
                      onChange={(e) =>
                        setSelectedSource((prev) => ({ ...prev, [p.provider]: e.target.value }))
                      }
                      style={{
                        background: "var(--control-bg)",
                        color: "var(--muted)",
                        border: "1px solid var(--control-border)",
                        borderRadius: 4,
                        font: "inherit",
                        padding: "1px 4px",
                      }}
                    >
                      {p.sources.map((s) => (
                        <option key={s.source} value={s.source}>
                          {sourceDisplayName(s.source, p.provider)}
                        </option>
                      ))}
                    </select>
                  ) : src.source.toLowerCase() === p.provider.toLowerCase() ? (
                    domain ?? src.source
                  ) : (
                    `${src.source} · local`
                  )}
                </span>
              </div>

              <div className="provider-metrics">
                <div>
                  <div className="metric-label">{tokensLabel}</div>
                  <div className="metric-val mono">{formatTokens(src.total_tokens)}</div>
                </div>
                <div>
                  <div className="metric-label">Cost</div>
                  <div className="metric-val mono">{formatCurrency(src.cost_usd)}</div>
                </div>
              </div>

              {bal ? (
                bal.kind === "limit" && bal.limit && bal.limit > 0 ? (
                  <div>
                    <div
                      className="mono"
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        fontSize: 12,
                        color: "var(--muted)",
                        marginBottom: 4,
                      }}
                    >
                      <span>monthly limit</span>
                      <span>
                        {Math.round((bal.amount / bal.limit) * 100)}% (
                        {formatCurrency(bal.amount, bal.currency)} /{" "}
                        {formatCurrency(bal.limit, bal.currency)})
                      </span>
                    </div>
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{
                          width: `${Math.min(100, (bal.amount / bal.limit) * 100)}%`,
                          background: color,
                        }}
                      />
                    </div>
                  </div>
                ) : (
                  <div>
                    <div
                      className="mono"
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        fontSize: 12,
                        color: "var(--muted)",
                        marginBottom: 4,
                      }}
                    >
                      <span>prepaid balance</span>
                      <span>{formatCurrency(bal.amount, bal.currency)}</span>
                    </div>
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{
                          width: `${Math.min(100, Math.max(8, (bal.amount / 100) * 100))}%`,
                          background: color,
                        }}
                      />
                    </div>
                  </div>
                )
              ) : null}

              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {src.models.length === 0 ? (
                  <div className="mono" style={{ fontSize: 12, color: "var(--faint)" }}>
                    No usage recorded in this period
                  </div>
                ) : (
                  src.models.slice(0, 5).map((m, idx) => {
                    const pct = Math.max(3, Math.round((m.total_tokens / maxModelTokens) * 100));
                    const opacity = Math.max(0.45, 1 - idx * 0.2);
                    return (
                      <div key={m.model} className="model-bar-row">
                        <span className="model-name" title={m.model}>
                          {m.model}
                        </span>
                        <div className="model-track">
                          <div
                            style={{
                              width: `${pct}%`,
                              height: "100%",
                              background: color,
                              opacity,
                              borderRadius: 2,
                            }}
                          />
                        </div>
                        <span className="model-tok">{formatTokens(m.total_tokens)}</span>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          );
        })}

        <div className="provider-card provider-card-dashed">
          <div style={{ fontWeight: 500 }}>Connect a provider</div>
          <div style={{ fontSize: 13, color: "var(--muted)" }}>
            Enable Anthropic, Moonshot, or push custom metrics to{" "}
            <span className="mono">/api/ingest</span> from any exporter.
          </div>
          <button
            type="button"
            className="btn"
            style={{ alignSelf: "flex-start" }}
            onClick={() => setShowConnectTip((v) => !v)}
          >
            {showConnectTip ? "Hide config hint" : "+ Add connector"}
          </button>
          {showConnectTip ? (
            <pre
              className="mono"
              style={{
                margin: 0,
                fontSize: 11,
                color: "#AEB6C2",
                background: "var(--bg)",
                border: "1px solid var(--border)",
                borderRadius: 6,
                padding: 8,
                overflowX: "auto",
              }}
            >
{`# config.yaml
connectors:
  - type: anthropic
    admin_key: \${ANTHROPIC_ADMIN_KEY}
  - type: moonshot
    api_key: \${MOONSHOT_API_KEY}`}
            </pre>
          ) : null}
        </div>
      </div>

      {chartData.days.length > 0 ? (
        <div>
          <div className="chart-head mono">
            <span>tokens by day ({period === "30d" ? "30d" : "7d"})</span>
            <span>
              {formatDayLabel(chartData.days[0])} —{" "}
              {formatDayLabel(chartData.days[chartData.days.length - 1])}
            </span>
          </div>
          <div
            className="chart-bars"
            role="img"
            aria-label="Stacked daily token usage by provider"
          >
            {chartData.days.map((day, idx) => {
              const row = chartData.byDay.get(day)!;
              const isLatest = idx === chartData.days.length - 1;
              const total = Array.from(row.values()).reduce((a, b) => a + b, 0);
              const tipParts = chartData.providers
                .filter((p) => (row.get(p) ?? 0) > 0)
                .map((p) => `${providerLabel(p)}: ${formatTokens(row.get(p) ?? 0)}`);

              return (
                <div
                  key={day}
                  className="chart-col"
                  title={`${day} · ${formatTokens(total)} (${tipParts.join(", ")})`}
                >
                  <div className="chart-stack">
                    {[...chartData.providers].reverse().map((prov) => {
                      const val = row.get(prov) ?? 0;
                      if (val <= 0 || chartData.max <= 0) return null;
                      const heightPct = Math.max(4, (val / chartData.max) * 100);
                      return (
                        <div
                          key={prov}
                          className={`chart-seg ${isLatest ? "chart-seg-today" : ""}`}
                          style={{
                            height: `${heightPct}%`,
                            background: providerColor(prov),
                          }}
                        />
                      );
                    })}
                  </div>
                  <div className="chart-day mono">{formatDayLabel(day)}</div>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </section>
  );
}
