"""End-to-end DuckDB data cleaning, unit economics, audit, and processed Parquet export."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from src.bonus import run_bonus_analysis
from src.config import (
    DATA_START_DATE,
    DB_PATH,
    LAUNCH_TS_IST,
    META_PATH,
    PROCESSED_DIR,
    SQL_DIR,
    load_cost_sheet,
    resolve_data_dir,
)
from src.experiment import run_experiment_analysis
from src.generate_demo_data import generate_demo_raw
from src.questions import crosscheck_pandas, run_all_questions


def _inject_params(sql_text: str, params: dict[str, object]) -> str:
    out = sql_text
    for k, v in params.items():
        out = out.replace(f"{{{k}}}", str(v))
    return out


def build_dq_tables(con: duckdb.DuckDBPyConnection) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Produce data quality audit table and raw file profile table."""
    raw_n = int(con.execute("SELECT COUNT(*) FROM raw_orders").fetchone()[0])
    utc_n = int(con.execute("SELECT SUM(CASE WHEN is_utc_raw THEN 1 ELSE 0 END) FROM stg_orders_tz_city").fetchone()[0])
    city_fix_n = int(con.execute("SELECT SUM(CASE WHEN city_raw != city THEN 1 ELSE 0 END) FROM stg_orders_tz_city").fetchone()[0])
    exact_dups_n = raw_n - int(con.execute("SELECT COUNT(*) FROM (SELECT DISTINCT * FROM raw_orders)").fetchone()[0])
    dedup_after = int(con.execute("SELECT COUNT(*) FROM stg_orders_dedup").fetchone()[0])
    dedup_removed = raw_n - dedup_after
    test_flag_n = int(con.execute("SELECT SUM(CASE WHEN is_test THEN 1 ELSE 0 END) FROM stg_orders_dedup").fetchone()[0])
    qa_cust_n = int(con.execute("SELECT SUM(CASE WHEN UPPER(customer_id) = 'C_TEST_QA' THEN 1 ELSE 0 END) FROM stg_orders_dedup").fetchone()[0])
    no_test_after = int(con.execute("SELECT COUNT(*) FROM stg_orders_no_test").fetchone()[0])
    test_removed = dedup_after - no_test_after
    refund_n = int(con.execute("SELECT COUNT(*) FROM refunds_clean").fetchone()[0])
    refund_orphan_n = int(con.execute("SELECT SUM(CASE WHEN NOT matched_delivered_order THEN 1 ELSE 0 END) FROM refunds_clean").fetchone()[0])
    cancelled_n = int(con.execute("SELECT COUNT(*) FROM orders_cancelled_audit").fetchone()[0])
    delivered_n = int(con.execute("SELECT COUNT(*) FROM orders_clean").fetchone()[0])
    blank_dm_n = int(con.execute("SELECT SUM(CASE WHEN is_delivered_min_blank THEN 1 ELSE 0 END) FROM orders_clean").fetchone()[0])

    audit_df = pd.DataFrame([
        {
            "step": "1. Time zones",
            "issue": "legacy_pos rows stamped in UTC ('Z')",
            "rows_affected": utc_n,
            "fix": "Convert UTC to IST (+5h 30m); keep app rows as IST",
            "rows_before": raw_n,
            "rows_after": raw_n,
        },
        {
            "step": "2. City spelling",
            "issue": "Non-canonical city names & whitespace",
            "rows_affected": city_fix_n,
            "fix": "Trim, lowercase, map to Bengaluru / Mumbai / Gurugram / Hyderabad",
            "rows_before": raw_n,
            "rows_after": raw_n,
        },
        {
            "step": "3. Deduplication",
            "issue": f"Duplicate order_ids across systems (exact DISTINCT copies: {exact_dups_n:,})",
            "rows_affected": dedup_removed,
            "fix": "Deduplicate on order_id after steps 1 & 2 (prefer app)",
            "rows_before": raw_n,
            "rows_after": dedup_after,
        },
        {
            "step": "4. Test orders",
            "issue": f"is_test=true ({test_flag_n:,}) and customer C_TEST_QA ({qa_cust_n:,})",
            "rows_affected": test_removed,
            "fix": "Exclude test flag and QA customer",
            "rows_before": dedup_after,
            "rows_after": no_test_after,
        },
        {
            "step": "5. Refunds",
            "issue": f"Negative REFUNDED -R rows (orphans: {refund_orphan_n:,})",
            "rows_affected": refund_n,
            "fix": "Strip -R suffix, join to delivered order, inherit city/time/daypart",
            "rows_before": no_test_after,
            "rows_after": no_test_after - refund_n,
        },
        {
            "step": "6. Cancelled",
            "issue": "CANCELLED orders excluded from metrics",
            "rows_affected": cancelled_n,
            "fix": "Keep DELIVERED only for business metrics",
            "rows_before": no_test_after - refund_n,
            "rows_after": delivered_n,
        },
        {
            "step": "Note: Blank delivery time",
            "issue": "Delivered orders with NULL delivered_minutes",
            "rows_affected": blank_dm_n,
            "fix": "Excluded from headline on-time denominator; sensitivity shown",
            "rows_before": delivered_n,
            "rows_after": delivered_n,
        },
    ])

    profile_rows = []
    for tbl, desc in [
        ("raw_orders", "orders.csv"),
        ("raw_customers", "customers.csv"),
        ("raw_stores", "stores.csv"),
        ("raw_riders", "riders.csv"),
        ("raw_experiment", "experiment_assignment.csv"),
        ("raw_rider_cost", "cost_rider_by_hour.csv"),
    ]:
        cnt = int(con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        ncols = len(con.execute(f"DESCRIBE {tbl}").fetchall())
        profile_rows.append({"file": desc, "rows": cnt, "columns": ncols})
    profile_df = pd.DataFrame(profile_rows)

    audit_df.to_parquet(PROCESSED_DIR / "dq_audit.parquet", index=False)
    profile_df.to_parquet(PROCESSED_DIR / "dq_profile.parquet", index=False)
    return audit_df, profile_df


def export_unit_economics(con: duckdb.DuckDBPyConnection, night_store_cost: float) -> dict:
    """Export waterfall breakdowns, break-even, fee-waiver comparison, and Parquet tables for Streamlit."""
    # Hour band summary (since launch)
    by_band = con.execute(
        """
        WITH store_totals AS (
            SELECT SUM(store_cost) AS total_store_cost FROM store_nights
        )
        SELECT
            o.hour_band,
            COUNT(*) AS orders,
            ROUND(SUM(o.gmv), 2) AS gmv,
            ROUND(SUM(o.discount), 2) AS discount,
            ROUND(SUM(o.refunded_gmv), 2) AS refunded_gmv,
            ROUND(SUM(o.net_revenue), 2) AS net_revenue,
            ROUND(SUM(o.rider_cost), 2) AS rider_cost,
            ROUND(SUM(o.packaging_cost), 2) AS packaging_cost,
            ROUND(CASE WHEN o.hour_band = '00–04' THEN MAX(st.total_store_cost) ELSE 0.0 END, 2) AS store_cost,
            ROUND(SUM(o.margin_before_store), 2) AS margin_before_store,
            ROUND(SUM(o.margin_before_store) - CASE WHEN o.hour_band = '00–04' THEN MAX(st.total_store_cost) ELSE 0.0 END, 2) AS contribution_margin
        FROM orders_clean o
        CROSS JOIN store_totals st
        WHERE o.since_launch = TRUE
        GROUP BY o.hour_band
        ORDER BY o.hour_band
        """
    ).df()
    by_band["margin_per_order"] = (by_band["contribution_margin"] / by_band["orders"]).round(2)
    by_band["margin_before_store_per_order"] = (by_band["margin_before_store"] / by_band["orders"]).round(2)
    by_band.to_parquet(PROCESSED_DIR / "ue_by_hour_band.parquet", index=False)

    # Night vs Day summary (since launch)
    by_daypart = con.execute(
        """
        WITH store_totals AS (SELECT SUM(store_cost) AS total_store_cost FROM store_nights)
        SELECT
            CASE WHEN o.is_night THEN 'Night' ELSE 'Day' END AS daypart,
            COUNT(*) AS orders,
            ROUND(AVG(o.gmv), 2) AS aov,
            ROUND(AVG(o.discount), 2) AS avg_discount,
            ROUND(AVG(o.delivery_fee), 2) AS avg_delivery_fee,
            ROUND(AVG(o.net_revenue), 2) AS avg_net_revenue,
            ROUND(AVG(o.rider_cost), 2) AS avg_rider_cost,
            ROUND(AVG(o.packaging_cost), 2) AS avg_packaging_cost,
            ROUND(CASE WHEN o.is_night THEN MAX(st.total_store_cost) / COUNT(*) ELSE 0.0 END, 2) AS avg_store_cost,
            ROUND(AVG(o.margin_before_store), 2) AS margin_before_store_per_order,
            ROUND((SUM(o.margin_before_store) - CASE WHEN o.is_night THEN MAX(st.total_store_cost) ELSE 0.0 END) / COUNT(*), 2) AS contribution_margin_per_order,
            ROUND(SUM(o.margin_before_store) - CASE WHEN o.is_night THEN MAX(st.total_store_cost) ELSE 0.0 END, 2) AS total_contribution_margin
        FROM orders_clean o
        CROSS JOIN store_totals st
        WHERE o.since_launch = TRUE
        GROUP BY o.is_night
        ORDER BY o.is_night DESC
        """
    ).df()
    by_daypart.to_parquet(PROCESSED_DIR / "ue_by_daypart.parquet", index=False)

    # Night margin by city (incl. empty nights)
    by_city_night = con.execute(
        """
        WITH cs AS (
            SELECT city, SUM(store_cost) AS store_cost, COUNT(*) AS store_nights,
                   SUM(CASE WHEN is_empty_night THEN 1 ELSE 0 END) AS empty_nights
            FROM store_nights
            GROUP BY city
        ),
        co AS (
            SELECT city, COUNT(*) AS night_orders,
                   SUM(net_revenue) AS net_revenue,
                   SUM(rider_cost) AS rider_cost,
                   SUM(packaging_cost) AS packaging_cost,
                   SUM(margin_before_store) AS margin_before_store,
                   SUM(CASE WHEN is_on_time AND NOT is_delivered_min_blank THEN 1 ELSE 0 END) * 100.0
                       / NULLIF(SUM(CASE WHEN NOT is_delivered_min_blank THEN 1 ELSE 0 END), 0) AS on_time_pct
            FROM orders_clean
            WHERE since_launch = TRUE AND is_night = TRUE
            GROUP BY city
        )
        SELECT
            co.city,
            co.night_orders,
            cs.store_nights,
            cs.empty_nights,
            ROUND(co.night_orders * 1.0 / cs.store_nights, 2) AS orders_per_store_night,
            ROUND(co.on_time_pct, 1) AS on_time_pct,
            ROUND(co.net_revenue / co.night_orders, 2) AS avg_net_revenue,
            ROUND(co.rider_cost / co.night_orders, 2) AS avg_rider_cost,
            ROUND(co.packaging_cost / co.night_orders, 2) AS avg_packaging_cost,
            ROUND(cs.store_cost / co.night_orders, 2) AS avg_store_cost,
            ROUND(co.margin_before_store / co.night_orders, 2) AS margin_before_store_per_order,
            ROUND((co.margin_before_store - cs.store_cost) / co.night_orders, 2) AS contribution_margin_per_order,
            ROUND(co.margin_before_store - cs.store_cost, 2) AS total_contribution_margin
        FROM co JOIN cs ON co.city = cs.city
        ORDER BY contribution_margin_per_order ASC
        """
    ).df()
    by_city_night.to_parquet(PROCESSED_DIR / "ue_by_city_night.parquet", index=False)

    # Break-even & fee-waiver comparison
    night_row = by_daypart[by_daypart["daypart"] == "Night"].iloc[0]
    m_before = float(night_row["margin_before_store_per_order"])
    breakeven = round(night_store_cost / m_before, 1) if m_before > 0 else None

    waiver_df = con.execute(
        """
        SELECT
            CASE WHEN delivery_fee = 0 THEN 'Fee waived (₹0)' ELSE 'Fee charged (>₹0)' END AS fee_bucket,
            COUNT(*) AS orders,
            ROUND(AVG(gmv), 2) AS aov,
            ROUND(AVG(delivery_fee), 2) AS avg_delivery_fee,
            ROUND(AVG(net_revenue), 2) AS avg_net_revenue,
            ROUND(AVG(margin_before_store), 2) AS margin_before_store_per_order
        FROM orders_clean
        WHERE since_launch = TRUE AND is_night = TRUE
        GROUP BY (delivery_fee = 0)
        ORDER BY avg_delivery_fee ASC
        """
    ).df()
    waiver_df.to_parquet(PROCESSED_DIR / "ue_fee_waiver.parquet", index=False)

    # Export compact parquet tables for fast Streamlit loading
    con.execute(
        """
        COPY (
            SELECT
                order_id, customer_id, store_id, city, order_date, order_hour,
                hour_band, is_night, since_launch, week_num, post_launch_week,
                gmv, discount, delivery_fee, refunded_gmv, net_gmv, net_revenue,
                rider_cost, packaging_cost, allocated_store_cost,
                margin_before_store, contribution_margin, contribution_margin_after_refunds,
                is_on_time, is_delivered_min_blank, experiment_group, promo_code,
                promised_minutes, delivered_minutes
            FROM orders_clean
        ) TO '{out}/orders_clean.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)
        """.format(out=PROCESSED_DIR.as_posix())
    )
    con.execute(
        """
        COPY (SELECT * FROM store_nights)
        TO '{out}/store_nights.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)
        """.format(out=PROCESSED_DIR.as_posix())
    )

    summary = {
        "night_margin_before_store_per_order": m_before,
        "night_margin_after_store_per_order": float(night_row["contribution_margin_per_order"]),
        "night_orders_per_store_night": round(float(night_row["orders"]) / float(con.execute("SELECT COUNT(*) FROM store_nights").fetchone()[0]), 2),
        "breakeven_orders_per_store_night": breakeven,
        "night_store_cost_per_store_night": night_store_cost,
        "night_is_margin_positive": bool(float(night_row["contribution_margin_per_order"]) > 0),
        "night_is_margin_positive_before_store": bool(m_before > 0),
    }
    (PROCESSED_DIR / "ue_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def run_pipeline(force_demo: bool = False) -> dict:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    SQL_DIR.mkdir(parents=True, exist_ok=True)

    raw_dir, is_demo = resolve_data_dir(force_demo=force_demo)
    if is_demo and not (raw_dir / "orders.csv").exists():
        generate_demo_raw()

    cs = load_cost_sheet(raw_dir)
    if DB_PATH.exists():
        DB_PATH.unlink()

    con = duckdb.connect(str(DB_PATH))
    try:
        clean_sql = _inject_params(
            (SQL_DIR / "01_clean.sql").read_text(encoding="utf-8"),
            {
                "raw_dir": raw_dir.as_posix(),
                "launch_ts": LAUNCH_TS_IST,
                "data_start_date": DATA_START_DATE,
            },
        )
        con.execute(clean_sql)

        ue_sql = _inject_params(
            (SQL_DIR / "02_unit_economics.sql").read_text(encoding="utf-8"),
            {
                "gm_rate": cs.gross_margin_on_goods,
                "pkg_cost": cs.packaging_cost_per_order,
                "night_store_cost": cs.night_store_cost_per_store_per_night,
                "launch_ts": LAUNCH_TS_IST,
            },
        )
        con.execute(ue_sql)

        audit_df, profile_df = build_dq_tables(con)
        ue_summary = export_unit_economics(con, cs.night_store_cost_per_store_per_night)
        answers_df, _details = run_all_questions(con)
        crosscheck_df = crosscheck_pandas(con)
        exp_summary = run_experiment_analysis(con)
        bonus_summary = run_bonus_analysis(con)

        # Save metadata
        meta = {
            "is_demo": is_demo,
            "data_dir": str(raw_dir),
            "launch_ts_ist": LAUNCH_TS_IST,
            "data_start_date": DATA_START_DATE,
            "gross_margin_on_goods": cs.gross_margin_on_goods,
            "packaging_cost_per_order": cs.packaging_cost_per_order,
            "night_store_cost_per_store_per_night": cs.night_store_cost_per_store_per_night,
            "delivered_orders_all": int(con.execute("SELECT COUNT(*) FROM orders_clean").fetchone()[0]),
            "store_nights_total": int(con.execute("SELECT COUNT(*) FROM store_nights").fetchone()[0]),
            "empty_store_nights": int(con.execute("SELECT SUM(CASE WHEN is_empty_night THEN 1 ELSE 0 END) FROM store_nights").fetchone()[0]),
            "pandas_crosschecks_all_pass": bool(crosscheck_df["match"].all()),
        }
        META_PATH.write_text(json.dumps(meta, indent=2), encoding="utf-8")

        return {
            "meta": meta,
            "dq_audit": audit_df,
            "dq_profile": profile_df,
            "ue_summary": ue_summary,
            "answers": answers_df,
            "crosscheck": crosscheck_df,
            "exp_summary": exp_summary,
            "bonus_summary": bonus_summary,
        }
    finally:
        con.close()
