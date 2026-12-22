-- Q12: Experiment: night orders per assigned user (incl. zero-order users) and % lift
WITH user_night AS (
    SELECT
        e.customer_id,
        e.experiment_group,
        COALESCE(o.night_orders, 0) AS night_orders
    FROM dim_experiment e
    LEFT JOIN (
        SELECT customer_id, COUNT(*) AS night_orders
        FROM orders_clean
        WHERE since_launch = TRUE AND is_night = TRUE
        GROUP BY customer_id
    ) o ON e.customer_id = o.customer_id
),
grp AS (
    SELECT
        experiment_group,
        COUNT(*) AS assigned_users,
        SUM(night_orders) AS total_night_orders,
        AVG(night_orders) AS night_orders_per_user
    FROM user_night
    GROUP BY experiment_group
)
SELECT
    g.experiment_group,
    g.assigned_users,
    g.total_night_orders,
    ROUND(g.night_orders_per_user, 5) AS night_orders_per_user,
    ROUND(
        100.0 * (g.night_orders_per_user - c.night_orders_per_user) / NULLIF(c.night_orders_per_user, 0),
        2
    ) AS lift_pct_vs_control
FROM grp g
CROSS JOIN (SELECT night_orders_per_user FROM grp WHERE experiment_group = 'control') c
ORDER BY g.experiment_group DESC;
