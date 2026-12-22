"""Read-only SQL assistant ('Ask the data') for Zippto Night Owl.

- Always opens DuckDB in strict `read_only=True` mode.
- Validates that only a single SELECT / WITH / DESCRIBE / SHOW statement is executed.
- Optionally uses a Gemini API key stored in Streamlit secrets (`st.secrets["GEMINI_API_KEY"]`)
  if configured; otherwise uses deterministic local NL-to-SQL routing for common questions.
"""

from __future__ import annotations

import re

import duckdb
import pandas as pd

from src.config import DB_PATH

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|COPY|EXPORT|IMPORT|PRAGMA|CALL|INSTALL|LOAD)\b",
    re.IGNORECASE,
)

PRESET_QUESTIONS: dict[str, str] = {
    "Night vs day orders and margin since launch": """SELECT
    CASE WHEN is_night THEN 'Night' ELSE 'Day' END AS daypart,
    COUNT(*) AS orders,
    ROUND(AVG(gmv), 2) AS aov,
    ROUND(AVG(margin_before_store), 2) AS margin_before_store
FROM orders_clean
WHERE since_launch = TRUE
GROUP BY is_night
ORDER BY is_night DESC;""",
    "Top 5 stores by night orders since launch": """SELECT
    o.store_id,
    o.city,
    COUNT(*) AS night_orders,
    ROUND(AVG(o.gmv), 2) AS aov,
    ROUND(100.0 * AVG(CASE WHEN o.is_on_time THEN 1 ELSE 0 END), 1) AS on_time_pct
FROM orders_clean o
WHERE o.since_launch = TRUE AND o.is_night = TRUE
GROUP BY o.store_id, o.city
ORDER BY night_orders DESC
LIMIT 5;""",
    "Night orders by hour (00:00-03:59 IST)": """SELECT
    order_hour,
    COUNT(*) AS orders,
    ROUND(AVG(gmv), 2) AS aov,
    ROUND(AVG(margin_before_store), 2) AS margin_before_store
FROM orders_clean
WHERE since_launch = TRUE AND is_night = TRUE
GROUP BY order_hour
ORDER BY order_hour;""",
    "Experiment lift by city": """WITH user_city AS (
    SELECT e.customer_id, e.experiment_group, c.city
    FROM dim_experiment e
    JOIN dim_customers c ON e.customer_id = c.customer_id
),
night_cnt AS (
    SELECT customer_id, COUNT(*) AS night_orders
    FROM orders_clean
    WHERE since_launch = TRUE AND is_night = TRUE
    GROUP BY customer_id
)
SELECT
    u.city,
    u.experiment_group,
    COUNT(*) AS assigned_users,
    ROUND(AVG(COALESCE(n.night_orders, 0)), 4) AS night_orders_per_user
FROM user_city u
LEFT JOIN night_cnt n ON u.customer_id = n.customer_id
GROUP BY u.city, u.experiment_group
ORDER BY u.city, u.experiment_group DESC;""",
}


def validate_readonly_sql(query: str) -> str:
    q = (query or "").strip().rstrip(";").strip()
    if not q:
        raise ValueError("SQL query cannot be empty.")
    if ";" in q:
        raise ValueError("Only a single read-only SQL statement is allowed.")
    if FORBIDDEN_SQL_PATTERN.search(q):
        raise ValueError("Write or DDL statements are blocked. Only read-only SELECT/WITH queries are allowed.")
    first_word = q.split()[0].upper()
    if first_word not in {"SELECT", "WITH", "DESCRIBE", "SHOW"}:
        raise ValueError(f"Query must start with SELECT, WITH, DESCRIBE, or SHOW (got {first_word}).")
    return q


def run_readonly_sql(query: str) -> pd.DataFrame:
    clean_q = validate_readonly_sql(query)
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        return con.execute(clean_q).df()
    finally:
        con.close()


def route_question_to_sql(prompt: str, api_key: str | None = None) -> tuple[str, str]:
    """Return (sql_query, source_note). Uses Gemini REST API if api_key is provided in st.secrets, else local router."""
    p = (prompt or "").strip().lower()
    if api_key:
        try:
            import requests

            schema_hint = (
                "DuckDB tables: orders_clean(order_id, customer_id, store_id, rider_id, city, created_at_ist, "
                "order_date, order_hour, hour_band, is_night, since_launch, week_num, post_launch_week, gmv, "
                "discount, delivery_fee, promo_code, promised_minutes, delivered_minutes, is_on_time, "
                "experiment_group, refunded_gmv, net_gmv, net_revenue, rider_cost, packaging_cost, "
                "allocated_store_cost, margin_before_store, contribution_margin), "
                "store_nights(store_id, city, night_date, night_orders, is_empty_night, store_cost), "
                "dim_experiment(customer_id, experiment_group), dim_customers(customer_id, city, signup_date). "
                "Return ONLY one valid DuckDB SELECT or WITH query with no markdown fences."
            )
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}",
                json={"contents": [{"parts": [{"text": f"{schema_hint}\n\nQuestion: {prompt}"}]}]},
                timeout=15,
            )
            if resp.ok:
                txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                txt = re.sub(r"^```sql\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
                return validate_readonly_sql(txt), "Generated via Gemini (key from Streamlit secrets)"
        except Exception:
            pass

    if "store" in p:
        return PRESET_QUESTIONS["Top 5 stores by night orders since launch"], "Local read-only SQL router"
    if "hour" in p:
        return PRESET_QUESTIONS["Night orders by hour (00:00-03:59 IST)"], "Local read-only SQL router"
    if "experiment" in p or "lift" in p or "free" in p:
        return PRESET_QUESTIONS["Experiment lift by city"], "Local read-only SQL router"
    return PRESET_QUESTIONS["Night vs day orders and margin since launch"], "Local read-only SQL router"
