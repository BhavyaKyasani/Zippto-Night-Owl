"""Phase 5: Experiment randomization, compliance, ITT, CUPED, novelty decay, and money analysis."""

from __future__ import annotations

import json

import duckdb
import numpy as np
import pandas as pd
from scipy import stats

from src.config import PROCESSED_DIR


def _smd(x_t: np.ndarray, x_c: np.ndarray) -> float:
    m_t, m_c = np.nanmean(x_t), np.nanmean(x_c)
    v_t, v_c = np.nanvar(x_t, ddof=1), np.nanvar(x_c, ddof=1)
    pooled = np.sqrt((v_t + v_c) / 2.0)
    if pooled == 0 or np.isnan(pooled):
        return 0.0
    return float((m_t - m_c) / pooled)


def _two_prop_test(k_t: int, n_t: int, k_c: int, n_c: int) -> tuple[float, float, float, float]:
    p_t = k_t / n_t if n_t else 0.0
    p_c = k_c / n_c if n_c else 0.0
    diff = p_t - p_c
    se_unpooled = np.sqrt(p_t * (1 - p_t) / n_t + p_c * (1 - p_c) / n_c)
    ci_low = diff - 1.96 * se_unpooled
    ci_high = diff + 1.96 * se_unpooled
    p_pool = (k_t + k_c) / (n_t + n_c)
    se_pool = np.sqrt(p_pool * (1 - p_pool) * (1 / n_t + 1 / n_c))
    z = diff / se_pool if se_pool > 0 else 0.0
    pval = float(2 * (1 - stats.norm.cdf(abs(z))))
    return float(diff), float(ci_low), float(ci_high), pval


def _welch_ci(x_t: np.ndarray, x_c: np.ndarray) -> tuple[float, float, float, float]:
    m_t, m_c = float(np.mean(x_t)), float(np.mean(x_c))
    diff = m_t - m_c
    res = stats.ttest_ind(x_t, x_c, equal_var=False)
    v_t, v_c = float(np.var(x_t, ddof=1)), float(np.var(x_c, ddof=1))
    n_t, n_c = len(x_t), len(x_c)
    se = np.sqrt(v_t / n_t + v_c / n_c)
    df = (v_t / n_t + v_c / n_c) ** 2 / ((v_t / n_t) ** 2 / max(n_t - 1, 1) + (v_c / n_c) ** 2 / max(n_c - 1, 1)) if se > 0 else max(n_t + n_c - 2, 1)
    tcrit = float(stats.t.ppf(0.975, df)) if se > 0 else 0.0
    return diff, float(diff - tcrit * se), float(diff + tcrit * se), float(res.pvalue)


def _cluster_ratio_bootstrap(
    df_t: pd.DataFrame,
    df_c: pd.DataFrame,
    num_col: str,
    den_col: str,
    n_boot: int = 400,
    seed: int = 42,
) -> tuple[float, float, float, float, float, float]:
    """Customer-level bootstrap for ratio metrics (e.g., AOV = sum(gmv)/sum(orders))."""
    rng = np.random.default_rng(seed)
    nt_arr = df_t[num_col].to_numpy(dtype=float)
    dt_arr = df_t[den_col].to_numpy(dtype=float)
    nc_arr = df_c[num_col].to_numpy(dtype=float)
    dc_arr = df_c[den_col].to_numpy(dtype=float)

    rt = float(nt_arr.sum() / dt_arr.sum()) if dt_arr.sum() > 0 else 0.0
    rc = float(nc_arr.sum() / dc_arr.sum()) if dc_arr.sum() > 0 else 0.0
    diff = rt - rc

    n_t, n_c = len(nt_arr), len(nc_arr)
    boots = np.empty(n_boot, dtype=float)
    for b in range(n_boot):
        it = rng.integers(0, n_t, size=n_t)
        ic = rng.integers(0, n_c, size=n_c)
        bt = nt_arr[it].sum() / max(dt_arr[it].sum(), 1e-9)
        bc = nc_arr[ic].sum() / max(dc_arr[ic].sum(), 1e-9)
        boots[b] = bt - bc

    ci_low, ci_high = float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))
    se = float(np.std(boots, ddof=1))
    z = diff / se if se > 0 else 0.0
    pval = float(2 * (1 - stats.norm.cdf(abs(z))))
    return rt, rc, diff, ci_low, ci_high, pval


