import { useCallback, useEffect, useRef, useState } from "react";
import { normalizeRun } from "../format";
import type {
  Alert,
  Balance,
  EventItem,
  OverviewResponse,
  Period,
  RunView,
  StreamStatus,
  UsageSummary,
} from "../types";

export interface FlightdeckState {
  overview: OverviewResponse | null;
  runs: RunView[];
  events: EventItem[];
  usage: UsageSummary | null;
  chartUsage: UsageSummary | null;
  balances: Balance[];
  period: Period;
  setPeriod: (p: Period) => void;
  streamStatus: StreamStatus;
  lastSync: Date | null;
  loading: boolean;
  error: string | null;
  refreshAll: () => Promise<void>;
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(url, { signal });
  if (!res.ok) {
    throw new Error(`${res.status} ${res.statusText}`);
  }
  return (await res.json()) as T;
}

export function useFlightdeck(): FlightdeckState {
  const [period, setPeriod] = useState<Period>("today");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [runs, setRuns] = useState<RunView[]>([]);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [chartUsage, setChartUsage] = useState<UsageSummary | null>(null);
  const [balances, setBalances] = useState<Balance[]>([]);
  const [streamStatus, setStreamStatus] = useState<StreamStatus>("connecting");
  const [lastSync, setLastSync] = useState<Date | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const periodRef = useRef<Period>(period);
  periodRef.current = period;
  const connectedOnceRef = useRef(false);
  const usageTimerRef = useRef<number | null>(null);
  const overviewTimerRef = useRef<number | null>(null);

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
        // Refetch full REST state after a reconnect (ADR 006)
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
  }, [fetchOverview, fetchUsage, refreshAll]);

  return {
    overview,
    runs,
    events,
    usage,
    chartUsage,
    balances,
    period,
    setPeriod,
    streamStatus,
    lastSync,
    loading,
    error,
    refreshAll,
  };
}
