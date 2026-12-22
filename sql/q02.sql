-- Q02: Net GMV by city since launch, ranked
SELECT
    city,
    RANK() OVER (ORDER BY SUM(net_gmv) DESC) AS rank,
    ROUND(SUM(gmv), 2) AS gross_gmv,
    ROUND(SUM(refunded_gmv), 2) AS refunded_gmv,
    ROUND(SUM(net_gmv), 2) AS net_gmv
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY city
ORDER BY rank;
