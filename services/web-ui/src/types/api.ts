export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
  };
}

export interface ReadinessResponse {
  status: string;
  postgres: string;
  clickhouse: string;
}

export interface DeviceItem {
  device_id: string;
  device_name: string;
}

export interface DeviceListResponse {
  items: DeviceItem[];
}

export interface DailyTrendPoint {
  metric_date: string;
  total_duration_sec: number;
  session_count: number;
  unique_apps_count: number;
  top_category: string;
  top_app: string;
}

export interface DailyTrendsResponse {
  start_date: string;
  end_date: string;
  device_id: string | null;
  items: DailyTrendPoint[];
}

export interface CategoryBreakdownItem {
  category: string;
  total_duration_sec: number;
  session_count: number;
  share_pct: number;
}

export interface CategoryBreakdownResponse {
  start_date: string;
  end_date: string;
  device_id: string | null;
  total_duration_sec: number;
  items: CategoryBreakdownItem[];
}

export interface AppBreakdownItem {
  metric_date: string;
  device_id: string;
  device_name: string;
  source: string;
  app_name: string;
  category: string;
  total_duration_sec: number;
  session_count: number;
  avg_session_sec: number;
  peak_hour_utc: number;
  sample_title: string;
}

export interface AppBreakdownResponse {
  metric_date: string;
  start_date?: string | null;
  end_date?: string | null;
  device_id: string | null;
  category: string | null;
  total: number;
  limit: number;
  offset: number;
  items: AppBreakdownItem[];
}

export interface RawEventDrilldownItem {
  event_id: string;
  event_date: string;
  source: string;
  device_id: string;
  device_name: string;
  app_name: string;
  title: string;
  category: string;
  started_at: string;
  ended_at: string;
  duration_sec: number;
  metadata: Record<string, unknown>;
}

export interface RawEventDrilldownResponse {
  metric_date: string;
  start_date?: string | null;
  end_date?: string | null;
  device_id: string | null;
  app_name: string | null;
  category: string | null;
  total: number;
  limit: number;
  offset: number;
  items: RawEventDrilldownItem[];
}

export type AlertSeverity = "info" | "warning" | "critical";

export interface FocusAlertEvent {
  alert_id: string;
  rule_id: string;
  severity: AlertSeverity;
  device_id: string;
  device_name: string;
  source: string;
  title: string;
  message: string;
  window_sec: number;
  observed_value: number;
  threshold_value: number;
  triggered_at: string;
  metadata: Record<string, unknown>;
}

export interface AlertListResponse {
  items: FocusAlertEvent[];
  total: number;
}
