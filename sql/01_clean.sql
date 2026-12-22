-- Zippto Night Owl: Phase 2 SQL Cleaning Pipeline (DuckDB)
-- Parameters injected by src/clean.py:
--   {raw_dir}: path to folder containing raw CSVs and cost_sheet.json
--   {launch_ts}: '2026-09-28 00:00:00'
--   {data_start_date}: '2026-08-03'

-- 0. Load raw dimension & fact tables
CREATE OR REPLACE TABLE raw_orders AS
SELECT * FROM read_csv_auto('{raw_dir}/orders.csv', header=true, all_varchar=true, ignore_errors=false);

CREATE OR REPLACE TABLE raw_customers AS
SELECT * FROM read_csv_auto('{raw_dir}/customers.csv', header=true);

CREATE OR REPLACE TABLE raw_stores AS
SELECT * FROM read_csv_auto('{raw_dir}/stores.csv', header=true);

CREATE OR REPLACE TABLE raw_riders AS
SELECT * FROM read_csv_auto('{raw_dir}/riders.csv', header=true);

CREATE OR REPLACE TABLE raw_experiment AS
SELECT * FROM read_csv_auto('{raw_dir}/experiment_assignment.csv', header=true);

CREATE OR REPLACE TABLE raw_rider_cost AS
SELECT
    CAST(hour AS INTEGER) AS hour,
    CAST(rider_cost_per_order AS DOUBLE) AS rider_cost_per_order
FROM read_csv_auto('{raw_dir}/cost_rider_by_hour.csv', header=true);

-- Clean dimension tables
CREATE OR REPLACE TABLE dim_stores AS
SELECT
    TRIM(store_id) AS store_id,
    CASE
        WHEN LOWER(TRIM(city)) IN ('bengaluru', 'bangalore', 'blr', 'bglr') THEN 'Bengaluru'
        WHEN LOWER(TRIM(city)) IN ('mumbai', 'bombay', 'mum', 'bom') THEN 'Mumbai'
        WHEN LOWER(TRIM(city)) IN ('gurugram', 'gurgaon', 'ggn') THEN 'Gurugram'
        WHEN LOWER(TRIM(city)) IN ('hyderabad', 'hyd') THEN 'Hyderabad'
        ELSE TRIM(city)
    END AS city,
    CASE
        WHEN LOWER(CAST(night_enabled AS VARCHAR)) IN ('true', '1', 'yes', 't') THEN TRUE
        ELSE FALSE
    END AS night_enabled
FROM raw_stores;

CREATE OR REPLACE TABLE dim_riders AS
SELECT
    TRIM(rider_id) AS rider_id,
    CASE
        WHEN LOWER(TRIM(city)) IN ('bengaluru', 'bangalore', 'blr', 'bglr') THEN 'Bengaluru'
        WHEN LOWER(TRIM(city)) IN ('mumbai', 'bombay', 'mum', 'bom') THEN 'Mumbai'
        WHEN LOWER(TRIM(city)) IN ('gurugram', 'gurgaon', 'ggn') THEN 'Gurugram'
        WHEN LOWER(TRIM(city)) IN ('hyderabad', 'hyd') THEN 'Hyderabad'
        ELSE TRIM(city)
    END AS city
FROM raw_riders;

CREATE OR REPLACE TABLE dim_customers AS
SELECT
    TRIM(customer_id) AS customer_id,
    CASE
        WHEN LOWER(TRIM(city)) IN ('bengaluru', 'bangalore', 'blr', 'bglr') THEN 'Bengaluru'
        WHEN LOWER(TRIM(city)) IN ('mumbai', 'bombay', 'mum', 'bom') THEN 'Mumbai'
        WHEN LOWER(TRIM(city)) IN ('gurugram', 'gurgaon', 'ggn') THEN 'Gurugram'
        WHEN LOWER(TRIM(city)) IN ('hyderabad', 'hyd') THEN 'Hyderabad'
        ELSE TRIM(city)
    END AS city,
    CAST(signup_date AS DATE) AS signup_date
