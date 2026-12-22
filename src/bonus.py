"""Phase 9 Bonus Analysis:
1. Night-user daytime order spillover via Difference-in-Differences (matched on pre-launch behaviour),
   with explicit caveat that choosing to order at night is self-selection, not causal proof.
2. 4-week (28-day) night demand forecast by city, backtested against a 7-day seasonal naive baseline,
   with 95% prediction intervals.
"""

from __future__ import annotations

import json

import duckdb
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from src.config import CITIES, PROCESSED_DIR


def run_did_spillover(con: duckdb.DuckDBPyConnection) -> tuple[pd.DataFrame, dict]:
    """Compare pre- vs post-launch daytime orders for night adopters vs non-adopters."""
    orders = con.execute("SELECT customer_id, city, since_launch, is_night FROM orders_clean").df()
    cust = con.execute("SELECT customer_id, city FROM dim_customers WHERE UPPER(customer_id) != 'C_TEST_QA'").df()

    pre_day = orders[(~orders["since_launch"]) & (~orders["is_night"])].groupby("customer_id").size().rename("pre_day")
    post_day = orders[(orders["since_launch"]) & (~orders["is_night"])].groupby("customer_id").size().rename("post_day")
    post_night = orders[(orders["since_launch"]) & (orders["is_night"])].groupby("customer_id").size().rename("post_night")

    u = cust.merge(pre_day, on="customer_id", how="left").merge(post_day, on="customer_id", how="left").merge(post_night, on="customer_id", how="left")
    u[["pre_day", "post_day", "post_night"]] = u[["pre_day", "post_day", "post_night"]].fillna(0.0)
    u["night_user"] = (u["post_night"] >= 1).astype(int)

    # Coarsened exact matching / stratification on city x pre-launch daytime order bucket
    u["pre_bucket"] = pd.cut(
        u["pre_day"],
        bins=[-0.1, 0.5, 2.5, 5.5, 10.5, 1e9],
        labels=["0", "1-2", "3-5", "6-10", "11+"],
    ).astype(str)
    u["stratum"] = u["city"] + "|" + u["pre_bucket"]

    # Keep strata with both night_user=1 and night_user=0 and compute inverse-propensity/stratum weights
    grp_counts = u.groupby(["stratum", "night_user"]).size().unstack(fill_value=0)
    valid_strata = grp_counts[(grp_counts[0] > 0) & (grp_counts[1] > 0)].index
    um = u[u["stratum"].isin(valid_strata)].copy()

    # Weight control users in each stratum to match the treated distribution of that stratum
    n1_stratum = um[um["night_user"] == 1].groupby("stratum").size()
    n0_stratum = um[um["night_user"] == 0].groupby("stratum").size()
    um["weight"] = np.where(
        um["night_user"] == 1,
        1.0,
        um["stratum"].map(n1_stratum) / um["stratum"].map(n0_stratum),
    )

    # Long format for weighted DiD with customer-clustered SEs
    pre_rows = um[["customer_id", "night_user", "weight", "pre_day"]].rename(columns={"pre_day": "day_orders"})
    pre_rows["post"] = 0
    post_rows = um[["customer_id", "night_user", "weight", "post_day"]].rename(columns={"post_day": "day_orders"})
    post_rows["post"] = 1
    long_df = pd.concat([pre_rows, post_rows], ignore_index=True)

    model = smf.wls("day_orders ~ night_user * post", data=long_df, weights=long_df["weight"]).fit(
        cov_type="cluster", cov_kwds={"groups": long_df["customer_id"]}
    )
    did_est = float(model.params["night_user:post"])
    did_se = float(model.bse["night_user:post"])
    did_ci_lo, did_ci_hi = did_est - 1.96 * did_se, did_est + 1.96 * did_se
    did_p = float(model.pvalues["night_user:post"])

    # Weighted group means table
    t_pre = float(np.average(um.loc[um["night_user"] == 1, "pre_day"], weights=um.loc[um["night_user"] == 1, "weight"]))
    t_post = float(np.average(um.loc[um["night_user"] == 1, "post_day"], weights=um.loc[um["night_user"] == 1, "weight"]))
    c_pre = float(np.average(um.loc[um["night_user"] == 0, "pre_day"], weights=um.loc[um["night_user"] == 0, "weight"]))
    c_post = float(np.average(um.loc[um["night_user"] == 0, "post_day"], weights=um.loc[um["night_user"] == 0, "weight"]))

    summary_tbl = pd.DataFrame([
        {
            "group": "Night adopters (≥1 night order)",
            "customers": int((um["night_user"] == 1).sum()),
            "pre_day_orders_per_user": round(t_pre, 3),
            "post_day_orders_per_user": round(t_post, 3),
            "change": round(t_post - t_pre, 3),
        },
        {
            "group": "Matched non-night users (0 night orders)",
            "customers": int((um["night_user"] == 0).sum()),
            "pre_day_orders_per_user": round(c_pre, 3),
            "post_day_orders_per_user": round(c_post, 3),
            "change": round(c_post - c_pre, 3),
        },
    ])
    did_meta = {
        "did_estimate_day_orders_per_user": round(did_est, 4),
        "ci_low": round(did_ci_lo, 4),
        "ci_high": round(did_ci_hi, 4),
        "p_value": round(did_p, 6),
        "matched_night_users": int((um["night_user"] == 1).sum()),
        "matched_control_users": int((um["night_user"] == 0).sum()),
        "caveat": (
            "Observational association only: choosing to order at night is self-selection "
            "(customers with rising overall appetite or schedule shifts may self-select into night orders), "
            "not proof of cause."
        ),
    }
    summary_tbl.to_parquet(PROCESSED_DIR / "bonus_did.parquet", index=False)
    (PROCESSED_DIR / "bonus_did_summary.json").write_text(json.dumps(did_meta, indent=2), encoding="utf-8")
    return summary_tbl, did_meta


