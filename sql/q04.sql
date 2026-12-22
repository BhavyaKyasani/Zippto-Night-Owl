-- Q04: AOV for night and day since launch
SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    COUNT(*) AS orders,
    ROUND(AVG(gmv), 2) AS aov
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
