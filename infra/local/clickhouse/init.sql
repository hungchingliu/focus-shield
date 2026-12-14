CREATE DATABASE IF NOT EXISTS focus_shield;

CREATE TABLE IF NOT EXISTS focus_shield.raw_activity_events (
    event_date    Date,
    event_id      UUID,
    batch_id      String,
    source        LowCardinality(String),
    device_id     LowCardinality(String),
    device_name   String,
    app_name      LowCardinality(String),
    title         String,
    category      LowCardinality(String),
    started_at    DateTime64(3, 'UTC'),
    ended_at      DateTime64(3, 'UTC'),
    duration_sec  UInt32,
    metadata_json String,
    ingested_at   DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(event_date)
ORDER BY (event_date, source, device_id, event_id);
