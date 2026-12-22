"""Optional synthetic demo data generator for previewing the full pipeline before real CSVs arrive.

IMPORTANT:
- Writes ONLY to data/demo_raw/ — NEVER touches data/raw/.
- Reuses the real stores.csv, riders.csv, cost_rider_by_hour.csv, and cost_sheet.json from data/raw/.
- Generates realistic schema-faithful orders.csv, customers.csv, and experiment_assignment.csv
  including every data quality quirk described in the brief (UTC legacy_pos timestamps, city spelling
  variants, cross-system duplicate order_ids, exact duplicate rows, test orders, C_TEST_QA,
  -R refund rows, blank delivered_minutes, and empty night store-nights).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from src.config import DATA_START_DATE, DEMO_RAW_DIR, RAW_DIR


def generate_demo_raw(seed: int = 42, n_customers: int = 18000, target_orders: int = 120000) -> Path:
    rng = np.random.default_rng(seed)
    DEMO_RAW_DIR.mkdir(parents=True, exist_ok=True)

    # Copy real reference files from data/raw/
    for fname in ["stores.csv", "riders.csv", "cost_rider_by_hour.csv", "cost_sheet.json", "README.md", "questions.md"]:
        src = RAW_DIR / fname
        if src.exists():
            shutil.copy2(src, DEMO_RAW_DIR / fname)

    stores = pd.read_csv(DEMO_RAW_DIR / "stores.csv")
    riders = pd.read_csv(DEMO_RAW_DIR / "riders.csv")
    cities = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]
    city_weights = np.array([0.34, 0.28, 0.20, 0.18])

    # City-level characteristics (synthetic preview data)
    city_aov = {"Bengaluru": 555.0, "Mumbai": 540.0, "Gurugram": 510.0, "Hyderabad": 490.0}
    city_night_mult = {"Bengaluru": 1.35, "Mumbai": 1.15, "Gurugram": 0.80, "Hyderabad": 0.65}
    city_variants = {
        "Bengaluru": ["Bengaluru", "Bangalore", "BLR", "bengaluru ", " Bengaluru"],
        "Mumbai": ["Mumbai", "Bombay", "mumbai ", " Mumbai "],
        "Gurugram": ["Gurugram", "Gurgaon", "gurugram ", " Gurgaon"],
        "Hyderabad": ["Hyderabad", "Hyd", "hyderabad ", "HYD"],
    }

    # --- 1. Customers ---
    cust_cities = rng.choice(cities, size=n_customers, p=city_weights)
    signup_offsets = rng.integers(0, 260, size=n_customers)
    base_signup = pd.Timestamp("2025-11-15")
    signup_dates = (base_signup + pd.to_timedelta(signup_offsets, unit="D")).strftime("%Y-%m-%d")
    cust_ids = [f"C{i:06d}" for i in range(1, n_customers + 1)]
    customers = pd.DataFrame({
        "customer_id": cust_ids,
        "city": cust_cities,
        "signup_date": signup_dates,
    })
    # Add QA test customer
    customers = pd.concat(
        [customers, pd.DataFrame([{"customer_id": "C_TEST_QA", "city": "Bengaluru", "signup_date": "2026-07-01"}])],
        ignore_index=True,
    )
    customers.to_csv(DEMO_RAW_DIR / "customers.csv", index=False)

    # --- 2. Experiment Assignment (random 50/50 split on real customers) ---
    groups = rng.choice(["free_delivery", "control"], size=n_customers, p=[0.5, 0.5])
    exp = pd.DataFrame({
        "customer_id": cust_ids,
        "experiment_group": groups,
        "assigned_at": "2026-09-27 18:00:00",
    })
    exp.to_csv(DEMO_RAW_DIR / "experiment_assignment.csv", index=False)

    cust_group_map = dict(zip(cust_ids, groups))
    cust_city_map = dict(zip(cust_ids, cust_cities))

    # Lookup stores and riders by city
    day_stores = {c: stores[stores["city"] == c]["store_id"].tolist() for c in cities}
    night_stores = {
        c: stores[(stores["city"] == c) & (stores["night_enabled"] == True)]["store_id"].tolist()  # noqa: E712
        for c in cities
    }
    city_riders = {c: riders[riders["city"] == c]["rider_id"].tolist() for c in cities}

    # --- 3. Orders over 16 weeks (Weeks 1-8 pre-launch, Weeks 9-16 post-launch) ---
    start_ts = pd.Timestamp(DATA_START_DATE)
    n_days = 16 * 7
    rows = []

    day_hour_probs = np.array([
        0, 0, 0, 0,  # 00-04
        0.02, 0.03,  # 04-06
        0.05, 0.07, 0.08, 0.07, 0.06, 0.06, 0.06, 0.05, 0.05, 0.05, 0.06, 0.07, 0.08, 0.06, 0.04, 0.02,  # 06-22
        0.015, 0.005,  # 22-24
    ])
    day_hour_probs = day_hour_probs / day_hour_probs.sum()

    order_seq = 1
    base_orders_per_day = target_orders // n_days

    for d in range(n_days):
        cur_date = start_ts + pd.Timedelta(days=d)
        week_num = d // 7 + 1  # 1..16
        post_launch = week_num >= 9
        post_week = week_num - 8 if post_launch else 0
        # Slight upward weekly trend + weekend bump
        dow = cur_date.dayofweek
        mult = 1.0 + 0.018 * (week_num - 1) + (0.12 if dow in (5, 6) else 0.0)
        n_day_orders = int(rng.poisson(base_orders_per_day * mult))

        # Day orders
        chosen_cust_idx = rng.integers(0, n_customers, size=n_day_orders)
        chosen_hours = rng.choice(24, size=n_day_orders, p=day_hour_probs)
        chosen_mins = rng.integers(0, 60, size=n_day_orders)
        chosen_secs = rng.integers(0, 60, size=n_day_orders)

        for i in range(n_day_orders):
            cid = cust_ids[chosen_cust_idx[i]]
            city = cust_city_map[cid]
            ts_ist = cur_date + pd.Timedelta(hours=int(chosen_hours[i]), minutes=int(chosen_mins[i]), seconds=int(chosen_secs[i]))
            sid = rng.choice(day_stores[city])
            rid = rng.choice(city_riders[city])
            gmv = max(120.0, float(np.round(rng.lognormal(np.log(city_aov[city] - 60), 0.42), 2)))
            discount = float(np.round(gmv * rng.choice([0.0, 0.05, 0.10, 0.15], p=[0.62, 0.18, 0.13, 0.07]), 2))
            delivery_fee = 0.0 if gmv >= 499 else 25.0
            promo = "DISC10" if discount > 0 and rng.random() < 0.5 else ""
            promised = int(rng.choice([10, 12, 15], p=[0.55, 0.30, 0.15]))
            delivered = float(max(5, int(np.round(rng.normal(promised - 1.2, 2.8)))))
            if rng.random() < 0.015:
                delivered = np.nan
            status = "CANCELLED" if rng.random() < 0.025 else "DELIVERED"
            source = "legacy_pos" if rng.random() < 0.30 else "app"
            city_raw = rng.choice(city_variants[city]) if rng.random() < 0.14 else city

            if source == "legacy_pos":
                ts_utc = ts_ist - pd.Timedelta(hours=5, minutes=30)
                created_str = ts_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            else:
                created_str = ts_ist.strftime("%Y-%m-%d %H:%M:%S")

            rows.append({
                "order_id": f"ORD{order_seq:07d}",
                "customer_id": cid,
                "store_id": sid,
                "rider_id": rid,
                "city": city_raw,
                "created_at": created_str,
                "source_system": source,
                "status": status,
                "gmv": gmv,
                "discount": discount,
                "delivery_fee": delivery_fee,
                "promo_code": promo,
                "promised_minutes": promised,
                "delivered_minutes": delivered,
                "is_test": False,
            })
            order_seq += 1

        # Night orders (only since launch: weeks 9-16)
        if post_launch:
            # Novelty decay in free_delivery lift: ~32% in W1 -> ~16% in W8
            lift = 0.32 - 0.022 * (post_week - 1)
            for city in cities:
                # Skew store volume so a couple low-demand stores have occasional empty nights
                c_stores = night_stores[city]
                store_weights = np.array([0.38, 0.30, 0.20, 0.12])[: len(c_stores)]
                store_weights = store_weights / store_weights.sum()
                base_night = 22.0 * city_night_mult[city] * (1.0 + 0.03 * (post_week - 1))
                if dow in (5, 6):
                    base_night *= 1.25

                # Control orders (~50% of users) and free_delivery orders (~50% * (1 + lift))
                n_ctrl = int(rng.poisson(base_night * 0.5))
                n_treat = int(rng.poisson(base_night * 0.5 * (1.0 + lift)))

                city_ctrl_pool = customers[(customers["city"] == city) & (customers["customer_id"] != "C_TEST_QA")]["customer_id"].to_numpy()
                ctrl_cids = [c for c in city_ctrl_pool if cust_group_map[c] == "control"]
                treat_cids = [c for c in city_ctrl_pool if cust_group_map[c] == "free_delivery"]

                # Bias sampling slightly toward repeat-prone subset for realistic night repeat rate
                ctrl_subset = ctrl_cids[: max(20, len(ctrl_cids) // 8)]
                treat_subset = treat_cids[: max(20, len(treat_cids) // 7)]

                for grp_name, count, pool in [("control", n_ctrl, ctrl_subset), ("free_delivery", n_treat, treat_subset)]:
                    for _ in range(count):
                        cid = rng.choice(pool)
                        hr = int(rng.choice([0, 1, 2, 3], p=[0.42, 0.28, 0.18, 0.12]))
                        mn = int(rng.integers(0, 60))
                        sc = int(rng.integers(0, 60))
                        ts_ist = cur_date + pd.Timedelta(hours=hr, minutes=mn, seconds=sc)
                        sid = rng.choice(c_stores, p=store_weights)
                        rid = rng.choice(city_riders[city])
                        gmv = max(140.0, float(np.round(rng.lognormal(np.log(city_aov[city] - 110), 0.38), 2)))
                        discount = float(np.round(gmv * rng.choice([0.0, 0.05, 0.10], p=[0.68, 0.20, 0.12]), 2))

                        # Fee waiver compliance (~96% compliant; 4% small edge leak for data realism)
                        if grp_name == "free_delivery":
                            if rng.random() < 0.96:
                                delivery_fee = 0.0
                                promo = "NIGHTOWL_FREE"
                            else:
                                delivery_fee = 35.0
                                promo = ""
                        else:
                            if rng.random() < 0.97:
                                delivery_fee = 35.0
                                promo = ""
                            else:
                                delivery_fee = 0.0
                                promo = "NIGHTOWL_FREE"

                        promised = int(rng.choice([12, 15, 18], p=[0.45, 0.40, 0.15]))
                        delivered = float(max(6, int(np.round(rng.normal(promised - 0.5, 4.1)))))
                        if rng.random() < 0.025:
                            delivered = np.nan
                        status = "CANCELLED" if rng.random() < 0.032 else "DELIVERED"
                        source = "legacy_pos" if rng.random() < 0.30 else "app"
                        city_raw = rng.choice(city_variants[city]) if rng.random() < 0.14 else city

                        if source == "legacy_pos":
                            ts_utc = ts_ist - pd.Timedelta(hours=5, minutes=30)
                            created_str = ts_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                        else:
                            created_str = ts_ist.strftime("%Y-%m-%d %H:%M:%S")

                        rows.append({
                            "order_id": f"ORD{order_seq:07d}",
                            "customer_id": cid,
                            "store_id": sid,
                            "rider_id": rid,
                            "city": city_raw,
                            "created_at": created_str,
                            "source_system": source,
                            "status": status,
                            "gmv": gmv,
                            "discount": discount,
                            "delivery_fee": delivery_fee,
                            "promo_code": promo,
                            "promised_minutes": promised,
                            "delivered_minutes": delivered,
                            "is_test": False,
                        })
                        order_seq += 1

    df = pd.DataFrame(rows)

    # --- 4. Inject realistic test orders ---
    n_test = 300
    test_idx = rng.choice(len(df), size=n_test, replace=False)
    df.loc[test_idx, "is_test"] = True
    qa_idx = test_idx[:45]
    df.loc[qa_idx, "customer_id"] = "C_TEST_QA"

    # --- 5. Inject Refund rows (-R suffix, negative GMV, later refund timestamp) ---
    deliv_non_test = df[(df["status"] == "DELIVERED") & (~df["is_test"])]
    is_night_approx = deliv_non_test["source_system"].eq("app") & deliv_non_test["created_at"].str.slice(11, 13).isin(["00", "01", "02", "03"])
    ref_prob = np.where(is_night_approx, 0.042, 0.022)
    ref_mask = rng.random(len(deliv_non_test)) < ref_prob
    ref_src = deliv_non_test[ref_mask].copy()
    ref_src["order_id"] = ref_src["order_id"] + "-R"
    ref_src["status"] = "REFUNDED"
    ref_src["gmv"] = -np.round(ref_src["gmv"] * rng.uniform(0.4, 1.0, size=len(ref_src)), 2)
    ref_src["discount"] = 0.0
    ref_src["delivery_fee"] = 0.0
    ref_src["promo_code"] = ""
    # Shift refund timestamp forward into a different hour (e.g. daytime 11:00) so night/day attribution matters!
    ref_src["source_system"] = "app"
    ref_src["created_at"] = "2026-10-15 11:22:00"
    ref_src["delivered_minutes"] = np.nan

    # --- 6. Inject cross-system duplicates + exact duplicates ---
    non_ref = df[~df["is_test"]].sample(n=1200, random_state=seed).copy()
    exact_dups = non_ref.iloc[:380].copy()
    cross_dups = non_ref.iloc[380:].copy()
    # Flip source_system & timestamp format + city spelling
    for idx in cross_dups.index:
        orig_sys = cross_dups.at[idx, "source_system"]
        orig_ts = cross_dups.at[idx, "created_at"]
        if orig_sys == "app":
            dt_ist = pd.Timestamp(orig_ts)
            dt_utc = dt_ist - pd.Timedelta(hours=5, minutes=30)
            cross_dups.at[idx, "source_system"] = "legacy_pos"
            cross_dups.at[idx, "created_at"] = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            dt_utc = pd.Timestamp(orig_ts.replace("Z", ""))
            dt_ist = dt_utc + pd.Timedelta(hours=5, minutes=30)
            cross_dups.at[idx, "source_system"] = "app"
            cross_dups.at[idx, "created_at"] = dt_ist.strftime("%Y-%m-%d %H:%M:%S")
        c_raw = cross_dups.at[idx, "city"].strip()
        if c_raw in city_variants:
            cross_dups.at[idx, "city"] = city_variants[c_raw][1]

    full_df = pd.concat([df, ref_src, exact_dups, cross_dups], ignore_index=True)
    full_df = full_df.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    full_df.to_csv(DEMO_RAW_DIR / "orders.csv", index=False)
    return DEMO_RAW_DIR


if __name__ == "__main__":
    out = generate_demo_raw()
    print(f"Generated synthetic demo raw dataset in {out}")
