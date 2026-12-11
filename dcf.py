"""
dcf.py: a 10-year unlevered discounted cash flow (DCF) valuation for one stock.

Run from the G:\\SCREENER folder:
    .\\.venv\\Scripts\\python.exe dcf.py MPC

What a DCF says: a business is worth the cash it will generate in the future,
discounted back to today, because a dollar in five years is worth less than a
dollar now. The steps:

  1. History     4 years of revenue and cash flow from the SEC 10-K filings
                 (sec.py), the newest being the last 12 months when a 10-Q is
                 newer, with Yahoo only filling gaps; price and beta from Yahoo
  2. Free cash   unlevered FCF = operating cash flow - capital spending
                 + after-tax interest - stock-based compensation. "Unlevered" means the cash available to
                 ALL investors (lenders and shareholders) before debt payments.
  3. Project     revenue growth fades from its 3-year average to the terminal
                 rate over 10 years; FCF margin moves from its last-2-year
                 level halfway back to the all-history average
  4. Discount    at the WACC: the blended return lenders and shareholders demand
  5. Terminal    value of all cash flows after year 5 (Gordon growth formula)
  6. Bridge      enterprise value - debt + cash - minority interest
                 = equity value; divided by shares = value per share
  7. Reverse     the starting growth rate today's price implies, holding
                 everything else fixed: what the market is betting on

Python computes every number here AND writes an Excel model with live formulas
(dcf_excel.py). The two must agree; the test run checks that they do.
For research and learning only. Not investment advice.
"""

import json
import os
import sys
from dataclasses import dataclass, field, replace
from io import StringIO

import numpy as np
import pandas as pd
import requests
import yfinance as yf

import config
import sec


class DCFRefused(Exception):
    """Raised when a DCF can't be done honestly for this company."""


@dataclass
class Inputs:
    ticker: str
    name: str
    sector: str
    sub_industry: str
    rank: int | None
    years: list            # fiscal year-end dates, oldest first
    revenue: list          # $m, per year
    ocf: list              # operating cash flow, $m
    capex: list            # capital spending, $m (negative = cash out)
    interest: list         # interest expense, $m (positive)
    sbc: list              # stock-based compensation, $m (positive)
    tax_provision: list    # $m
    pretax_income: list    # $m
    price: float
    shares_m: float
    debt_m: float
    cash_m: float
    minority_m: float
    balance_sheet_date: str
    rf: float
    rf_source: str
    beta: float
    tax_rate: float
    cost_of_debt: float
    notes: list = field(default_factory=list)   # every assumption we had to make
    sources: dict = field(default_factory=dict)  # item -> where its number came from
    yahoo: dict = field(default_factory=dict)    # Yahoo's LTM figures, for comps
    ttm_end: str | None = None   # set when the last history column is trailing 12 months
    growth_from: int = 0         # history column growth is measured from (after a big acquisition)
    # Boom-and-bust check (see _cycle): long history, whether it's cyclical, why.
    cycle: dict = field(default_factory=lambda: {"cyclical": False})


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def risk_free_rate() -> tuple[float, str]:
    """10-year US Treasury yield: the return on a "riskless" 10-year investment.

    Yahoo's ^TNX quotes it in percent (5.08 = 5.08%). FRED is the backup.
    If both fail we stop rather than guess: the whole valuation is very
    sensitive to this number.
    """
    try:
        close = yf.Ticker("^TNX").history(period="10d")["Close"].dropna()
        if len(close):
            return float(close.iloc[-1]) / 100, f"Yahoo ^TNX close {close.index[-1]:%Y-%m-%d}"
    except Exception:
        pass
    try:
        r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        df = pd.read_csv(StringIO(r.text)).dropna()
        df = df[pd.to_numeric(df.iloc[:, 1], errors="coerce").notna()]
        return float(df.iloc[-1, 1]) / 100, f"FRED DGS10 {df.iloc[-1, 0]}"
    except Exception as err:
        raise DCFRefused(f"Could not get the 10-year Treasury yield ({err}).")


def _row(statement: pd.DataFrame, *names) -> pd.Series:
    """First row that exists among several possible yfinance labels."""
    for n in names:
        if n in statement.index:
            return statement.loc[n]
    return pd.Series(np.nan, index=statement.columns)


