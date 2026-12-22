-- Q09: Refund rate for night and day since launch (refunded GMV / GMV)
SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    ROUND(SUM(gmv), 2) AS gross_gmv,
    ROUND(SUM(refunded_gmv), 2) AS refunded_gmv,
    ROUND(100.0 * SUM(refunded_gmv) / NULLIF(SUM(gmv), 0), 2) AS refund_rate_pct
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
