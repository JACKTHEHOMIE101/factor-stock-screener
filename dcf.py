"""
dcf.py: a 5-year unlevered discounted cash flow (DCF) valuation for one stock.

Run from the G:\\SCREENER folder:
    .\\.venv\\Scripts\\python.exe dcf.py MPC

What a DCF says: a business is worth the cash it will generate in the future,
discounted back to today, because a dollar in five years is worth less than a
dollar now. The steps:

  1. History     4 years of revenue and cash flow from the financial statements
  2. Free cash   unlevered FCF = operating cash flow - capital spending
                 + after-tax interest. "Unlevered" means the cash available to
                 ALL investors (lenders and shareholders) before debt payments.
  3. Project     revenue growth fades from its 3-year average to the terminal
                 rate; FCF = revenue x the 4-year average FCF margin
  4. Discount    at the WACC: the blended return lenders and shareholders demand
  5. Terminal    value of all cash flows after year 5 (Gordon growth formula)
  6. Bridge      enterprise value - debt + cash - minority interest
                 = equity value; divided by shares = value per share

Python computes every number here AND writes an Excel model with live formulas
(dcf_excel.py). The two must agree; the test run checks that they do.
For research and learning only. Not investment advice.
"""

import sys
from dataclasses import dataclass, field
from io import StringIO

import numpy as np
import pandas as pd
import requests
import yfinance as yf

import config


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

    # Company facts come from the screener's own files, so the DCF agrees
    # with how the screener classified the company.
    if not config.METRICS_FILE.exists():
        raise DCFRefused("Run main.py first: the DCF uses its classification data.")
    metrics = pd.read_csv(config.METRICS_FILE, index_col=0)
    if ticker not in metrics.index:
        raise DCFRefused(f"{ticker} is not in the S&P 500 universe.")
    m = metrics.loc[ticker]
    rank = None
    if config.SCORES_FILE.exists():
        scores = pd.read_csv(config.SCORES_FILE, index_col=0)
        if ticker in scores.index:
            rank = int(scores.at[ticker, "rank"])

    # Guardrail 1: banks and insurers.
    if m["is_financial"]:
        raise DCFRefused(
            f"{ticker} is a bank/insurer ({m['sub_industry']}). A DCF doesn't work "
            "here: for a bank, debt and deposits are raw material, not financing, "
            "so 'free cash flow' and 'enterprise value' have no clean meaning. "
            "Banks are valued with a dividend discount or excess-return model, "
            "or on price-to-book vs return on equity.")

    t = yf.Ticker(ticker)
    inc, cf = t.income_stmt, t.cashflow
    qbs = t.quarterly_balance_sheet
    bs = qbs if qbs is not None and not qbs.empty else t.balance_sheet
    info = t.info

    hist = pd.DataFrame({
        "revenue": _row(inc, "Total Revenue"),
        "ocf": _row(cf, "Operating Cash Flow"),
        "capex": _row(cf, "Capital Expenditure"),
        "interest": _row(inc, "Interest Expense", "Interest Expense Non Operating"),
        "tax_provision": _row(inc, "Tax Provision"),
        "pretax_income": _row(inc, "Pretax Income"),
    }).sort_index()   # oldest first

    notes = []
    # yfinance often adds a 5th, completely empty year. That isn't missing
    # data, it's no data, so drop it quietly. Partial years are reported.
    hist = hist.dropna(how="all")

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

    latest_bs = bs.columns[0]
    def bs_val(*names):
        v = _row(bs, *names).iloc[0]
        return 0.0 if pd.isna(v) else float(v) / 1e6

    debt = bs_val("Total Debt")
    cash = bs_val("Cash Cash Equivalents And Short Term Investments",
                  "Cash And Cash Equivalents")
    minority = bs_val("Minority Interest")

    price = info.get("currentPrice") or info.get("regularMarketPrice")
    shares = info.get("sharesOutstanding")
    if not price or not shares:
        raise DCFRefused("Yahoo has no current price or share count for this stock.")

    beta = info.get("beta")
    if beta is None or not (0 < beta < 4):
        notes.append(f"Raw beta unavailable or implausible ({beta}); used 1.0 (market average).")
        beta = 1.0

    latest_interest = float(core["interest"].iloc[-1]) / 1e6
    cost_of_debt = latest_interest / debt if debt > 0 else 0.0
    if debt > 0 and not (0.005 <= cost_of_debt <= 0.15):
        notes.append(f"Interest/debt gives an implausible cost of debt ({cost_of_debt:.1%}); "
                     "used the risk-free rate + 1.5% instead.")
        cost_of_debt = None   # filled in once rf is known

    rf, rf_source = risk_free_rate()
    if cost_of_debt is None:
        cost_of_debt = rf + 0.015

    to_m = lambda s: [float(v) / 1e6 for v in s]
    return Inputs(
        ticker=ticker, name=m["name"], sector=m["sector"],
        sub_industry=m["sub_industry"], rank=rank,
        years=[d.strftime("%Y-%m-%d") for d in core.index],
        revenue=to_m(core["revenue"]), ocf=to_m(core["ocf"]),
        capex=to_m(core["capex"]), interest=to_m(core["interest"]),
        tax_provision=to_m(core["tax_provision"].fillna(0)),
        pretax_income=to_m(core["pretax_income"].fillna(0)),
        price=float(price), shares_m=float(shares) / 1e6,
        debt_m=debt, cash_m=cash, minority_m=minority,
        balance_sheet_date=latest_bs.strftime("%Y-%m-%d"),
        rf=rf, rf_source=rf_source, beta=float(beta),
        tax_rate=float(tax_rate), cost_of_debt=float(cost_of_debt), notes=notes,
    )