def get_inputs(ticker: str) -> Inputs:
    ticker = ticker.upper().replace(".", "-")

    t = yf.Ticker(ticker)
    info = t.info or {}
    if not (info.get("currentPrice") or info.get("regularMarketPrice")):
        raise DCFRefused(f"Yahoo has no price for {ticker}: check the ticker.")
    if info.get("quoteType") not in (None, "EQUITY"):
        raise DCFRefused(f"{ticker} is not a company's stock (Yahoo type: {info.get('quoteType')}).")
    if info.get("financialCurrency", "USD") != "USD":
        raise DCFRefused(
            f"{ticker} reports in {info['financialCurrency']}, not US dollars. Its "
            "statements, price and the US Treasury rate would be in different "
            "currencies; this model only handles US-dollar reporters.")
    m, rank = _profile(ticker, info)

    # Guardrail 1: banks and insurers.
    if m["is_financial"]:
        raise DCFRefused(
            f"{ticker} is a bank/insurer ({m['sub_industry']}). A DCF doesn't work "
            "here: for a bank, debt and deposits are raw material, not financing, "
            "so 'free cash flow' and 'enterprise value' have no clean meaning. "
            "Banks are valued with a dividend discount or excess-return model, "
            "or on price-to-book vs return on equity.")

    # Guardrail 1a: REITs. Their real investment is buying property, which
    # isn't in "capital spending", so free cash flow comes out far too high
    # (LTC Properties valued at 4x its price). REITs are valued on funds from
    # operations (FFO/AFFO) multiples or net asset value instead.
    if m["sector"] == "Real Estate" and "REIT" in str(m["sub_industry"]):
        raise DCFRefused(
            f"{ticker} is a REIT ({m['sub_industry']}). A DCF on its cash flow "
            "leaves out its main investment, buying property, so the value would "
            "be far too high. REITs are valued on price / AFFO (adjusted funds "
            "from operations) or net asset value.")

    # Guardrail 1b: automakers that are mostly a car-loan lender.
    if ticker in config.DCF_CAPTIVE_FINANCE:
        arm = config.DCF_CAPTIVE_FINANCE[ticker]
        raise DCFRefused(
            f"{ticker}'s balance sheet is dominated by {arm}, its car-loan arm. "
            "That debt is a lender's raw material, like a bank's deposits, but a "
            "DCF treats it as company debt, which drags the discount rate down "
            "to 3-4% and the value up by 10x or more. Value the car business on "
            "EV/EBIT and the finance arm on price-to-book separately instead.")

    notes, sources = [], {}
    if rank is None and m["source"] == "Yahoo":
        notes.append(f"{ticker} is outside the screener's universe: name, sector and "
                     f"industry from Yahoo ({m['sub_industry']}).")
    yahoo_hist, yahoo_bs, yahoo_bs_date = _yahoo_statements(t)

    # --- Statements: SEC filings first, Yahoo only to fill gaps -------------
    facts, tags = None, {}
    try:
        facts = sec.get_facts(ticker)
        # One extra year: the one the trailing-12-months column overlaps is
        # dropped below, and the model still wants 4 points of history.
        sec_hist, tags = sec.annual_history(facts, n_years=config.DCF_HISTORY_YEARS + 1)
        hist = pd.DataFrame({k: v for k, v in sec_hist.items() if k != "years"},
                            index=pd.to_datetime(sec_hist["years"]), dtype=float)
        for item in hist.columns:
            gaps = hist.index[hist[item].isna()]
            filled = 0
            for d in gaps:
                y = _nearest(yahoo_hist, d)
                if y is not None and pd.notna(yahoo_hist.at[y, item]):
                    hist.at[d, item] = yahoo_hist.at[y, item]
                    filled += 1
            if item in tags:
                sources[item] = f"SEC 10-K ({tags[item]})"
                if filled:
                    sources[item] += f"; Yahoo for {filled} missing year(s)"
            else:
                sources[item] = ("Yahoo (no matching SEC label)" if filled
                                 else "not reported")
            if filled:
                notes.append(f"{item}: {filled} year(s) missing in SEC filings, "
                             "filled from Yahoo.")
        bs_vals, bs_tags, bs_date = sec.balance_sheet(facts)
        sec_shares, shares_src = sec.shares_outstanding(facts)
    except sec.SECUnavailable as err:
        hint = ("" if os.environ.get("SEC_USER_AGENT") else
                " Outside the S&P 500 the SEC needs a contact email to look the company "
                "up: set SEC_USER_AGENT (see README).")
        notes.append(f"SEC data unavailable ({err}); every statement figure is from "
                     f"Yahoo.{hint}")
        hist = yahoo_hist
        sources = {item: "Yahoo" for item in hist.columns}
        bs_vals, bs_tags, bs_date = {}, {}, None
        sec_shares, shares_src = None, None

    # Balance sheet: SEC where found, Yahoo where not, labelled either way.
    balance = {}
    for item in ("debt", "cash", "minority"):
        if bs_vals.get(item) is not None:
            balance[item] = bs_vals[item]
            sources[item] = f"SEC {bs_date} ({bs_tags[item]})"
        else:
            balance[item] = yahoo_bs.get(item, 0.0)
            sources[item] = f"Yahoo {yahoo_bs_date}"
            if bs_date:
                notes.append(f"{item}: not found in SEC filings; used Yahoo.")
    debt, cash, minority = balance["debt"], balance["cash"], balance["minority"]
    sub = config.LISTED_SUBSIDIARIES.get(ticker)
    if sub:
        try:
            cap = yf.Ticker(sub["ticker"]).info.get("marketCap") or 0
        except Exception:
            cap = 0
        outside = sub["outside_share"] * cap / 1e6
        if outside > minority:
            notes.append(f"Minority interest: outside owners' {sub['outside_share']:.0%} of "
                         f"{sub['ticker']} (listed) at market value, ${outside:,.0f}m, not the "
                         f"${minority:,.0f}m book value.")
            minority = outside
            sources["minority"] = (f"Yahoo: {sub['outside_share']:.0%} of {sub['ticker']}'s "
                                   "market value (config.LISTED_SUBSIDIARIES)")
        elif not cap:
            notes.append(f"WARNING: no market value for {sub['ticker']}; minority interest "
                         "left at book value, which probably understates it.")
    latest_bs = bs_date or yahoo_bs_date
    notes += _cross_check(hist, balance, sources, yahoo_hist, yahoo_bs)

    # yfinance often adds a 5th, completely empty year. That isn't missing
    # data, it's no data, so drop it quietly. Partial years are reported.
    hist = hist.dropna(how="all")

    # Trailing twelve months: the latest 10-K can be up to a year old (a
    # December run of a calendar-year company misses Jan-Sep). International
    # Seaways' 2025 10-K showed $843M of revenue; the 12 months to Sep 2026
    # had $1,544M. So when a 10-Q is newer, add a TTM column and drop the
    # annual year it overlaps, so no month is counted twice.
    ttm_end = None
    if facts is not None:
        ttm_row, ttm_end, ttm_src, ttm_notes = _ttm_row(facts, tags, t)
        notes += ttm_notes
        if ttm_row is not None:
            keep = hist.index <= pd.Timestamp(ttm_end) - pd.Timedelta(days=355)
            dropped_fy = [d.strftime("%Y-%m-%d") for d in hist.index[~keep]]
            hist = pd.concat([hist[keep], pd.DataFrame(ttm_row, index=[pd.Timestamp(ttm_end)])])
            for item, src in ttm_src.items():
                sources[item] = f"{sources.get(item, '')}; TTM from {src}".lstrip("; ")
            notes.append(f"Latest column is the 12 months to {ttm_end} (last 10-K + 10-Q "
                         f"year to date - the same months a year earlier); fiscal year "
                         f"{', '.join(dropped_fy) or '-'} dropped because it overlaps.")
    hist = hist.iloc[-config.DCF_HISTORY_YEARS:]

    # Guardrail 2: need complete core data for at least 3 years.
    core = hist.dropna(subset=["revenue", "ocf", "capex"]).copy()
    dropped = len(hist) - len(core)
    if dropped:
        notes.append(f"{dropped} year(s) dropped for missing revenue/cash flow data.")

    # Interest is genuinely blank for some debt-free companies. Treat as 0, say so.
    if core["interest"].isna().all():
        notes.append("No interest expense reported; treated as 0.")
    elif core["interest"].isna().any():
        notes.append("Interest expense missing in some years; treated as 0 there.")
    core["interest"] = core["interest"].fillna(0)
    # Stock-based pay: blank means not reported, which for most companies
    # means it's tiny. Treat as 0, and say so.
    if "sbc" not in core:
        core["sbc"] = np.nan
    if core["sbc"].isna().all():
        notes.append("No stock-based compensation reported; treated as 0.")
    elif core["sbc"].isna().any():
        notes.append("Stock-based compensation missing in some years; treated as 0 there.")
    core["sbc"] = core["sbc"].fillna(0)
    if len(core) < 3:
        missing = [c for c in ["revenue", "ocf", "capex"] if hist[c].notna().sum() < 3]
        raise DCFRefused(f"Only {len(core)} complete year(s) of statements; need 3. "
                         f"Short on: {', '.join(missing) or 'overlapping years'}.")

    # Effective tax rate over all years combined (one bad year can't dominate).
    pre, tax = core["pretax_income"].sum(), core["tax_provision"].sum()
    tax_rate = tax / pre if pre > 0 else np.nan
    if not (0 <= tax_rate <= 0.40):
        notes.append(f"Effective tax rate unusable ({tax_rate:.1%}); "
                     f"used {config.FALLBACK_TAX_RATE:.0%} US federal rate.")
        tax_rate = config.FALLBACK_TAX_RATE

    cycle = _cycle(ticker, facts, m["sub_industry"], tax_rate, notes)

    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if sec_shares:
        shares, sources["shares"] = sec_shares, f"SEC {shares_src}"
        # The share count is as of the filing; the price is as of today. A
        # stock split in between (Sandisk split 8-for-1 after its last 10-Q)
        # would make every per-share number 8x wrong. Apply any splits since.
        cover_date = pd.Timestamp(shares_src.split()[-1])
        try:
            splits = t.splits
            splits.index = splits.index.tz_localize(None)
            later = splits[splits.index > cover_date]
        except Exception:
            later = pd.Series(dtype=float)
        if len(later):
            ratio = float(later.prod())
            shares *= ratio
            sources["shares"] += f" x {ratio:g} for split(s) since"
            notes.append(f"Share count adjusted x{ratio:g} for stock split(s) after "
                         f"the {cover_date:%Y-%m-%d} filing.")
        # Safety net: a big gap to Yahoo's current count means something
        # (a split, merger or big buyback) happened that we haven't caught.
        y_shares = (info.get("sharesOutstanding") or 0) / 1e6
        if y_shares and abs(shares / y_shares - 1) > 0.10:
            notes.append(f"SEC share count ({shares:,.0f}m) differs from Yahoo's current "
                         f"count ({y_shares:,.0f}m) by more than 10%; check for a "
                         "corporate action since the last filing.")
    else:
        shares = (info.get("sharesOutstanding") or 0) / 1e6
        sources["shares"] = "Yahoo"
    sources["price"] = sources["beta"] = "Yahoo"
    if not price or not shares:
        raise DCFRefused("No current price or share count for this stock.")

    beta = info.get("beta")
    if beta is None or not (0 < beta < 4):
        # Yahoo has no beta for recent listings (Sandisk, spun off Feb 2025).
        # Assuming 1.0 there called Sandisk worth double: its measured beta
        # is about 3, which raises the discount rate from 9% to 15%. So
        # measure it from the stock's own prices when there's enough history.
        measured, weeks = measure_beta(ticker)
        if measured is not None and 0 < measured < 6:
            notes.append(f"Yahoo has no usable beta ({beta}); measured {measured:.2f} from "
                         f"{weeks} weeks of the stock's own returns against "
                         f"{config.BENCHMARK} (Yahoo's would use 5 years of monthly returns).")
            beta, sources["beta"] = measured, f"measured, {weeks} weeks vs {config.BENCHMARK}"
        else:
            notes.append(f"WARNING: no usable beta from Yahoo ({beta}) and under "
                         f"{config.BETA_MIN_WEEKS} weeks of price history to measure one; "
                         "used 1.0 (market average). If the stock is more volatile than the "
                         "market, this overstates its value, possibly by a lot.")
            beta = 1.0

    # Use the industry's median beta, not the stock's own: one stock's beta
    # is noisy, an industry's median is not (industry_betas.py).
    ib = industry_beta(m["sub_industry"])
    if ib is not None:
        notes.append(f"Beta: {m['sub_industry']} median {ib[0]:.2f} ({ib[1]}), "
                     f"in place of the stock's own {beta:.2f}.")
        beta, sources["beta"] = ib[0], f"Industry median ({ib[1]}), industry_betas.py"

    latest_interest = float(core["interest"].iloc[-1])
    cost_of_debt = latest_interest / debt if debt > 0 else 0.0
    if debt > 0 and not (0.005 <= cost_of_debt <= 0.15):
        notes.append(f"Interest/debt gives an implausible cost of debt ({cost_of_debt:.1%}); "
                     "used the risk-free rate + 1.5% instead.")
        cost_of_debt = None   # filled in once rf is known

    rf, rf_source = risk_free_rate()
    if cost_of_debt is None:
        cost_of_debt = rf + 0.015

    growth_from = _after_acquisition(facts, core, notes)

    as_list = lambda s: [float(v) for v in s]
    return Inputs(
        ticker=ticker, name=m["name"], sector=m["sector"],
        sub_industry=m["sub_industry"], rank=rank,
        years=[d.strftime("%Y-%m-%d") for d in core.index],
        revenue=as_list(core["revenue"]), ocf=as_list(core["ocf"]),
        capex=as_list(core["capex"]), interest=as_list(core["interest"]),
        sbc=as_list(core["sbc"]),
        tax_provision=as_list(core["tax_provision"].fillna(0)),
        pretax_income=as_list(core["pretax_income"].fillna(0)),
        price=float(price), shares_m=float(shares),
        debt_m=float(debt), cash_m=float(cash), minority_m=float(minority),
        balance_sheet_date=str(latest_bs),
        rf=rf, rf_source=rf_source, beta=float(beta),
        tax_rate=float(tax_rate), cost_of_debt=float(cost_of_debt),
        notes=notes, sources=sources,
        yahoo={k: info.get(k) for k in YAHOO_COMPS_FIELDS},
        ttm_end=ttm_end if ttm_end and core.index[-1] == pd.Timestamp(ttm_end) else None,
        cycle=cycle, growth_from=growth_from,
    )


