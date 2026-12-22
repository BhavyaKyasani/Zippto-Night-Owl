-- Q05: On-time % for night and day since launch
SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    COUNT(*) AS total_orders,
    SUM(CASE WHEN is_delivered_min_blank THEN 1 ELSE 0 END) AS blank_delivered_minutes,
    COUNT(*) FILTER (WHERE NOT is_delivered_min_blank) AS valid_denom,
    ROUND(100.0 * SUM(CASE WHEN is_on_time AND NOT is_delivered_min_blank THEN 1 ELSE 0 END)
          / NULLIF(COUNT(*) FILTER (WHERE NOT is_delivered_min_blank), 0), 2) AS on_time_pct_excl_blanks,
    ROUND(100.0 * SUM(CASE WHEN is_on_time THEN 1 ELSE 0 END) / COUNT(*), 2) AS on_time_pct_blanks_as_late
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
