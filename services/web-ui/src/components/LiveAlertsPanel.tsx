import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Bell,
  CheckCheck,
  ChevronDown,
  ChevronUp,
  Info,
  Radio,
  RotateCcw,
  ShieldAlert,
  X,
} from "lucide-react";
import { getAlertStreamUrl, getAlerts } from "../api/client";
import type { AlertSeverity, FocusAlertEvent } from "../types/api";
import { formatTaipeiTime } from "../utils/format";

interface LiveAlertsPanelProps {
  deviceId?: string;
}

type AlertWindow = "24h" | "7d" | "all";

const DISMISSED_STORAGE_KEY = "focus-shield:dismissed-alert-ids";
const MAX_STORED_DISMISSED = 500;

const WINDOW_MS: Record<Exclude<AlertWindow, "all">, number> = {
  "24h": 24 * 60 * 60 * 1000,
  "7d": 7 * 24 * 60 * 60 * 1000,
};

const SEVERITY_STYLES: Record<
  AlertSeverity,
  { badge: string; border: string; icon: typeof AlertTriangle }
> = {
  critical: {
    badge: "bg-rose-100 text-rose-800 border-rose-200",
    border: "border-l-rose-500",
    icon: ShieldAlert,
  },
  warning: {
    badge: "bg-amber-100 text-amber-800 border-amber-200",
    border: "border-l-amber-500",
    icon: AlertTriangle,
  },
  info: {
    badge: "bg-sky-100 text-sky-800 border-sky-200",
    border: "border-l-sky-500",
    icon: Info,
  },
};