YAHOO_COMPS_FIELDS = ["ebitda", "trailingEps", "enterpriseValue", "marketCap",
                      "fiftyTwoWeekLow", "fiftyTwoWeekHigh", "industry", "industryKey",
                      "currentPrice", "regularMarketPrice"]

# Yahoo industries treated as banks/lenders/insurers for stocks outside the
# screener's universe (inside it, the screener's GICS rules in config.py win).
YAHOO_FINANCIAL_INDUSTRIES = {"Credit Services", "Mortgage Finance", "Capital Markets"}


def industry_beta(sub_industry: str) -> tuple[float, str] | None:
    """(median beta, basis) for a GICS sub-industry, from industry_betas.csv.
    None if the file is missing or the industry isn't in it (Yahoo names for
    stocks outside the S&P 1500): the stock's own beta is then used."""
    f = config.INDUSTRY_BETAS_FILE
    if not f.exists():
        return None
    t = pd.read_csv(f, index_col=0)
    if sub_industry not in t.index:
        return None
    row = t.loc[sub_industry]
    basis = (f"{int(row['stocks'])} stocks" if row["basis"] == "industry"
             else f"too few stocks, {row['sector']} sector median")
    return float(row["industry_beta"]), basis


def measure_beta(ticker: str) -> tuple[float | None, int]:
    """Beta from up to 5 years of weekly returns against the benchmark.

    Weekly rather than monthly because the stocks that need this are the
    recently listed ones: 2 years gives about 100 weekly returns but only 24
    monthly ones. Returns (beta, weeks used), or (None, weeks) when there are
    fewer than BETA_MIN_WEEKS returns, too few to measure anything.
    """
    try:
        px = yf.download([ticker, config.BENCHMARK], period="5y", interval="1wk",
                         auto_adjust=True, progress=False)["Close"]
        r = px[[ticker, config.BENCHMARK]].pct_change().dropna()
    except Exception:
        return None, 0
    if len(r) < config.BETA_MIN_WEEKS:
        return None, len(r)
    b = r[ticker].cov(r[config.BENCHMARK]) / r[config.BENCHMARK].var()
    return float(b), len(r)


def _profile(ticker: str, info: dict) -> tuple[dict, int | None]:
    """Name, sector, industry and bank flag: from the screener if the stock is
    in its universe (so the two agree), otherwise from Yahoo."""
    if config.METRICS_FILE.exists():
        metrics = pd.read_csv(config.METRICS_FILE, index_col=0)
        if ticker in metrics.index:
            row = metrics.loc[ticker]
            rank = None
            if config.SCORES_FILE.exists():
                scores = pd.read_csv(config.SCORES_FILE, index_col=0)
                if ticker in scores.index:
                    rank = int(scores.at[ticker, "rank"])
            return {"name": row["name"], "sector": row["sector"],
                    "sub_industry": row["sub_industry"],
                    "is_financial": bool(row["is_financial"]), "source": "screener"}, rank
    industry = info.get("industry") or "unknown industry"
    fin = (info.get("sector") == "Financial Services" and (
        (industry.startswith(("Banks", "Insurance")) and industry != "Insurance Brokers")
        or industry in YAHOO_FINANCIAL_INDUSTRIES))
    return {"name": info.get("longName") or info.get("shortName") or ticker,
            "sector": info.get("sector") or "unknown sector",
            "sub_industry": industry, "is_financial": fin, "source": "Yahoo"}, None


def _yahoo_statements(t):
    """Yahoo's version of the statements, in $ millions: the fallback.

    Returns (history indexed by fiscal year end, balance sheet dict, its date).
    """
    def safe(attr):
        try:
            df = getattr(t, attr)
            return df if df is not None else pd.DataFrame()
        except Exception:
            return pd.DataFrame()

    inc, cf = safe("income_stmt"), safe("cashflow")
    qbs = safe("quarterly_balance_sheet")
    bs = qbs if not qbs.empty else safe("balance_sheet")

    hist = pd.DataFrame({
        "revenue": _row(inc, "Total Revenue", "Operating Revenue"),
        "ocf": _row(cf, "Operating Cash Flow"),
        "capex": _row(cf, "Capital Expenditure"),
        "interest": _row(inc, "Interest Expense", "Interest Expense Non Operating"),
        "sbc": _row(cf, "Stock Based Compensation").abs(),
        "tax_provision": _row(inc, "Tax Provision"),
        "pretax_income": _row(inc, "Pretax Income"),
    }).sort_index() / 1e6    # oldest first, $ millions

    if bs.empty:
        return hist, {}, None
    def bs_val(*names):
        v = _row(bs, *names).iloc[0]
        return 0.0 if pd.isna(v) else float(v) / 1e6
    balance = {
        "debt": bs_val("Total Debt"),
        "cash": bs_val("Cash Cash Equivalents And Short Term Investments",
                       "Cash And Cash Equivalents"),
        "minority": bs_val("Minority Interest"),
    }
    return hist, balance, bs.columns[0].strftime("%Y-%m-%d")


