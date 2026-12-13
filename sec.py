"""
sec.py: read a company's official reported financials from SEC EDGAR.

Every US public company files its 10-K (annual) and 10-Q (quarterly) reports
with the SEC in a machine-readable format called XBRL. The SEC publishes all
of a company's reported numbers as one free JSON file ("company facts"), so
this is the same data as the filings themselves: no scraping, no middleman.

The catch: companies label the same item differently. Revenue might be
"Revenues" at one company and "RevenueFromContractWithCustomerExcludingAssessedTax"
at another. So every item below has a list of known labels ("tags"), tried
in order. Whatever label was used is recorded, so the source of every number
can be traced back to the filing.
"""

import json
import os
from datetime import date, datetime, timedelta

import requests

import config

SEC_CACHE = config.CACHE_DIR / "sec"
MAX_AGE_DAYS = 7     # filings change at most once a quarter

# The SEC asks automated tools to identify themselves. A generic name works;
# put "Name email@example.com" in an SEC_USER_AGENT environment variable (e.g.
# via a .env file that git ignores) if the SEC ever starts refusing requests.
HEADERS = {"User-Agent": os.environ.get("SEC_USER_AGENT", "factor-screener research script")}

# ---------------------------------------------------------------------------
# Labels to try for each item, best first
# ---------------------------------------------------------------------------
ANNUAL_TAGS = {
    "revenue": ["Revenues",
                "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax",
                "SalesRevenueNet", "SalesRevenueGoodsNet"],
    "ocf": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment",
              "PaymentsToAcquireProductiveAssets",
              "PaymentsForCapitalImprovements",
              # International Seaways files ship purchases here (net of any
              # sale proceeds; its values match the PP&E label where both exist).
              "PaymentsForProceedsFromProductiveAssets",
              # Oil and gas producers (EOG, and Valero's latest year) file
              # drilling and equipment spending under these.
              "PaymentsToAcquireOilAndGasPropertyAndEquipment",
              "PaymentsToAcquireOilAndGasProperty",
              # Last resort: some software companies (Veeva) only invest in
              # capitalized software, and report nothing as property/equipment.
              "PaymentsForSoftware",
              # Gap-fill only (see annual_history): Dorian LPG moved its ship
              # spending here in 2024; APA files drilling spend here; royalty
              # and streaming companies (Royal Gold) buy mining interests
              # rather than equipment, and Yahoo counts these as their capex.
              "PaymentsToAcquireOtherPropertyPlantAndEquipment",
              "PaymentsToExploreAndDevelopOilAndGasProperties",
              "PaymentsToAcquireMineralRights",
              "PaymentsToAcquireRoyaltyInterestsInMiningProperties"],
    # Gross interest owed to lenders. "InterestAndDebtExpense" is last because
    # some companies report it net of interest income.
    "interest": ["InterestExpense", "InterestExpenseNonoperating",
                 "InterestExpenseDebt", "InterestAndDebtExpense"],
    "tax_provision": ["IncomeTaxExpenseBenefit"],
    # Stock-based compensation, as added back in the cash flow statement.
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "pretax_income": [
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
}

# Debt is reported in pieces. Try a single "total debt" label first; if the
# company doesn't use one, add up long-term + current portion + short-term
# borrowings. Using a total OR the pieces (never both) avoids double counting.
DEBT_TOTAL_TAGS = ["DebtAndCapitalLeaseObligations",
                   "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
                   "DebtLongtermAndShorttermCombinedAmount"]
DEBT_LONG_TAGS = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
                  "LongTermDebt"]
DEBT_CURRENT_TAGS = ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent",
                     "DebtCurrent"]
