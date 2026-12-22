"""Read-only SQL assistant ('Ask the data') for Zippto Night Owl.

- Runs against an in-memory DuckDB connection backed by read-only VIEWs over the
  committed Parquet files in data/processed/ (works on Streamlit Community Cloud
  without raw CSVs or a .duckdb database file).
- Validates that only a single SELECT / WITH / DESCRIBE / SHOW statement is executed.
- Optionally uses a Gemini API key stored in Streamlit secrets (`st.secrets["GEMINI_API_KEY"]`)
  if configured; otherwise uses deterministic local NL-to-SQL routing.
"""

from __future__ import annotations

import re

import duckdb
import pandas as pd

from src.config import PROCESSED_DIR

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
    store_id,
    city,
    COUNT(*) AS night_orders,
    ROUND(AVG(gmv), 2) AS aov,
    ROUND(100.0 * AVG(CASE WHEN is_on_time THEN 1 ELSE 0 END), 1) AS on_time_pct
FROM orders_clean
WHERE since_launch = TRUE AND is_night = TRUE
GROUP BY store_id, city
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
    "Night unit economics by city": """SELECT
    city,
    night_orders,
    orders_per_store_night,
    margin_before_store_per_order,
    contribution_margin_per_order,
    on_time_pct
FROM ue_by_city_night
ORDER BY contribution_margin_per_order ASC;""",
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
    con = duckdb.connect(":memory:")
    try:
        parquet_tables = {
            "orders_clean": PROCESSED_DIR / "orders_clean.parquet",
            "store_nights": PROCESSED_DIR / "store_nights.parquet",
            "answers_12": PROCESSED_DIR / "answers_12.parquet",
            "ue_by_city_night": PROCESSED_DIR / "ue_by_city_night.parquet",
            "ue_by_daypart": PROCESSED_DIR / "ue_by_daypart.parquet",
            "exp_itt": PROCESSED_DIR / "exp_itt.parquet",
            "exp_weekly_novelty": PROCESSED_DIR / "exp_weekly_novelty.parquet",
        }
        for tbl, p in parquet_tables.items():
            if p.exists():
                con.execute(f"CREATE VIEW {tbl} AS SELECT * FROM read_parquet('{p.as_posix()}');")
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
                "DuckDB views: orders_clean(order_id, customer_id, store_id, city, order_date, order_hour, "
                "hour_band, is_night, since_launch, week_num, post_launch_week, gmv, discount, delivery_fee, "
                "refunded_gmv, net_gmv, net_revenue, rider_cost, packaging_cost, allocated_store_cost, "
                "margin_before_store, contribution_margin, is_on_time, is_delivered_min_blank, experiment_group), "
                "store_nights(store_id, city, night_date, night_orders, is_empty_night, store_cost), "
                "ue_by_city_night(city, night_orders, orders_per_store_night, margin_before_store_per_order, "
                "contribution_margin_per_order, on_time_pct), exp_itt, exp_weekly_novelty, answers_12. "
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
    if "city" in p or "cities" in p:
        return PRESET_QUESTIONS["Night unit economics by city"], "Local read-only SQL router"
    return PRESET_QUESTIONS["Night vs day orders and margin since launch"], "Local read-only SQL router"
