# Zippto Night Owl (Data Analyst Build)

LIVE LINK : "https://zippto-night-owl-dipfvmns3zoupkdopu6vbq.streamlit.app/"

End-to-end analytics & experimentation project evaluating Zippto's **00:00–04:00 IST** night delivery launch and **free night delivery fee** experiment across 4 cities (Bengaluru, Mumbai, Gurugram, Hyderabad).

## Data Source Status

- Put the unzipped dataset files into `data/raw/`:
  - `orders.csv`, `customers.csv`, `stores.csv`, `riders.csv`, `experiment_assignment.csv`, `cost_rider_by_hour.csv`, `cost_sheet.json`
- If `orders.csv`, `customers.csv`, and `experiment_assignment.csv` are not yet present in `data/raw/`, running `python src/run_all.py` automatically runs in **DEMO DATA MODE** using schema-faithful synthetic preview data in `data/demo_raw/` (clearly flagged across the dashboard, report PDF, and CFO memo). Once the real CSVs are dropped into `data/raw/`, re-running `python src/run_all.py` seamlessly switches to **REAL DATA** mode.

## Quickstart

```powershell
# 1. Rebuild DuckDB, Parquet tables, 12 SQL files, pandas cross-checks, report.pdf, and cfo_memo.pdf
.\.venv\Scripts\python.exe src\run_all.py

# 2. Run automated data quality & parity tests
.\.venv\Scripts\pytest.exe -q

# 3. Launch Streamlit dashboard locally
.\.venv\Scripts\streamlit.exe run app\streamlit_app.py
```

## Project Structure

- `data/raw/` — immutable source files
- `data/demo_raw/` — optional synthetic preview data (never touches `data/raw/`)
- `data/processed/` — DuckDB database (`zippto.duckdb`) + compact Parquet summaries for Streamlit
- `sql/01_clean.sql`, `sql/02_unit_economics.sql`, `sql/q01.sql` … `sql/q12.sql` — single-source-of-truth SQL
- `src/` — pipeline, experiment analysis, PDF report & CFO memo generator, demo generator
- `app/streamlit_app.py` — interactive Streamlit dashboard matching the brand palette (`#0B5D3B`, `#C9A227`, `#EEF6F1`, `#FFFFFF`, `#17251F`)
- `tests/test_pipeline.py` — automated cleaning, store-night, SQL-vs-pandas, and dashboard parity checks
- `docs/` — `report.pdf`, `cfo_memo.pdf`, `ai_log.md`, `sample_dashboard.png`