DEBT_SHORT_TAGS = ["ShortTermBorrowings", "CommercialPaper"]
# Note what debt does NOT include: operating lease liabilities. Yahoo's "Total
# Debt" adds them (MGM: $5.7B of borrowings becomes $29.4B with casino
# leases). Operating cash flow is already AFTER rent is paid, so subtracting
# leases as debt as well would charge the company for them twice.
CASH_TOTAL_TAGS = ["CashCashEquivalentsAndShortTermInvestments"]
CASH_TAGS = ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"]
# Liquid investments due within a year count as cash. Only "Current" labels:
# longer-dated bonds can't be spent today.
SHORT_INVEST_TAGS = ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                     "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
                     "HeldToMaturitySecuritiesCurrent",
                     "DebtSecuritiesHeldToMaturityAmortizedCostAfterAllowanceForCreditLossCurrent"]
MINORITY_TAGS = ["MinorityInterest"]


class SECUnavailable(Exception):
    """The SEC data couldn't be fetched or doesn't cover this company."""


# ---------------------------------------------------------------------------
# Download + cache
# ---------------------------------------------------------------------------
def _cached_json(path, url):
    if path.exists():
        age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
        if age < timedelta(days=MAX_AGE_DAYS):
            return json.loads(path.read_text())
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        r.raise_for_status()
    except Exception as err:
        if path.exists():           # stale beats nothing; filings rarely change
            return json.loads(path.read_text())
        raise SECUnavailable(f"SEC request failed ({err})") from err
    SEC_CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(r.text)
    return r.json()


def get_cik(ticker: str) -> int:
    """The SEC's ID number for a company, looked up from its ticker.

    First choice: the CIK column of the saved S&P 500/400/600 lists (Wikipedia).
    Fallback: the SEC's own ticker file, which the SEC only serves to
    requests that include a contact email (see HEADERS above).
    """
    import pandas as pd
    for index in config.INDEXES:          # S&P 500, 400 and 600 lists
        path = config.ticker_backup(index)
        if not path.exists():
            continue
        uni = pd.read_csv(path)
        if "cik" in uni.columns:
            hit = uni.loc[uni["ticker"] == ticker.upper(), "cik"].dropna()
            if len(hit):
                return int(hit.iloc[0])
    data = _cached_json(SEC_CACHE / "company_tickers.json",
                        "https://www.sec.gov/files/company_tickers.json")
    wanted = {ticker.upper(), ticker.upper().replace("-", "."),
              ticker.upper().replace(".", "-")}
    for row in data.values():
        if row["ticker"].upper() in wanted:
            return int(row["cik_str"])
    raise SECUnavailable(f"{ticker} not found in the SEC's ticker list")


