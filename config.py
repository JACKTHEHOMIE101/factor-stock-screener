"""
config.py: every setting for the screener lives here, so you change numbers
in one place instead of hunting through the code.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Which stocks to screen. Change this one word and re-run main.py:
#   "sp500"  S&P 500, large caps (~500 stocks, ~10 minutes the first time)
#   "sp400"  S&P MidCap 400 (~400): the companies middle-market banks advise
#   "sp600"  S&P SmallCap 600 (~600)
#   "sp1500" all three together (~1,500 stocks, ~30-40 minutes the first time)
# Stocks are always scored against their own sector within the chosen
# universe, so in "sp1500" a small bank is compared with all banks.
# ---------------------------------------------------------------------------
UNIVERSE = "sp500"
# (For a one-off run without editing this file: set the SCREENER_UNIVERSE
# environment variable, e.g. $env:SCREENER_UNIVERSE = "sp400" in PowerShell.)
UNIVERSE = os.environ.get("SCREENER_UNIVERSE", UNIVERSE)

INDEXES = {   # index -> (name, Wikipedia page, roughly how many stocks)
    "sp500": ("S&P 500", "List_of_S%26P_500_companies", 500),
    "sp400": ("S&P MidCap 400", "List_of_S%26P_400_companies", 400),
    "sp600": ("S&P SmallCap 600", "List_of_S%26P_600_companies", 600),
}
UNIVERSE_PARTS = ["sp500", "sp400", "sp600"] if UNIVERSE == "sp1500" else [UNIVERSE]
UNIVERSE_LABEL = ("S&P Composite 1500" if UNIVERSE == "sp1500"
                  else INDEXES[UNIVERSE][0])

# ---------------------------------------------------------------------------
# Folders
# ---------------------------------------------------------------------------
ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
FUNDAMENTALS_CACHE = CACHE_DIR / "fundamentals"   # one JSON file per stock, shared
# One set of results per universe, so switching doesn't overwrite the other.
PRICES_CACHE = CACHE_DIR / f"prices_{UNIVERSE}.csv"
METRICS_FILE = CACHE_DIR / f"metrics_{UNIVERSE}.csv"    # cleaned output of Phase 1
SCORES_FILE = CACHE_DIR / f"scores_{UNIVERSE}.csv"      # ranked output of Phase 2
EXCEL_FILE = ROOT / f"screener_results_{UNIVERSE}.xlsx"
EXCLUSIONS_FILE = CACHE_DIR / f"exclusions_{UNIVERSE}.csv"
# A copy of the latest S&P 1500 results that IS on GitHub, so the hosted
# dashboard has data (data/cache/ is not). Refreshed by publish.py.
PUBLISHED_DIR = ROOT / "published"
PUBLISHED_UNIVERSE = "sp1500"
CLEANING_LOG_FILE = CACHE_DIR / f"cleaning_log_{UNIVERSE}.csv"


# Windows reserves these names for devices: a file called CON.json is the
# keyboard, and reading it waits forever. Concentra Group trades as CON.
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{k}" for k in range(1, 10)),
             *(f"LPT{k}" for k in range(1, 10))}


def ticker_file(folder: Path, ticker: str, ext: str = ".json") -> Path:
    """A cache file for one ticker, safe on Windows (CON -> _CON.json)."""
    name = f"_{ticker}" if ticker.upper() in _RESERVED else ticker
    return folder / f"{name}{ext}"


def ticker_backup(index: str) -> Path:
    """Last good copy of an index's member list, used if Wikipedia fails."""
    return DATA_DIR / f"{index}_tickers.csv"


def wiki_url(index: str) -> str:
    return f"https://en.wikipedia.org/wiki/{INDEXES[index][1]}"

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