def _fit_trend_dow_forecast(y: np.ndarray, dow: np.ndarray, horizon: int, future_dow: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """OLS with linear trend + day-of-week fixed effects and 95% prediction intervals."""
    t = np.arange(len(y), dtype=float)
    df_fit = pd.DataFrame({"y": y, "t": t, "dow": pd.Categorical(dow, categories=list(range(7)))})
    res = smf.ols("y ~ t + C(dow)", data=df_fit).fit()

    t_fut = np.arange(len(y), len(y) + horizon, dtype=float)
    df_fut = pd.DataFrame({"t": t_fut, "dow": pd.Categorical(future_dow, categories=list(range(7)))})
    pred = res.get_prediction(df_fut).summary_frame(alpha=0.05)
    mean = np.maximum(0.0, pred["mean"].to_numpy())
    lo = np.maximum(0.0, pred["obs_ci_lower"].to_numpy())
    hi = np.maximum(0.0, pred["obs_ci_upper"].to_numpy())
    return mean, lo, hi


def run_city_forecast(con: duckdb.DuckDBPyConnection, horizon_days: int = 28, backtest_days: int = 14) -> tuple[pd.DataFrame, pd.DataFrame]:
    """4-week daily night demand forecast by city, backtested vs 7-day seasonal naive."""
    daily = con.execute(
        """
        SELECT
            city,
            order_date,
            COUNT(*)::DOUBLE AS night_orders
        FROM orders_clean
        WHERE since_launch = TRUE AND is_night = TRUE
        GROUP BY city, order_date
        ORDER BY city, order_date
        """
    ).df()
    daily["order_date"] = pd.to_datetime(daily["order_date"])

    min_d = daily["order_date"].min()
    max_d = daily["order_date"].max()
    all_dates = pd.date_range(min_d, max_d, freq="D")

    backtest_rows = []
    forecast_rows = []

    for city in CITIES:
        c_df = daily[daily["city"] == city].set_index("order_date").reindex(all_dates, fill_value=0.0)
        c_df.index.name = "order_date"
        c_df = c_df.reset_index()
        y = c_df["night_orders"].to_numpy(dtype=float)
        dow = c_df["order_date"].dt.dayofweek.to_numpy()

        # Backtest on last `backtest_days`
        y_tr, y_te = y[:-backtest_days], y[-backtest_days:]
        dow_tr, dow_te = dow[:-backtest_days], dow[-backtest_days:]

        model_bt, _, _ = _fit_trend_dow_forecast(y_tr, dow_tr, backtest_days, dow_te)
        # 7-day seasonal naive: y[t - 7] (repeating last 7 days of train if horizon > 7)
        last_week = y_tr[-7:]
        naive_bt = np.array([last_week[i % 7] for i in range(backtest_days)], dtype=float)

        mae_model = float(np.mean(np.abs(y_te - model_bt)))
        rmse_model = float(np.sqrt(np.mean((y_te - model_bt) ** 2)))
        mae_naive = float(np.mean(np.abs(y_te - naive_bt)))
        rmse_naive = float(np.sqrt(np.mean((y_te - naive_bt) ** 2)))
        backtest_rows.append({
            "city": city,
            "backtest_days": backtest_days,
            "model_mae": round(mae_model, 2),
            "seasonal_naive_mae": round(mae_naive, 2),
            "model_rmse": round(rmse_model, 2),
            "seasonal_naive_rmse": round(rmse_naive, 2),
            "beats_naive_mae": bool(mae_model <= mae_naive),
        })

        # Actual historical rows
        for dt, val in zip(c_df["order_date"], y):
            forecast_rows.append({
                "city": city,
                "date": dt,
                "kind": "Actual",
                "night_orders": round(float(val), 1),
                "ci_low": None,
                "ci_high": None,
            })

        # Full-sample 28-day (4-week) ahead forecast
        fut_dates = pd.date_range(max_d + pd.Timedelta(days=1), periods=horizon_days, freq="D")
        fut_dow = fut_dates.dayofweek.to_numpy()
        f_mean, f_lo, f_hi = _fit_trend_dow_forecast(y, dow, horizon_days, fut_dow)
        for dt, m, lo, hi in zip(fut_dates, f_mean, f_lo, f_hi):
            forecast_rows.append({
                "city": city,
                "date": dt,
                "kind": "Forecast",
                "night_orders": round(float(m), 1),
                "ci_low": round(float(lo), 1),
                "ci_high": round(float(hi), 1),
            })

    bt_df = pd.DataFrame(backtest_rows)
    fc_df = pd.DataFrame(forecast_rows)
    bt_df.to_parquet(PROCESSED_DIR / "bonus_forecast_backtest.parquet", index=False)
    fc_df.to_parquet(PROCESSED_DIR / "bonus_forecast.parquet", index=False)
    return bt_df, fc_df


def run_bonus_analysis(con: duckdb.DuckDBPyConnection) -> dict:
    _, did_meta = run_did_spillover(con)
    bt_df, _ = run_city_forecast(con)
    return {"did": did_meta, "backtest": bt_df.to_dict(orient="records")}
