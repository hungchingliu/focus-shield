from __future__ import annotations

CLICKHOUSE_DISCOVER_DATES_SQL = """
SELECT DISTINCT toString(toDate(started_at, %(rollup_timezone)s)) AS metric_date
FROM focus_shield.raw_activity_events
WHERE ingested_at >= now64(3) - INTERVAL %(lookback_hours)s HOUR
ORDER BY metric_date ASC
"""

CLICKHOUSE_DEVICE_ROLLUP_SQL = """
WITH
    scoped AS (
        SELECT
            toDate(started_at, %(rollup_timezone)s) AS local_date,
            device_id,
            device_name,
            app_name,
            category,
            duration_sec
        FROM focus_shield.raw_activity_events FINAL
        WHERE event_date BETWEEN toDate(%(metric_date)s) - INTERVAL 1 DAY
                             AND toDate(%(metric_date)s) + INTERVAL 1 DAY
          AND toDate(started_at, %(rollup_timezone)s) = toDate(%(metric_date)s)
    ),
    base AS (
        SELECT
            local_date,
            device_id,
            anyLast(device_name)         AS device_name,
            toInt64(sum(duration_sec))   AS total_duration_sec,
            toInt32(count())             AS session_count,
            toInt32(uniqExact(app_name)) AS unique_apps_count
        FROM scoped
        GROUP BY local_date, device_id
    ),
    cat_ranked AS (
        SELECT
            local_date,
            device_id,
            argMax(category, cat_dur) AS top_category
        FROM (
            SELECT
                local_date,
                device_id,
                category,
                sum(duration_sec) AS cat_dur
            FROM scoped
            GROUP BY local_date, device_id, category
            ORDER BY local_date, device_id, cat_dur DESC, category ASC
        )
        GROUP BY local_date, device_id
    ),
    app_ranked AS (
        SELECT
            local_date,
            device_id,
            argMax(app_name, app_dur) AS top_app
        FROM (
            SELECT
                local_date,
                device_id,
                app_name,
                sum(duration_sec) AS app_dur
            FROM scoped
            GROUP BY local_date, device_id, app_name
            ORDER BY local_date, device_id, app_dur DESC, app_name ASC
        )
        GROUP BY local_date, device_id
    )
SELECT
    toString(b.local_date) AS metric_date,
    b.device_id            AS device_id,
    b.device_name          AS device_name,
    b.total_duration_sec   AS total_duration_sec,
    b.session_count        AS session_count,
    b.unique_apps_count    AS unique_apps_count,
    c.top_category         AS top_category,
    a.top_app              AS top_app
FROM base AS b
INNER JOIN cat_ranked AS c
    ON b.local_date = c.local_date AND b.device_id = c.device_id
INNER JOIN app_ranked AS a
    ON b.local_date = a.local_date AND b.device_id = a.device_id
ORDER BY b.device_id ASC
"""

CLICKHOUSE_CATEGORY_ROLLUP_SQL = """
SELECT
    toString(toDate(started_at, %(rollup_timezone)s)) AS metric_date,
    device_id,
    category,
    toInt64(sum(duration_sec)) AS total_duration_sec,
    toInt32(count())           AS session_count
FROM focus_shield.raw_activity_events FINAL
WHERE event_date BETWEEN toDate(%(metric_date)s) - INTERVAL 1 DAY
                     AND toDate(%(metric_date)s) + INTERVAL 1 DAY
  AND toDate(started_at, %(rollup_timezone)s) = toDate(%(metric_date)s)
GROUP BY metric_date, device_id, category
ORDER BY device_id ASC, total_duration_sec DESC, category ASC
"""

