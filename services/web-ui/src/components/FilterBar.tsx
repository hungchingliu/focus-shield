import { Calendar, RefreshCw, Smartphone } from "lucide-react";
import type { DeviceItem } from "../types/api";

export type RangePreset = "7d" | "14d" | "30d" | "custom";

interface FilterBarProps {
  preset: RangePreset;
  fromDate: string;
  toDate: string;
  deviceId: string;
  devices: DeviceItem[];
  loading: boolean;
  onSelectPreset: (preset: "7d" | "14d" | "30d") => void;
  onChangeFrom: (date: string) => void;
  onChangeTo: (date: string) => void;
  onChangeDevice: (deviceId: string) => void;
  onRefresh: () => void;
}

const PRESETS: Array<{ id: "7d" | "14d" | "30d"; label: string }> = [
  { id: "7d", label: "7D" },
  { id: "14d", label: "14D" },
  { id: "30d", label: "30D" },
];

export function FilterBar({
  preset,
  fromDate,
  toDate,
  deviceId,
  devices,
  loading,
  onSelectPreset,
  onChangeFrom,
  onChangeTo,
  onChangeDevice,
  onRefresh,
}: FilterBarProps) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-lg bg-slate-100 p-1">
            {PRESETS.map((item) => {
              const active = preset === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectPreset(item.id)}
                  className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                    active
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {item.label}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2 text-sm text-slate-600">
            <Calendar className="h-4 w-4 text-slate-400" />
            <input
              type="date"
              aria-label="From date"
              value={fromDate}
              onChange={(e) => onChangeFrom(e.target.value)}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-800 focus:border-indigo-500 focus:bg-white focus:outline-none"
            />
            <span className="text-slate-400">to</span>
            <input
              type="date"
              aria-label="To date"
              value={toDate}
              onChange={(e) => onChangeTo(e.target.value)}
              className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-800 focus:border-indigo-500 focus:bg-white focus:outline-none"
            />
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <Smartphone className="h-4 w-4 text-slate-400" />
            <select
              aria-label="Device filter"
              value={deviceId}
              onChange={(e) => onChangeDevice(e.target.value)}
              className="bg-transparent text-xs font-medium text-slate-800 focus:outline-none"
            >
              <option value="">All Devices</option>
              {devices.map((d) => (
                <option key={d.device_id} value={d.device_id}>
                  {d.device_name}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>
    </section>
  );
}
