"""Write all 12 standalone SQL files (sql/q01.sql .. sql/q12.sql) and execute + cross-check them."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from src.config import PROCESSED_DIR, SQL_DIR

QUESTION_SQLS: dict[str, tuple[str, str, str]] = {
    "q01": (
        "Delivered orders after cleaning, all 16 weeks",
        "orders",
        """SELECT COUNT(*) AS delivered_orders
FROM orders_clean;
""",
    ),
    "q02": (
        "Net GMV by city since launch, ranked",
        "INR",
        """SELECT
    city,
    RANK() OVER (ORDER BY SUM(net_gmv) DESC) AS rank,
    ROUND(SUM(gmv), 2) AS gross_gmv,
    ROUND(SUM(refunded_gmv), 2) AS refunded_gmv,
    ROUND(SUM(net_gmv), 2) AS net_gmv
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY city
ORDER BY rank;
""",
    ),
    "q03": (
        "Night orders as % of orders since launch",
        "%",
        """SELECT
    SUM(CASE WHEN is_night THEN 1 ELSE 0 END) AS night_orders,
    COUNT(*) AS total_orders,
    ROUND(100.0 * SUM(CASE WHEN is_night THEN 1 ELSE 0 END) / COUNT(*), 4) AS night_share_pct
FROM orders_clean
WHERE since_launch = TRUE;
""",
    ),
    "q04": (
        "AOV for night and day since launch",
        "INR",
        """SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    COUNT(*) AS orders,
    ROUND(AVG(gmv), 2) AS aov
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
""",
    ),
    "q05": (
        "On-time % for night and day since launch",
        "%",
        """SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    COUNT(*) AS total_orders,
    SUM(CASE WHEN is_delivered_min_blank THEN 1 ELSE 0 END) AS blank_delivered_minutes,
    COUNT(*) FILTER (WHERE NOT is_delivered_min_blank) AS valid_denom,
    ROUND(100.0 * SUM(CASE WHEN is_on_time AND NOT is_delivered_min_blank THEN 1 ELSE 0 END)
          / NULLIF(COUNT(*) FILTER (WHERE NOT is_delivered_min_blank), 0), 2) AS on_time_pct_excl_blanks,
    ROUND(100.0 * SUM(CASE WHEN is_on_time THEN 1 ELSE 0 END) / COUNT(*), 2) AS on_time_pct_blanks_as_late
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
""",
    ),
    "q06": (
        "Contribution margin per order for night and day since launch (incl. empty store-nights)",
        "INR/order",
        """WITH night_store_totals AS (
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
""",
    ),
    "q07": (
        "City with the most negative contribution margin per night order",
        "city / INR",
        """WITH city_store AS (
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
""",
    ),
    "q08": (
        "Night repeat rate (customers with >=2 night orders / >=1 night order since launch)",
        "%",
        """WITH per_cust AS (
    SELECT
        customer_id,
        COUNT(*) AS night_orders
    FROM orders_clean
    WHERE since_launch = TRUE AND is_night = TRUE
    GROUP BY customer_id
)
SELECT
    COUNT(*) AS night_customers,
    SUM(CASE WHEN night_orders >= 2 THEN 1 ELSE 0 END) AS repeat_night_customers,
    ROUND(100.0 * SUM(CASE WHEN night_orders >= 2 THEN 1 ELSE 0 END) / COUNT(*), 2) AS night_repeat_rate_pct
FROM per_cust;
""",
    ),
    "q09": (
        "Refund rate for night and day since launch (refunded GMV / GMV)",
        "%",
        """SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    ROUND(SUM(gmv), 2) AS gross_gmv,
    ROUND(SUM(refunded_gmv), 2) AS refunded_gmv,
    ROUND(100.0 * SUM(refunded_gmv) / NULLIF(SUM(gmv), 0), 2) AS refund_rate_pct
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;
""",
    ),
    "q10": (
        "Duplicate order rows removed (order_id dedup vs exact DISTINCT copies)",
        "rows",
        """SELECT
    (SELECT COUNT(*) FROM stg_orders_tz_city) AS rows_before_dedup,
    (SELECT COUNT(*) FROM stg_orders_dedup) AS rows_after_dedup,
    (SELECT COUNT(*) FROM stg_orders_tz_city) - (SELECT COUNT(*) FROM stg_orders_dedup) AS duplicate_rows_removed,
    (SELECT COUNT(*) FROM raw_orders) - (SELECT COUNT(*) FROM (SELECT DISTINCT * FROM raw_orders)) AS exact_copy_rows;
""",
    ),
    "q11": (
        "Raw rows stamped in UTC",
        "rows",
        """SELECT
    SUM(CASE WHEN is_utc_raw THEN 1 ELSE 0 END) AS raw_utc_rows,
    SUM(CASE WHEN source_system = 'legacy_pos' THEN 1 ELSE 0 END) AS legacy_pos_rows,
    SUM(CASE WHEN RIGHT(created_at_raw, 1) = 'Z' THEN 1 ELSE 0 END) AS iso_z_rows
FROM stg_orders_tz_city;
""",
    ),
    "q12": (
        "Experiment: night orders per assigned user (incl. zero-order users) and % lift",
        "orders/user & %",
        """WITH user_night AS (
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
""",
    ),
}


def write_question_sql_files(sql_dir: Path = SQL_DIR) -> None:
    sql_dir.mkdir(parents=True, exist_ok=True)
    for qid, (desc, _unit, query) in QUESTION_SQLS.items():
        path = sql_dir / f"{qid}.sql"
        path.write_text(f"-- {qid.upper()}: {desc}\n{query}", encoding="utf-8")


def run_all_questions(con: duckdb.DuckDBPyConnection) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    write_question_sql_files()
    details: dict[str, pd.DataFrame] = {}
    summary_rows = []

    for qid, (desc, unit, query) in QUESTION_SQLS.items():
        df = con.execute(query).df()
        details[qid] = df
        if qid == "q01":
            ans = f"{int(df['delivered_orders'].iloc[0]):,}"
        elif qid == "q02":
            ans = "; ".join(
                f"#{int(r['rank'])} {r['city']}: ₹{r['net_gmv']:,.0f}" for _, r in df.iterrows()
            )
        elif qid == "q03":
            ans = f"{df['night_share_pct'].iloc[0]:.2f}% ({int(df['night_orders'].iloc[0]):,} / {int(df['total_orders'].iloc[0]):,})"
        elif qid == "q04":
            ans = "; ".join(f"{r['daypart']}: ₹{r['aov']:.2f}" for _, r in df.iterrows())
        elif qid == "q05":
            ans = "; ".join(
                f"{r['daypart']}: {r['on_time_pct_excl_blanks']:.2f}% (blanks as late: {r['on_time_pct_blanks_as_late']:.2f}%, blanks={int(r['blank_delivered_minutes'])})"
                for _, r in df.iterrows()
            )
        elif qid == "q06":
            ans = "; ".join(
                f"{r['daypart']}: ₹{r['contribution_margin_per_order']:.2f} (before store: ₹{r['margin_before_store_per_order']:.2f}; incl refunds: ₹{r['margin_per_order_incl_refunds']:.2f})"
                for _, r in df.iterrows()
            )
        elif qid == "q07":
            worst = df.iloc[0]
            ans = f"{worst['city']} (₹{worst['contribution_margin_per_order']:.2f}/night order; {int(worst['empty_store_nights'])} empty nights)"
        elif qid == "q08":
            ans = f"{df['night_repeat_rate_pct'].iloc[0]:.2f}% ({int(df['repeat_night_customers'].iloc[0]):,} / {int(df['night_customers'].iloc[0]):,})"
        elif qid == "q09":
            ans = "; ".join(f"{r['daypart']}: {r['refund_rate_pct']:.2f}%" for _, r in df.iterrows())
        elif qid == "q10":
            ans = f"{int(df['duplicate_rows_removed'].iloc[0]):,} removed (exact DISTINCT copies: {int(df['exact_copy_rows'].iloc[0]):,})"
        elif qid == "q11":
            ans = f"{int(df['raw_utc_rows'].iloc[0]):,} raw UTC rows"
        elif qid == "q12":
            fd = df[df["experiment_group"] == "free_delivery"].iloc[0]
            ct = df[df["experiment_group"] == "control"].iloc[0]
            ans = (
                f"free_delivery={fd['night_orders_per_user']:.5f}, control={ct['night_orders_per_user']:.5f}, "
                f"lift={fd['lift_pct_vs_control']:+.2f}%"
            )
        else:
            ans = ""

        summary_rows.append({
            "qid": qid.upper(),
            "question": desc,
            "answer": ans,
            "unit": unit,
            "query_file": f"sql/{qid}.sql",
        })

    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_parquet(PROCESSED_DIR / "answers_12.parquet", index=False)
    summary_df.to_csv(PROCESSED_DIR / "answers_12.csv", index=False)
    return summary_df, details


def crosscheck_pandas(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Cross-check Q1, Q3, Q6, and Q12 independently in pandas from clean base tables."""
    orders = con.execute("SELECT * FROM orders_clean").df()
    sn = con.execute("SELECT * FROM store_nights").df()
    exp = con.execute("SELECT * FROM dim_experiment").df()

    # Q1
    sql_q1 = int(con.execute(QUESTION_SQLS["q01"][2]).df()["delivered_orders"].iloc[0])
    pd_q1 = int(len(orders))

    # Q3
    post = orders[orders["since_launch"]]
    sql_q3 = float(con.execute(QUESTION_SQLS["q03"][2]).df()["night_share_pct"].iloc[0])
    pd_q3 = round(100.0 * post["is_night"].sum() / len(post), 4)

    # Q6 (night & day)
    q6_sql_df = con.execute(QUESTION_SQLS["q06"][2]).df().set_index("daypart")
    night_post = post[post["is_night"]]
    day_post = post[~post["is_night"]]
    total_store_cost = float(sn["store_cost"].sum())
    pd_q6_night = round((night_post["margin_before_store"].sum() - total_store_cost) / len(night_post), 2)
    pd_q6_day = round(day_post["margin_before_store"].sum() / len(day_post), 2)

    # Q12
    q12_sql_df = con.execute(QUESTION_SQLS["q12"][2]).df().set_index("experiment_group")
    night_counts = night_post.groupby("customer_id").size().rename("night_orders")
    merged = exp.merge(night_counts, on="customer_id", how="left")
    merged["night_orders"] = merged["night_orders"].fillna(0)
    pd_fd = round(merged.loc[merged["experiment_group"] == "free_delivery", "night_orders"].mean(), 5)
    pd_ct = round(merged.loc[merged["experiment_group"] == "control", "night_orders"].mean(), 5)
    pd_lift = round(100.0 * (pd_fd - pd_ct) / pd_ct, 2)

    checks = [
        {"metric": "Q1 Delivered orders", "sql": sql_q1, "pandas": pd_q1, "diff": abs(sql_q1 - pd_q1), "match": sql_q1 == pd_q1},
        {"metric": "Q3 Night share %", "sql": sql_q3, "pandas": pd_q3, "diff": round(abs(sql_q3 - pd_q3), 6), "match": abs(sql_q3 - pd_q3) < 1e-3},
        {"metric": "Q6 Night margin/order", "sql": float(q6_sql_df.loc["Night", "contribution_margin_per_order"]), "pandas": pd_q6_night, "diff": round(abs(float(q6_sql_df.loc["Night", "contribution_margin_per_order"]) - pd_q6_night), 4), "match": abs(float(q6_sql_df.loc["Night", "contribution_margin_per_order"]) - pd_q6_night) <= 0.01},
        {"metric": "Q6 Day margin/order", "sql": float(q6_sql_df.loc["Day", "contribution_margin_per_order"]), "pandas": pd_q6_day, "diff": round(abs(float(q6_sql_df.loc["Day", "contribution_margin_per_order"]) - pd_q6_day), 4), "match": abs(float(q6_sql_df.loc["Day", "contribution_margin_per_order"]) - pd_q6_day) <= 0.01},
        {"metric": "Q12 free_delivery orders/user", "sql": float(q12_sql_df.loc["free_delivery", "night_orders_per_user"]), "pandas": pd_fd, "diff": round(abs(float(q12_sql_df.loc["free_delivery", "night_orders_per_user"]) - pd_fd), 6), "match": abs(float(q12_sql_df.loc["free_delivery", "night_orders_per_user"]) - pd_fd) <= 1e-5},
        {"metric": "Q12 control orders/user", "sql": float(q12_sql_df.loc["control", "night_orders_per_user"]), "pandas": pd_ct, "diff": round(abs(float(q12_sql_df.loc["control", "night_orders_per_user"]) - pd_ct), 6), "match": abs(float(q12_sql_df.loc["control", "night_orders_per_user"]) - pd_ct) <= 1e-5},
        {"metric": "Q12 lift %", "sql": float(q12_sql_df.loc["free_delivery", "lift_pct_vs_control"]), "pandas": pd_lift, "diff": round(abs(float(q12_sql_df.loc["free_delivery", "lift_pct_vs_control"]) - pd_lift), 3), "match": abs(float(q12_sql_df.loc["free_delivery", "lift_pct_vs_control"]) - pd_lift) <= 0.05},
    ]
    df = pd.DataFrame(checks)
    df.to_parquet(PROCESSED_DIR / "pandas_crosschecks.parquet", index=False)
    return df