# One-time items are taken out of P/E, ROE and earnings growth by scaling
# Yahoo's ratio with its own quarterly statement (data.clean_earnings). That
# only works when the ratio and the statement describe the same earnings, so
# they must agree within this much first (market cap / 4-quarter earnings vs
# P/E; statement's quarter-on-year-ago change vs Yahoo's growth).
PE_CONSISTENCY = 0.25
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
    "Mortgage REITs",            # Annaly, AGNC, Starwood: borrow to hold loans
    "Specialized Finance",       # Credit Acceptance, Hannon Armstrong: lenders
    "Diversified Financial Services",   # Equitable: an annuity and life insurer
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
    "Diversified Capital Markets",   # Lazard: an advisory and asset-management fee business
    "Application Software",      # Alarm.com: Wikipedia lists it under Financials
}
# Companies filed under asset management that run bank or insurer balance
# sheets: the three custody banks (deposit-taking banks), and managers that
# consolidate an insurer (Apollo/Athene, KKR/Global Atlantic) or a bank and
# annuity book (Ameriprise). These are scored as financials. Virtu is filed
# under exchanges but is a market maker: its balance sheet is trading
# inventory funded by broker loans, like a broker-dealer (a DCF on it gave
# $592 a share against a $59 price).
FINANCIAL_TICKERS = {"BNY", "STT", "NTRS", "APO", "KKR", "AMP", "VIRT"}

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
# SEC cross-check (sec_check.py)
# ---------------------------------------------------------------------------
# Yahoo's ratios are free and usually right, but they can lag a quarter or
# leave out one-time charges. The highest-ranked stocks are the ones people
# look at, so each of them is compared with its own latest SEC filings and
# flagged where the two disagree by more than these amounts.
SEC_CHECK_TOP_N = 100            # stocks checked, by default rank
SEC_PE_TOLERANCE = 0.25          # P/E: relative gap (Yahoo 20x vs SEC 26x = 30%)
SEC_MARGIN_TOLERANCE = 0.10      # operating margin: 10 percentage points, and it
                                 # must miss BOTH the 12-month and latest-quarter margin
SEC_GROWTH_TOLERANCE = 0.10      # revenue / earnings growth: 10 points
                                 # (both sides capped at GROWTH_CAP first)
SEC_MAX_QUARTER_AGE_DAYS = 200  # ignore SEC figures whose latest quarter is older

# ---------------------------------------------------------------------------
# DCF (Phase 5)
# ---------------------------------------------------------------------------
DCF_DIR = ROOT / "dcf"

# ---------------------------------------------------------------------------
# Prediction tracker (tracker.py)
# ---------------------------------------------------------------------------
# Every DCF run and every screener run is written to a log that is never
# edited afterwards, then later compared with what prices actually did. The
# logs live in git on purpose: the commit history proves when each call was made.
TRACKER_DIR = ROOT / "tracker"
DCF_LOG = TRACKER_DIR / "dcf_predictions.csv"
SCREENER_LOG = TRACKER_DIR / "screener_snapshots.csv"
TRACKER_FILE = TRACKER_DIR / "prediction_tracker.xlsx"
SNAPSHOT_TOP_N = 25              # screener picks saved per run
BENCHMARK = "SPY"                # S&P 500 fund: what "beating the market" means here
# A call younger than this is shown but not scored: over a few weeks, prices
# move on news, and a hit rate built on that would be noise.
TRACKER_MIN_DAYS = 90
# Only snapshots at least this far apart count toward the screener's average
# (the daily run logs one every market day; consecutive top-25s overlap).
SNAPSHOT_SPACING_DAYS = 30
# Averages need enough calls behind them; below this the scorecard says so.
TRACKER_MIN_CALLS = 10
# Projection horizon. 10 years, not 5: growth fades to the terminal rate over
# the whole period, so a company growing 15% today isn't forced down to GDP
# growth within five years. Banks use 10 years for growing companies.
DCF_YEARS = 10
# Points of history the DCF works from. When a 10-Q is newer than the last
# 10-K, the newest point is the trailing 12 months (dcf._ttm_row).
DCF_HISTORY_YEARS = 4
# Extra return investors demand for owning stocks instead of Treasuries.
# Damodaran's implied premium for the S&P 500 (the return built into today's
# prices, not a historical average): 4.23% on 1 Jan 2026, 4.42% on 1 Jul 2026
# (pages.stern.nyu.edu/~adamodar, "Historical Implied Equity Risk Premiums").
# Re-check it once a year; it moves with the market.
EQUITY_RISK_PREMIUM = 0.044
# When Yahoo has no beta (recent listings), dcf.py measures one from the
# stock's weekly returns against BENCHMARK, if it has at least this many.
BETA_MIN_WEEKS = 52
# The DCF uses its industry's median beta (industry_betas.py), not the
# stock's own: one stock's beta is noisy (Yahoo had J&J and AbbVie at 0.20).
# An industry needs this many measured stocks, else its sector's median.
INDUSTRY_BETAS_FILE = DATA_DIR / "industry_betas.csv"
INDUSTRY_MIN_STOCKS = 5
# Warn when capital spending is this many times what it was two periods ago.
CAPEX_SURGE = 2.0
# Starting growth skips a big acquisition: measured from the year of the
# latest deal costing at least this share of the prior year's sales, given
# at least ACQUISITION_MIN_YEARS of history after it.
ACQUISITION_SHARE = 0.20
ACQUISITION_MIN_YEARS = 1.0
# FCF margin starts at the last 2 years' level and moves this share of the way
# back to the all-history average by the final projection year (the terminal
# year carries that margin forever). 0 = recent margin forever; 1 = full
# reversion, the old rule. 0.5 splits the difference: a cyclical peak (a
# refiner, a memory-chip maker) is still pulled halfway down, and a company
# whose margin has really improved keeps half the improvement.
RECENT_MARGIN_YEARS = 2
MARGIN_REVERSION = 0.5

