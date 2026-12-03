"""
config.py: every setting for the screener lives here, so you change numbers
in one place instead of hunting through the code.
"""

from pathlib import Path

# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------
ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
FUNDAMENTALS_CACHE = CACHE_DIR / "fundamentals"   # one JSON file per stock
PRICES_CACHE = CACHE_DIR / "prices.csv"            # one table, every stock
METRICS_FILE = CACHE_DIR / "metrics.csv"           # cleaned output of Phase 1
SCORES_FILE = CACHE_DIR / "scores.csv"             # ranked output of Phase 2
TICKER_BACKUP = DATA_DIR / "sp500_tickers.csv"     # fallback if Wikipedia fails

SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

# ---------------------------------------------------------------------------
# Data pulling
# ---------------------------------------------------------------------------
# Pause between stocks so Yahoo doesn't think we're a bot and block us.
PAUSE_SECONDS = 0.6
# How many times to retry a stock before giving up on it.
MAX_RETRIES = 3
# Fundamentals only change once a quarter, so a week-old cache is fine.
# Prices move daily, so they're re-pulled if older than 1 day.
FUNDAMENTALS_MAX_AGE_DAYS = 7
PRICES_MAX_AGE_DAYS = 1
# 13 months of prices: enough for a 12-month return that skips the last month.
PRICE_HISTORY_PERIOD = "13mo"

# ---------------------------------------------------------------------------
# Sanity limits: values outside these are bad data, not real numbers
# ---------------------------------------------------------------------------
# A price-to-book under 0.1 means the stock trades at a 90% discount to its
# net assets. That basically never happens for an S&P 500 company; it's a
# Yahoo bug (Berkshire's book value per share is reported for the A shares
# while the price is for the B shares, giving P/B = 0.001).
MIN_PLAUSIBLE_PB = 0.1

# ---------------------------------------------------------------------------
# Factors and metrics
# ---------------------------------------------------------------------------
# For each metric: which factor it belongs to, and whether higher is better.
# Phase 2 uses "higher_is_better" to flip the sign of metrics like P/E,
# where a LOWER number is the good one.
METRICS = {
    # Value
    "pe":             {"factor": "Value",    "higher_is_better": False, "label": "P/E"},
    "ev_ebitda":      {"factor": "Value",    "higher_is_better": False, "label": "EV/EBITDA"},
    "fcf_yield":      {"factor": "Value",    "higher_is_better": True,  "label": "FCF yield"},
    "pb":             {"factor": "Value",    "higher_is_better": False, "label": "Price/Book"},
    # Quality
    "roe":            {"factor": "Quality",  "higher_is_better": True,  "label": "ROE"},
    "op_margin":      {"factor": "Quality",  "higher_is_better": True,  "label": "Operating margin"},
    "debt_to_equity": {"factor": "Quality",  "higher_is_better": False, "label": "Debt/Equity"},
    # Momentum
    "mom_12_1":       {"factor": "Momentum", "higher_is_better": True,  "label": "12-1 month return"},
    "mom_6":          {"factor": "Momentum", "higher_is_better": True,  "label": "6 month return"},
    # Growth
    "rev_growth":     {"factor": "Growth",   "higher_is_better": True,  "label": "Revenue growth YoY"},
    "eps_growth":     {"factor": "Growth",   "higher_is_better": True,  "label": "Earnings growth YoY"},
}

FACTORS = ["Value", "Quality", "Momentum", "Growth"]

# Banks and insurers: EV/EBITDA and debt/equity are meaningless (a bank's
# "debt" is customer deposits, which is its raw material, not leverage).
# They get price-to-book instead. Everyone else doesn't use price-to-book.
FINANCIAL_SKIP = {"ev_ebitda", "debt_to_equity"}
NON_FINANCIAL_SKIP = {"pb"}

# Banks and insurers are spotted by their official GICS sub-industry name.
# Anything containing one of these words counts.
FINANCIAL_SUB_INDUSTRY_WORDS = ["Bank", "Insurance", "Reinsurance"]

# ---------------------------------------------------------------------------
# Scoring (used in Phase 2)
# ---------------------------------------------------------------------------
FACTOR_WEIGHTS = {"Value": 0.25, "Quality": 0.25, "Momentum": 0.25, "Growth": 0.25}
WINSOR_LOWER = 0.05
WINSOR_UPPER = 0.95
# Drop a stock if more than this share of its metrics are missing.
MAX_MISSING_SHARE = 0.5
# A z-score compares a stock to its sector peers. With fewer than this many
# peers reporting a metric, the sector average and spread are too noisy to
# trust, so the z-score is left blank instead of pretending to be precise.
MIN_SECTOR_PEERS = 5
TOP_N_PRINT = 25
