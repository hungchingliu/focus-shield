import { Clock, Database, Lock, X } from "lucide-react";
import type { AppBreakdownItem, RawEventDrilldownItem } from "../types/api";
import { categoryColor, DISPLAY_TZ_LABEL, formatDuration, formatTaipeiTime } from "../utils/format";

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

function formatClockOnly(iso: string): string {
  return formatTaipeiTime(iso).replace(` (${DISPLAY_TZ_LABEL})`, "");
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

  const accentColor = categoryColor(selectedApp.category);
  const maxDuration = Math.max(1, ...events.map((ev) => ev.duration_sec));
  const allTitlesOmitted = events.length > 0 && events.every((ev) => !ev.title.trim());

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-[1px]">
      <div className="flex h-full w-full max-w-xl flex-col bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span
                className="h-2.5 w-2.5 rounded-full"
                style={{ backgroundColor: accentColor }}
              />
              <h3 className="text-base font-semibold text-slate-900">
                {selectedApp.app_name} — Session Timeline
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
          <div>
            Showing <span className="font-semibold text-slate-900">{events.length}</span> of{" "}
            <span className="font-semibold text-slate-900">{total}</span> deduplicated sessions (
            <code className="font-mono text-[11px]">FINAL</code>) • Total{" "}
            <span className="font-semibold text-slate-900">
              {formatDuration(selectedApp.total_duration_sec)}
            </span>{" "}
            • Times in {DISPLAY_TZ_LABEL}
          </div>
          {allTitlesOmitted && (
            <p className="mt-1 flex items-center gap-1 text-[11px] text-slate-400">
              <Lock className="h-3 w-3 shrink-0" />
              Window titles are omitted for privacy — showing verified session intervals and
              durations.
            </p>
          )}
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
            <ul className="space-y-2.5">
              {events.map((ev) => {
                const rawTitle = ev.title.trim();
                const isHashedTitle = rawTitle.startsWith("sha256:");
                const barWidthPct = Math.max(4, Math.round((ev.duration_sec / maxDuration) * 100));

                return (
                  <li
                    key={ev.event_id}
                    className="rounded-lg border border-slate-200 bg-white p-3.5 shadow-sm"
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-1.5 font-mono text-sm font-semibold text-slate-900">
                        <Clock className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                        {showEventDate && (
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">
                            {ev.event_date.slice(5)}
                          </span>
                        )}
                        <span>
                          {formatClockOnly(ev.started_at)} → {formatClockOnly(ev.ended_at)}
                        </span>
                      </div>
                      <span className="shrink-0 rounded-md bg-indigo-50 px-2 py-0.5 text-xs font-semibold text-indigo-700">
                        {formatDuration(ev.duration_sec)}
                      </span>
                    </div>

                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                      <div
                        className="h-full rounded-full transition-all"
                        style={{
                          width: `${barWidthPct}%`,
                          backgroundColor: accentColor,
                        }}
                      />
                    </div>

                    {rawTitle && !isHashedTitle && (
                      <p className="mt-2 truncate text-xs text-slate-600" title={rawTitle}>
                        {rawTitle}
                      </p>
                    )}

                    <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                        {ev.source}
                      </span>
                      <span className="font-mono">{ev.event_id.slice(0, 8)}</span>
                      {isHashedTitle && (
                        <span className="inline-flex items-center gap-1 rounded bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          <Lock className="h-2.5 w-2.5" />
                          {rawTitle}
                        </span>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
