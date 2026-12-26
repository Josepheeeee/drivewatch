-- Only posted entries are passed in. A day with multiple expenses and jobs
-- must not multiply either set of rows, hence UNION ALL before aggregation.
WITH calendar AS (
    SELECT value::DATE AS day
    FROM generate_series(
        date_trunc('quarter', $as_of::DATE), $as_of::DATE, INTERVAL '1 day'
    ) AS days(value)
),
entries AS (
    SELECT unnest($booked_days::DATE[]) AS day,
           unnest($booked_fen::BIGINT[]) AS booked_fen,
           0::BIGINT AS other_fen
    UNION ALL
    SELECT unnest($other_days::DATE[]) AS day,
           0::BIGINT AS booked_fen,
           unnest($other_fen::BIGINT[]) AS other_fen
),
daily AS (
    SELECT calendar.day,
           coalesce(sum(entries.booked_fen), 0) AS day_booked,
           coalesce(sum(entries.other_fen), 0) AS day_other
    FROM calendar
    LEFT JOIN entries ON entries.day = calendar.day
    GROUP BY calendar.day
)
SELECT day, day_booked, day_other,
       sum(day_booked) OVER running AS booked,
       sum(day_other) OVER running AS other,
       sum(day_booked + day_other) OVER running AS spent
FROM daily
WINDOW running AS (ORDER BY day ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
ORDER BY day
