"""Shared configuration, constants, and single-source-of-truth metric definitions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT_DIR / "data" / "raw"
DEMO_RAW_DIR = ROOT_DIR / "data" / "demo_raw"
PROCESSED_DIR = ROOT_DIR / "data" / "processed"
SQL_DIR = ROOT_DIR / "sql"
DOCS_DIR = ROOT_DIR / "docs"
DB_PATH = PROCESSED_DIR / "zippto.duckdb"
META_PATH = PROCESSED_DIR / "run_metadata.json"

REQUIRED_REAL_FILES = [
    "orders.csv",
    "customers.csv",
    "stores.csv",
    "riders.csv",
    "experiment_assignment.csv",
    "cost_rider_by_hour.csv",
    "cost_sheet.json",
]

# Timeline definitions (all timestamps evaluated in IST)
DATA_START_DATE = "2026-08-03"  # Week 1 Monday (16 weeks total)
LAUNCH_TS_IST = "2026-09-28 00:00:00"  # Week 9 Monday, night delivery launch
TOTAL_WEEKS = 16
PRE_LAUNCH_WEEKS = 8
POST_LAUNCH_WEEKS = 8

# Canonical cities
CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]

# Brand palette (matching sample dashboard design)
COLORS = {
    "white": "#FFFFFF",
    "green": "#0B5D3B",
    "green_mid": "#167A50",
    "pale_green": "#EEF6F1",
    "border": "#D6E3DC",
    "gold": "#C9A227",
    "gold_soft": "#F3E8C4",
    "text": "#17251F",
    "muted": "#5C6F66",
    "red": "#B43427",
    "red_soft": "#FBECE9",
}

HOUR_BAND_ORDER = ["00–04", "04–06", "06–22", "22–24"]


@dataclass(frozen=True)
class CostSheet:
    gross_margin_on_goods: float
    packaging_cost_per_order: float
    night_store_cost_per_store_per_night: float


def load_cost_sheet(raw_dir: Path | None = None) -> CostSheet:
    base = raw_dir or RAW_DIR
    path = base / "cost_sheet.json"
    if not path.exists():
        path = RAW_DIR / "cost_sheet.json"
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return CostSheet(
        gross_margin_on_goods=float(data["gross_margin_on_goods"]),
        packaging_cost_per_order=float(data["packaging_cost_per_order"]),
        night_store_cost_per_store_per_night=float(data["night_store_cost_per_store_per_night_inr"]),
    )


def has_complete_real_data() -> bool:
    return all((RAW_DIR / name).exists() for name in REQUIRED_REAL_FILES)


def resolve_data_dir(force_demo: bool = False) -> tuple[Path, bool]:
    """Return (data_dir, is_demo). Real data always takes precedence unless force_demo=True."""
    if not force_demo and has_complete_real_data():
        return RAW_DIR, False
    return DEMO_RAW_DIR, True


def load_run_metadata() -> dict:
    if META_PATH.exists():
        with META_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)
    return {"is_demo": True, "data_dir": str(DEMO_RAW_DIR), "note": "Pipeline has not been run yet."}


def fmt_inr(value: float, decimals: int = 0) -> str:
    """Format INR with Indian grouping and explicit minus sign for negatives."""
    if value is None:
        return "—"
    sign = "−" if value < 0 else ""
    abs_val = abs(value)
    if decimals > 0:
        s = f"{abs_val:.{decimals}f}"
        int_part, frac = s.split(".")
        frac_str = f".{frac}"
    else:
        int_part = f"{round(abs_val):.0f}"
        frac_str = ""
    if len(int_part) > 3:
        last3 = int_part[-3:]
        rest = int_part[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        int_part = ",".join(groups) + "," + last3
    return f"{sign}₹{int_part}{frac_str}"


def fmt_indian_int(value: float | int) -> str:
    """Format integer with Indian digit grouping (e.g. 1,24,500)."""
    sign = "−" if value < 0 else ""
    s = f"{round(abs(value)):.0f}"
    if len(s) <= 3:
        return f"{sign}{s}"
    last3 = s[-3:]
    rest = s[:-3]
    groups = []
    while len(rest) > 2:
        groups.insert(0, rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.insert(0, rest)
    return f"{sign}{','.join(groups)},{last3}"


def fmt_crore(value: float) -> str:
    """Format INR amount in crores (Cr) or lakhs (L)."""
    sign = "−" if value < 0 else ""
    av = abs(value)
    if av >= 1e7:
        return f"{sign}₹{av / 1e7:.2f} Cr"
    if av >= 1e5:
        return f"{sign}₹{av / 1e5:.2f} L"
    return fmt_inr(value, 0)
