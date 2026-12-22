-- Q11: Raw rows stamped in UTC
SELECT
    SUM(CASE WHEN is_utc_raw THEN 1 ELSE 0 END) AS raw_utc_rows,
    SUM(CASE WHEN source_system = 'legacy_pos' THEN 1 ELSE 0 END) AS legacy_pos_rows,
    SUM(CASE WHEN RIGHT(created_at_raw, 1) = 'Z' THEN 1 ELSE 0 END) AS iso_z_rows
FROM stg_orders_tz_city;