def run_experiment_analysis(con: duckdb.DuckDBPyConnection) -> dict:
    exp = con.execute("SELECT * FROM dim_experiment").df()
    cust = con.execute("SELECT * FROM dim_customers").df()
    orders = con.execute("SELECT * FROM orders_clean").df()
    sn = con.execute("SELECT * FROM store_nights").df()

    # Merge customers & signup age relative to launch date (2026-09-28)
    launch_dt = pd.Timestamp("2026-09-28")
    users = exp.merge(cust, on="customer_id", how="left")
    users["signup_age_days"] = (launch_dt - pd.to_datetime(users["signup_date"])).dt.days.astype(float)

    # Pre-launch customer metrics
    pre = orders[~orders["since_launch"]]
    pre_agg = pre.groupby("customer_id").agg(
        pre_orders=("order_id", "count"),
        pre_night_orders=("is_night", "sum"),
        pre_gmv=("gmv", "sum"),
        pre_margin=("margin_before_store", "sum"),
    ).reset_index()

    # Post-launch customer metrics
    post = orders[orders["since_launch"]]
    post_night = post[post["is_night"]]
    post_agg = post.groupby("customer_id").agg(
        post_total_orders=("order_id", "count"),
        post_gmv=("gmv", "sum"),
        post_margin_before_store=("margin_before_store", "sum"),
        post_margin_alloc_store=("contribution_margin", "sum"),
    ).reset_index()
    post_night_agg = post_night.groupby("customer_id").agg(
        post_night_orders=("order_id", "count"),
        post_night_gmv=("gmv", "sum"),
        post_night_fee=("delivery_fee", "sum"),
        post_night_margin_before_store=("margin_before_store", "sum"),
    ).reset_index()

    u = users.merge(pre_agg, on="customer_id", how="left").merge(post_agg, on="customer_id", how="left").merge(post_night_agg, on="customer_id", how="left")
    for col in [
        "pre_orders", "pre_night_orders", "pre_gmv", "pre_margin",
        "post_total_orders", "post_gmv", "post_margin_before_store", "post_margin_alloc_store",
        "post_night_orders", "post_night_gmv", "post_night_fee", "post_night_margin_before_store",
    ]:
        u[col] = u[col].fillna(0.0)
    u["converted_night"] = (u["post_night_orders"] >= 1).astype(float)
    u["pre_aov"] = np.where(u["pre_orders"] > 0, u["pre_gmv"] / u["pre_orders"], np.nan)
    u["pre_margin_per_order"] = np.where(u["pre_orders"] > 0, u["pre_margin"] / u["pre_orders"], np.nan)

    t_df = u[u["experiment_group"] == "free_delivery"]
    c_df = u[u["experiment_group"] == "control"]
    n_t, n_c = len(t_df), len(c_df)

    # 1. Sample Ratio Mismatch (SRM)
    srm_chi2, srm_p = stats.chisquare([n_t, n_c], f_exp=[(n_t + n_c) / 2, (n_t + n_c) / 2])
    srm = {
        "n_free_delivery": int(n_t),
        "n_control": int(n_c),
        "total_assigned": int(n_t + n_c),
        "share_free_delivery_pct": round(100.0 * n_t / (n_t + n_c), 3),
        "chi2": round(float(srm_chi2), 4),
        "p_value": round(float(srm_p), 4),
        "pass": bool(srm_p >= 0.01),
    }

    # 2. Covariate Balance (SMDs)
    balance_rows = []
    for label, col in [
        ("Signup age (days)", "signup_age_days"),
        ("Pre-launch orders", "pre_orders"),
        ("Pre-launch night-hour orders", "pre_night_orders"),
        ("Pre-launch AOV (orderers)", "pre_aov"),
        ("Pre-launch margin/order (orderers)", "pre_margin_per_order"),
    ]:
        xt = t_df[col].dropna().to_numpy(dtype=float)
        xc = c_df[col].dropna().to_numpy(dtype=float)
        smd = _smd(xt, xc) if (len(xt) > 1 and len(xc) > 1) else 0.0
        balance_rows.append({
            "feature": label,
            "free_delivery_mean": round(float(np.mean(xt)) if len(xt) else 0.0, 3),
            "control_mean": round(float(np.mean(xc)) if len(xc) else 0.0, 3),
            "smd": round(smd, 4),
            "balanced": bool(abs(smd) < 0.1),
        })
    for city in ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]:
        xt = (t_df["city"] == city).astype(float).to_numpy()
        xc = (c_df["city"] == city).astype(float).to_numpy()
        smd = _smd(xt, xc)
        balance_rows.append({
            "feature": f"City share: {city}",
            "free_delivery_mean": round(float(np.mean(xt)), 4),
            "control_mean": round(float(np.mean(xc)), 4),
            "smd": round(smd, 4),
            "balanced": bool(abs(smd) < 0.1),
        })
    balance_df = pd.DataFrame(balance_rows)

    # 3. Compliance check on night delivered orders
    pn_exp = post_night.copy()
    pn_exp["got_free_fee"] = pn_exp["delivery_fee"] == 0
    pn_exp["has_night_promo"] = pn_exp["promo_code"].fillna("").str.upper().str.contains("NIGHT|FREE")
    comp_df = (
        pn_exp.groupby("experiment_group", dropna=False)
        .agg(
            night_orders=("order_id", "count"),
            zero_fee_orders=("got_free_fee", "sum"),
            avg_delivery_fee=("delivery_fee", "mean"),
            night_promo_orders=("has_night_promo", "sum"),
        )
        .reset_index()
    )
    comp_df["zero_fee_pct"] = (100.0 * comp_df["zero_fee_orders"] / comp_df["night_orders"]).round(2)
    comp_df["night_promo_pct"] = (100.0 * comp_df["night_promo_orders"] / comp_df["night_orders"]).round(2)
    comp_df["avg_delivery_fee"] = comp_df["avg_delivery_fee"].round(2)

    # 4. Intention-to-Treat (ITT) metrics
    itt_rows = []
    # Night conversion
    conv_t, conv_c = float(t_df["converted_night"].mean()), float(c_df["converted_night"].mean())
    d, lo, hi, pv = _two_prop_test(int(t_df["converted_night"].sum()), n_t, int(c_df["converted_night"].sum()), n_c)
    itt_rows.append({
        "metric": "Night conversion rate",
        "free_delivery": round(conv_t, 5),
        "control": round(conv_c, 5),
        "abs_diff": round(d, 5),
        "lift_pct": round(100.0 * d / conv_c, 2) if conv_c else 0.0,
        "ci_low": round(lo, 5),
        "ci_high": round(hi, 5),
        "p_value": round(pv, 5),
        "method": "Two-proportion z-test",
    })

    # Per-user metrics (Welch t-test)
    for label, col in [
        ("Night orders / assigned user", "post_night_orders"),
        ("Total orders / assigned user", "post_total_orders"),
        ("Total margin (before store) / user (₹)", "post_margin_before_store"),
        ("Total margin (incl. alloc store) / user (₹)", "post_margin_alloc_store"),
    ]:
        xt = t_df[col].to_numpy(dtype=float)
        xc = c_df[col].to_numpy(dtype=float)
        mt, mc = float(np.mean(xt)), float(np.mean(xc))
        d, lo, hi, pv = _welch_ci(xt, xc)
        itt_rows.append({
            "metric": label,
            "free_delivery": round(mt, 5),
            "control": round(mc, 5),
            "abs_diff": round(d, 5),
            "lift_pct": round(100.0 * d / mc, 2) if abs(mc) > 1e-9 else 0.0,
            "ci_low": round(lo, 5),
            "ci_high": round(hi, 5),
            "p_value": round(pv, 5),
            "method": "Welch t-test",
        })

    # Ratio metrics via customer-level cluster bootstrap
    for label, ncol, dcol in [
        ("AOV (post-launch total, ₹)", "post_gmv", "post_total_orders"),
        ("Night AOV (₹)", "post_night_gmv", "post_night_orders"),
        ("Margin/order before store (₹)", "post_margin_before_store", "post_total_orders"),
        ("Night margin/order before store (₹)", "post_night_margin_before_store", "post_night_orders"),
    ]:
        rt, rc, d, lo, hi, pv = _cluster_ratio_bootstrap(t_df, c_df, ncol, dcol, n_boot=400, seed=42)
        itt_rows.append({
            "metric": label,
            "free_delivery": round(rt, 3),
            "control": round(rc, 3),
            "abs_diff": round(d, 3),
            "lift_pct": round(100.0 * d / rc, 2) if abs(rc) > 1e-9 else 0.0,
            "ci_low": round(lo, 3),
            "ci_high": round(hi, 3),
            "p_value": round(pv, 5),
            "method": "Customer bootstrap (400)",
        })

    itt_df = pd.DataFrame(itt_rows)

    # 5. CUPED adjustment on total orders/user and night orders/user using pre-launch orders
    cuped_rows = []
    for label, ycol, xcol in [
        ("Night orders / user (CUPED)", "post_night_orders", "pre_orders"),
        ("Total orders / user (CUPED)", "post_total_orders", "pre_orders"),
        ("Total margin before store / user (CUPED)", "post_margin_before_store", "pre_margin"),
    ]:
        y = u[ycol].to_numpy(dtype=float)
        x = u[xcol].to_numpy(dtype=float)
        vx = float(np.var(x, ddof=1))
        theta = float(np.cov(y, x, ddof=1)[0, 1] / vx) if vx > 0 else 0.0
        u_adj = y - theta * (x - float(np.mean(x)))
        mask_t = (u["experiment_group"] == "free_delivery").to_numpy()
        d, lo, hi, pv = _welch_ci(u_adj[mask_t], u_adj[~mask_t])
        raw_var = float(np.var(y, ddof=1))
        adj_var = float(np.var(u_adj, ddof=1))
        vr_pct = 100.0 * (1.0 - adj_var / raw_var) if raw_var > 0 else 0.0
        cuped_rows.append({
            "metric": label,
            "covariate": xcol,
            "theta": round(theta, 4),
            "variance_reduction_pct": round(vr_pct, 2),
            "cuped_effect": round(d, 5),
            "ci_low": round(lo, 5),
            "ci_high": round(hi, 5),
            "p_value": round(pv, 5),
        })
    cuped_df = pd.DataFrame(cuped_rows)

    # 6. Weekly novelty decay across all 8 post-launch weeks
    weekly_rows = []
    for wk in sorted(post_night["post_launch_week"].dropna().unique().astype(int)):
        wk_orders = post_night[post_night["post_launch_week"] == wk]
        wk_cnt = wk_orders.groupby("customer_id").size().rename("wk_n")
        wm = exp.merge(wk_cnt, on="customer_id", how="left")
        wm["wk_n"] = wm["wk_n"].fillna(0.0)
        xt = wm.loc[wm["experiment_group"] == "free_delivery", "wk_n"].to_numpy(dtype=float)
        xc = wm.loc[wm["experiment_group"] == "control", "wk_n"].to_numpy(dtype=float)
        mt, mc = float(np.mean(xt)), float(np.mean(xc))
        d, lo, hi, _pv = _welch_ci(xt, xc)
        lift = 100.0 * d / mc if mc > 0 else 0.0
        lift_lo = 100.0 * lo / mc if mc > 0 else 0.0
        lift_hi = 100.0 * hi / mc if mc > 0 else 0.0
        weekly_rows.append({
            "post_launch_week": int(wk),
            "week_label": f"W{int(wk)}",
            "free_delivery_per_user": round(mt, 5),
            "control_per_user": round(mc, 5),
            "lift_pct": round(lift, 2),
            "ci_low_pct": round(lift_lo, 2),
            "ci_high_pct": round(lift_hi, 2),
        })
    weekly_novelty_df = pd.DataFrame(weekly_rows)

    # Linear trend test on weekly lift %
    if len(weekly_novelty_df) >= 3:
        slope, intercept, r_val, p_val, std_err = stats.linregress(
            weekly_novelty_df["post_launch_week"], weekly_novelty_df["lift_pct"]
        )
        early = weekly_novelty_df[weekly_novelty_df["post_launch_week"].isin([1, 2])]["lift_pct"].mean()
        late = weekly_novelty_df[weekly_novelty_df["post_launch_week"].isin([7, 8])]["lift_pct"].mean()
        novelty_summary = {
            "slope_pct_per_week": round(float(slope), 3),
            "p_value": round(float(p_val), 4),
            "r_squared": round(float(r_val ** 2), 3),
            "weeks_1_2_avg_lift_pct": round(float(early), 2),
            "weeks_7_8_avg_lift_pct": round(float(late), 2),
            "change_pct_pts": round(float(late - early), 2),
            "decay_detected": bool(slope < 0 and p_val < 0.05),
        }
    else:
        novelty_summary = {}

    # 7. Money / ROI summary (store cost treated as fixed)
    inc_margin_before_store = float(t_df["post_margin_before_store"].mean() - c_df["post_margin_before_store"].mean())
    inc_margin_alloc_store = float(t_df["post_margin_alloc_store"].mean() - c_df["post_margin_alloc_store"].mean())
    inc_night_margin_before_store = float(t_df["post_night_margin_before_store"].mean() - c_df["post_night_margin_before_store"].mean())
    total_store_cost = float(sn["store_cost"].sum())
    money_summary = {
        "inc_total_margin_before_store_per_user": round(inc_margin_before_store, 2),
        "inc_total_margin_incl_alloc_store_per_user": round(inc_margin_alloc_store, 2),
        "inc_night_margin_before_store_per_user": round(inc_night_margin_before_store, 2),
        "total_night_store_cost_inr": round(total_store_cost, 2),
        "total_empty_night_cost_inr": round(float(sn["empty_night_cost"].sum()), 2),
        "waiver_total_incremental_contribution_ex_store": round(inc_margin_before_store * n_t, 2),
        "waiver_pays_for_itself_ex_store": bool(inc_margin_before_store > 0),
        "waiver_pays_for_itself_night_only_ex_store": bool(inc_night_margin_before_store > 0),
    }

    # Save processed parquet & json files
    balance_df.to_parquet(PROCESSED_DIR / "exp_balance.parquet", index=False)
    comp_df.to_parquet(PROCESSED_DIR / "exp_compliance.parquet", index=False)
    itt_df.to_parquet(PROCESSED_DIR / "exp_itt.parquet", index=False)
    cuped_df.to_parquet(PROCESSED_DIR / "exp_cuped.parquet", index=False)
    weekly_novelty_df.to_parquet(PROCESSED_DIR / "exp_weekly_novelty.parquet", index=False)

    summary = {
        "srm": srm,
        "novelty": novelty_summary,
        "money": money_summary,
    }
    (PROCESSED_DIR / "exp_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
