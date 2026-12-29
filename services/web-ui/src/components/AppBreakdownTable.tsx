import { ChevronRight } from "lucide-react";
import type { AppBreakdownItem } from "../types/api";
import { categoryColor, formatDuration, formatPeakHour } from "../utils/format";

interface AppBreakdownTableProps {
  scope: "day" | "range";
  metricDate: string;
  rangeLabel: string;
  selectedCategory: string | null;
  items: AppBreakdownItem[];
  total: number;
  loading: boolean;
  onChangeScope: (scope: "day" | "range") => void;
  onClearCategory: () => void;
  onSelectApp: (item: AppBreakdownItem) => void;
}

export function AppBreakdownTable({
  scope,
  metricDate,
  rangeLabel,
  selectedCategory,
  items,
  total,
  loading,
  onChangeScope,
  onClearCategory,
  onSelectApp,
}: AppBreakdownTableProps) {
  const maxDuration = items.reduce((max, item) => Math.max(max, item.total_duration_sec), 1);
  const scopeTitle =
    scope === "day" ? metricDate || "No date selected" : rangeLabel;

  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            {scope === "day" ? "Daily App Breakdown" : "App Breakdown"} — {scopeTitle}
          </h2>
          <p className="text-xs text-slate-500">
            Served from PostgreSQL rollups ({total} app{total === 1 ? "" : "s"}). Click any row
            to drill down into raw ClickHouse sessions.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {scope === "day" && (
            <button
              type="button"
              onClick={() => onChangeScope("range")}
              className="rounded-full border border-slate-200 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Back to Range
            </button>
          )}
          {selectedCategory && (
            <button
              type="button"
              onClick={onClearCategory}
              className="rounded-full bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
            >
              Category: {selectedCategory} ×
            </button>
          )}
        </div>
      </div>

      {loading ? (
        <div className="p-8 text-center text-xs text-slate-500">Loading app rollups...</div>
      ) : items.length === 0 ? (
        <div className="p-8 text-center text-xs text-slate-500">
          No app rollups found for this date and filter combination.
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-5 py-3 font-medium">App & Sample Activity</th>
                <th className="px-4 py-3 font-medium">Category</th>
                <th className="px-4 py-3 font-medium">Device</th>
                <th className="px-4 py-3 font-medium text-right">Sessions</th>
                <th className="px-4 py-3 font-medium text-right">Avg Session</th>
                <th className="px-4 py-3 font-medium text-right">Peak Hour (UTC+8)</th>
                <th className="px-5 py-3 font-medium text-right">Total Duration</th>
                <th className="w-10 px-2 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((item) => {
                const widthPct = Math.max(4, Math.round((item.total_duration_sec / maxDuration) * 100));
                return (
                  <tr
                    key={`${item.device_id}-${item.source}-${item.app_name}`}
                    onClick={() => onSelectApp(item)}
                    className="cursor-pointer transition hover:bg-indigo-50/40"
                  >
                    <td className="px-5 py-3.5">
                      <div className="font-medium text-slate-900">{item.app_name}</div>
                      {item.sample_title && (
                        <div className="mt-0.5 max-w-xs truncate text-xs text-slate-500">
                          {item.sample_title}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3.5">
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                        <span
                          className="h-2 w-2 rounded-full"
                          style={{ backgroundColor: categoryColor(item.category) }}
                        />
                        {item.category}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-xs text-slate-600">
                      <div>{item.device_name}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                        {item.source}
                      </div>
                    </td>
                    <td className="px-4 py-3.5 text-right text-xs font-medium text-slate-700">
                      {item.session_count}
                    </td>
                    <td className="px-4 py-3.5 text-right text-xs text-slate-600">
                      {formatDuration(item.avg_session_sec)}
                    </td>
                    <td className="px-4 py-3.5 text-right text-xs text-slate-600">
                      {formatPeakHour(item.peak_hour_utc)}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <div className="font-semibold text-slate-900">
                        {formatDuration(item.total_duration_sec)}
                      </div>
                      <div className="mt-1 ml-auto h-1.5 w-24 overflow-hidden rounded-full bg-slate-100">
                        <div
                          className="h-full rounded-full"
                          style={{
                            width: `${widthPct}%`,
                            backgroundColor: categoryColor(item.category),
                          }}
                        />
                      </div>
                    </td>
                    <td className="px-2 py-3.5 text-slate-400">
                      <ChevronRight className="h-4 w-4" />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
