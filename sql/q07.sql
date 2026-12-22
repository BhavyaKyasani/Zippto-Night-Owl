-- Q07: City with the most negative contribution margin per night order
WITH city_store AS (
    SELECT
        city,
        SUM(store_cost) AS total_store_cost,
        SUM(CASE WHEN is_empty_night THEN 1 ELSE 0 END) AS empty_store_nights
    FROM store_nights
    GROUP BY city
),
city_orders AS (
    SELECT
        city,
        COUNT(*) AS night_orders,
        SUM(margin_before_store) AS sum_margin_before_store
    FROM orders_clean
    WHERE since_launch = TRUE AND is_night = TRUE
    GROUP BY city
)
SELECT
    co.city,
    co.night_orders,
    cs.empty_store_nights,
    ROUND(co.sum_margin_before_store / co.night_orders, 2) AS margin_before_store_per_order,
    ROUND((co.sum_margin_before_store - cs.total_store_cost) / co.night_orders, 2) AS contribution_margin_per_order
FROM city_orders co
JOIN city_store cs ON co.city = cs.city
ORDER BY contribution_margin_per_order ASC;