# --- Boom-and-bust (cyclical) companies -------------------------------------
# Four years of history can sit entirely inside a boom. For cyclical companies
# the "normal" margin is the average over up to CYCLE_YEARS of 10-K history
# (Micron's free-cash margin ran from -39% to +44% over 2017-2026), the margin
# goes ALL the way back to it, within CYCLE_REVERSION_YEARS, and starting
# growth is the average over that whole span instead of the last 3 years.
CYCLE_YEARS = 10
CYCLE_REVERSION_YEARS = 3
# Cyclical if its industry is below, OR its yearly FCF margin swings a lot:
# standard deviation at least CYCLE_SWING x the average margin (measured over
# at least CYCLE_MIN_SWING_YEARS). Micron 2.3, Nucor 0.8, Marathon 0.75;
# Motorola and Home Depot about 0.15.
CYCLE_SWING = 0.5
# ...and only if it has actually cycled: a year above its normal margin,
# then a year below it within the last CYCLE_RECENT_BUST_YEARS. Otherwise a
# company whose profits simply improved (Halozyme) counts as boom-and-bust.
CYCLE_RECENT_BUST_YEARS = 5
CYCLE_MIN_SWING_YEARS = 4
CYCLICAL_SUB_INDUSTRIES = {
    "Oil & Gas Refining & Marketing", "Oil & Gas Exploration & Production",
    "Integrated Oil & Gas", "Oil & Gas Drilling", "Oil & Gas Equipment & Services",
    "Coal & Consumable Fuels", "Marine Transportation", "Steel", "Aluminum",
    "Copper", "Gold", "Silver", "Diversified Metals & Mining",
    "Commodity Chemicals", "Diversified Chemicals",
    "Fertilizers & Agricultural Chemicals", "Paper Products", "Homebuilding",
    "Passenger Airlines",
    # Yahoo's names, for stocks outside the screener's universe
    "Oil & Gas Refining & Marketing", "Oil & Gas E&P", "Oil & Gas Integrated",
    "Marine Shipping", "Other Industrial Metals & Mining", "Residential Construction",
    "Chemicals", "Airlines",
}
# Needs this many years of its own history for a "normal" margin. With fewer
# (a recent spin-off), the median of the peers below is used, if listed.
CYCLE_MIN_YEARS = 6
# Sandisk was spun out of Western Digital in Feb 2025. Micron, the closest
# pure memory maker, stands in. Western Digital was dropped: after the
# spin-off its 10-Ks restated 2023-2024 without flash ($6.3bn of sales) while
# 2017-2022 still include it, so its history has a break in the middle.
CYCLE_PEERS = {"SNDK": ["MU"],
               # APA Corp is a 2021 holding company: too little SEC history.
               "APA": ["DVN", "EOG", "OXY"],
               # Phillips 66 files capex under its own label, which the SEC's
               # free feed leaves out; Yahoo covers only 4 years. Refiners:
               "PSX": ["MPC", "VLO"],
               # Revenue only under their own labels, so Yahoo's 4 years plus peers:
               "XOM": ["CVX"],
               "MTH": ["LEN", "DHI", "PHM"]}
