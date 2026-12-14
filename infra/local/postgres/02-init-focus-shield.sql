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