CROSS_CHECK_GAP = 0.15   # flag SEC vs Yahoo differences bigger than 15%


def _cross_check(hist, balance, sources, yahoo_hist, yahoo_bs) -> list:
    """Compare SEC figures with Yahoo's and flag big disagreements.

    Neither source is automatically right: Yahoo counts operating leases as
    debt and sometimes adds extra lines to capex; the SEC data can hit the
    wrong label. A flag means "open the filing and check this line".
    """
    flags = []
    if hist.empty:
        return flags
    last = hist.index[-1]
    y = _nearest(yahoo_hist, last)
    pairs = []
    for item in ("revenue", "ocf", "capex"):
        if y is not None and str(sources.get(item, "")).startswith("SEC"):
            pairs.append((item, hist.at[last, item], yahoo_hist.at[y, item]))
    for item in ("debt", "cash"):
        if str(sources.get(item, "")).startswith("SEC"):
            pairs.append((item, balance[item], yahoo_bs.get(item)))
    for item, a, b in pairs:
        if a and b and pd.notna(a) and pd.notna(b) and abs(a / b - 1) > CROSS_CHECK_GAP:
            why = (" (Yahoo includes operating leases in debt; we don't, because "
                   "operating cash flow is already after rent)") if item == "debt" and a < b else ""
            flags.append(f"Cross-check: SEC {item} ${a:,.0f}m vs Yahoo ${b:,.0f}m "
                         f"({a / b - 1:+.0%}){why}. Worth checking in the filing.")
    return flags


YAHOO_QUARTER_ROWS = {"revenue": "Total Revenue", "ocf": "Operating Cash Flow",
                      "capex": "Capital Expenditure", "interest": "Interest Expense",
                      "sbc": "Stock Based Compensation", "tax_provision": "Tax Provision",
                      "pretax_income": "Pretax Income"}


def _ttm_row(facts, tags, t):
    """The trailing-twelve-months column, in $m with the model's signs.

    Each item comes from the SEC filings (sec.ttm_value) when they reach the
    same quarter end as revenue, otherwise from the sum of Yahoo's last four
    quarters ending then (International Seaways files ship purchases under a
    label the SEC lookup doesn't know). Revenue, operating cash flow and
    capex must all be found, or there is no TTM column at all: a column
    mixing this year's revenue with last year's cash flow would be worse than
    a column that is simply older.

    Returns (row or None, end date, {item: source}, notes).
    """
    rev = sec.ttm_value(facts, tags["revenue"]) if "revenue" in tags else None
    if rev is None:
        return None, None, {}, []
    end = rev[0]
    yq = {}
    try:
        yq = pd.concat([t.quarterly_income_stmt, t.quarterly_cashflow])
    except Exception:
        yq = pd.DataFrame()

    def from_yahoo(item):
        name = YAHOO_QUARTER_ROWS[item]
        if yq is None or len(yq) == 0 or name not in yq.index:
            return None
        s = yq.loc[name]
        s = s[~s.index.duplicated()].dropna().sort_index()
        s.index = pd.to_datetime(s.index)
        last4 = s.iloc[-4:]
        if len(last4) < 4 or abs((last4.index[-1] - pd.Timestamp(end)).days) > 10 \
                or (last4.index[-1] - last4.index[0]).days > 300:
            return None
        return float(last4.sum())

    row, src, notes = {}, {}, []
    for item in YAHOO_QUARTER_ROWS:
        v, where = None, None
        if item in tags:
            got = sec.ttm_value(facts, tags[item])
            if got is not None and abs((pd.Timestamp(got[0]) - pd.Timestamp(end)).days) <= 10:
                v, where = got[1], "SEC 10-K + 10-Q"
        if v is None:
            v = from_yahoo(item)
            where = "Yahoo quarterly" if v is not None else None
        if v is None:
            if item in ("revenue", "ocf", "capex"):
                return None, None, {}, [
                    f"No trailing-12-months {item} to {end} in the SEC filings or Yahoo; "
                    "the model uses the last full fiscal year only, which may be months old."]
            row[item] = np.nan
            continue
        v = v / 1e6
        if item == "capex":
            v = -abs(v)               # cash spent is negative in this model
        if item in ("interest", "sbc"):
            v = abs(v)
        row[item], src[item] = v, where
    return row, end, src, notes