# ---------------------------------------------------------------------------
# Model (dcf_excel.py writes the SAME math as Excel formulas)
# ---------------------------------------------------------------------------
def unlevered_fcf(i: Inputs) -> list:
    """OCF already has interest taken out; add it back (after tax) so the cash
    flow belongs to lenders AND shareholders. Capex is negative in yfinance."""
    return [o + c + r * (1 - i.tax_rate)
            for o, c, r in zip(i.ocf, i.capex, i.interest)]


def start_growth(i: Inputs) -> float:
    """Average yearly revenue growth over the history (compound), capped."""
    n = len(i.revenue) - 1
    cagr = (i.revenue[-1] / i.revenue[0]) ** (1 / n) - 1
    return max(config.MIN_START_GROWTH, min(config.MAX_START_GROWTH, cagr))


def fcf_margin(i: Inputs) -> float:
    """Total FCF / total revenue across all years.

    Averaging over the whole history matters most for cyclical companies: a
    refiner or chipmaker at peak margins would otherwise be valued as if the
    peak lasted forever.
    """
    return sum(unlevered_fcf(i)) / sum(i.revenue)


def adjusted_beta(i: Inputs) -> float:
    """Blume adjustment: pull the measured (raw) beta toward 1.0.

    A beta measured on the last 5 years of prices is a noisy estimate, and
    betas drift toward the market average over time. Bloomberg reports
    0.67 x raw + 0.33 x 1.0 by default; banks use that number.
    """
    w = config.BETA_RAW_WEIGHT
    return w * i.beta + (1 - w) * 1.0


def wacc_parts(i: Inputs) -> dict:
    cost_equity = i.rf + adjusted_beta(i) * config.EQUITY_RISK_PREMIUM   # CAPM
    after_tax_debt = i.cost_of_debt * (1 - i.tax_rate)  # interest is tax-deductible
    mcap = i.price * i.shares_m
    w_e = mcap / (mcap + i.debt_m)
    wacc = w_e * cost_equity + (1 - w_e) * after_tax_debt
    return {"cost_equity": cost_equity, "after_tax_debt": after_tax_debt,
            "market_cap": mcap, "weight_equity": w_e, "wacc": wacc}


def project(i: Inputs, g_terminal: float) -> pd.DataFrame:
    """Years 1-N: growth fades in a straight line from the start rate to the
    terminal rate, so year 1 = recent growth and year N = long-run growth."""
    g0, n, margin = start_growth(i), config.DCF_YEARS, fcf_margin(i)
    rows, rev = [], i.revenue[-1]
    for year in range(1, n + 1):
        g = g0 + (g_terminal - g0) * (year - 1) / (n - 1)
        rev = rev * (1 + g)
        rows.append({"year": year, "growth": g, "revenue": rev, "fcf": rev * margin})
    return pd.DataFrame(rows)


def value_per_share(i: Inputs, proj: pd.DataFrame, wacc: float, g: float) -> float:
    """Discount the projected FCF and the terminal value, then bridge to equity.

    The sensitivity table calls this with other WACC/g pairs while holding the
    projected cash flows fixed, which is the standard banking convention.
    """
    if wacc <= g:
        return np.nan
    n = config.DCF_YEARS
    pv_fcf = sum(f / (1 + wacc) ** y for f, y in zip(proj["fcf"], proj["year"]))
    tv = proj["fcf"].iloc[-1] * (1 + g) / (wacc - g)
    ev = pv_fcf + tv / (1 + wacc) ** n
    equity = ev - i.debt_m + i.cash_m - i.minority_m
    return equity / i.shares_m


