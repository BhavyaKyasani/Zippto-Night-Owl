"""Single command entry point to rebuild the entire Zippto Night Owl project.

Usage:
    python src/run_all.py          # Uses data/raw/ if complete, else falls back to demo preview data
    python src/run_all.py --demo   # Explicitly rebuilds from synthetic data/demo_raw/
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import has_complete_real_data
from src.pipeline import run_pipeline
from src.report import generate_reports


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild Zippto Night Owl pipeline, answers, and reports.")
    parser.add_argument("--demo", action="store_true", help="Force synthetic preview data in data/demo_raw/.")
    args = parser.parse_args()

    use_demo = args.demo or not has_complete_real_data()
    if use_demo and not args.demo:
        print(
            "[INFO] Real CSVs (orders.csv, customers.csv, experiment_assignment.csv) not all present in data/raw/. "
            "Running in clearly-labeled DEMO DATA MODE using data/demo_raw/."
        )
    else:
        print("[INFO] Running full pipeline on:", "DEMO DATA (data/demo_raw/)" if use_demo else "REAL DATA (data/raw/)")

    res = run_pipeline(force_demo=use_demo)
    report_path, memo_path = generate_reports()

    print("\n=== PIPELINE SUMMARY ===")
    print(f"Mode: {'DEMO' if res['meta']['is_demo'] else 'REAL'}")
    print(f"Delivered orders (all 16 weeks): {res['meta']['delivered_orders_all']:,}")
    print(f"Night margin before store: INR {res['ue_summary']['night_margin_before_store_per_order']:.2f}/order")
    print(f"Night margin after store:  INR {res['ue_summary']['night_margin_after_store_per_order']:.2f}/order")
    print(f"Break-even orders/store-night: {res['ue_summary']['breakeven_orders_per_store_night']}")
    print(f"Pandas cross-checks pass: {res['meta']['pandas_crosschecks_all_pass']}")
    print(f"Reports written: {report_path.name}, {memo_path.name}")


if __name__ == "__main__":
    main()