CLICKHOUSE_APP_ROLLUP_SQL = """
SELECT
    toString(toDate(started_at, %(rollup_timezone)s)) AS metric_date,
    device_id,
    anyLast(device_name)                    AS device_name,
    source,
    app_name,
    anyLast(category)                       AS category,
    toInt64(sum(duration_sec))              AS total_duration_sec,
    toInt32(count())                        AS session_count,
    toInt32(round(avg(duration_sec)))       AS avg_session_sec,
    toInt16(topK(1)(toHour(started_at))[1]) AS peak_hour_utc,
    anyLast(title)                          AS sample_title
FROM focus_shield.raw_activity_events FINAL
WHERE event_date BETWEEN toDate(%(metric_date)s) - INTERVAL 1 DAY
                     AND toDate(%(metric_date)s) + INTERVAL 1 DAY
  AND toDate(started_at, %(rollup_timezone)s) = toDate(%(metric_date)s)
GROUP BY metric_date, device_id, source, app_name
ORDER BY device_id ASC, total_duration_sec DESC, app_name ASC
"""

POSTGRES_DELETE_DEVICE_DATE_SQL = """
DELETE FROM daily_device_summary
WHERE metric_date = %(metric_date)s
"""

POSTGRES_DELETE_CATEGORY_DATE_SQL = """
DELETE FROM daily_category_summary
WHERE metric_date = %(metric_date)s
"""

POSTGRES_DELETE_APP_DATE_SQL = """
DELETE FROM daily_app_summary
WHERE metric_date = %(metric_date)s
"""

POSTGRES_UPSERT_DEVICE_SQL = """
INSERT INTO daily_device_summary (
    metric_date,
    device_id,
    device_name,
    total_duration_sec,
    session_count,
    unique_apps_count,
    top_category,
    top_app,
    updated_at
) VALUES (
    %(metric_date)s,
    %(device_id)s,
    %(device_name)s,
    %(total_duration_sec)s,
    %(session_count)s,
    %(unique_apps_count)s,
    %(top_category)s,
    %(top_app)s,
    NOW()
)
ON CONFLICT (metric_date, device_id) DO UPDATE SET
    device_name        = EXCLUDED.device_name,
    total_duration_sec = EXCLUDED.total_duration_sec,
    session_count      = EXCLUDED.session_count,
    unique_apps_count  = EXCLUDED.unique_apps_count,
    top_category       = EXCLUDED.top_category,
    top_app            = EXCLUDED.top_app,
    updated_at         = NOW()
"""

POSTGRES_UPSERT_CATEGORY_SQL = """
INSERT INTO daily_category_summary (
    metric_date,
    device_id,
    category,
    total_duration_sec,
    session_count,
    updated_at
) VALUES (
    %(metric_date)s,
    %(device_id)s,
    %(category)s,
    %(total_duration_sec)s,
    %(session_count)s,
    NOW()
)
ON CONFLICT (metric_date, device_id, category) DO UPDATE SET
    total_duration_sec = EXCLUDED.total_duration_sec,
    session_count      = EXCLUDED.session_count,
    updated_at         = NOW()
"""

POSTGRES_UPSERT_APP_SQL = """
INSERT INTO daily_app_summary (
    metric_date,
    device_id,
    device_name,
    source,
    app_name,
    category,
    total_duration_sec,
    session_count,
    avg_session_sec,
    peak_hour_utc,
    sample_title,
    updated_at
) VALUES (
    %(metric_date)s,
    %(device_id)s,
    %(device_name)s,
    %(source)s,
    %(app_name)s,
    %(category)s,
    %(total_duration_sec)s,
    %(session_count)s,
    %(avg_session_sec)s,
    %(peak_hour_utc)s,
    %(sample_title)s,
    NOW()
)
ON CONFLICT (metric_date, device_id, source, app_name) DO UPDATE SET
    device_name        = EXCLUDED.device_name,
    category           = EXCLUDED.category,
    total_duration_sec = EXCLUDED.total_duration_sec,
    session_count      = EXCLUDED.session_count,
    avg_session_sec    = EXCLUDED.avg_session_sec,
    peak_hour_utc      = EXCLUDED.peak_hour_utc,
    sample_title       = EXCLUDED.sample_title,
    updated_at         = NOW()
"""

