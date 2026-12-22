-- Q10: Duplicate order rows removed (order_id dedup vs exact DISTINCT copies)
SELECT
    (SELECT COUNT(*) FROM stg_orders_tz_city) AS rows_before_dedup,
    (SELECT COUNT(*) FROM stg_orders_dedup) AS rows_after_dedup,
    (SELECT COUNT(*) FROM stg_orders_tz_city) - (SELECT COUNT(*) FROM stg_orders_dedup) AS duplicate_rows_removed,
    (SELECT COUNT(*) FROM raw_orders) - (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM raw_orders)) AS exact_copy_rows;
