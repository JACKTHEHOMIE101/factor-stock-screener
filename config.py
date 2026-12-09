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
# Growth is capped at +/-100% before scoring. Yahoo's growth figures compare
# the latest quarter with the same quarter a year earlier, so a company coming
# off a near-zero quarter shows absurd numbers (Air Products: +13,005% EPS
# growth). Past "more than doubled", the size of the number mostly measures
# how bad last year was, not how good this year is. 70 of ~500 stocks were
# above +100% on EPS growth when this was added (Dec 2026).
GROWTH_CAP = 1.0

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

# Banks and insurers are spotted by their official GICS sub-industry, by
# exact name. (Matching the word "Bank" used to catch "Asset Management &
# Custody Banks", so BlackRock and KKR were scored as banks; "Insurance"
# caught insurance brokers like Aon, which are fee businesses with normal debt.)
FINANCIAL_SUB_INDUSTRIES = {
    "Diversified Banks", "Regional Banks", "Investment Banking & Brokerage",
    "Consumer Finance",          # AmEx, Capital One, Synchrony: deposit-funded lenders
    "Commercial & Residential Mortgage Finance",   # Rocket: borrows to fund mortgages
    "Life & Health Insurance", "Multi-line Insurance",
    "Property & Casualty Insurance", "Reinsurance",
}
# Financials sub-industries that are deliberately NOT treated as banks:
# fee businesses where EV/EBITDA and debt/equity mean what they normally mean.
# Any Financials sub-industry in neither set triggers a warning, so a GICS
# rename can't silently change how a stock is scored.
NON_FINANCIAL_SUB_INDUSTRIES = {
    "Asset Management & Custody Banks", "Insurance Brokers",
    "Financial Exchanges & Data", "Transaction & Payment Processing Services",
    "Multi-Sector Holdings",
}
# Companies filed under asset management that run bank or insurer balance
# sheets: the three custody banks (deposit-taking banks), and managers that
# consolidate an insurer (Apollo/Athene, KKR/Global Atlantic) or a bank and
# annuity book (Ameriprise). These are scored as financials.
FINANCIAL_TICKERS = {"BNY", "STT", "NTRS", "APO", "KKR", "AMP"}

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

# ---------------------------------------------------------------------------
# DCF (Phase 5)
# ---------------------------------------------------------------------------
DCF_DIR = ROOT / "dcf"
# Projection horizon. 10 years, not 5: growth fades to the terminal rate over
# the whole period, so a company growing 15% today isn't forced down to GDP
# growth within five years. Banks use 10 years for growing companies.
DCF_YEARS = 10
# Extra return investors demand for owning stocks instead of Treasuries.
# Damodaran's implied premium for the S&P 500 (the return built into today's
# prices, not a historical average): 4.23% on 1 Jan 2026, 4.42% on 1 Jul 2026
# (pages.stern.nyu.edu/~adamodar, "Historical Implied Equity Risk Premiums").
# Re-check it once a year; it moves with the market.
EQUITY_RISK_PREMIUM = 0.044
# FCF margin starts at the last 2 years' level and moves this share of the way
# back to the all-history average by the final projection year (the terminal
# year carries that margin forever). 0 = recent margin forever; 1 = full
# reversion, the old rule. 0.5 splits the difference: a cyclical peak (a
# refiner, a memory-chip maker) is still pulled halfway down, and a company
# whose margin has really improved keeps half the improvement.
RECENT_MARGIN_YEARS = 2
MARGIN_REVERSION = 0.5
# Long-run growth after the projection. Kept at or below long-run nominal GDP
# growth (~4%): no company can outgrow the whole economy forever.
TERMINAL_GROWTH = 0.025
# Starting revenue growth is the 3-year average, but capped. A 378% year
# (Sandisk) can't be projected forward; neither can a collapse.
MAX_START_GROWTH = 0.20
MIN_START_GROWTH = -0.10
# Adjusted beta = 0.67 x raw beta + 0.33 x 1.0 (the Blume adjustment,
# Bloomberg's default). Betas measured from past prices drift toward 1.0 over
# time, so a raw 0.19 (AbbVie) overstates how safe the stock will be.
BETA_RAW_WEIGHT = 0.67
# Used only if the company's own effective tax rate is nonsense (negative
# or over 40%, which happens with one-off charges). 21% = US federal rate.
FALLBACK_TAX_RATE = 0.21
# Automakers whose balance sheet is mostly a car-loan lender (a "captive
# finance" arm). Its $100bn+ of borrowing is the lender's raw material, like
# a bank's deposits, but a DCF counts it as company debt: the cheap debt drags
# WACC down to 3-4% and the model said GM was worth +1,169% and Ford +4,740%.
# They are refused, with this reason, like banks. Caterpillar, Deere and
# PACCAR also have finance arms but small enough that their DCFs stay sane.
DCF_CAPTIVE_FINANCE = {"GM": "GM Financial", "F": "Ford Credit"}
# Warn when debt is more than this share of (debt + market cap): the WACC is
# then mostly the cost of debt, and the valuation leans on it heavily.
DCF_HIGH_DEBT_WEIGHT = 0.5
# Warn when WACC is within this distance of terminal growth: the terminal
# value formula divides by (WACC - g), which explodes as that gap shrinks.
MIN_WACC_GROWTH_GAP = 0.01
# Comparable companies (comps.py). Up to 8 peers from the same Yahoo
# industry, the closest in market cap; a multiple needs at least 3 peers with
# a positive value, or a "median" is just one or two companies.
COMPS_MAX_PEERS = 8
COMPS_MIN_PEERS = 3
COMPS_CACHE_DAYS = 7
# Sensitivity table steps
SENS_WACC_STEP = 0.01
SENS_GROWTH_STEP = 0.005
