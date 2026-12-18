import { useEffect, useState } from "react";
import { AlertTriangle, Bell, Info, Radio, ShieldAlert } from "lucide-react";
import { getAlertStreamUrl, getAlerts } from "../api/client";
import type { AlertSeverity, FocusAlertEvent } from "../types/api";

interface LiveAlertsPanelProps {
  deviceId?: string;
}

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

function formatAlertTime(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function LiveAlertsPanel({ deviceId }: LiveAlertsPanelProps) {
  const [alerts, setAlerts] = useState<FocusAlertEvent[]>([]);
  const [streamStatus, setStreamStatus] = useState<"connecting" | "live" | "reconnecting">(
    "connecting",
  );

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const res = await getAlerts({ deviceId, limit: 10 });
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
          return [parsed, ...prev].slice(0, 12);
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

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div className="flex items-center gap-2">
          <Bell className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">
            Live Streaming Alerts (Hot Path)
          </h2>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
            {alerts.length}
          </span>
        </div>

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

      {alerts.length === 0 ? (
        <p className="pt-3 text-xs text-slate-500">
          No real-time alerts fired yet. Streamed events evaluated by Redpanda &amp;{" "}
          <code className="rounded bg-slate-100 px-1 py-0.5 text-[11px]">stream-worker</code>{" "}
          appear here in &lt; 1 second.
        </p>
      ) : (
        <ul className="mt-3 space-y-2">
          {alerts.map((alert) => {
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

                <div className="text-right text-[11px] text-slate-500">
                  <div className="font-medium text-slate-700">{alert.device_name}</div>
                  <div>{formatAlertTime(alert.triggered_at)}</div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
