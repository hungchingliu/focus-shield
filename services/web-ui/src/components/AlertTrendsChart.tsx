import { useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AlertDomain, AlertTrendsResponse } from "../types/api";
import { DISPLAY_TZ_LABEL } from "../utils/format";

interface AlertTrendsChartProps {
  trends: AlertTrendsResponse | null;
  loading: boolean;
}

type DomainFilter = "all" | AlertDomain;

interface SeriesDef {
  key:
    | "doomscrolling_count"
    | "daily_budget_count"
    | "ping_burst_count"
    | "late_night_count"
    | "marathon_fatigue_count";
  label: string;
  color: string;
  domain: AlertDomain;
}

const SERIES_DEFS: SeriesDef[] = [
  {
    key: "doomscrolling_count",
    label: "Doomscrolling",
    color: "#f43f5e",
    domain: "attention",
  },
  {
    key: "daily_budget_count",
    label: "Daily Budget",
    color: "#ea580c",
    domain: "attention",
  },
  {
    key: "ping_burst_count",
    label: "Switch Burst",
    color: "#f59e0b",
    domain: "focus_hygiene",
  },
  {
    key: "late_night_count",
    label: "Late-Night Guard",
    color: "#6366f1",
    domain: "recovery",
  },
  {
    key: "marathon_fatigue_count",
    label: "Screen Fatigue",
    color: "#0ea5e9",
    domain: "recovery",
  },
];

const DOMAIN_BADGE: Record<AlertDomain, string> = {
  attention: "bg-rose-50 text-rose-700 border-rose-200",
  focus_hygiene: "bg-amber-50 text-amber-700 border-amber-200",
  recovery: "bg-indigo-50 text-indigo-700 border-indigo-200",
};

const DOMAIN_TEXT: Record<AlertDomain, string> = {
  attention: "Attention",
  focus_hygiene: "Focus Hygiene",
  recovery: "Recovery",
};

export function AlertTrendsChart({ trends, loading }: AlertTrendsChartProps) {
  const [domainFilter, setDomainFilter] = useState<DomainFilter>("all");
  const [showTotal, setShowTotal] = useState(true);

  const visibleSeries = SERIES_DEFS.filter(
    (s) => domainFilter === "all" || s.domain === domainFilter,
  );
  const visibleRules = (trends?.by_rule ?? []).filter(
    (r) => domainFilter === "all" || r.domain === domainFilter,
  );

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Behavioral Alert Trends Over Time
          </h2>
          <p className="text-xs text-slate-500">
            Daily alert frequency by rule (PostgreSQL Gold <code className="font-mono">daily_alert_summary</code>{" "}
            + live today overlay • {DISPLAY_TZ_LABEL})
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px]">
            {(
              [
                ["all", "All"],
                ["attention", "Attention"],
                ["focus_hygiene", "Focus Hygiene"],
                ["recovery", "Recovery"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => setDomainFilter(val)}
                className={`rounded-md px-2.5 py-1 font-medium transition ${
                  domainFilter === val
                    ? "bg-white text-indigo-700 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => setShowTotal((prev) => !prev)}
            className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition ${
              showTotal
                ? "border-slate-800 bg-slate-900 text-white"
                : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
            }`}
          >
            Total Line
          </button>
        </div>
      </div>

      {loading ? (
        <div className="flex h-64 items-center justify-center text-xs text-slate-500">
          Loading alert trend history...
        </div>
      ) : !trends || trends.items.length === 0 ? (
        <div className="flex h-64 items-center justify-center text-xs text-slate-500">
          No date range selected.
        </div>
      ) : (
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={trends.items} margin={{ top: 8, right: 16, left: -12, bottom: 4 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey="metric_date"
                tick={{ fontSize: 11, fill: "#64748b" }}
                tickFormatter={(val: string) => val.slice(5)}
              />
              <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "#64748b" }} />
              <Tooltip
                contentStyle={{
                  borderRadius: "0.75rem",
                  borderColor: "#e2e8f0",
                  fontSize: "12px",
                }}
              />
              <Legend wrapperStyle={{ fontSize: "11px" }} />
              {showTotal && domainFilter === "all" && (
                <Line
                  type="monotone"
                  dataKey="total_alerts"
                  name="Total Alerts"
                  stroke="#0f172a"
                  strokeWidth={2}
                  strokeDasharray="4 4"
                  dot={{ r: 3 }}
                  activeDot={{ r: 5 }}
                />
              )}
              {visibleSeries.map((s) => (
                <Line
                  key={s.key}
                  type="monotone"
                  dataKey={s.key}
                  name={s.label}
                  stroke={s.color}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                  activeDot={{ r: 5 }}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      {visibleRules.length > 0 && (
        <div className="mt-4 border-t border-slate-100 pt-4">
          <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
            Trigger Breakdown
          </h3>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {visibleRules.map((rule) => (
              <div
                key={rule.rule_id}
                className="rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-semibold text-slate-900">
                    {rule.label}
                  </span>
                  <span
                    className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${
                      DOMAIN_BADGE[rule.domain]
                    }`}
                  >
                    {DOMAIN_TEXT[rule.domain]}
                  </span>
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-600">
                  <span className="font-semibold text-slate-900">
                    {rule.count}× ({rule.share_pct}%)
                  </span>
                  {rule.critical_count > 0 && (
                    <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700">
                      {rule.critical_count} crit
                    </span>
                  )}
                  {rule.warning_count > 0 && (
                    <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700">
                      {rule.warning_count} warn
                    </span>
                  )}
                  {rule.info_count > 0 && (
                    <span className="rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700">
                      {rule.info_count} info
                    </span>
                  )}
                </div>
                <p className="mt-1 truncate text-[11px] text-slate-500">
                  {rule.top_app ? `Top app: ${rule.top_app}` : "All apps"}
                  {rule.peak_hour_local !== null
                    ? ` • Peak ${String(rule.peak_hour_local).padStart(2, "0")}:00`
                    : ""}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