def get_facts(ticker: str) -> dict:
    cik = get_cik(ticker)
    return _cached_json(SEC_CACHE / f"CIK{cik:010d}.json",
                        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")


# ---------------------------------------------------------------------------
# Reading values
# ---------------------------------------------------------------------------
def _facts_for(facts, tag, taxonomy="us-gaap"):
    """Every reported value for one tag, from 10-K/10-Q filings (incl. amendments)."""
    node = facts.get("facts", {}).get(taxonomy, {}).get(tag)
    if not node:
        return []
    return [f for unit in node["units"].values() for f in unit
            if f.get("form", "").split("/")[0] in ("10-K", "10-Q")]


def _annual_series(facts, tag) -> dict:
    """Full-year values from 10-Ks: {fiscal year end: value}.

    A full year is a period of 350-380 days (52/53-week years included). When
    the same year appears in several filings (later 10-Ks repeat prior years
    for comparison, sometimes restated), the most recently filed value wins.
    """
    out = {}
    for f in _facts_for(facts, tag):
        if not f["form"].startswith("10-K") or "start" not in f:
            continue
        days = (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
        if 350 <= days <= 380:
            prev = out.get(f["end"])
            if prev is None or f["filed"] >= prev["filed"]:
                out[f["end"]] = f
    return {end: f["val"] for end, f in out.items()}


def ttm_value(facts, tag):
    """Trailing twelve months for one item, from the latest 10-K and 10-Q.

        TTM = last full year + this year so far - the same months a year ago

    10-Qs report year-to-date figures (cash flow always, income statement as
    well), and each one repeats the prior year's same months for comparison,
    so all three pieces are in the filings. Returns (period end, value in
    dollars), or None when there is no 10-Q after the latest 10-K or a piece
    is missing.
    """
    annual = _annual_series(facts, tag)
    if not annual:
        return None
    fy_end = max(annual)
    rows = [f for f in _facts_for(facts, tag) if "start" in f]
    # This year so far: starts the day after the fiscal year ended.
    ytd = [f for f in rows
           if abs((date.fromisoformat(f["start"]) - date.fromisoformat(fy_end)).days - 1) <= 7
           and f["end"] > fy_end]
    if not ytd:
        return None
    cur = max(ytd, key=lambda f: (f["end"], f["filed"]))
    length = (date.fromisoformat(cur["end"]) - date.fromisoformat(cur["start"])).days
    if length > 350:          # a full year, i.e. a 10-K not yet in the annual series
        return None
    # The same months a year earlier (52/53-week years shift dates a few days).
    year_ago = date.fromisoformat(cur["end"]) - timedelta(days=364)
    prior = [f for f in rows
             if abs((date.fromisoformat(f["end"]) - year_ago).days) <= 10
             and abs((date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
                     - length) <= 10]
    if not prior:
        return None
    p = max(prior, key=lambda f: f["filed"])
    return cur["end"], annual[fy_end] + cur["val"] - p["val"]


def annual_history(facts, n_years=4) -> tuple[dict, dict]:
    """The last n fiscal years of each income/cash-flow item, in $ millions.

    Returns (history, sources). history[item] is a list aligned to
    history["years"] (oldest first); a year the company didn't report is None.
    sources[item] names the SEC tag used.
    """
    series, sources = {}, {}
    for item, tags in ANNUAL_TAGS.items():
        # Use the label whose data is most recent (companies switch labels
        # over time; an old label can have years of stale data). On a tie,
        # the earlier label in the list wins.
        best = None
        for tag in tags:
            s = _annual_series(facts, tag)
            if s and (best is None or max(s) > max(best[1])):
                best = (tag, s)
        if best:
            sources[item], series[item] = best
            if item in ("revenue", "ocf", "capex"):
                # Fill years the chosen label skips from the other labels, in
                # list order: companies switch labels mid-history (Dorian LPG
                # capex: PP&E to 2023, "other PP&E" from 2024; many revenue
                # labels changed with the 2018 revenue accounting rule).
                merged = dict(best[1])
                for tag in tags:
                    for y, v in (_annual_series(facts, tag) or {}).items():
                        merged.setdefault(y, v)
                series[item] = merged

    if "revenue" not in series:
        raise SECUnavailable("no annual revenue found in the SEC filings")
    years = sorted(series["revenue"])[-n_years:]
    history = {"years": years}
    for item in ANNUAL_TAGS:
        s = series.get(item, {})
        vals = [s.get(y) for y in years]
        if item == "capex":   # filings report capex as a positive payment
            vals = [None if v is None else -abs(v) for v in vals]
        if item in ("interest", "sbc"):
            # Costs; some companies tag them as negative numbers (Disney's
            # interest since 2021). Our formulas need them positive.
            vals = [None if v is None else abs(v) for v in vals]
        history[item] = [None if v is None else v / 1e6 for v in vals]
    return history, sources


def _latest_bs_date(facts) -> str:
    dates = [f["end"] for f in _facts_for(facts, "Assets") if "start" not in f]
    if not dates:
        raise SECUnavailable("no balance sheet found in the SEC filings")
    return max(dates)


def _at(facts, tags, on_date):
    """(value in $m, tag) for the first tag reported on exactly this date."""
    for tag in tags:
        hits = [f for f in _facts_for(facts, tag)
                if "start" not in f and f["end"] == on_date]
        if hits:
            latest = max(hits, key=lambda f: f["filed"])
            return latest["val"] / 1e6, tag
    return None, None


def balance_sheet(facts) -> tuple[dict, dict, str]:
    """Debt, cash and minority interest on the latest balance sheet date.

    Returns (values in $m, sources, date). A value that can't be found is
    None, so the caller can fall back and say so. Optional pieces (short-term
    borrowings, short-term investments, minority interest) count as 0 when
    the company doesn't report them: a company only tags what it has.
    """
    d = _latest_bs_date(facts)
    vals, src = {}, {}

    total, tag = _at(facts, DEBT_TOTAL_TAGS, d)
    if total is not None:
        vals["debt"], src["debt"] = total, tag
    else:
        long_, t1 = _at(facts, DEBT_LONG_TAGS, d)
        if long_ is None:
            vals["debt"], src["debt"] = None, None
        else:
            parts, used = long_, [t1]
            # LongTermDebt already includes the current portion.
            if t1 != "LongTermDebt":
                cur, t2 = _at(facts, DEBT_CURRENT_TAGS, d)
                if cur is not None:
                    parts += cur
                    used.append(t2)
            short, t3 = _at(facts, DEBT_SHORT_TAGS, d)
            if short is not None:
                parts += short
                used.append(t3)
            vals["debt"], src["debt"] = parts, " + ".join(used)

    total_cash, t = _at(facts, CASH_TOTAL_TAGS, d)
    cash, t1 = _at(facts, CASH_TAGS, d)
    if total_cash is not None:
        vals["cash"], src["cash"] = total_cash, t
    elif cash is None:
        vals["cash"], src["cash"] = None, None
    else:
        # A company may hold several kinds of short-term investment: add every
        # one that's reported (each label is a different line, not a repeat).
        total, used, seen = cash, [t1], set()
        for tag in SHORT_INVEST_TAGS:
            v, _ = _at(facts, [tag], d)
            # The same amount under two labels is one line tagged twice
            # (e.g. in a footnote), not two investments: count it once.
            if v and round(v, 1) not in seen:
                seen.add(round(v, 1))
                total += v
                used.append(tag)
        vals["cash"], src["cash"] = total, " + ".join(used)

    mi, t = _at(facts, MINORITY_TAGS, d)
    vals["minority"] = mi or 0.0
    src["minority"] = t or "none reported (0)"
    return vals, src, d


# A share count dated this long before the latest balance sheet is stale.
SHARES_STALE_DAYS = 120


def shares_outstanding(facts):
    """Current shares in millions, and where the number came from.

    Three places in the filings carry a share count, tried in this order:
      1. the cover page of the latest 10-Q/10-K (share classes added up, as
         Alphabet-style companies report one number per class);
      2. diluted weighted-average shares from the latest income statement;
      3. shares outstanding on the latest balance sheet.
    A count is used only if it is dated within SHARES_STALE_DAYS of the latest
    balance sheet. Without that rule, a company that stopped tagging its
    cover page (Nike in 2015, Visa in 2010) was valued on a share count from
    a decade ago. Returns (None, None) when no count is current, and the
    caller falls back to Yahoo. The source string ends with the as-of date,
    so the caller can apply stock splits since then.
    """
    try:
        bs_date = date.fromisoformat(_latest_bs_date(facts))
    except SECUnavailable:
        return None, None

    def current(end):
        return (bs_date - date.fromisoformat(end)).days <= SHARES_STALE_DAYS

    rows = _facts_for(facts, "EntityCommonStockSharesOutstanding", "dei")
    if rows:
        latest = max(f["end"] for f in rows)
        if current(latest):
            same = {}
            for f in rows:
                if f["end"] == latest:
                    same.setdefault(f["accn"], []).append(f)
            accn = max(same, key=lambda a: max(f["filed"] for f in same[a]))
            return sum(f["val"] for f in same[accn]) / 1e6, f"cover page {latest}"
    for tag, label in (("WeightedAverageNumberOfDilutedSharesOutstanding", "diluted weighted average"),
                       ("CommonStockSharesOutstanding", "balance sheet")):
        rows = [f for f in _facts_for(facts, tag) if f.get("val")]
        if rows:
            f = max(rows, key=lambda f: (f["end"], f["filed"]))
            if current(f["end"]):
                return f["val"] / 1e6, f"{label} {f['end']}"
    return None, None