def run_dcf(i: Inputs) -> dict:
    g = config.TERMINAL_GROWTH
    margin = fcf_margin(i)

    # Guardrail 3: a company that burns cash on average can't be valued by
    # discounting its cash flows; the answer would be negative and meaningless.
    if margin <= 0:
        raise DCFRefused(
            f"{i.ticker}'s average free cash flow over {len(i.years)} years is "
            f"negative (margin {margin:.1%}). A DCF would just say 'worth less "
            "than nothing'. Value it on revenue or a turnaround case instead.")

    w = wacc_parts(i)
    warnings = list(i.notes)
    # Guardrail 4: terminal value explodes as WACC approaches g.
    if w["wacc"] - g < config.MIN_WACC_GROWTH_GAP:
        warnings.append(
            f"WACC ({w['wacc']:.1%}) is within {config.MIN_WACC_GROWTH_GAP:.0%} of "
            f"terminal growth ({g:.1%}); the terminal value is unreliable.")

    proj = project(i, g)
    n = config.DCF_YEARS
    pv = [f / (1 + w["wacc"]) ** y for f, y in zip(proj["fcf"], proj["year"])]
    tv = proj["fcf"].iloc[-1] * (1 + g) / (w["wacc"] - g)
    pv_tv = tv / (1 + w["wacc"]) ** n
    ev = sum(pv) + pv_tv
    equity = ev - i.debt_m + i.cash_m - i.minority_m
    per_share = equity / i.shares_m

    if pv_tv / ev > 0.85:
        warnings.append(f"Terminal value is {pv_tv / ev:.0%} of enterprise value: "
                        "the answer rests mostly on what happens after year 5.")

    waccs = [w["wacc"] + k * config.SENS_WACC_STEP for k in (-2, -1, 0, 1, 2)]
    gs = [g + k * config.SENS_GROWTH_STEP for k in (-2, -1, 0, 1, 2)]
    sens = pd.DataFrame([[value_per_share(i, proj, ww, gg) for gg in gs] for ww in waccs],
                        index=waccs, columns=gs)

    return {"wacc": w, "projection": proj, "pv_fcf": sum(pv), "tv": tv,
            "pv_tv": pv_tv, "ev": ev, "equity": equity, "per_share": per_share,
            "upside": per_share / i.price - 1, "tv_share": pv_tv / ev,
            "start_growth": start_growth(i), "fcf_margin": margin,
            "hist_fcf": unlevered_fcf(i), "sensitivity": sens, "warnings": warnings}


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def print_summary(i: Inputs, r: dict):
    w = r["wacc"]
    rank = f"screener rank {i.rank}" if i.rank else "not ranked by the screener"
    print(f"\nDCF: {i.ticker}  {i.name}  ({i.sector}; {rank})")
    print("All $ figures in millions except per-share. For research and learning only.\n")
    print(f"History ({i.years[0][:4]}-{i.years[-1][:4]}): revenue "
          f"${i.revenue[0]:,.0f} -> ${i.revenue[-1]:,.0f}; "
          f"unlevered FCF {', '.join(f'${f:,.0f}' for f in r['hist_fcf'])}")
    print(f"  Starting growth {r['start_growth']:+.1%} (3-yr average, capped) fading "
          f"to {config.TERMINAL_GROWTH:.1%}; FCF margin {r['fcf_margin']:.1%} (all-year average)")
    print(f"WACC {w['wacc']:.2%} = {w['weight_equity']:.0%} equity at "
          f"{w['cost_equity']:.2%} + {1 - w['weight_equity']:.0%} debt at "
          f"{w['after_tax_debt']:.2%} after tax")
    print(f"  Cost of equity = {i.rf:.2%} Treasury + {adjusted_beta(i):.2f} adjusted beta "
          f"(raw {i.beta:.2f}) x {config.EQUITY_RISK_PREMIUM:.0%} premium")
    print(f"\nEnterprise value   ${r['ev']:>12,.0f}   (terminal value = {r['tv_share']:.0%} of it)")
    print(f"- Debt             ${i.debt_m:>12,.0f}")
    print(f"+ Cash             ${i.cash_m:>12,.0f}")
    print(f"- Minority int.    ${i.minority_m:>12,.0f}")
    print(f"= Equity value     ${r['equity']:>12,.0f}")
    print(f"\nValue per share  ${r['per_share']:,.2f}   vs price ${i.price:,.2f}   "
          f"-> {r['upside']:+.0%}")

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


def main(ticker: str):
    try:
        inputs = get_inputs(ticker)
        result = run_dcf(inputs)
    except DCFRefused as err:
        print(f"\nNo DCF for {ticker.upper()}: {err}")
        return None
    print_summary(inputs, result)

    from dcf_excel import write_dcf_workbook   # imported here: only needed on success
    try:
        path = write_dcf_workbook(inputs, result)
        print(f"\nExcel model saved: {path}")
    except PermissionError:
        print("\nCould not save the Excel model: close it in Excel and re-run.")
    return inputs, result


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: .\\.venv\\Scripts\\python.exe dcf.py TICKER")
        sys.exit(1)
    main(sys.argv[1])
