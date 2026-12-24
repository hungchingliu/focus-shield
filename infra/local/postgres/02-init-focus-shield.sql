-- FocusShield PostgreSQL Serving Schema (docs/SPEC.md Section 4.2)

CREATE TABLE IF NOT EXISTS daily_device_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    device_name         TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    unique_apps_count   INTEGER NOT NULL CHECK (unique_apps_count >= 0),
    top_category        TEXT NOT NULL,
    top_app             TEXT NOT NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id)
);

CREATE TABLE IF NOT EXISTS daily_category_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    category            TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id, category)
);

CREATE TABLE IF NOT EXISTS daily_app_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    device_name         TEXT NOT NULL,
    source              TEXT NOT NULL,
    app_name            TEXT NOT NULL,
    category            TEXT NOT NULL,
    total_duration_sec  BIGINT NOT NULL CHECK (total_duration_sec >= 0),
    session_count       INTEGER NOT NULL CHECK (session_count >= 0),
    avg_session_sec     INTEGER NOT NULL CHECK (avg_session_sec >= 0),
    peak_hour_utc       SMALLINT NOT NULL CHECK (peak_hour_utc BETWEEN 0 AND 23),
    sample_title        TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id, source, app_name)
);

CREATE INDEX IF NOT EXISTS idx_daily_app_summary_date_cat
    ON daily_app_summary (metric_date, category);

CREATE TABLE IF NOT EXISTS focus_alerts (
    alert_id        UUID PRIMARY KEY,
    rule_id         TEXT NOT NULL,
    severity        TEXT NOT NULL,
    device_id       TEXT NOT NULL,
    device_name     TEXT NOT NULL,
    source          TEXT NOT NULL,
    title           TEXT NOT NULL,
    message         TEXT NOT NULL,
    window_sec      INTEGER NOT NULL CHECK (window_sec >= 0),
    observed_value  DOUBLE PRECISION NOT NULL CHECK (observed_value >= 0),
    threshold_value DOUBLE PRECISION NOT NULL CHECK (threshold_value >= 0),
    triggered_at    TIMESTAMPTZ NOT NULL,
    metadata_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_focus_alerts_triggered_at
    ON focus_alerts (triggered_at DESC);

CREATE INDEX IF NOT EXISTS idx_focus_alerts_device_rule
    ON focus_alerts (device_id, rule_id, triggered_at DESC);

CREATE TABLE IF NOT EXISTS daily_alert_summary (
    metric_date         DATE NOT NULL,
    device_id           TEXT NOT NULL,
    device_name         TEXT NOT NULL,
    rule_id             TEXT NOT NULL,
    severity            TEXT NOT NULL,
    alert_count         INTEGER NOT NULL CHECK (alert_count >= 0),
    avg_observed_value  DOUBLE PRECISION NOT NULL CHECK (avg_observed_value >= 0),
    max_observed_value  DOUBLE PRECISION NOT NULL CHECK (max_observed_value >= 0),
    peak_hour_local     SMALLINT NOT NULL CHECK (peak_hour_local BETWEEN 0 AND 23),
    top_app             TEXT NOT NULL DEFAULT '',
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (metric_date, device_id, rule_id, severity)
);

CREATE INDEX IF NOT EXISTS idx_daily_alert_summary_date_rule
    ON daily_alert_summary (metric_date, rule_id);