POSTGRES_QUALITY_CHECK_SQL = """
SELECT
    COALESCE(
        (
            SELECT SUM(total_duration_sec)
            FROM daily_device_summary
            WHERE metric_date = %(metric_date)s
        ),
        0
    ) AS device_total,
    COALESCE(
        (
            SELECT SUM(total_duration_sec)
            FROM daily_category_summary
            WHERE metric_date = %(metric_date)s
        ),
        0
    ) AS category_total,
    COALESCE(
        (
            SELECT SUM(total_duration_sec)
            FROM daily_app_summary
            WHERE metric_date = %(metric_date)s
        ),
        0
    ) AS app_total,
    (
        (
            SELECT COUNT(*) FROM daily_device_summary
            WHERE metric_date = %(metric_date)s AND (total_duration_sec < 0 OR session_count < 0)
        )
        + (
            SELECT COUNT(*) FROM daily_category_summary
            WHERE metric_date = %(metric_date)s AND (total_duration_sec < 0 OR session_count < 0)
        )
        + (
            SELECT COUNT(*) FROM daily_app_summary
            WHERE metric_date = %(metric_date)s AND (total_duration_sec < 0 OR session_count < 0)
        )
    ) AS negative_rows
"""

POSTGRES_CHECK_ALERTS_TABLE_SQL = """
SELECT to_regclass('public.focus_alerts') IS NOT NULL AS alerts_table_exists
"""

POSTGRES_ENSURE_DAILY_ALERT_SUMMARY_SQL = """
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
"""

POSTGRES_COUNT_RAW_ALERTS_FOR_DATE_SQL = """
SELECT COUNT(*)::integer
FROM focus_alerts
WHERE (triggered_at AT TIME ZONE %(alert_timezone)s)::date = %(metric_date)s::date
"""

POSTGRES_DELETE_ALERT_SUMMARY_DATE_SQL = """
DELETE FROM daily_alert_summary
WHERE metric_date = %(metric_date)s::date
"""

POSTGRES_ROLLUP_ALERTS_DATE_SQL = """
WITH scoped AS (
    SELECT
        (triggered_at AT TIME ZONE %(alert_timezone)s)::date AS metric_date,
        device_id,
        device_name,
        rule_id,
        severity,
        observed_value,
        EXTRACT(HOUR FROM triggered_at AT TIME ZONE %(alert_timezone)s)::smallint AS local_hour,
        COALESCE(
            NULLIF(metadata_json->>'last_app', ''),
            NULLIF(metadata_json->>'app_name', ''),
            ''
        ) AS app_hint
    FROM focus_alerts
    WHERE (triggered_at AT TIME ZONE %(alert_timezone)s)::date = %(metric_date)s::date
),
agg AS (
    SELECT
        metric_date,
        device_id,
        MAX(device_name) AS device_name,
        rule_id,
        severity,
        COUNT(*)::integer AS alert_count,
        AVG(observed_value)::double precision AS avg_observed_value,
        MAX(observed_value)::double precision AS max_observed_value,
        MODE() WITHIN GROUP (ORDER BY local_hour)::smallint AS peak_hour_local,
        COALESCE(
            MODE() WITHIN GROUP (ORDER BY NULLIF(app_hint, '')),
            ''
        ) AS top_app
    FROM scoped
    GROUP BY metric_date, device_id, rule_id, severity
),
inserted AS (
    INSERT INTO daily_alert_summary (
        metric_date,
        device_id,
        device_name,
        rule_id,
        severity,
        alert_count,
        avg_observed_value,
        max_observed_value,
        peak_hour_local,
        top_app,
        updated_at
    )
    SELECT
        metric_date,
        device_id,
        device_name,
        rule_id,
        severity,
        alert_count,
        avg_observed_value,
        max_observed_value,
        peak_hour_local,
        top_app,
        NOW()
    FROM agg
    RETURNING 1
)
SELECT COUNT(*) FROM inserted
"""

POSTGRES_PRUNE_STALE_ALERTS_SQL = """
WITH deleted AS (
    DELETE FROM focus_alerts
    WHERE triggered_at < NOW() - make_interval(days => %(retention_days)s)
    RETURNING 1
)
SELECT COUNT(*) FROM deleted
"""