def _yahoo_annual(ticker: str) -> dict:
    """Yahoo's last ~4 annual reports: {period end: {revenue, ocf, capex,
    sbc}} in $m, model signs. Cached for FUNDAMENTALS_MAX_AGE_DAYS. Used only
    to fill years the SEC's free data feed lacks, because the company files
    that line under its own custom label (Phillips 66 and Valero capex, APA
    revenue), which the feed leaves out."""
    path = config.ticker_file(config.CACHE_DIR / "yahoo_annual", ticker)
    if path.exists() and (pd.Timestamp.now() - pd.Timestamp(path.stat().st_mtime, unit="s")).days \
            < config.FUNDAMENTALS_MAX_AGE_DAYS:
        return json.loads(path.read_text())
    rows = {"revenue": ("financials", ["Total Revenue", "Operating Revenue"]),   # APA: only the second
            "ocf": ("cashflow", ["Operating Cash Flow"]),
            "capex": ("cashflow", ["Capital Expenditure"]),
            "sbc": ("cashflow", ["Stock Based Compensation"])}
    out = {}
    try:
        t = yf.Ticker(ticker)
        for item, (sheet, names) in rows.items():
            df = getattr(t, sheet)
            for row in (n for n in names if n in df.index):
                for d, v in df.loc[row].items():
                    if pd.notna(v):
                        out.setdefault(str(d)[:10], {}).setdefault(item, float(v) / 1e6)
    except Exception:
        return {}
    for v in out.values():
        if "capex" in v:
            v["capex"] = -abs(v["capex"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def _match(years: list, day: str) -> int | None:
    """Index of the SEC year whose period end is within a month of `day`."""
    for k, y in enumerate(years):
        if abs((pd.Timestamp(y) - pd.Timestamp(day)).days) <= 31:
            return k
    return None


def _fill_from_yahoo(h: dict | None, ticker: str) -> tuple[dict | None, str]:
    """Fill missing revenue/OCF/capex years from Yahoo. Where both sources
    report a year, Yahoo's capex is scaled by the median SEC/Yahoo ratio if
    they disagree by more than YAHOO_FILL_TOLERANCE (Yahoo counts only part
    of Valero's capex, about half). Returns (history, note)."""
    ya = _yahoo_annual(ticker)
    if not ya:
        return h, ""
    if h is None:   # nothing usable at SEC (APA's revenue): Yahoo's years alone
        h = {"years": [], **{c: [] for c in ("revenue", "ocf", "capex", "interest", "sbc")}}
    else:
        h = {c: list(v) for c, v in h.items() if isinstance(v, list)}
    ratio, filled = 1.0, []
    both = [(h["capex"][k], v["capex"]) for d, v in ya.items()
            if "capex" in v and (k := _match(h["years"], d)) is not None
            and h["capex"][k] is not None and v["capex"]]
    if both:
        rs = [a / b for a, b in both]
        if max(rs) / min(rs) > 1.5:          # no steady relationship: don't use Yahoo capex
            ya = {d: {i: x for i, x in v.items() if i != "capex"} for d, v in ya.items()}
        elif abs(float(np.median(rs)) - 1) > config.YAHOO_FILL_TOLERANCE:
            ratio = float(np.median(rs))
    for d, v in sorted(ya.items()):
        k = _match(h["years"], d)
        if k is None:
            if not all(i in v for i in ("revenue", "ocf", "capex")):
                continue
            for c in h:                      # every per-year list grows by one
                h[c].append(d if c == "years" else None)
            k = len(h["years"]) - 1
        for c in ("revenue", "ocf", "capex", "sbc"):
            if c in h and h[c][k] is None and c in v:
                h[c][k] = v[c] * (ratio if c == "capex" else 1.0)
                filled.append(f"{c} {d[:4]}")
    order = sorted(range(len(h["years"])), key=lambda k: h["years"][k])
    h = {c: [h[c][k] for k in order] for c in h}
    note = ("Yahoo filled: " + ", ".join(filled)
            + (f" (capex scaled x{ratio:.2f} to match SEC)" if ratio != 1.0 else "")) if filled else ""
    return h, note


def _long_history(facts, ticker: str | None = None) -> dict | None:
    """Up to CYCLE_YEARS of complete 10-K years: revenue, OCF, capex, interest,
    stock pay ($m, model signs). With a ticker, years the SEC feed lacks are
    filled from Yahoo (_fill_from_yahoo) and the result carries a "note".
    None if there's no data."""
    try:
        h, _ = sec.annual_history(facts, n_years=config.CYCLE_YEARS)
    except sec.SECUnavailable:
        h = None
    note = ""
    if ticker:
        h, note = _fill_from_yahoo(h, ticker)
    if h is None:
        return None
    keep = [k for k in range(len(h["years"]))
            if all(h[c][k] is not None for c in ("revenue", "ocf", "capex"))
            and h["revenue"][k] > 0]
    return {"years": [h["years"][k] for k in keep],
            **{c: [h[c][k] or 0.0 for k in keep]
               for c in ("revenue", "ocf", "capex", "interest", "sbc")},
            "note": note}


def _fcf_list(h: dict, tax_rate: float) -> list:
    """Unlevered FCF per year, the same formula as unlevered_fcf()."""
    return [o + c + r * (1 - tax_rate) - s
            for o, c, r, s in zip(h["ocf"], h["capex"], h["interest"], h["sbc"])]


def _normal_margin(h: dict, tax_rate: float) -> float:
    """A full cycle's typical margin: each year's FCF margin counted equally,
    with the single best and worst years dropped (a trimmed average).

    Not total FCF / total revenue: revenue is biggest in the boom, so boom
    years would outweigh the busts (Micron 19.6% that way vs about 8% with
    each year equal). Dropping the extremes keeps one freak year, like a
    shipper's 2023 or a memory maker's 2023 loss, from setting the answer.
    Excel: (SUM - MAX - MIN) / (COUNT - 2) on the Cycle sheet's margin row."""
    m = [f / r for f, r in zip(_fcf_list(h, tax_rate), h["revenue"])]
    return (sum(m) - max(m) - min(m)) / (len(m) - 2)


def _span(h: dict) -> list:
    """Years from the first history year to each year, rounded to 2 decimals
    (the Cycle sheet types the same numbers)."""
    first = pd.Timestamp(h["years"][0])
    return [round((pd.Timestamp(y) - first).days / 365.25, 2) for y in h["years"]]


def _trend(h: dict, t: float) -> float:
    """Sales on the trend line through the history, at t years after its
    first year. Least squares on log sales: Excel's GROWTH() does the same."""
    slope, icpt = np.polyfit(_span(h), np.log(h["revenue"]), 1)
    return float(np.exp(icpt + slope * t))


def _trend_growth(h: dict) -> float:
    """Yearly growth along the sales trend line (Excel: LOGEST() - 1)."""
    slope, _ = np.polyfit(_span(h), np.log(h["revenue"]), 1)
    return float(np.exp(slope) - 1)


def _had_bust(h: dict, tax_rate: float) -> bool:
    """A real cycle: some year above the normal margin, followed later by a
    year below it. A company that went from losses to steadily higher
    profits (Halozyme) swings a lot too, but that is improvement, not a
    boom waiting to bust, so the swing test alone doesn't count it."""
    m = [f / r for f, r in zip(_fcf_list(h, tax_rate), h["revenue"])]
    normal = _normal_margin(h, tax_rate)
    first_above = next((k for k, x in enumerate(m) if x > normal), None)
    if first_above is None:
        return False
    # The bust must be recent: Halozyme's 2018-19 losses after a one-off 2017
    # payment were followed by six steady years of 34-63% margins.
    recent = len(m) - config.CYCLE_RECENT_BUST_YEARS
    return any(x < normal for k, x in enumerate(m) if k > first_above and k >= recent)


def _swing(h: dict, tax_rate: float) -> float | None:
    """How much the yearly FCF margin swings: standard deviation / |average|."""
    m = pd.Series(_fcf_list(h, tax_rate)) / pd.Series(h["revenue"])
    if len(m) < config.CYCLE_MIN_SWING_YEARS or m.mean() == 0:
        return None
    return float(m.std() / abs(m.mean()))


def _cycle(ticker, facts, sub_industry, tax_rate, notes) -> dict:
    """Is this a boom-and-bust company, and what is its 'normal' margin?

    Cyclical if its industry is in CYCLICAL_SUB_INDUSTRIES or its margin
    swings by CYCLE_SWING or more. The normal margin is then the average over
    its own long history (needs CYCLE_MIN_YEARS), or failing that the median
    of CYCLE_PEERS' long-run margins. Without either, it stays on the usual
    method with a warning.
    """
    h = _long_history(facts, ticker)
    swing = _swing(h, tax_rate) if h else None
    reasons = []
    if sub_industry in config.CYCLICAL_SUB_INDUSTRIES:
        reasons.append(f"industry ({sub_industry})")
    if ticker in config.CYCLICAL_TICKERS:
        reasons.append(f"listed in CYCLICAL_TICKERS ({config.CYCLICAL_TICKERS[ticker]})")
    if swing is not None and swing >= config.CYCLE_SWING and _had_bust(h, tax_rate):
        reasons.append(f"its free-cash margin swings a lot ({swing:.1f}x its average, "
                       f"over {len(h['years'])} years)")
    out = {"cyclical": False, "swing": swing, "history": h, "peers": None,
           "why": " and ".join(reasons)}
    if not reasons:
        return out
    if h and len(h["years"]) >= config.CYCLE_MIN_YEARS:
        out["cyclical"] = True
        return out
    peers = {}
    for p in config.CYCLE_PEERS.get(ticker, []):
        try:
            ph = _long_history(sec.get_facts(p), p)
        except sec.SECUnavailable:
            ph = None
        if ph and len(ph["years"]) >= config.CYCLE_MIN_YEARS:
            # Peer FCF uses this company's tax rate: close enough for an
            # average margin, and it keeps the Excel check simple.
            peers[p] = {"margin": _normal_margin(ph, tax_rate),
                        # Latest sales / trend: how far above normal it is now.
                        "vs_trend": ph["revenue"][-1] / _trend(ph, _span(ph)[-1]),
                        "trend_growth": _trend_growth(ph),
                        "years": f"{ph['years'][0][:4]}-{ph['years'][-1][:4]}"}
    if peers:
        out["cyclical"], out["peers"] = True, peers
        notes.append(f"Boom-and-bust business, but only {len(h['years']) if h else 0} "
                     f"years of its own history: the normal margin is the median of "
                     f"{', '.join(peers)}'s long-run margins.")
    else:
        notes.append(f"WARNING: looks like a boom-and-bust business ({out['why']}) but "
                     f"has under {config.CYCLE_MIN_YEARS} years of history and no peers "
                     "listed in CYCLE_PEERS, so the value assumes today's margins "
                     "mostly last. Treat it as an upper bound.")
    return out


def _nearest(df: pd.DataFrame, when, tolerance_days=10):
    """The row label in df closest to date `when`, if within a few days.

    Yahoo and the SEC sometimes date the same fiscal year a day or two apart
    (52/53-week years), so exact matching would miss real matches.
    """
    if df.empty:
        return None
    gaps = abs(df.index - when)
    i = gaps.argmin()
    return df.index[i] if gaps[i] <= pd.Timedelta(days=tolerance_days) else None


# ---------------------------------------------------------------------------
# Model (dcf_excel.py writes the SAME math as Excel formulas)
# ---------------------------------------------------------------------------
def unlevered_fcf(i: Inputs) -> list:
    """OCF already has interest taken out; add it back (after tax) so the cash
    flow belongs to lenders AND shareholders. Capex is negative.

    Stock-based compensation is subtracted. Operating cash flow adds it back
    because no cash left the company, but employees were still paid: in new
    shares, which shrink every existing shareholder's slice. Treating it as a
    real cost is the honest version (it can be 10-20% of a tech company's
    cash flow), and it means the share count doesn't also need a dilution
    adjustment."""
    return [o + c + r * (1 - i.tax_rate) - s
            for o, c, r, s in zip(i.ocf, i.capex, i.interest, i.sbc)]


def _after_acquisition(facts, core: pd.DataFrame, notes: list) -> int:
    """History column to measure growth from: the year of the latest big
    acquisition (cash paid >= ACQUISITION_SHARE of the year before's sales),
    so a bought company's sales don't count as growth. Hilton Grand Vacations
    paid $1.4bn for Bluegreen in 2024, 36% of its 2023 sales. 0 (the first
    column) when there's no big deal, no SEC data, or too little time after
    it. Only as good as the SEC tag: many companies don't report it."""
    if facts is None:
        return 0
    acq = sec._annual_series(facts, "PaymentsToAcquireBusinessesNetOfCashAcquired")
    ends = list(core.index)
    pick = 0
    for k in range(1, len(ends)):
        paid = next((v for e, v in acq.items()
                     if abs((pd.Timestamp(e) - ends[k]).days) <= 10), 0) / 1e6
        if paid >= config.ACQUISITION_SHARE * core["revenue"].iloc[k - 1]:
            pick = k
    if not pick:
        return 0
    years_after = (ends[-1] - ends[pick]).days / 365.25
    if years_after < config.ACQUISITION_MIN_YEARS:
        notes.append(f"A big acquisition in the year to {ends[pick]:%Y-%m-%d}, but too "
                     "little history since to measure growth without it: starting growth "
                     "includes the bought company's sales and is probably too high.")
        return 0
    notes.append(f"Big acquisition in the year to {ends[pick]:%Y-%m-%d} (at least "
                 f"{config.ACQUISITION_SHARE:.0%} of the prior year's sales): starting "
                 "growth is measured from that year, so bought sales don't count as growth.")
    return pick


def growth_span(i: Inputs) -> float:
    """Years between the first and last history points. Whole years between
    fiscal year ends; with a trailing-12-months column, the gap from the last
    fiscal year end to it counts at its real length (Dec 2024 to Sep 2026 is
    1.75 years, not 1). Rounded to 2 decimals so Excel uses the same number."""
    n = len(i.revenue) - 1 - i.growth_from
    if i.ttm_end:
        gap = (pd.Timestamp(i.years[-1]) - pd.Timestamp(i.years[-2])).days / 365.25
        n = (n - 1) + gap
    return round(n, 2)


def is_cyclical(i: Inputs) -> bool:
    return bool(i.cycle.get("cyclical"))


def _own_cycle(i: Inputs) -> bool:
    """Cyclical, with a normal margin from its own long history (not peers)."""
    return is_cyclical(i) and not i.cycle.get("peers")


def cycle_growth_span(i: Inputs) -> float:
    """Years from the first long-history year to the latest point."""
    first = pd.Timestamp(i.cycle["history"]["years"][0])
    return round((pd.Timestamp(i.years[-1]) - first).days / 365.25, 2)


def start_growth(i: Inputs) -> float:
    """Average yearly revenue growth over the history (compound), capped.

    For a cyclical company with its own long history, the lower of that and
    the average over the whole cycle (up to 10 years): the last 3 years can be
    all boom, and the long span can include an acquisition (Marathon bought
    Andeavor in late 2018, which reads as 9.6% a year of 'growth')."""
    n = growth_span(i)
    cagr = (i.revenue[-1] / i.revenue[i.growth_from]) ** (1 / n) - 1
    if _own_cycle(i):
        long = (i.revenue[-1] / i.cycle["history"]["revenue"][0]) ** (1 / cycle_growth_span(i)) - 1
        cagr = min(cagr, long, _trend_growth(i.cycle["history"]))
    elif is_cyclical(i):
        cagr = min(cagr, float(np.median([p["trend_growth"] for p in i.cycle["peers"].values()])))
    return max(config.MIN_START_GROWTH, min(config.MAX_START_GROWTH, cagr))


def fcf_margin(i: Inputs) -> float:
    """Long-run margin: total FCF / total revenue across all years.

    Averaging over the whole history matters most for cyclical companies: a
    refiner or chipmaker at peak margins would otherwise be valued as if the
    peak lasted forever. For a cyclical company the average runs over the
    long history (up to 10 years, best and worst years dropped, each year
    counted equally: see _normal_margin), or is the peers' median (see _cycle).
    """
    if is_cyclical(i):
        if i.cycle.get("peers"):
            return float(np.median([p["margin"] for p in i.cycle["peers"].values()]))
        return _normal_margin(i.cycle["history"], i.tax_rate)
    return sum(unlevered_fcf(i)) / sum(i.revenue)


def recent_margin(i: Inputs) -> float:
    """FCF / revenue over the last RECENT_MARGIN_YEARS years: where it is now."""
    k = config.RECENT_MARGIN_YEARS
    return sum(unlevered_fcf(i)[-k:]) / sum(i.revenue[-k:])


def terminal_margin(i: Inputs) -> float:
    """The margin reached in the final year, and carried forever after.

    Recent margin moved MARGIN_REVERSION of the way back to the long-run one.
    """
    m0, m_long = recent_margin(i), fcf_margin(i)
    return m0 + (m_long - m0) * margin_reversion(i)


def trend_sales(i: Inputs) -> float | None:
    """Own-history cyclicals: sales on the trend line at the latest point."""
    return _trend(i.cycle["history"], cycle_growth_span(i)) if _own_cycle(i) else None


def sales_level(i: Inputs) -> float:
    """Normal sales / latest sales: where revenue settles once the boom (or
    bust) passes, as a multiple of today's. 1.0 for steady businesses.
    Peers' case: the inverse of the peers' median latest-sales-vs-trend."""
    if not is_cyclical(i):
        return 1.0
    if i.cycle.get("peers"):
        return 1 / float(np.median([p["vs_trend"] for p in i.cycle["peers"].values()]))
    return trend_sales(i) / i.revenue[-1]


def margin_reversion(i: Inputs) -> float:
    """Share of the gap to the normal margin closed: all of it for cyclicals."""
    return 1.0 if is_cyclical(i) else config.MARGIN_REVERSION


def reversion_years(i: Inputs) -> int:
    """Years until the terminal margin is reached: fast for cyclicals (a boom
    rarely outlasts a few years), the whole projection otherwise."""
    return config.CYCLE_REVERSION_YEARS if is_cyclical(i) else config.DCF_YEARS - 1


def adjusted_beta(i: Inputs) -> float:
    """Blume adjustment: pull the measured (raw) beta toward 1.0.

    A beta measured on the last 5 years of prices is a noisy estimate, and
    betas drift toward the market average over time. Bloomberg reports
    0.67 x raw + 0.33 x 1.0 by default; banks use that number.
    """
    w = config.BETA_RAW_WEIGHT
    return w * raw_beta(i) + (1 - w) * 1.0


def raw_beta(i: Inputs) -> float:
    """Measured beta, raised to CYCLE_MIN_BETA for boom-and-bust businesses:
    calm recent prices don't make a refiner safer than the market."""
    return max(i.beta, config.CYCLE_MIN_BETA) if is_cyclical(i) else i.beta


def wacc_parts(i: Inputs) -> dict:
    cost_equity = i.rf + adjusted_beta(i) * config.EQUITY_RISK_PREMIUM   # CAPM
    after_tax_debt = i.cost_of_debt * (1 - i.tax_rate)  # interest is tax-deductible
    mcap = i.price * i.shares_m
    w_e = mcap / (mcap + i.debt_m)
    wacc = w_e * cost_equity + (1 - w_e) * after_tax_debt
    return {"cost_equity": cost_equity, "after_tax_debt": after_tax_debt,
            "market_cap": mcap, "weight_equity": w_e, "wacc": wacc}


def project(i: Inputs, g_terminal: float, g0: float | None = None,
            scenario: str = "Base") -> pd.DataFrame:
    """Years 1-N: growth fades in a straight line from the start rate to the
    terminal rate, so year 1 = recent growth and year N = long-run growth.
    The FCF margin moves the same way, from the recent margin to the terminal
    margin. The scenario (config.SCENARIOS) shifts the starting growth and
    scales the terminal margin. g0 overrides the starting growth (the reverse
    DCF uses this)."""
    n, sc = config.DCF_YEARS, config.SCENARIOS[scenario]
    g0 = start_growth(i) + sc["growth_shift"] if g0 is None else g0
    m0, m_end = recent_margin(i), terminal_margin(i) * sc["margin_scale"]
    rows, rev, lvl = [], i.revenue[-1], sales_level(i)
    for year in range(1, n + 1):
        step = (year - 1) / (n - 1)
        g = g0 + (g_terminal - g0) * step
        settle = min(1.0, (year - 1) / reversion_years(i))
        margin = m0 + (m_end - m0) * settle
        rev = rev * (1 + g)
        # Cyclicals: sales move to their normal level on the same clock as
        # the margin (lvl = 1 otherwise, so nothing changes).
        sales = rev * (1 + (lvl - 1) * settle)
        rows.append({"year": year, "growth": g, "revenue": sales,
                     "margin": margin, "fcf": sales * margin})
    return pd.DataFrame(rows)


IMPLIED_GROWTH_RANGE = (-0.30, 0.60)   # search range for the reverse DCF


def implied_growth(i: Inputs, wacc: float, g: float,
                   scenario: str = "Base") -> float | None:
    """Reverse DCF: the starting revenue growth that makes value = price.

    Everything else (margins, WACC, terminal growth, the fade) is held fixed.
    Value rises with growth, so a simple halving search finds it. None if even
    -30% or +60% a year can't reach the price: the gap is then about margins
    or the balance sheet, not growth, and a number would mislead.
    """
    lo, hi = IMPLIED_GROWTH_RANGE
    f = lambda g0: value_per_share(i, project(i, g, g0, scenario), wacc, g) - i.price
    if np.isnan(f(lo)) or f(lo) > 0 or f(hi) < 0:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
    return (lo + hi) / 2


def value_per_share(i: Inputs, proj: pd.DataFrame, wacc: float, g: float) -> float:
    """Discount the projected FCF and the terminal value, then bridge to equity.

    The sensitivity table calls this with other WACC/g pairs while holding the
    projected cash flows fixed, which is the standard banking convention.
    """
    if wacc <= g:
        return np.nan
    n, h = config.DCF_YEARS, config.DISCOUNT_SHIFT
    pv_fcf = sum(f / (1 + wacc) ** (y - h) for f, y in zip(proj["fcf"], proj["year"]))
    tv = proj["fcf"].iloc[-1] * (1 + g) / (wacc - g)
    ev = pv_fcf + tv / (1 + wacc) ** (n - h)
    equity = ev - i.debt_m + i.cash_m - i.minority_m
    return equity / i.shares_m


def run_dcf(i: Inputs, scenario: str = "Base") -> dict:
    g = config.TERMINAL_GROWTH
    sc = config.SCENARIOS[scenario]
    margin, m_end = fcf_margin(i), terminal_margin(i)

    # Guardrail 3: a company that burns cash on average can't be valued by
    # discounting its cash flows; the answer would be negative and meaningless.
    if margin <= 0 or m_end <= 0:
        raise DCFRefused(
            f"{i.ticker}'s free cash flow is negative on average or heading there "
            f"(all-year margin {margin:.1%}, terminal margin {m_end:.1%}). A DCF "
            "would just say 'worth less than nothing'. Value it on revenue or a "
            "turnaround case instead.")

    w = wacc_parts(i)
    warnings = list(i.notes)
    # Guardrail 4: terminal value explodes as WACC approaches g.
    if w["wacc"] - g < config.MIN_WACC_GROWTH_GAP:
        warnings.append(
            f"WACC ({w['wacc']:.1%}) is within {config.MIN_WACC_GROWTH_GAP:.0%} of "
            f"terminal growth ({g:.1%}); the terminal value is unreliable.")

    if 1 - w["weight_equity"] > config.DCF_HIGH_DEBT_WEIGHT:
        warnings.append(
            f"Debt is {1 - w['weight_equity']:.0%} of the capital structure, so the "
            f"WACC ({w['wacc']:.1%}) is mostly the cost of debt. Check that the debt "
            "is really corporate borrowing, not a lending arm's.")

    # An investment surge (Microsoft's AI data centres: capital spending from
    # $28bn to $136bn a year) shrinks today's free cash flow, and the model
    # carries the low margin forward as if the spending never paid off.
    if len(i.capex) >= 3 and i.capex[-3] and i.capex[-1] / i.capex[-3] >= config.CAPEX_SURGE:
        warnings.append(
            f"Capital spending is {i.capex[-1] / i.capex[-3]:.1f}x what it was two periods "
            "ago. If that is investment for growth, today's free cash flow understates "
            "the business, and so does this value.")

    proj = project(i, g, scenario=scenario)
    n = config.DCF_YEARS
    h = config.DISCOUNT_SHIFT     # mid-year convention
    pv = [f / (1 + w["wacc"]) ** (y - h) for f, y in zip(proj["fcf"], proj["year"])]
    tv = proj["fcf"].iloc[-1] * (1 + g) / (w["wacc"] - g)
    pv_tv = tv / (1 + w["wacc"]) ** (n - h)
    ev = sum(pv) + pv_tv
    equity = ev - i.debt_m + i.cash_m - i.minority_m
    per_share = equity / i.shares_m

    if pv_tv / ev > 0.85:
        warnings.append(f"Terminal value is {pv_tv / ev:.0%} of enterprise value: "
                        f"the answer rests mostly on what happens after year {n}.")

    waccs = [w["wacc"] + k * config.SENS_WACC_STEP for k in (-2, -1, 0, 1, 2)]
    gs = [g + k * config.SENS_GROWTH_STEP for k in (-2, -1, 0, 1, 2)]
    sens = pd.DataFrame([[value_per_share(i, proj, ww, gg) for gg in gs] for ww in waccs],
                        index=waccs, columns=gs)

    return {"wacc": w, "projection": proj, "pv_fcf": sum(pv), "tv": tv,
            "pv_tv": pv_tv, "ev": ev, "equity": equity, "per_share": per_share,
            "upside": per_share / i.price - 1, "tv_share": pv_tv / ev,
            "scenario": scenario,
            "start_growth": start_growth(i) + sc["growth_shift"], "fcf_margin": margin,
            "growth_span": growth_span(i),
            "cycle_growth_span": cycle_growth_span(i) if _own_cycle(i) else None,
            "cyclical": is_cyclical(i), "margin_reversion": margin_reversion(i),
            "reversion_years": reversion_years(i),
            "sales_level": sales_level(i), "trend_sales": trend_sales(i),
            # What it's worth if today's margins mostly last (the usual method).
            "boom_per_share": (value_per_share(
                replace(i, cycle={"cyclical": False}),
                project(replace(i, cycle={"cyclical": False}), g, scenario=scenario),
                w["wacc"], g) if is_cyclical(i) else None),
            "recent_margin": recent_margin(i),
            "terminal_margin": m_end * sc["margin_scale"],
            "implied_growth": implied_growth(i, w["wacc"], g, scenario),
            # Value per share under every scenario, same WACC and terminal growth.
            "scenarios": {name: value_per_share(i, project(i, g, scenario=name),
                                                w["wacc"], g)
                          for name in config.SCENARIOS},
            "hist_fcf": unlevered_fcf(i), "sensitivity": sens, "warnings": warnings}


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def print_summary(i: Inputs, r: dict):
    w = r["wacc"]
    rank = f"screener rank {i.rank}" if i.rank else "not ranked by the screener"
    print(f"\nDCF: {i.ticker}  {i.name}  ({i.sector}; {rank})")
    print("All $ figures in millions except per-share. For research and learning only.\n")
    span = (f"{i.years[0][:4]} to 12m ending {i.years[-1][:7]}" if i.ttm_end
            else f"{i.years[0][:4]}-{i.years[-1][:4]}")
    print(f"History ({span}): revenue "
          f"${i.revenue[0]:,.0f} -> ${i.revenue[-1]:,.0f}; "
          f"unlevered FCF {', '.join(f'${f:,.0f}' for f in r['hist_fcf'])}")
    basis = (f"lowest of the {r['growth_span']:g}-yr and {r['cycle_growth_span']:g}-yr "
             "averages and the sales trend line" if r["cycle_growth_span"] else
             f"lower of the {r['growth_span']:g}-yr average and peers' sales trend"
             if r["cyclical"] else f"{r['growth_span']:g}-yr average")
    print(f"  Starting growth {r['start_growth']:+.1%} ({basis}, capped) fading "
          f"to {config.TERMINAL_GROWTH:.1%} over {config.DCF_YEARS} years")
    if r["cyclical"]:
        c = i.cycle
        src = (f"median of {', '.join(f'{p} {v['margin']:.1%} ({v['years']})' for p, v in c['peers'].items())}"
               if c.get("peers") else
               f"{c['history']['years'][0][:4]}-{c['history']['years'][-1][:4]} typical year, "
               "best and worst dropped")
        print(f"  BOOM-AND-BUST: {c['why']}. Valued at a normal margin, not today's.")
        print(f"  FCF margin {r['recent_margin']:.1%} (last {config.RECENT_MARGIN_YEARS} yrs) "
              f"moving to the normal {r['terminal_margin']:.1%} within "
              f"{r['reversion_years']} years ({src})")
        lvl_src = ("peers' median distance from their sales trend" if c.get("peers") else
                   f"trend line through {c['history']['years'][0][:4]}-"
                   f"{c['history']['years'][-1][:4]} sales: ${r['trend_sales']:,.0f}")
        print(f"  Sales move to {r['sales_level']:.0%} of today's level within "
              f"{r['reversion_years']} years ({lvl_src})")
        if i.beta < config.CYCLE_MIN_BETA:
            print(f"  Raw beta {i.beta:.2f} raised to {config.CYCLE_MIN_BETA:.2f}: "
                  "a boom-and-bust business is at least as risky as the market")
    else:
        print(f"  FCF margin {r['recent_margin']:.1%} (last {config.RECENT_MARGIN_YEARS} yrs) "
              f"moving to {r['terminal_margin']:.1%} ({config.MARGIN_REVERSION:.0%} of the way "
              f"back to the {r['fcf_margin']:.1%} all-year average)")
    print(f"WACC {w['wacc']:.2%} = {w['weight_equity']:.0%} equity at "
          f"{w['cost_equity']:.2%} + {1 - w['weight_equity']:.0%} debt at "
          f"{w['after_tax_debt']:.2%} after tax")
    print(f"  Cost of equity = {i.rf:.2%} Treasury + {adjusted_beta(i):.2f} adjusted beta "
          f"(raw {raw_beta(i):.2f}) x {config.EQUITY_RISK_PREMIUM:.1%} premium")
    print(f"\nEnterprise value   ${r['ev']:>12,.0f}   (terminal value = {r['tv_share']:.0%} of it)")
    print(f"- Debt             ${i.debt_m:>12,.0f}")
    print(f"+ Cash             ${i.cash_m:>12,.0f}")
    print(f"- Minority int.    ${i.minority_m:>12,.0f}")
    print(f"= Equity value     ${r['equity']:>12,.0f}")
    print(f"\nValue per share  ${r['per_share']:,.2f}   vs price ${i.price:,.2f}   "
          f"-> {r['upside']:+.0%}")
    if r["boom_per_share"] is not None:
        b = r["boom_per_share"]
        print(f"  If today's margins mostly last (the usual method): ${b:,.2f} "
              f"({b / i.price - 1:+.0%}). The value above assumes a normal cycle.")
    print("Scenarios (value per share): " + "   ".join(
        f"{k} ${v:,.2f} ({v / i.price - 1:+.0%})" for k, v in r["scenarios"].items())
        + f"   [bear/bull = growth {config.SCENARIOS['Bear']['growth_shift']:+.0%} pts, "
          f"terminal margin x{config.SCENARIOS['Bear']['margin_scale']:g}; and the reverse]")
    ig = r["implied_growth"]
    print("Reverse DCF: today's price implies starting growth of "
          + (f"{ig:+.1%} a year (model uses {r['start_growth']:+.1%})" if ig is not None
             else "outside -30% to +60%: the gap is margins or the balance sheet, not growth"))

    s = r["sensitivity"]
    print("\nSensitivity: value per share (rows = WACC, columns = terminal growth)")
    print("          " + "".join(f"{g:>10.1%}" for g in s.columns))
    for wv, row in s.iterrows():
        print(f"{wv:>9.1%} " + "".join(
            f"{'n/a':>10}" if pd.isna(v) else f"{v:>10,.0f}" for v in row))
    if r["warnings"]:
        print("\nAssumptions and warnings:")
        for x in r["warnings"]:
            print(f"  - {x}")


def main(ticker: str, peers: list | None = None):
    try:
        inputs = get_inputs(ticker)
        result = run_dcf(inputs)
    except DCFRefused as err:
        print(f"\nNo DCF for {ticker.upper()}: {err}")
        return None
    print_summary(inputs, result)

    # Write the call to the prediction log, so tracker.py can later check it.
    import tracker
    try:
        tracker.log_dcf(inputs, result)
        print(f"\nLogged to {config.DCF_LOG.name} (run tracker.py to see past calls).")
    except PermissionError:
        print(f"\nCould not log the call: close {config.DCF_LOG.name} and re-run.")

    # Comps and the football field are extras: if they fail, the DCF stands.
    import comps
    import football
    c = None
    try:
        found, how = comps.find_peers(inputs.ticker, inputs.yahoo.get("industryKey"),
                                      inputs.yahoo.get("marketCap") or 1, peers)
        c = comps.run_comps(inputs, found, how)
        comps.print_comps(c)
    except comps.CompsUnavailable as err:
        print(f"\nNo comps: {err}")
    ff_rows, png = football.make(inputs, result, c)
    print(f"\nFootball field chart saved: {png}")

    from dcf_excel import write_dcf_workbook   # imported here: only needed on success
    try:
        path = write_dcf_workbook(inputs, result, c, ff_rows, png)
        print(f"Excel model saved: {path}")
    except PermissionError:
        print("\nCould not save the Excel model: close it in Excel and re-run.")
    return inputs, result, c


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        print(r"Usage: .\.venv\Scripts\python.exe dcf.py TICKER [PEER1,PEER2,...]")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2].split(",") if len(sys.argv) == 3 else None)
