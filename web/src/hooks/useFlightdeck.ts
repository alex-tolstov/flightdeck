import { useCallback, useEffect, useRef, useState } from "react";
import { normalizeRun } from "../format";
import type {
  Alert,
  Balance,
  DirectiveItem,
  EventItem,
  OverviewResponse,
  Period,
  QuotaConfig,
  QuotaWindow,
  RunView,
  StreamStatus,
  SystemMetrics,
  UsageSummary,
} from "../types";

const TOKEN_STORAGE_KEY = "flightdeck_ingest_token";

export class AuthRequiredError extends Error {
  constructor() {
    super("Ingest token required for write actions");
    this.name = "AuthRequiredError";
  }
}

export interface FlightdeckState {
  overview: OverviewResponse | null;
  runs: RunView[];
  events: EventItem[];
  usage: UsageSummary | null;
  chartUsage: UsageSummary | null;
  balances: Balance[];
  quotas: QuotaWindow[];
  quotaConfig: QuotaConfig;
  system: SystemMetrics | null;
  directivesByRun: Record<string, DirectiveItem[]>;
  period: Period;
  setPeriod: (p: Period) => void;
  streamStatus: StreamStatus;
  lastSync: Date | null;
  loading: boolean;
  error: string | null;
  authPromptOpen: boolean;
  hasToken: boolean;
  saveToken: (token: string) => void;
  clearToken: () => void;
  closeAuthPrompt: () => void;
  openAuthPrompt: () => void;
  refreshAll: () => Promise<void>;
  loadDirectives: (runId: string) => Promise<void>;
  requestStatus: (runId: string) => Promise<boolean>;
  replyToRun: (runId: string, text: string, dialogId?: string | null) => Promise<boolean>;
  dismissDialog: (runId: string, dialogId?: string | null) => Promise<boolean>;
  renameRun: (runId: string, title: string) => Promise<boolean>;
  sendNote: (runId: string, text: string) => Promise<boolean>;
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}`);
  }
  return (await res.json()) as T;
}

function readStoredToken(): string {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

const DEFAULT_QUOTA_CONFIG: QuotaConfig = {
  warn_below_pct: 20,
  critical_below_pct: 10,
  default_hidden: [],
  default_mode: "remaining",
};

function sortQuotas(items: QuotaWindow[]): QuotaWindow[] {
  const provOrder: Record<string, number> = { anthropic: 0, google: 1, openai: 2, moonshot: 3 };
  const winOrder: Record<string, number> = { "5h": 0, "7d": 1, Fable: 2, Opus: 3, Sonnet: 4, Credits: 5 };
  return [...items].sort((a, b) => {
    const pa = provOrder[a.provider] ?? 9;
    const pb = provOrder[b.provider] ?? 9;
    if (pa !== pb) return pa - pb;
    if (a.source !== b.source) return a.source.localeCompare(b.source);
    const wa = winOrder[a.window] ?? 9;
    const wb = winOrder[b.window] ?? 9;
    if (wa !== wb) return wa - wb;
    return a.id.localeCompare(b.id);
  });
}

export function useFlightdeck(): FlightdeckState {
  const [period, setPeriod] = useState<Period>("today");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [runs, setRuns] = useState<RunView[]>([]);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [chartUsage, setChartUsage] = useState<UsageSummary | null>(null);
  const [balances, setBalances] = useState<Balance[]>([]);
  const [quotas, setQuotas] = useState<QuotaWindow[]>([]);
  const [quotaConfig, setQuotaConfig] = useState<QuotaConfig>(DEFAULT_QUOTA_CONFIG);
  const [system, setSystem] = useState<SystemMetrics | null>(null);
  const [directivesByRun, setDirectivesByRun] = useState<Record<string, DirectiveItem[]>>({});
  const [streamStatus, setStreamStatus] = useState<StreamStatus>("connecting");
  const [lastSync, setLastSync] = useState<Date | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [token, setToken] = useState<string>(() => readStoredToken());
  const [authPromptOpen, setAuthPromptOpen] = useState(false);

  const periodRef = useRef<Period>(period);
  periodRef.current = period;
  const tokenRef = useRef<string>(token);
  tokenRef.current = token;
  const connectedOnceRef = useRef(false);
  const usageTimerRef = useRef<number | null>(null);
  const overviewTimerRef = useRef<number | null>(null);

  const saveToken = useCallback((next: string) => {
    const trimmed = next.trim();
    setToken(trimmed);
    try {
      if (trimmed) window.localStorage.setItem(TOKEN_STORAGE_KEY, trimmed);
      else window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    } catch {
      // ignore storage errors
    }
    setAuthPromptOpen(false);
  }, []);

  const clearToken = useCallback(() => {
    saveToken("");
  }, [saveToken]);

  const postWrite = useCallback(async <T,>(url: string, body: unknown): Promise<T> => {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (tokenRef.current) {
      headers.Authorization = `Bearer ${tokenRef.current}`;
    }
    const res = await fetch(url, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    if (res.status === 401) {
      setAuthPromptOpen(true);
      throw new AuthRequiredError();
    }
    if (!res.ok) {
      throw new Error(`${res.status} ${res.statusText}`);
    }
    return (await res.json()) as T;
  }, []);

  const upsertDirective = useCallback((d: DirectiveItem) => {
    setDirectivesByRun((prev) => {
      const existing = prev[d.run_id] ?? [];
      const idx = existing.findIndex((item) => item.id === d.id);
      const next = idx === -1 ? [d, ...existing] : existing.map((x, i) => (i === idx ? d : x));
      return { ...prev, [d.run_id]: next.slice(0, 20) };
    });
  }, []);

  const loadDirectives = useCallback(async (runId: string) => {
    try {
      const list = await fetchJson<DirectiveItem[]>(
        `/api/runs/${encodeURIComponent(runId)}/directives`,
      );
      setDirectivesByRun((prev) => ({ ...prev, [runId]: list }));
    } catch {
      // keep existing
    }
  }, []);

  const requestStatus = useCallback(
    async (runId: string): Promise<boolean> => {
      try {
        const d = await postWrite<DirectiveItem>(
          `/api/runs/${encodeURIComponent(runId)}/directives`,
          { kind: "request_status" },
        );
        upsertDirective(d);
        return true;
      } catch {
        return false;
      }
    },
    [postWrite, upsertDirective],
  );

  const sendNote = useCallback(
    async (runId: string, text: string): Promise<boolean> => {
      const trimmed = text.trim();
      if (!trimmed) return false;
      try {
        const d = await postWrite<DirectiveItem>(
          `/api/runs/${encodeURIComponent(runId)}/directives`,
          { kind: "note", text: trimmed },
        );
        upsertDirective(d);
        return true;
      } catch {
        return false;
      }
    },
    [postWrite, upsertDirective],
  );

  const replyToRun = useCallback(
    async (runId: string, text: string, dialogId?: string | null): Promise<boolean> => {
      const trimmed = text.trim();
      if (!trimmed) return false;
      try {
        const updated = normalizeRun(
          await postWrite<RunView>(`/api/runs/${encodeURIComponent(runId)}/reply`, {
            text: trimmed,
            dialog_id: dialogId ?? null,
          }),
        );
        setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
        return true;
      } catch {
        return false;
      }
    },
    [postWrite],
  );

  const dismissDialog = useCallback(
    async (runId: string, dialogId?: string | null): Promise<boolean> => {
      try {
        const updated = normalizeRun(
          await postWrite<RunView>(`/api/runs/${encodeURIComponent(runId)}/dialogs/dismiss`, {
            reason: "user_dismissed",
            dialog_id: dialogId ?? null,
          }),
        );
        setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
        return true;
      } catch {
        return false;
      }
    },
    [postWrite],
  );

  const renameRun = useCallback(
    async (runId: string, title: string): Promise<boolean> => {
      const trimmed = title.trim();
      if (!trimmed) return false;
      try {
        const updated = normalizeRun(
          await postWrite<RunView>(`/api/runs/${encodeURIComponent(runId)}/title`, {
            title: trimmed,
          }),
        );
        setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
        return true;
      } catch {
        return false;
      }
    },
    [postWrite],
  );

  const fetchUsage = useCallback(async (p: Period) => {
    try {
      const main = await fetchJson<UsageSummary>(`/api/usage?period=${p}`);
      setUsage(main);
      if (p === "today") {
        const weekly = await fetchJson<UsageSummary>("/api/usage?period=7d");
        setChartUsage(weekly);
      } else {
        setChartUsage(main);
      }
      setLastSync(new Date());
    } catch {
      // keep existing usage data on transient failure
    }
  }, []);

  const fetchOverview = useCallback(async () => {
    try {
      const ov = await fetchJson<OverviewResponse>("/api/overview");
      setOverview(ov);
      setBalances(ov.balances);
      if (ov.quotas) setQuotas(sortQuotas(ov.quotas));
      if (ov.quota_config) setQuotaConfig(ov.quota_config);
      if (ov.system) setSystem(ov.system);
      setLastSync(new Date());
    } catch {
      // keep existing overview on transient failure
    }
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const p = periodRef.current;
      const [ov, runList, evList, mainUsage, extraUsage] = await Promise.all([
        fetchJson<OverviewResponse>("/api/overview"),
        fetchJson<RunView[]>("/api/runs?active=true"),
        fetchJson<EventItem[]>("/api/events?limit=80"),
        fetchJson<UsageSummary>(`/api/usage?period=${p}`),
        p === "today"
          ? fetchJson<UsageSummary>("/api/usage?period=7d")
          : Promise.resolve(null),
      ]);
      setOverview(ov);
      setBalances(ov.balances);
      if (ov.quotas) setQuotas(sortQuotas(ov.quotas));
      if (ov.quota_config) setQuotaConfig(ov.quota_config);
      if (ov.system) setSystem(ov.system);
      setRuns(runList.map((r) => normalizeRun(r)));
      setEvents(evList);
      setUsage(mainUsage);
      setChartUsage(extraUsage ?? mainUsage);
      setLastSync(new Date());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reach Flightdeck hub");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    void fetchUsage(period);
  }, [period, fetchUsage]);

  useEffect(() => {
    const es = new EventSource("/api/stream");

    const scheduleOverview = () => {
      if (overviewTimerRef.current !== null) return;
      overviewTimerRef.current = window.setTimeout(() => {
        overviewTimerRef.current = null;
        void fetchOverview();
      }, 400);
    };

    const scheduleUsage = () => {
      if (usageTimerRef.current !== null) return;
      usageTimerRef.current = window.setTimeout(() => {
        usageTimerRef.current = null;
        void fetchUsage(periodRef.current);
      }, 1200);
    };

    es.addEventListener("hello", () => {
      setStreamStatus("live");
      setLastSync(new Date());
      if (connectedOnceRef.current) {
        void refreshAll();
      }
      connectedOnceRef.current = true;
    });

    es.addEventListener("run.updated", (e: MessageEvent<string>) => {
      try {
        const incoming = normalizeRun(JSON.parse(e.data) as RunView);
        setRuns((prev) => {
          const idx = prev.findIndex((r) => r.id === incoming.id);
          if (incoming.state === "done") {
            if (idx === -1) return prev;
            const next = [...prev];
            next.splice(idx, 1);
            return next;
          }
          if (idx === -1) return [incoming, ...prev];
          const next = [...prev];
          next[idx] = incoming;
          return next;
        });
        setLastSync(new Date());
        scheduleOverview();
      } catch {
        // ignore malformed frame
      }
    });

    es.addEventListener("directive.updated", (e: MessageEvent<string>) => {
      try {
        const d = JSON.parse(e.data) as DirectiveItem;
        upsertDirective(d);
        setLastSync(new Date());
      } catch {
        // ignore
      }
    });

    es.addEventListener("event.created", (e: MessageEvent<string>) => {
      try {
        const ev = JSON.parse(e.data) as EventItem;
        setEvents((prev) => {
          const key = `${ev.ts}|${ev.source}|${ev.kind}|${ev.text}`;
          if (prev.some((x) => `${x.ts}|${x.source}|${x.kind}|${x.text}` === key)) {
            return prev;
          }
          return [ev, ...prev].slice(0, 100);
        });
        setLastSync(new Date());
      } catch {
        // ignore malformed frame
      }
    });

    es.addEventListener("balance.updated", (e: MessageEvent<string>) => {
      try {
        const updated = JSON.parse(e.data) as Balance[];
        setBalances((prev) => {
          const map = new Map(prev.map((b) => [`${b.provider}:${b.source}`, b]));
          for (const b of updated) {
            map.set(`${b.provider}:${b.source}`, b);
          }
          return Array.from(map.values());
        });
        setLastSync(new Date());
        scheduleOverview();
      } catch {
        // ignore
      }
    });

    es.addEventListener("quota.updated", (e: MessageEvent<string>) => {
      try {
        const updated = JSON.parse(e.data) as QuotaWindow[];
        setQuotas((prev) => {
          const map = new Map(prev.map((q) => [q.id, q]));
          for (const q of updated) {
            const cur = map.get(q.id);
            if (!cur || new Date(q.updated_at).getTime() >= new Date(cur.updated_at).getTime()) {
              map.set(q.id, q);
            }
          }
          return sortQuotas(Array.from(map.values()));
        });
        setLastSync(new Date());
      } catch {
        // ignore
      }
    });

    es.addEventListener("system.updated", (e: MessageEvent<string>) => {
      try {
        const metrics = JSON.parse(e.data) as SystemMetrics;
        setSystem(metrics);
        setLastSync(new Date());
      } catch {
        // ignore
      }
    });

    es.addEventListener("alerts.updated", (e: MessageEvent<string>) => {
      try {
        const alerts = JSON.parse(e.data) as Alert[];
        setOverview((prev) => (prev ? { ...prev, alerts } : prev));
        setLastSync(new Date());
      } catch {
        // ignore
      }
    });

    es.addEventListener("usage.updated", () => {
      setLastSync(new Date());
      scheduleUsage();
    });

    es.onerror = () => {
      setStreamStatus((prev) => (prev === "live" ? "reconnecting" : "offline"));
    };

    return () => {
      es.close();
      if (overviewTimerRef.current !== null) window.clearTimeout(overviewTimerRef.current);
      if (usageTimerRef.current !== null) window.clearTimeout(usageTimerRef.current);
    };
  }, [fetchOverview, fetchUsage, refreshAll, upsertDirective]);

  return {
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
    hasToken: Boolean(token),
    saveToken,
    clearToken,
    closeAuthPrompt: () => setAuthPromptOpen(false),
    openAuthPrompt: () => setAuthPromptOpen(true),
    refreshAll,
    loadDirectives,
    requestStatus,
    replyToRun,
    dismissDialog,
    renameRun,
    sendNote,
  };
}
