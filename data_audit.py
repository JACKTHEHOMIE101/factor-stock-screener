"""
data_audit.py: check the screener's inputs against SEC filings on every run.

sec_check.py checks the top-ranked stocks' P/E, margins and growth. This file
covers what that check does not, across every stock whose SEC filings are on
disk (no extra downloads):

  FCF yield    free cash flow over the last 12 months / market cap, where free
               cash flow = operating cash flow - capital spending, from the
               10-K and 10-Q (the same definition the screener and backtest use)
  Market cap   the screener's market cap vs price x the share count in the
               latest filing

Why it exists: Yahoo's ready-made "freeCashflow" field disagreed with the
filings by over 1 point of yield for 60% of stocks, and nothing caught it for
months. A metric that silently goes wrong should now show up as a falling
agreement rate on the next run, not in front of an interviewer.

The audit labels; it does not change scores. Results go to
audit/data_audit_<universe>.csv, one row per stock and metric.
"""

import json
import sys
from pathlib import Path

import pandas as pd

import config
import sec

# A stock "agrees" when the two numbers are within either tolerance. Periods
# can differ by a quarter (Yahoo's statement vs the latest 10-Q), so these are
# loose on purpose: they catch wrong definitions, not rounding.
FCF_ABS_TOL = 0.005        # 0.5 percentage points of yield
FCF_REL_TOL = 0.25         # or within 25% of the SEC figure
MCAP_REL_TOL = 0.10        # market cap within 10%
# Below this share of stocks agreeing, the run prints a loud warning.
MIN_AGREEMENT = 0.85
AUDIT_DIR = Path(__file__).parent / "audit"


def _sec_fcf(facts):
    """(period end, trailing-12-month free cash flow in $) from the filings."""
    def ttm(tags):
        out = {}
        for tag in tags:
            r = sec.ttm_value(facts, tag)
            if r:
                out.setdefault(r[0], r[1])
        return out
    ocf, capex = ttm(sec.ANNUAL_TAGS["ocf"]), ttm(sec.ANNUAL_TAGS["capex"])
    both = sorted(set(ocf) & set(capex))
    if both:
        end = both[-1]
        return end, ocf[end] - abs(capex[end])
    try:
        h, _ = sec.annual_history(facts, 1)
    except sec.SECUnavailable:
        return None
    if h["ocf"][0] is None or h["capex"][0] is None:
        return None
    return h["years"][0], (h["ocf"][0] + h["capex"][0]) * 1e6   # capex is stored negative


def _facts_on_disk(ticker):
    try:
        cik = sec.get_cik(ticker)
    except Exception:
        return None
    path = sec.SEC_CACHE / f"CIK{cik:010d}.json"
    return json.loads(path.read_text()) if path.exists() else None


def audit(df: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """One row per stock and metric: screener value, SEC value, agree or not."""
    last_px = prices.ffill().iloc[-1]
    rows = []
    for t, r in df.iterrows():
        facts = _facts_on_disk(t)
        if facts is None:
            continue
        mcap = pd.to_numeric(r.get("market_cap"), errors="coerce")
        if pd.isna(mcap) or mcap <= 0:
            continue

        f = _sec_fcf(facts)
        if f and pd.notna(r.get("fcf_yield")) and not r.get("is_financial", False):
            sec_y, ours = f[1] / mcap, r["fcf_yield"]
            ok = abs(ours - sec_y) <= FCF_ABS_TOL or \
                abs(ours - sec_y) <= FCF_REL_TOL * abs(sec_y)
            rows.append({"ticker": t, "metric": "fcf_yield", "screener": ours, "sec": sec_y,
                         "sec_period": f[0], "agree": ok})

        shares, src = sec.shares_outstanding(facts)
        px = last_px.get(t)
        if shares and pd.notna(px):
            sec_mcap = shares * 1e6 * px
            ok = abs(mcap / sec_mcap - 1) <= MCAP_REL_TOL
            rows.append({"ticker": t, "metric": "market_cap", "screener": mcap, "sec": sec_mcap,
                         "sec_period": src, "agree": ok})
    return pd.DataFrame(rows, columns=["ticker", "metric", "screener", "sec", "sec_period", "agree"])


def report(res: pd.DataFrame) -> bool:
    """Print agreement rates. Returns False if any metric falls below MIN_AGREEMENT."""
    healthy = True
    if res.empty:
        print("  No stocks had SEC filings on disk to audit.")
        return True
    for metric, g in res.groupby("metric"):
        rate = g["agree"].mean()
        line = f"  {metric:<11} {g['agree'].sum():>4} of {len(g):<4} agree with the filings ({rate:.0%})"
        if rate < MIN_AGREEMENT:
            healthy = False
            line += f"   <-- BELOW {MIN_AGREEMENT:.0%}: check this metric before using the rankings"
        print(line)
        worst = g[~g["agree"]].assign(gap=(g["screener"] - g["sec"]).abs()).nlargest(5, "gap")
        for _, w in worst.iterrows():
            fmt = (lambda x: f"{x:.1%}") if metric == "fcf_yield" else (lambda x: f"${x / 1e9:,.1f}B")
            print(f"      {w['ticker']:<6} screener {fmt(w['screener'])}, SEC {fmt(w['sec'])} ({w['sec_period']})")
    if not healthy:
        print("\n  !!! DATA AUDIT FAILED: a metric disagrees with the SEC filings for too many stocks.")
    return healthy


def run(df, prices):
    print("\nAuditing inputs against SEC filings (stocks with filings on disk)...")
    res = audit(df, prices)
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    out = AUDIT_DIR / f"data_audit_{config.UNIVERSE}.csv"
    res.to_csv(out, index=False)
    ok = report(res)
    print(f"  Details: {out}")
    return ok


if __name__ == "__main__":
    # Audit the saved metrics without re-running the screener.
    m = pd.read_csv(config.METRICS_FILE).set_index("ticker")
    p = pd.read_csv(config.CACHE_DIR / f"prices_{config.UNIVERSE}.csv", index_col=0, parse_dates=True)
    sys.exit(0 if run(m, p) else 1)
