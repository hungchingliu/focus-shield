import { Database, X } from "lucide-react";
import type { AppBreakdownItem, RawEventDrilldownItem } from "../types/api";
import { categoryColor, formatDuration, formatUtcTime } from "../utils/format";

interface RawSessionDrawerProps {
  selectedApp: AppBreakdownItem | null;
  scopeLabel?: string;
  showEventDate?: boolean;
  events: RawEventDrilldownItem[];
  total: number;
  loading: boolean;
  error: string | null;
  onClose: () => void;
}

export function RawSessionDrawer({
  selectedApp,
  scopeLabel,
  showEventDate = false,
  events,
  total,
  loading,
  error,
  onClose,
}: RawSessionDrawerProps) {
  if (!selectedApp) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-xl flex-col bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: categoryColor(selectedApp.category) }}
              />
              <h3 className="text-base font-semibold text-slate-900">
                {selectedApp.app_name} — Raw Sessions
              </h3>
            </div>
            <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
              <Database className="h-3.5 w-3.5 text-amber-500" />
              ClickHouse OLAP Drill-down • {scopeLabel || selectedApp.metric_date} •{" "}
              {selectedApp.device_name}
            </p>
          </div>
          <button
            type="button"
            aria-label="Close session drawer"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="border-b border-slate-100 bg-slate-50 px-6 py-3 text-xs text-slate-600">
          Showing <span className="font-semibold text-slate-900">{events.length}</span> of{" "}
          <span className="font-semibold text-slate-900">{total}</span> deduplicated interval
          events (`FINAL`) • Total{" "}
          <span className="font-semibold text-slate-900">
            {formatDuration(selectedApp.total_duration_sec)}
          </span>
        </div>

        <div className="flex-1 overflow-y-auto px-6 py-4">
          {loading ? (
            <div className="py-12 text-center text-xs text-slate-500">
              Querying ClickHouse raw_activity_events FINAL...
            </div>
          ) : error ? (
            <div className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-xs text-rose-700">
              {error}
            </div>
          ) : events.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">
              No raw interval events found.
            </div>
          ) : (
            <ul className="space-y-3">
              {events.map((ev) => (
                <li
                  key={ev.event_id}
                  className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="text-sm font-medium text-slate-900">
                        {ev.title || "(Untitled activity)"}
                      </p>
                      <p className="mt-1 font-mono text-xs text-slate-500">
                        {showEventDate ? `${ev.event_date.slice(5)} • ` : ""}
                        {formatUtcTime(ev.started_at)} → {formatUtcTime(ev.ended_at)}
                      </p>
                    </div>
                    <span className="shrink-0 rounded-md bg-indigo-50 px-2 py-1 text-xs font-semibold text-indigo-700">
                      {formatDuration(ev.duration_sec)}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                      {ev.source}
                    </span>
                    <span className="font-mono">{ev.event_id.slice(0, 8)}</span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