function loadDismissedIds(): string[] {
  try {
    const raw = window.localStorage.getItem(DISMISSED_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
  } catch {
    return [];
  }
}

function saveDismissedIds(ids: string[]): void {
  try {
    window.localStorage.setItem(
      DISMISSED_STORAGE_KEY,
      JSON.stringify(ids.slice(-MAX_STORED_DISMISSED)),
    );
  } catch {
    // ignore storage quota / private mode errors
  }
}

function formatAlertTime(iso: string): string {
  return formatTaipeiTime(iso);
}

export function LiveAlertsPanel({ deviceId }: LiveAlertsPanelProps) {
  const [alerts, setAlerts] = useState<FocusAlertEvent[]>([]);
  const [windowFilter, setWindowFilter] = useState<AlertWindow>("24h");
  const [isExpanded, setIsExpanded] = useState(false);
  const [dismissedIds, setDismissedIds] = useState<string[]>(() => loadDismissedIds());
  const [streamStatus, setStreamStatus] = useState<"connecting" | "live" | "reconnecting">(
    "connecting",
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const res = await getAlerts({ deviceId, limit: 50 });
        if (active) setAlerts(res.items);
      } catch {
        // Alert table / backend may still be starting; SSE will populate live
      }
    })();
    return () => {
      active = false;
    };
  }, [deviceId]);

  useEffect(() => {
    const es = new EventSource(getAlertStreamUrl());

    es.onopen = () => setStreamStatus("live");
    es.onerror = () => setStreamStatus("reconnecting");

    const onAlert = (event: MessageEvent<string>) => {
      try {
        const parsed = JSON.parse(event.data) as FocusAlertEvent;
        if (deviceId && parsed.device_id !== deviceId) return;
        setAlerts((prev) => {
          if (prev.some((a) => a.alert_id === parsed.alert_id)) return prev;
          return [parsed, ...prev].slice(0, 50);
        });
      } catch {
        // ignore malformed SSE frame
      }
    };

    es.addEventListener("alert", onAlert as EventListener);
    return () => {
      es.removeEventListener("alert", onAlert as EventListener);
      es.close();
    };
  }, [deviceId]);

  const dismissedSet = useMemo(() => new Set(dismissedIds), [dismissedIds]);

  const { visibleAlerts, hiddenInWindowCount } = useMemo(() => {
    const nowMs = Date.now();
    const inWindow = alerts.filter((alert) => {
      if (windowFilter === "all") return true;
      const ts = new Date(alert.triggered_at).getTime();
      if (Number.isNaN(ts)) return true;
      return nowMs - ts <= WINDOW_MS[windowFilter];
    });
    const visible = inWindow.filter((a) => !dismissedSet.has(a.alert_id));
    return {
      visibleAlerts: visible.slice(0, 12),
      hiddenInWindowCount: inWindow.length - visible.length,
    };
  }, [alerts, windowFilter, dismissedSet]);

  const handleDismiss = (alertId: string) => {
    setDismissedIds((prev) => {
      if (prev.includes(alertId)) return prev;
      const next = [...prev, alertId].slice(-MAX_STORED_DISMISSED);
      saveDismissedIds(next);
      return next;
    });
  };

  const handleClearVisible = () => {
    if (visibleAlerts.length === 0) return;
    setDismissedIds((prev) => {
      const merged = Array.from(
        new Set([...prev, ...visibleAlerts.map((a) => a.alert_id)]),
      ).slice(-MAX_STORED_DISMISSED);
      saveDismissedIds(merged);
      return merged;
    });
  };

  const handleRestoreDismissed = () => {
    setDismissedIds([]);
    saveDismissedIds([]);
  };

  const displayedAlerts = isExpanded ? visibleAlerts : visibleAlerts.slice(0, 1);
  const remainingCount = Math.max(0, visibleAlerts.length - 1);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div className="flex items-center gap-2">
          <Bell className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">
            Live Streaming Alerts (Hot Path)
          </h2>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
            {visibleAlerts.length}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isExpanded && (
            <>
              <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px]">
                {(["24h", "7d", "all"] as const).map((opt) => (
                  <button
                    key={opt}
                    type="button"
                    onClick={() => setWindowFilter(opt)}
                    className={`rounded-md px-2 py-0.5 font-medium transition ${
                      windowFilter === opt
                        ? "bg-white text-indigo-700 shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {opt === "all" ? "All" : opt}
                  </button>
                ))}
              </div>

              {visibleAlerts.length > 0 && (
                <button
                  type="button"
                  onClick={handleClearVisible}
                  title="Dismiss visible alerts in this browser (read-only App Plane)"
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                >
                  <CheckCheck className="h-3 w-3" />
                  Clear
                </button>
              )}

              {hiddenInWindowCount > 0 && (
                <button
                  type="button"
                  onClick={handleRestoreDismissed}
                  className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                >
                  <RotateCcw className="h-3 w-3" />
                  Show {hiddenInWindowCount} dismissed
                </button>
              )}
            </>
          )}

          <button
            type="button"
            aria-expanded={isExpanded}
            onClick={() => setIsExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-50 hover:text-slate-900"
          >
            {isExpanded ? (
              <>
                <ChevronUp className="h-3.5 w-3.5" />
                Collapse
              </>
            ) : (
              <>
                <ChevronDown className="h-3.5 w-3.5" />
                {remainingCount > 0 ? `Show ${remainingCount} more` : "History"}
              </>
            )}
          </button>

          <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
            <Radio
              className={`h-3 w-3 ${
                streamStatus === "live"
                  ? "text-emerald-500 animate-pulse"
                  : streamStatus === "reconnecting"
                    ? "text-amber-500"
                    : "text-slate-400"
              }`}
            />
            {streamStatus === "live"
              ? "SSE Live"
              : streamStatus === "reconnecting"
                ? "Reconnecting..."
                : "Connecting..."}
          </span>
        </div>
      </div>

      {displayedAlerts.length === 0 ? (
        <p className="pt-3 text-xs text-slate-500">
          No active alerts in the selected window ({windowFilter === "all" ? "all history" : `last ${windowFilter}`}).
          Streamed events evaluated by Redpanda &amp;{" "}
          <code className="rounded bg-slate-100 px-1 py-0.5 text-[11px]">stream-worker</code>{" "}
          appear here in &lt; 1 second.
        </p>
      ) : (
        <ul className="mt-3 space-y-2">
          {displayedAlerts.map((alert) => {
            const style = SEVERITY_STYLES[alert.severity] ?? SEVERITY_STYLES.info;
            const Icon = style.icon;
            return (
              <li
                key={alert.alert_id}
                className={`flex flex-wrap items-start justify-between gap-2 rounded-lg border border-slate-200 border-l-4 ${style.border} bg-slate-50/60 px-3 py-2`}
              >
                <div className="flex items-start gap-2.5">
                  <Icon className="mt-0.5 h-4 w-4 shrink-0 text-slate-700" />
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-slate-900">{alert.title}</span>
                      <span
                        className={`rounded-full border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${style.badge}`}
                      >
                        {alert.severity}
                      </span>
                      <span className="rounded bg-slate-200/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                        {alert.rule_id}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-slate-600">{alert.message}</p>
                  </div>
                </div>

                <div className="flex items-start gap-2.5">
                  <div className="text-right text-[11px] text-slate-500">
                    <div className="font-medium text-slate-700">{alert.device_name}</div>
                    <div>{formatAlertTime(alert.triggered_at)}</div>
                  </div>
                  <button
                    type="button"
                    aria-label={`Dismiss alert ${alert.title}`}
                    onClick={() => handleDismiss(alert.alert_id)}
                    className="rounded p-1 text-slate-400 hover:bg-slate-200/70 hover:text-slate-700"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
