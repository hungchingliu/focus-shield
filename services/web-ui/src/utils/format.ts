export function formatDuration(totalSeconds: number): string {
  if (totalSeconds <= 0) return "0m";
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;

  if (hours > 0) {
    return `${hours}h ${String(minutes).padStart(2, "0")}m`;
  }
  if (minutes > 0) {
    return seconds > 0 && minutes < 5 ? `${minutes}m ${seconds}s` : `${minutes}m`;
  }
  return `${seconds}s`;
}

export function formatUtcTime(isoString: string): string {
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return isoString;
  return dt.toISOString().slice(11, 19) + " UTC";
}

export function formatPeakHour(hour: number): string {
  return `${String(hour).padStart(2, "0")}:00 UTC`;
}

export function shiftIsoDate(isoDate: string, deltaDays: number): string {
  const dt = new Date(`${isoDate}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
}

export function todayUtcIso(): string {
  return new Date().toISOString().slice(0, 10);
}

const CATEGORY_COLORS: Record<string, string> = {
  Social: "#f43f5e",
  Entertainment: "#f59e0b",
  Productivity: "#10b981",
  Communication: "#3b82f6",
  Reading: "#8b5cf6",
  Utilities: "#64748b",
  Other: "#94a3b8",
};

export function categoryColor(category: string): string {
  return CATEGORY_COLORS[category] ?? "#6366f1";
}