FROM raw_customers;

CREATE OR REPLACE TABLE dim_experiment AS
SELECT
    TRIM(customer_id) AS customer_id,
    LOWER(TRIM(experiment_group)) AS experiment_group,
    CAST(assigned_at AS TIMESTAMP) AS assigned_at
FROM raw_experiment;

-- =====================================================================
-- STEP 1: Time zone normalization (legacy_pos UTC 'Z' -> IST +5h 30m)
-- STEP 2: City standardization
-- =====================================================================
CREATE OR REPLACE TABLE stg_orders_tz_city AS
SELECT
    TRIM(order_id) AS order_id,
    TRIM(customer_id) AS customer_id,
    TRIM(store_id) AS store_id,
    TRIM(rider_id) AS rider_id,
    TRIM(city) AS city_raw,
    CASE
        WHEN LOWER(TRIM(city)) IN ('bengaluru', 'bangalore', 'blr', 'bglr') THEN 'Bengaluru'
        WHEN LOWER(TRIM(city)) IN ('mumbai', 'bombay', 'mum', 'bom') THEN 'Mumbai'
        WHEN LOWER(TRIM(city)) IN ('gurugram', 'gurgaon', 'ggn') THEN 'Gurugram'
        WHEN LOWER(TRIM(city)) IN ('hyderabad', 'hyd') THEN 'Hyderabad'
        ELSE TRIM(city)
    END AS city,
    TRIM(created_at) AS created_at_raw,
    LOWER(TRIM(source_system)) AS source_system,
    (RIGHT(TRIM(created_at), 1) = 'Z' OR LOWER(TRIM(source_system)) = 'legacy_pos') AS is_utc_raw,
    CASE
        WHEN RIGHT(TRIM(created_at), 1) = 'Z' THEN
            CAST(REPLACE(REPLACE(TRIM(created_at), 'T', ' '), 'Z', '') AS TIMESTAMP) + INTERVAL 330 MINUTE
        WHEN LOWER(TRIM(source_system)) = 'legacy_pos' THEN
            CAST(REPLACE(TRIM(created_at), 'T', ' ') AS TIMESTAMP) + INTERVAL 330 MINUTE
        ELSE
            CAST(REPLACE(TRIM(created_at), 'T', ' ') AS TIMESTAMP)
    END AS created_at_ist,
    UPPER(TRIM(status)) AS status,
    CAST(gmv AS DOUBLE) AS gmv,
    COALESCE(CAST(NULLIF(TRIM(discount), '') AS DOUBLE), 0.0) AS discount,
    COALESCE(CAST(NULLIF(TRIM(delivery_fee), '') AS DOUBLE), 0.0) AS delivery_fee,
    NULLIF(TRIM(COALESCE(promo_code, '')), '') AS promo_code,
    TRY_CAST(NULLIF(TRIM(COALESCE(promised_minutes, '')), '') AS DOUBLE) AS promised_minutes,
    TRY_CAST(NULLIF(TRIM(COALESCE(delivered_minutes, '')), '') AS DOUBLE) AS delivered_minutes,
    CASE
        WHEN LOWER(TRIM(COALESCE(is_test, 'false'))) IN ('true', '1', 'yes', 't') THEN TRUE
        ELSE FALSE
    END AS is_test
FROM raw_orders;

-- =====================================================================
-- STEP 3: Deduplicate on order_id AFTER timezone & city normalization
-- Prefer 'app' row deterministically when duplicate exists across systems.
-- =====================================================================
CREATE OR REPLACE TABLE stg_orders_dedup AS
SELECT * EXCLUDE (rn)
FROM (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY
                CASE WHEN source_system = 'app' THEN 0 ELSE 1 END,
                created_at_ist ASC
        ) AS rn
    FROM stg_orders_tz_city
) t
WHERE rn = 1;

