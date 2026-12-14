import { Activity, Clock, Layers, Sparkles } from "lucide-react";
import type { CategoryBreakdownItem, DailyTrendPoint } from "../types/api";
import { categoryColor, formatDuration } from "../utils/format";

interface KpiCardsProps {
  trends: DailyTrendPoint[];
  categories: CategoryBreakdownItem[];
  totalDurationSec: number;
}

export function KpiCards({ trends, categories, totalDurationSec }: KpiCardsProps) {
  const daysWithData = trends.length;
  const dailyAvgSec = daysWithData > 0 ? Math.round(totalDurationSec / daysWithData) : 0;
  const totalSessions = trends.reduce((acc, item) => acc + item.session_count, 0);

  const topCategory = categories[0];

  const appFrequency = new Map<string, number>();
  for (const point of trends) {
    if (!point.top_app) continue;
    appFrequency.set(point.top_app, (appFrequency.get(point.top_app) ?? 0) + point.total_duration_sec);
  }
  let topApp = "—";
  let topAppWeight = -1;
  for (const [app, weight] of appFrequency.entries()) {
    if (weight > topAppWeight) {
      topApp = app;
      topAppWeight = weight;
    }
  }

  return (
    <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Total Screen Time
          </span>
          <Clock className="h-4 w-4 text-indigo-500" />
        </div>
        <p className="mt-2 text-2xl font-bold text-slate-900">{formatDuration(totalDurationSec)}</p>
        <p className="mt-1 text-xs text-slate-500">
          {totalSessions} sessions across {daysWithData} active day{daysWithData === 1 ? "" : "s"}
        </p>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Daily Average
          </span>
          <Activity className="h-4 w-4 text-emerald-500" />
        </div>
        <p className="mt-2 text-2xl font-bold text-slate-900">{formatDuration(dailyAvgSec)}</p>
        <p className="mt-1 text-xs text-slate-500">Average per active UTC day</p>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Top Category
          </span>
          <Layers className="h-4 w-4 text-rose-500" />
        </div>
        <div className="mt-2 flex items-center gap-2">
          {topCategory && (
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{ backgroundColor: categoryColor(topCategory.category) }}
            />
          )}
          <p className="text-2xl font-bold text-slate-900">{topCategory?.category ?? "—"}</p>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          {topCategory
            ? `${formatDuration(topCategory.total_duration_sec)} (${topCategory.share_pct.toFixed(1)}%)`
            : "No category data"}
        </p>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex items-center justify-between">
          <span className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Top App
          </span>
          <Sparkles className="h-4 w-4 text-amber-500" />
        </div>
        <p className="mt-2 truncate text-2xl font-bold text-slate-900">{topApp}</p>
        <p className="mt-1 text-xs text-slate-500">Most frequent daily leader in range</p>
      </div>
    </section>
  );
}
