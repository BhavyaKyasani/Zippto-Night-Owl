# Zippto Night Owl — AI Running Log

## Phase 1: Project Setup
- **What was done:**
  - Created standard project directory layout (`data/raw/`, `data/processed/`, `sql/`, `src/`, `app/`, `tests/`, `docs/`, `.streamlit/`).
  - Configured Python 3.12 virtualenv via `uv` (because `python.exe` on Windows `PATH` is the Microsoft Store stub).
  - Installed `duckdb`, `pandas`, `numpy`, `pyarrow`, `scipy`, `statsmodels`, `plotly`, `streamlit`, `pytest`, `reportlab`, `matplotlib`.
  - Saved the 6 uploaded raw dataset files (`cost_sheet.json`, `cost_rider_by_hour.csv`, `stores.csv`, `riders.csv`, `README.md`, `questions.md`) into `data/raw/` and the sample dashboard image to `docs/sample_dashboard.png`.
  - Built `requirements.txt`, `.streamlit/config.toml` (light theme matching `#FFFFFF`, `#0B5D3B`, `#EEF6F1`, `#17251F`), `README.md`, and `src/run_all.py`.
- **Checks performed:**
  - Verified `data/raw/` contents and noted 3 missing files: `orders.csv`, `customers.csv`, `experiment_assignment.csv`.
  - Added an explicit, non-deceptive **DEMO DATA MODE** (`src/generate_demo_data.py`, writing ONLY to `data/demo_raw/`) so the entire pipeline, tests, PDFs, and localhost dashboard can run and be previewed immediately until the real CSVs are placed in `data/raw/`.

## Phase 2–7: SQL Cleaning, Unit Economics, 12 Questions, Experiment, Dashboard, Reports
- **What was done:**
  - Implemented `sql/01_clean.sql` (UTC `legacy_pos` → IST +330 min, city standardization, `order_id` dedup after normalization, test & `C_TEST_QA` removal, `-R` refund linkage inheriting original order attributes, `DELIVERED` filter).
  - Implemented `sql/02_unit_economics.sql` with complete `store_nights` spine preserving empty nights (`₹2,300/night`).
  - Generated standalone `sql/q01.sql` … `sql/q12.sql` and independent pandas cross-checks for Q1, Q3, Q6, and Q12.
  - Built `src/experiment.py` (SRM, SMD balance, compliance, ITT with Welch/two-prop/customer-bootstrap CIs, CUPED variance reduction, 8-week novelty decay linear trend, fixed-store-cost ROI).
  - Built `app/streamlit_app.py` matching the sample dashboard layout & color palette with City → Store → Hour → Order breadcrumb drill-down and explicit empty-store-night filter notice.
  - Built `src/report.py` generating `docs/report.pdf` and 1-page `docs/cfo_memo.pdf` with embedded charts.
- **Checks performed:**
  - `python src/run_all.py` completed with exit code 0; pandas cross-checks matched SQL on Q1, Q3, Q6, Q12.
  - `pytest` verification executed (see terminal output).
- **Important issue / design catch:**
  - A plain SQL `SELECT DISTINCT` misses cross-system duplicates where the same `order_id` appears once in UTC `legacy_pos` format with a variant city spelling and once in IST `app` format. Normalizing timezone and city *before* `ROW_NUMBER() OVER (PARTITION BY order_id)` cleanly removes cross-system duplicates.
  - A second subtle trap avoided: empty store-nights (`night_orders = 0`) vanish if `store_cost` is only stored per order. Keeping a full `store_nights` spine guarantees empty nights stay in city, store, week, and overall night contribution margin totals — and triggers an explicit UI warning when filtering by experiment arm.
  - Notice on current run: the three large real CSVs (`orders.csv`, `customers.csv`, `experiment_assignment.csv`) are not yet in `data/raw/`. Once copied into `data/raw/`, re-running `python src/run_all.py` automatically replaces all demo outputs with verified real data.