# The screener judges boom-and-bust companies on a normal year
# (cycle_adjust.py). It checks every stock in a cyclical industry plus the
# top CYCLE_CHECK_TOP_N of a first scoring pass. The "normal year" factor
# (normal FCF / latest FCF) is kept within CYCLE_K_RANGE.
CYCLE_CHECK_TOP_N = 100
# Yahoo fills years the SEC feed lacks. If Yahoo's capex differs from the
# SEC's by more than this in years both report, it is scaled to match.
YAHOO_FILL_TOLERANCE = 0.15
# Upper end 1.0: the adjustment only removes a boom's flattery. It never
# boosts a stock, because the margin-swing test also catches steady
# companies with one odd year (Keurig Dr Pepper, Target), and pushing those
# up as "in a bust" moved them into the top 25 for the wrong reason.
CYCLE_K_RANGE = (0.2, 1.0)
# Skip a company whose latest 10-K year in the SEC data is older than this:
# ConocoPhillips' revenue tag stops in 2022, a boom year now long gone.
CYCLE_MAX_AGE_DAYS = 550
# Boom-and-bust businesses filed under a steady-looking industry.
CYCLICAL_TICKERS = {"LPG": "gas shipping, filed as Oil & Gas Midstream"}
# Sales are cyclical too: a refiner's revenue rises and falls with oil prices,
# a memory maker's with chip prices. So for these companies, revenue also goes
# back to a "normal" level within CYCLE_REVERSION_YEARS: the trend line
# through its 10-K sales history (least squares on the log, like Excel's
# GROWTH), read at the latest point. With peers instead of its own history,
# it is assumed to sit as far above (or below) its trend as the peers' median.
# A boom-and-bust business is at least as risky as the market, whatever its
# recent stock moves say: its raw beta is raised to CYCLE_MIN_BETA if lower.
# Marathon measured 0.57, which gave a 7% discount rate.
CYCLE_MIN_BETA = 1.0
# Listed subsidiaries: when a company owns part of a listed company, outside
# owners' share is worth its market value, not the book value on the balance
# sheet. Marathon owns about 64% of MPLX (2025 10-K); the other 36% traded at
# about $21bn in Dec 2026 against $6.6bn of book minority interest. The model
# subtracts the larger of the two. Re-check the share yearly in the 10-K.
LISTED_SUBSIDIARIES = {"MPC": {"ticker": "MPLX", "outside_share": 0.36}}
# Long-run growth after the projection. Set by calibrate.py: the equity risk
# premium above is implied from market prices assuming long-run growth near
# the risk-free rate, so 2.5% paired with it valued the typical large company
# 28% below its price (Dec 2026, 45 steady S&P 500 stocks). 4.0% puts the
# median at -6%; 4.3% would be zero. Kept a little under the 10-year Treasury
# (4.9%, the ceiling: nothing outgrows the economy forever) and long-run
# nominal GDP growth. Re-run calibrate.py when the premium is updated.
TERMINAL_GROWTH = 0.04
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
# Mid-year convention: a year's cash arrives through the year, not all on
# 31 December, so each year is discounted from its middle (year 1 at 0.5
# years, year 2 at 1.5...). The terminal value is discounted the same way,
# since it is the value of mid-year cash flows from year 11 on. Standard in
# banking models; it raises value by roughly half a year's discount rate.
MID_YEAR = True
DISCOUNT_SHIFT = 0.5 if MID_YEAR else 0.0
# Bull / base / bear scenarios. Each shifts the starting revenue growth (in
# percentage points) and scales the terminal FCF margin. Base = the model as
# built from history. These are round, symmetric stress tests, not forecasts:
# change them to your own view of the company.
SCENARIOS = {
    "Bear": {"growth_shift": -0.05, "margin_scale": 0.85},
    "Base": {"growth_shift": 0.0, "margin_scale": 1.0},
    "Bull": {"growth_shift": 0.05, "margin_scale": 1.15},
}
# Comparable companies (comps.py). Up to 8 peers from the same Yahoo
# industry, the closest in market cap; a multiple needs at least 3 peers with
# a positive value, or a "median" is just one or two companies.
COMPS_MAX_PEERS = 8
COMPS_MIN_PEERS = 3
COMPS_CACHE_DAYS = 7
# Sensitivity table steps
SENS_WACC_STEP = 0.01
SENS_GROWTH_STEP = 0.005
