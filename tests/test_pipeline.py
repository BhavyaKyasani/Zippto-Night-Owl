"""Automated data integrity, SQL-vs-pandas, and dashboard parity tests."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import duckdb
import pandas as pd
import pytest

from src.ask_data import run_readonly_sql, validate_readonly_sql
from src.config import DB_PATH, PROCESSED_DIR


def _con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(DB_PATH), read_only=True)


def test_unique_order_id_in_clean_table() -> None:
    con = _con()
    total, uniq = con.execute("SELECT COUNT(*), COUNT(DISTINCT order_id) FROM orders_clean").fetchone()
    con.close()
    assert total > 0
    assert total == uniq


def test_four_canonical_cities_only() -> None:
    con = _con()
    cities = {r[0] for r in con.execute("SELECT DISTINCT city FROM orders_clean").fetchall()}
    con.close()
    assert cities == {"Bengaluru", "Mumbai", "Gurugram", "Hyderabad"}


def test_every_refund_matches_delivered_order() -> None:
    con = _con()
    orphans = con.execute("SELECT COUNT(*) FROM refunds_clean WHERE NOT matched_delivered_order").fetchone()[0]
    con.close()
    assert orphans == 0


def test_no_test_rows_in_clean_table() -> None:
    con = _con()
    qa = con.execute("SELECT COUNT(*) FROM orders_clean WHERE UPPER(customer_id) = 'C_TEST_QA'").fetchone()[0]
    con.close()
    assert qa == 0


def test_no_night_order_from_non_night_enabled_store() -> None:
    con = _con()
    bad = con.execute(
        "SELECT COUNT(*) FROM orders_clean WHERE is_night = TRUE AND since_launch = TRUE AND store_night_enabled = FALSE"
    ).fetchone()[0]
    con.close()
    assert bad == 0


def test_empty_store_nights_preserved() -> None:
    con = _con()
    n_stores = con.execute("SELECT COUNT(*) FROM dim_stores WHERE night_enabled = TRUE").fetchone()[0]
    n_sn = con.execute("SELECT COUNT(*) FROM store_nights").fetchone()[0]
    n_days = con.execute("SELECT COUNT(DISTINCT night_date) FROM store_nights").fetchone()[0]
    con.close()
    assert n_sn == n_stores * n_days


def test_pandas_crosschecks_all_pass() -> None:
    cc = pd.read_parquet(PROCESSED_DIR / "pandas_crosschecks.parquet")
    assert len(cc) >= 4
    assert bool(cc["match"].all())


def test_dashboard_parquet_totals_equal_sql_answers() -> None:
    orders = pd.read_parquet(PROCESSED_DIR / "orders_clean.parquet")
    sn = pd.read_parquet(PROCESSED_DIR / "store_nights.parquet")
    con = _con()
    sql_q1 = con.execute("SELECT COUNT(*) FROM orders_clean").fetchone()[0]
    sql_night_orders = con.execute("SELECT COUNT(*) FROM orders_clean WHERE since_launch AND is_night").fetchone()[0]
    sql_store_cost = con.execute("SELECT SUM(store_cost) FROM store_nights").fetchone()[0]
    sql_night_m = con.execute(
        """
        SELECT (SUM(margin_before_store) - (SELECT SUM(store_cost) FROM store_nights)) / COUNT(*)
        FROM orders_clean WHERE since_launch AND is_night
        """
    ).fetchone()[0]
    con.close()

    post_night = orders[orders["since_launch"] & orders["is_night"]]
    pq_night_m = (post_night["margin_before_store"].sum() - sn["store_cost"].sum()) / len(post_night)

    assert len(orders) == sql_q1
    assert len(post_night) == sql_night_orders
    assert abs(float(sn["store_cost"].sum()) - float(sql_store_cost)) < 1e-6
    assert abs(float(pq_night_m) - float(sql_night_m)) < 1e-6


def test_bonus_did_and_forecast_outputs_exist() -> None:
    did = pd.read_parquet(PROCESSED_DIR / "bonus_did.parquet")
    fc = pd.read_parquet(PROCESSED_DIR / "bonus_forecast.parquet")
    bt = pd.read_parquet(PROCESSED_DIR / "bonus_forecast_backtest.parquet")
    assert len(did) == 2
    assert len(bt) == 4
    assert (fc["kind"] == "Forecast").sum() == 4 * 28


def test_ask_data_readonly_guard() -> None:
    with pytest.raises(ValueError):
        validate_readonly_sql("DROP TABLE orders_clean;")
    with pytest.raises(ValueError):
        validate_readonly_sql("DELETE FROM orders_clean;")
    df = run_readonly_sql("SELECT COUNT(*) AS n FROM orders_clean")
    assert int(df["n"].iloc[0]) > 0
