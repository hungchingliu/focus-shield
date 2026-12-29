import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { CategoryBreakdownItem } from "../types/api";
import { categoryColor, formatDuration } from "../utils/format";

export type CategoryScope = "day" | "range";

interface CategoryBarChartProps {
  items: CategoryBreakdownItem[];
  scope: CategoryScope;
  selectedDate: string;
  rangeLabel: string;
  selectedCategory: string | null;
  onChangeScope: (scope: CategoryScope) => void;
  onToggleCategory: (category: string) => void;
}

interface BarDatum {
  category: string;
  minutes: number;
  total_duration_sec: number;
  session_count: number;
  share_pct: number;
}

export function CategoryBarChart({
  items,
  scope,
  selectedDate,
  rangeLabel,
  selectedCategory,
  onChangeScope,
  onToggleCategory,
}: CategoryBarChartProps) {
  const data: BarDatum[] = items.map((item) => ({
    category: item.category,
    minutes: Math.round(item.total_duration_sec / 60),
    total_duration_sec: item.total_duration_sec,
    session_count: item.session_count,
    share_pct: item.share_pct,
  }));

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Category Breakdown</h2>
          <p className="text-xs text-slate-500">
            {scope === "day" && selectedDate
              ? `Showing ${selectedDate} • click a bar to filter apps`
              : `Showing ${rangeLabel} • click a day on the left or a bar to filter`}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px]">
            <button
              type="button"
              disabled={!selectedDate}
              onClick={() => onChangeScope("day")}
              className={`rounded-md px-2 py-0.5 font-medium transition ${
                scope === "day"
                  ? "bg-white text-indigo-700 shadow-sm"
                  : "text-slate-600 hover:text-slate-900 disabled:opacity-40"
              }`}
            >
              {selectedDate ? `Day (${selectedDate.slice(5)})` : "Day"}
            </button>
            <button
              type="button"
              onClick={() => onChangeScope("range")}
              className={`rounded-md px-2 py-0.5 font-medium transition ${
                scope === "range"
                  ? "bg-white text-indigo-700 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Range
            </button>
          </div>

          {selectedCategory && (
            <button
              type="button"
              onClick={() => onToggleCategory(selectedCategory)}
              className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-200"
            >
              Filter: {selectedCategory} ×
            </button>
          )}
        </div>
      </div>

      {data.length === 0 ? (
        <div className="flex h-64 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-400">
          No category data in this date range.
        </div>
      ) : (
        <>
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={data}
                margin={{ top: 8, right: 16, left: 0, bottom: 8 }}
                onClick={(state) => {
                  if (state && typeof state.activeLabel === "string") {
                    onToggleCategory(state.activeLabel);
                  }
                }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                <XAxis
                  dataKey="category"
                  tick={{ fontSize: 11, fill: "#64748b" }}
                  tickLine={false}
                />
                <YAxis tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} unit="m" />
                <Tooltip
                  cursor={{ fill: "#f8fafc" }}
                  content={({ active, payload }) => {
                    if (!active || !payload || payload.length === 0) return null;
                    const datum = payload[0].payload as BarDatum;
                    return (
                      <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-md">
                        <p className="font-semibold text-slate-900">{datum.category}</p>
                        <p className="mt-1 text-slate-700">
                          Duration: {formatDuration(datum.total_duration_sec)} (
                          {datum.share_pct.toFixed(1)}%)
                        </p>
                        <p className="text-slate-500">Sessions: {datum.session_count}</p>
                      </div>
                    );
                  }}
                />
                <Bar
                  dataKey="minutes"
                  minPointSize={6}
                  radius={[6, 6, 0, 0]}
                  className="cursor-pointer"
                >
                  {data.map((entry) => {
                    const isDimmed =
                      selectedCategory !== null && selectedCategory !== entry.category;
                    return (
                      <Cell
                        key={entry.category}
                        fill={categoryColor(entry.category)}
                        fillOpacity={isDimmed ? 0.3 : 1}
                      />
                    );
                  })}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-3">
            {data.map((entry) => {
              const isActive = selectedCategory === entry.category;
              const isDimmed = selectedCategory !== null && !isActive;
              return (
                <button
                  key={entry.category}
                  type="button"
                  onClick={() => onToggleCategory(entry.category)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-medium transition ${
                    isActive
                      ? "border-indigo-500 bg-indigo-50 text-indigo-800 shadow-sm"
                      : isDimmed
                        ? "border-slate-200 bg-white text-slate-400 hover:border-slate-300 hover:text-slate-700"
                        : "border-slate-200 bg-slate-50/70 text-slate-700 hover:border-slate-300 hover:bg-slate-100"
                  }`}
                >
                  <span
                    className="h-2 w-2 shrink-0 rounded-full"
                    style={{ backgroundColor: categoryColor(entry.category) }}
                  />
                  <span>{entry.category}</span>
                  <span className="text-[10px] text-slate-500">
                    {formatDuration(entry.total_duration_sec)}
                  </span>
                </button>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
