-- Q06: Contribution margin per order for night and day since launch (incl. empty store-nights)
WITH night_store_totals AS (
    SELECT SUM(store_cost) AS total_night_store_cost
    FROM store_nights
),
by_daypart AS (
    SELECT
        is_night,
        COUNT(*) AS orders,
        SUM(margin_before_store) AS sum_margin_before_store,
        SUM(contribution_margin_after_refunds) AS sum_margin_after_refunds_alloc
    FROM orders_clean
    WHERE since_launch = TRUE
    GROUP BY is_night
),
empty_cost AS (
    SELECT COALESCE(SUM(empty_night_cost), 0.0) AS total_empty_night_cost
    FROM store_nights
)
SELECT
    CASE WHEN b.is_night THEN 'Night' ELSE 'Day' END AS daypart,
    b.orders,
    ROUND(b.sum_margin_before_store / b.orders, 2) AS margin_before_store_per_order,
    ROUND(
        (b.sum_margin_before_store - CASE WHEN b.is_night THEN nst.total_night_store_cost ELSE 0.0 END) / b.orders,
        2
    ) AS contribution_margin_per_order,
    ROUND(
        (b.sum_margin_after_refunds_alloc - CASE WHEN b.is_night THEN ec.total_empty_night_cost ELSE 0.0 END) / b.orders,
        2
    ) AS margin_per_order_incl_refunds
FROM by_daypart b
CROSS JOIN night_store_totals nst
CROSS JOIN empty_cost ec
ORDER BY b.is_night DESC;
