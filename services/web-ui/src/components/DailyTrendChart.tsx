import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { DailyTrendPoint } from "../types/api";
import { formatDuration } from "../utils/format";

interface DailyTrendChartProps {
  items: DailyTrendPoint[];
  selectedDate: string;
  isDayScoped?: boolean;
  onSelectDate: (metricDate: string) => void;
  onClearDayScope?: () => void;
}

interface ChartDatum {
  metric_date: string;
  minutes: number;
  total_duration_sec: number;
  session_count: number;
  top_app: string;
}

interface DotProps {
  cx?: number;
  cy?: number;
  payload?: ChartDatum;
}

export function DailyTrendChart({
  items,
  selectedDate,
  isDayScoped = true,
  onSelectDate,
  onClearDayScope,
}: DailyTrendChartProps) {
  const data: ChartDatum[] = items.map((point) => ({
    metric_date: point.metric_date,
    minutes: Math.round(point.total_duration_sec / 60),
    total_duration_sec: point.total_duration_sec,
    session_count: point.session_count,
    top_app: point.top_app,
  }));

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="mb-4 flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">Daily Screen Time Trend</h2>
          <p className="text-xs text-slate-500">
            Click a day point to slice Category &amp; App breakdown (click again for full range)
          </p>
        </div>
        {isDayScoped && selectedDate ? (
          <button
            type="button"
            onClick={() => onClearDayScope?.()}
            className="rounded-full bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100"
          >
            Day: {selectedDate} ×
          </button>
        ) : (
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-600">
            Full Range
          </span>
        )}
      </div>

      {data.length === 0 ? (
        <div className="flex h-64 items-center justify-center rounded-lg border border-dashed border-slate-200 text-xs text-slate-400">
          No daily rollup data in this date range.
        </div>
      ) : (
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart
              data={data}
              margin={{ top: 8, right: 16, left: 0, bottom: 8 }}
              onClick={(state) => {
                if (state && typeof state.activeLabel === "string") {
                  onSelectDate(state.activeLabel);
                }
              }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis
                dataKey="metric_date"
                tick={{ fontSize: 11, fill: "#64748b" }}
                tickLine={false}
              />
              <YAxis
                tick={{ fontSize: 11, fill: "#64748b" }}
                tickLine={false}
                unit="m"
              />
              <Tooltip
                content={({ active, payload }) => {
                  if (!active || !payload || payload.length === 0) return null;
                  const datum = payload[0].payload as ChartDatum;
                  return (
                    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-md">
                      <p className="font-semibold text-slate-900">{datum.metric_date}</p>
                      <p className="mt-1 text-indigo-600">
                        Screen Time: {formatDuration(datum.total_duration_sec)}
                      </p>
                      <p className="text-slate-600">Sessions: {datum.session_count}</p>
                      {datum.top_app && (
                        <p className="text-slate-500">Top App: {datum.top_app}</p>
                      )}
                    </div>
                  );
                }}
              />
              <Line
                type="monotone"
                dataKey="minutes"
                stroke="#4f46e5"
                strokeWidth={2.5}
                dot={(props: DotProps) => {
                  const { cx, cy, payload } = props;
                  if (cx === undefined || cy === undefined || !payload) {
                    return <g key="empty" />;
                  }
                  const isSelected = isDayScoped && payload.metric_date === selectedDate;
                  return (
                    <circle
                      key={payload.metric_date}
                      cx={cx}
                      cy={cy}
                      r={isSelected ? 6 : 4}
                      fill={isSelected ? "#4f46e5" : "#ffffff"}
                      stroke="#4f46e5"
                      strokeWidth={2}
                      className="cursor-pointer"
                      onClick={() => onSelectDate(payload.metric_date)}
                    />
                  );
                }}
                activeDot={{ r: 7, fill: "#4338ca" }}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
