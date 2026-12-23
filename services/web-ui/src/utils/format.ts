export const DISPLAY_TIMEZONE = "Asia/Taipei";
export const DISPLAY_TZ_OFFSET_HOURS = 8;
export const DISPLAY_TZ_LABEL = "UTC+8";

const TAIPEI_TIME_FMT = new Intl.DateTimeFormat("en-GB", {
  timeZone: DISPLAY_TIMEZONE,
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

const TAIPEI_DATE_FMT = new Intl.DateTimeFormat("en-CA", {
  timeZone: DISPLAY_TIMEZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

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

export function formatTaipeiTime(isoString: string): string {
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return isoString;
  return `${TAIPEI_TIME_FMT.format(dt)} (${DISPLAY_TZ_LABEL})`;
}

export function formatPeakHour(hourUtc: number): string {
  const localHour = ((hourUtc + DISPLAY_TZ_OFFSET_HOURS) % 24 + 24) % 24;
  return `${String(localHour).padStart(2, "0")}:00 (${DISPLAY_TZ_LABEL})`;
}

export function shiftIsoDate(isoDate: string, deltaDays: number): string {
  const dt = new Date(`${isoDate}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
}

export function todayTaipeiIso(): string {
  return TAIPEI_DATE_FMT.format(new Date());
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
