import { Activity, AlertTriangle, Clock, ShieldCheck, TrendingDown, TrendingUp } from "lucide-react";
import type { AlertDomain, AlertTrendsResponse, FocusInsightsResponse } from "../types/api";
import { DISPLAY_TZ_LABEL } from "../utils/format";

interface FocusInsightsHeaderProps {
  trends: AlertTrendsResponse | null;
  insights: FocusInsightsResponse | null;
}

const DOMAIN_LABELS: Record<AlertDomain, { label: string; style: string }> = {
  attention: { label: "Attention", style: "bg-rose-50 text-rose-700 border-rose-200" },
  focus_hygiene: {
    label: "Focus Hygiene",
    style: "bg-amber-50 text-amber-700 border-amber-200",
  },
  recovery: { label: "Recovery", style: "bg-indigo-50 text-indigo-700 border-indigo-200" },
};

function scoreBadgeStyle(score: number): string {
  if (score >= 82) return "bg-emerald-100 text-emerald-800 border-emerald-200";
  if (score >= 65) return "bg-amber-100 text-amber-800 border-amber-200";
  return "bg-rose-100 text-rose-800 border-rose-200";
}

function formatHourRange(hour: number | null): string {
  if (hour === null) return "—";
  const next = (hour + 1) % 24;
  return `${String(hour).padStart(2, "0")}:00–${String(next).padStart(2, "0")}:00`;
}

export function FocusInsightsHeader({ trends, insights }: FocusInsightsHeaderProps) {
  const health = insights?.health;
  const topRule = trends?.by_rule[0] ?? null;
  const delta = trends?.delta_pct ?? null;

  return (
    <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {/* 1. Focus Health Score */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Focus Health Score</span>
          <ShieldCheck className="h-4 w-4 text-emerald-600" />
        </div>
        <div className="mt-2 flex items-baseline gap-2.5">
          <span className="text-2xl font-bold text-slate-900">
            {health ? `${health.score}` : "—"}
          </span>
          <span className="text-xs text-slate-400">/ 100</span>
          {health && (
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] font-bold ${scoreBadgeStyle(health.score)}`}
            >
              {health.grade}
            </span>
          )}
        </div>
        {health && (
          <div className="mt-2.5">
            <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className="bg-emerald-500"
                style={{ width: `${Math.min(100, health.productive_share_pct)}%` }}
              />
              <div
                className="bg-rose-400"
                style={{ width: `${Math.min(100, health.distraction_share_pct)}%` }}
              />
            </div>
            <p className="mt-1.5 text-[11px] text-slate-500">
              {health.productive_share_pct.toFixed(0)}% productive •{" "}
              {health.distraction_share_pct.toFixed(0)}% distraction
              {health.alert_penalty > 0 ? ` • -${health.alert_penalty} alert pts` : ""}
            </p>
          </div>
        )}
      </div>

      {/* 2. Total Alerts + Period Delta */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Total Behavioral Alerts</span>
          <AlertTriangle className="h-4 w-4 text-amber-500" />
        </div>
        <div className="mt-2 flex items-baseline gap-2">
          <span className="text-2xl font-bold text-slate-900">
            {trends ? trends.total_alerts : "—"}
          </span>
          {delta !== null && (
            <span
              className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                delta <= 0 ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"
              }`}
            >
              {delta <= 0 ? (
                <TrendingDown className="h-3 w-3" />
              ) : (
                <TrendingUp className="h-3 w-3" />
              )}
              {delta > 0 ? `+${delta}%` : `${delta}%`}
            </span>
          )}
        </div>
        <p className="mt-1.5 text-[11px] text-slate-500">
          {trends
            ? trends.prev_period_alerts > 0
              ? `Prior period: ${trends.prev_period_alerts} alert(s)`
              : "No alerts in prior comparison window"
            : "Loading trend window..."}
        </p>
      </div>

      {/* 3. Top Trigger Rule */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Top Trigger Pattern</span>
          <Activity className="h-4 w-4 text-indigo-500" />
        </div>
        {topRule ? (
          <>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="truncate text-sm font-bold text-slate-900">{topRule.label}</span>
              <span
                className={`rounded-full border px-1.5 py-0.5 text-[10px] font-semibold ${
                  DOMAIN_LABELS[topRule.domain].style
                }`}
              >
                {DOMAIN_LABELS[topRule.domain].label}
              </span>
            </div>
            <p className="mt-1.5 truncate text-[11px] text-slate-500">
              {topRule.count}× ({topRule.share_pct}%)
              {topRule.top_app ? ` • led by ${topRule.top_app}` : ""}
            </p>
          </>
        ) : (
          <>
            <div className="mt-2 text-lg font-bold text-slate-900">None</div>
            <p className="mt-1.5 text-[11px] text-slate-500">No triggers in this range</p>
          </>
        )}
      </div>

      {/* 4. Peak Risk Window */}
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between text-xs font-medium text-slate-500">
          <span>Peak Distraction Hour</span>
          <Clock className="h-4 w-4 text-rose-500" />
        </div>
        <div className="mt-2 text-lg font-bold text-slate-900">
          {formatHourRange(trends?.peak_hour_local ?? null)}
        </div>
        <p className="mt-1.5 text-[11px] text-slate-500">
          {DISPLAY_TZ_LABEL}
          {health ? ` • ${health.late_night_alerts} late-night alert(s)` : ""}
        </p>
      </div>
    </section>
  );
}
