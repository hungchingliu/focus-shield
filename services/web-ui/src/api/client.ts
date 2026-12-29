import type {
  AlertListResponse,
  AlertTrendsResponse,
  AppBreakdownResponse,
  CategoryBreakdownResponse,
  DailyTrendsResponse,
  DeviceListResponse,
  ErrorEnvelope,
  FocusInsightsResponse,
  RawEventDrilldownResponse,
  ReadinessResponse,
} from "../types/api";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? "";

export class ApiClientError extends Error {
  code: string;
  status: number;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
  }
}

async function fetchJson<T>(path: string, params?: Record<string, string | number | undefined>): Promise<T> {
  const url = new URL(`${API_BASE}${path}`, window.location.origin);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "") {
        url.searchParams.set(key, String(value));
      }
    }
  }

  const response = await fetch(url.toString(), {
    headers: { Accept: "application/json" },
  });

  if (!response.ok) {
    let code = `HTTP_${response.status}`;
    let message = response.statusText || "Request failed";
    try {
      const parsed = (await response.json()) as Partial<ErrorEnvelope>;
      if (parsed.error?.code) code = parsed.error.code;
      if (parsed.error?.message) message = parsed.error.message;
    } catch {
      // keep fallback HTTP error
    }
    throw new ApiClientError(response.status, code, message);
  }

  return (await response.json()) as T;
}

export function getReady(): Promise<ReadinessResponse> {
  return fetchJson<ReadinessResponse>("/ready");
}

export function getDevices(): Promise<DeviceListResponse> {
  return fetchJson<DeviceListResponse>("/v1/devices");
}

export function getDailyTrends(args: {
  from: string;
  to: string;
  deviceId?: string;
}): Promise<DailyTrendsResponse> {
  return fetchJson<DailyTrendsResponse>("/v1/trends/daily", {
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
  });
}

export function getCategoryBreakdown(args: {
  from: string;
  to: string;
  deviceId?: string;
}): Promise<CategoryBreakdownResponse> {
  return fetchJson<CategoryBreakdownResponse>("/v1/breakdown/categories", {
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
  });
}

export function getAppBreakdown(args: {
  date?: string;
  from?: string;
  to?: string;
  deviceId?: string;
  category?: string;
  limit?: number;
  offset?: number;
}): Promise<AppBreakdownResponse> {
  return fetchJson<AppBreakdownResponse>("/v1/breakdown/apps", {
    date: args.date,
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
    category: args.category,
    limit: args.limit ?? 50,
    offset: args.offset ?? 0,
  });
}

export function getRawEvents(args: {
  date?: string;
  from?: string;
  to?: string;
  deviceId?: string;
  appName?: string;
  category?: string;
  limit?: number;
  offset?: number;
}): Promise<RawEventDrilldownResponse> {
  return fetchJson<RawEventDrilldownResponse>("/v1/drilldown/events", {
    date: args.date,
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
    app_name: args.appName,
    category: args.category,
    limit: args.limit ?? 50,
    offset: args.offset ?? 0,
  });
}

export function getAlerts(args?: {
  deviceId?: string;
  ruleId?: string;
  severity?: string;
  limit?: number;
}): Promise<AlertListResponse> {
  return fetchJson<AlertListResponse>("/v1/alerts", {
    device_id: args?.deviceId,
    rule_id: args?.ruleId,
    severity: args?.severity,
    limit: args?.limit ?? 10,
  });
}

export function getAlertStreamUrl(): string {
  return `${API_BASE}/v1/stream/alerts`;
}

export function getAlertTrends(args: {
  from: string;
  to: string;
  deviceId?: string;
}): Promise<AlertTrendsResponse> {
  return fetchJson<AlertTrendsResponse>("/v1/alerts/trends", {
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
  });
}

export function getFocusInsights(args: {
  from: string;
  to: string;
  deviceId?: string;
}): Promise<FocusInsightsResponse> {
  return fetchJson<FocusInsightsResponse>("/v1/insights/summary", {
    from: args.from,
    to: args.to,
    device_id: args.deviceId,
  });
}
