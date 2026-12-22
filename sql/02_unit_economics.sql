-- Zippto Night Owl: Phase 3 Order-level Unit Economics & Store-Night Table (DuckDB)
-- Parameters injected by src/pipeline.py:
--   {gm_rate}: 0.22
--   {pkg_cost}: 7.0
--   {night_store_cost}: 2300.0
--   {launch_ts}: '2026-09-28 00:00:00'

-- 1. Complete spine of every night-enabled store x every night since launch
CREATE OR REPLACE TABLE store_nights AS
WITH date_bounds AS (
    SELECT
        CAST(TIMESTAMP '{launch_ts}' AS DATE) AS launch_date,
        MAX(order_date) AS max_order_date
    FROM orders_delivered_base
),
night_dates AS (
    SELECT
        CAST(d AS DATE) AS night_date
    FROM date_bounds,
    GENERATE_SERIES(launch_date, max_order_date, INTERVAL 1 DAY) AS t(d)
),
night_stores AS (
    SELECT store_id, city
    FROM dim_stores
    WHERE night_enabled = TRUE
),
night_order_counts AS (
    SELECT
        store_id,
        order_date AS night_date,
        COUNT(*) AS night_orders
    FROM orders_delivered_base
    WHERE is_night = TRUE
      AND since_launch = TRUE
    GROUP BY store_id, order_date
)
SELECT
    ns.store_id,
    ns.city,
    nd.night_date,
    (FLOOR(DATE_DIFF('day', CAST(TIMESTAMP '{launch_ts}' AS DATE), nd.night_date) / 7) + 1)::INTEGER AS post_launch_week,
    (FLOOR(DATE_DIFF('day', CAST(TIMESTAMP '{launch_ts}' AS DATE) - INTERVAL 56 DAY, nd.night_date) / 7) + 1)::INTEGER AS week_num,
    COALESCE(noc.night_orders, 0)::INTEGER AS night_orders,
    (COALESCE(noc.night_orders, 0) = 0) AS is_empty_night,
    CAST({night_store_cost} AS DOUBLE) AS store_cost,
    CASE
        WHEN COALESCE(noc.night_orders, 0) > 0 THEN CAST({night_store_cost} AS DOUBLE) / noc.night_orders
        ELSE NULL
    END AS store_cost_per_order,
    CASE
        WHEN COALESCE(noc.night_orders, 0) = 0 THEN CAST({night_store_cost} AS DOUBLE)
        ELSE 0.0
    END AS empty_night_cost
FROM night_stores ns
CROSS JOIN night_dates nd
LEFT JOIN night_order_counts noc
    ON ns.store_id = noc.store_id
   AND nd.night_date = noc.night_date;

-- 2. Order-level clean table with every margin component
CREATE OR REPLACE TABLE orders_clean AS
SELECT
    o.order_id,
    o.customer_id,
    o.store_id,
    o.rider_id,
    o.city,
    o.created_at_ist,
    o.order_date,
    o.order_hour,
    o.hour_band,
    o.is_night,
    o.since_launch,
    o.week_num,
    CASE
        WHEN o.since_launch THEN (o.week_num - 8)::INTEGER
        ELSE NULL
    END AS post_launch_week,
    o.source_system,
    o.status,
    o.gmv,
    o.discount,
    o.delivery_fee,
    o.promo_code,
    o.promised_minutes,
    o.delivered_minutes,
    o.is_on_time,
    o.is_delivered_min_blank,
    o.store_night_enabled,
    o.experiment_group,
    COALESCE(r.refunded_gmv, 0.0) AS refunded_gmv,
    (o.gmv - COALESCE(r.refunded_gmv, 0.0)) AS net_gmv,
    ({gm_rate} * (o.gmv - o.discount)) AS gross_margin_goods,
    ({gm_rate} * (o.gmv - o.discount) + o.delivery_fee) AS net_revenue,
    rc.rider_cost_per_order AS rider_cost,
    CAST({pkg_cost} AS DOUBLE) AS packaging_cost,
    CASE
        WHEN o.is_night AND o.since_launch THEN COALESCE(sn.store_cost_per_order, 0.0)
        ELSE 0.0
    END AS allocated_store_cost,
    -- Margin BEFORE store cost (variable contribution margin per order)
    ({gm_rate} * (o.gmv - o.discount) + o.delivery_fee)
        - rc.rider_cost_per_order
        - CAST({pkg_cost} AS DOUBLE) AS margin_before_store,
    -- Contribution margin per headline formula (excluding empty store-nights until aggregated with store_nights)
    ({gm_rate} * (o.gmv - o.discount) + o.delivery_fee)
        - rc.rider_cost_per_order
        - CAST({pkg_cost} AS DOUBLE)
        - CASE WHEN o.is_night AND o.since_launch THEN COALESCE(sn.store_cost_per_order, 0.0) ELSE 0.0 END AS contribution_margin,
    -- Alternative margin deducting refunded GMV * gross margin or full refunded GMV
    ({gm_rate} * (o.gmv - o.discount) + o.delivery_fee)
        - COALESCE(r.refunded_gmv, 0.0)
        - rc.rider_cost_per_order
        - CAST({pkg_cost} AS DOUBLE)
        - CASE WHEN o.is_night AND o.since_launch THEN COALESCE(sn.store_cost_per_order, 0.0) ELSE 0.0 END AS contribution_margin_after_refunds
FROM orders_delivered_base o
LEFT JOIN refunds_by_order r ON o.order_id = r.order_id
LEFT JOIN raw_rider_cost rc ON o.order_hour = rc.hour
LEFT JOIN store_nights sn
    ON o.store_id = sn.store_id
   AND o.order_date = sn.night_date
   AND o.is_night = TRUE
   AND o.since_launch = TRUE;