-- =====================================================================
-- STEP 4: Remove test orders (is_test = true OR customer_id = 'C_TEST_QA')
-- =====================================================================
CREATE OR REPLACE TABLE stg_orders_no_test AS
SELECT *
FROM stg_orders_dedup
WHERE NOT is_test
  AND UPPER(customer_id) != 'C_TEST_QA';

-- =====================================================================
-- STEP 5: Separate DELIVERED orders and link REFUNDED rows (-R suffix)
-- Give each refund the ORIGINAL order's city, date, hour, and night/day flag.
-- =====================================================================
CREATE OR REPLACE TABLE orders_delivered_base AS
SELECT
    o.order_id,
    o.customer_id,
    o.store_id,
    o.rider_id,
    o.city,
    o.created_at_ist,
    CAST(o.created_at_ist AS DATE) AS order_date,
    EXTRACT(HOUR FROM o.created_at_ist)::INTEGER AS order_hour,
    CASE
        WHEN EXTRACT(HOUR FROM o.created_at_ist) BETWEEN 0 AND 3 THEN '00–04'
        WHEN EXTRACT(HOUR FROM o.created_at_ist) BETWEEN 4 AND 5 THEN '04–06'
        WHEN EXTRACT(HOUR FROM o.created_at_ist) BETWEEN 6 AND 21 THEN '06–22'
        ELSE '22–24'
    END AS hour_band,
    (EXTRACT(HOUR FROM o.created_at_ist) BETWEEN 0 AND 3) AS is_night,
    (o.created_at_ist >= TIMESTAMP '{launch_ts}') AS since_launch,
    (FLOOR(DATE_DIFF('day', DATE '{data_start_date}', CAST(o.created_at_ist AS DATE)) / 7) + 1)::INTEGER AS week_num,
    o.source_system,
    o.status,
    o.gmv,
    o.discount,
    o.delivery_fee,
    o.promo_code,
    o.promised_minutes,
    o.delivered_minutes,
    (o.delivered_minutes IS NOT NULL AND o.promised_minutes IS NOT NULL AND o.delivered_minutes <= o.promised_minutes) AS is_on_time,
    (o.delivered_minutes IS NULL) AS is_delivered_min_blank,
    COALESCE(s.night_enabled, FALSE) AS store_night_enabled,
    e.experiment_group
FROM stg_orders_no_test o
LEFT JOIN dim_stores s ON o.store_id = s.store_id
LEFT JOIN dim_experiment e ON o.customer_id = e.customer_id
WHERE o.status = 'DELIVERED';

CREATE OR REPLACE TABLE refunds_clean AS
SELECT
    r.order_id AS refund_order_id,
    REGEXP_REPLACE(r.order_id, '-R$', '') AS original_order_id,
    r.gmv AS refund_gmv_signed,
    ABS(r.gmv) AS refund_gmv,
    r.created_at_ist AS refund_created_at_ist,
    -- Inherited attributes from original delivered order
    o.customer_id,
    o.store_id,
    o.city,
    o.order_date,
    o.order_hour,
    o.hour_band,
    o.is_night,
    o.since_launch,
    o.week_num,
    o.experiment_group,
    (o.order_id IS NOT NULL) AS matched_delivered_order
FROM stg_orders_no_test r
LEFT JOIN orders_delivered_base o
    ON REGEXP_REPLACE(r.order_id, '-R$', '') = o.order_id
WHERE r.status = 'REFUNDED';

-- Aggregate refunds per original order
CREATE OR REPLACE TABLE refunds_by_order AS
SELECT
    original_order_id AS order_id,
    COUNT(*) AS refund_row_count,
    SUM(refund_gmv) AS refunded_gmv
FROM refunds_clean
WHERE matched_delivered_order
GROUP BY original_order_id;

-- Store cancelled count separately for audit
CREATE OR REPLACE TABLE orders_cancelled_audit AS
SELECT *
FROM stg_orders_no_test
WHERE status = 'CANCELLED';
