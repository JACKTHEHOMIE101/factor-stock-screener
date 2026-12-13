r"""Export company research data for the Command Center dashboard.

Writes, into the dashboard folder (G:\WORK\launchpad\research by default):
  index.json      every S&P 1500 company: name, sector, industry, screener
                  rank and the metrics used for comparable-company tables
  <TICKER>.json   full research file for each chosen company: five years of
                  statements from SEC filings, ratios, recent filing links and
                  the DCF inputs the dashboard recalculates live

Usage (from G:\SCREENER):
  .\.venv\Scripts\python.exe research_export.py              # top 25 + watchlist
  .\.venv\Scripts\python.exe research_export.py NVDA COST    # add these too

The dashboard only sees new files after they are published to it, so after
running this, ask Claude to "publish the research data".
"""
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import config
import dcf
import sec

OUT = Path(r"G:\WORK\launchpad\research")
UNIVERSE = "sp1500"
YEARS = 5
WATCHLIST = ["SNDK", "MU", "AAPL", "MSFT", "HLI", "RJF", "SF", "PIPR", "GOLF", "NKE"]
TOP_N = 25

# Statement lines beyond the ones sec.ANNUAL_TAGS already covers (best tag first).
FLOW_TAGS = {
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "gross_profit": ["GrossProfit"],
    "rd": ["ResearchAndDevelopmentExpense"],
    "sga": ["SellingGeneralAndAdministrativeExpense"],
    "operating_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    # Cash-flow-statement lines first; plain "Depreciation" is often a footnote
    # figure that leaves out amortization.
    "da": ["DepreciationDepreciationAndAmortization", "DepreciationAmortizationAndOther",
           "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet",
           "Depreciation"],
    "dividends": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
}
PER_SHARE_TAGS = {"eps_diluted": ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]}
STOCK_TAGS = {
    "total_assets": ["Assets"],
    "current_assets": ["AssetsCurrent"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "total_liabilities": ["Liabilities"],
    "current_liabilities": ["LiabilitiesCurrent"],
    "long_term_debt": ["LongTermDebtNoncurrent", "LongTermDebt",
                       "LongTermDebtAndCapitalLeaseObligations"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "liab_and_equity": ["LiabilitiesAndStockholdersEquity"],
}
FILING_FORMS = {"10-K": 3, "10-Q": 4, "8-K": 8, "DEF 14A": 2, "4": 10}


def clean(x):
    """JSON-safe number: NaN and infinity become None, floats are rounded."""
    if x is None:
        return None
    if isinstance(x, (int,)) and not isinstance(x, bool):
        return x
    try:
        f = float(x)
    except (TypeError, ValueError):
        return x
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, 6)


def best_series(facts, tags, per_share=False):
    """{year end: value} from the first tag whose data reaches the latest year
    any tag reaches (within a month); other tags fill gaps."""
    got = [(t, sec._annual_series(facts, t) if not per_share else per_share_series(facts, t))
           for t in tags]
    got = [(t, s) for t, s in got if s]
    if not got:
        return {}, None
    latest = max(max(s) for _, s in got)
    cutoff = (date.fromisoformat(latest).toordinal() - 31)
    best, tag_used = None, None
    for tag, s in got:
        if date.fromisoformat(max(s)).toordinal() >= cutoff:
            best, tag_used = s, tag
            break
    merged = dict(best)
    for _, s in got:
        for y, v in s.items():
            merged.setdefault(y, v)
    return merged, tag_used


# Stock splits for the company being exported (set in export_one). Per-share
# figures are divided by every split after the filing they came from: Sandisk
# split 8-for-1 after its last 10-K, so that 10-K's EPS is 8x today's basis.
SPLITS = pd.Series(dtype=float)


def per_share_series(facts, tag):
    """Like sec._annual_series, but for USD/share units, split-adjusted."""
    node = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    if not node:
        return {}
    out = {}
    for unit in node["units"].values():
        for f in unit:
            if not f.get("form", "").startswith("10-K") or "start" not in f:
                continue
            days = (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
            if 350 <= days <= 380:
                prev = out.get(f["end"])
                if prev is None or f["filed"] >= prev["filed"]:
                    out[f["end"]] = f
    def adj(f):
        later = SPLITS[SPLITS.index > pd.Timestamp(f["filed"])]
        return f["val"] / float(later.prod()) if len(later) else f["val"]
    return {e: adj(f) for e, f in out.items()}


def instant_series(facts, tags):
    """{date: value} for balance-sheet items, from 10-K filings."""
    for tag in tags:
        out = {}
        for f in sec._facts_for(facts, tag):
            if "start" in f or not f["form"].startswith("10-K"):
                continue
            prev = out.get(f["end"])
            if prev is None or f["filed"] >= prev["filed"]:
                out[f["end"]] = f
        if out:
            return {e: f["val"] for e, f in out.items()}, tag
    return {}, None


def near(series, day, tol=10):
    """Value at the date closest to `day`, within tol days."""
    d0 = date.fromisoformat(day)
    best = None
    for k, v in series.items():
        gap = abs((date.fromisoformat(k) - d0).days)
        if gap <= tol and (best is None or gap < best[0]):
            best = (gap, v)
    return None if best is None else best[1]


def statements(facts):
    hist, sources = sec.annual_history(facts, n_years=YEARS)
    years = hist["years"]
    st = {"years": years, "revenue": hist["revenue"], "ocf": hist["ocf"],
          "capex": hist["capex"], "interest": hist["interest"], "sbc": hist["sbc"],
          "tax_provision": hist["tax_provision"], "pretax_income": hist["pretax_income"]}
    for item, tags in FLOW_TAGS.items():
        s, tag = best_series(facts, tags)
        st[item] = [None if near(s, y, 5) is None else near(s, y, 5) / 1e6 for y in years]
        sources[item] = tag
    for item, tags in PER_SHARE_TAGS.items():
        s, tag = best_series(facts, tags, per_share=True)
        st[item] = [near(s, y, 5) for y in years]
        sources[item] = tag
    for item, tags in STOCK_TAGS.items():
        s, tag = instant_series(facts, tags)
        st[item] = [None if near(s, y) is None else near(s, y) / 1e6 for y in years]
        sources[item] = tag

    # Derived lines, each marked in sources so the page can say "calculated".
    for k, y in enumerate(years):
        rev, cost = st["revenue"][k], st["cost_of_revenue"][k]
        if st["gross_profit"][k] is None and rev is not None and cost is not None:
            st["gross_profit"][k] = rev - cost
            sources["gross_profit"] = "calculated: revenue - cost of revenue"
        if st["total_liabilities"][k] is None and st["liab_and_equity"][k] is not None \
                and st["equity"][k] is not None:
            st["total_liabilities"][k] = st["liab_and_equity"][k] - st["equity"][k]
            sources["total_liabilities"] = "calculated: total liabilities and equity - equity"
    st["fcf"] = [None if o is None or c is None else o + c for o, c in zip(st["ocf"], st["capex"])]
    st["ebitda"] = [None if oi is None or da is None else oi + da
                    for oi, da in zip(st["operating_income"], st["da"])]
    sources["fcf"] = "calculated: operating cash flow - capital spending"
    sources["ebitda"] = "calculated: operating income + depreciation and amortization"
    st.pop("liab_and_equity")
    return {k: ([clean(x) for x in v] if isinstance(v, list) and k != "years" else v)
            for k, v in st.items()}, sources


def ratios(st):
    """Per-year ratios. Averages use the start and end of each year where both exist."""
    yrs, out = st["years"], {}

    def g(key, k):
        v = st[key]
        return v[k] if 0 <= k < len(v) else None

    def div(a, b):
        return None if a is None or b in (None, 0) else a / b

    def avg(key, k):
        a, b = g(key, k), g(key, k - 1)
        return a if b is None else (None if a is None else (a + b) / 2)

    tax = []
    for k in range(len(yrs)):
        t = div(g("tax_provision", k), g("pretax_income", k))
        tax.append(t if t is not None and 0 <= t <= 0.5 else config.FALLBACK_TAX_RATE)
    rows = {
        "revenue_growth": [None] + [div(g("revenue", k), g("revenue", k - 1)) - 1
                                    if div(g("revenue", k), g("revenue", k - 1)) else None
                                    for k in range(1, len(yrs))],
        "gross_margin": [div(g("gross_profit", k), g("revenue", k)) for k in range(len(yrs))],
        "operating_margin": [div(g("operating_income", k), g("revenue", k)) for k in range(len(yrs))],
        "ebitda_margin": [div(g("ebitda", k), g("revenue", k)) for k in range(len(yrs))],
        "net_margin": [div(g("net_income", k), g("revenue", k)) for k in range(len(yrs))],
        "fcf_margin": [div(g("fcf", k), g("revenue", k)) for k in range(len(yrs))],
        "roe": [div(g("net_income", k), avg("equity", k)) for k in range(len(yrs))],
        "roa": [div(g("net_income", k), avg("total_assets", k)) for k in range(len(yrs))],
        "roic": [div(None if g("operating_income", k) is None else g("operating_income", k) * (1 - tax[k]),
                     None if None in (g("long_term_debt", k), g("equity", k)) else
                     g("long_term_debt", k) + g("equity", k) - (g("cash", k) or 0))
                 for k in range(len(yrs))],
        "debt_to_equity": [div(g("long_term_debt", k), g("equity", k)) for k in range(len(yrs))],
        "current_ratio": [div(g("current_assets", k), g("current_liabilities", k)) for k in range(len(yrs))],
    }
    return {k: [clean(x) for x in v] for k, v in rows.items()}


def filings(cik):
    data = sec._cached_json(sec.SEC_CACHE / f"submissions_CIK{cik:010d}.json",
                            f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
    r = data.get("filings", {}).get("recent", {})
    out, counts = [], {f: 0 for f in FILING_FORMS}
    for form, filed, accn, doc, period in zip(r.get("form", []), r.get("filingDate", []),
                                              r.get("accessionNumber", []),
                                              r.get("primaryDocument", []),
                                              r.get("reportDate", [])):
        if form in counts and counts[form] < FILING_FORMS[form]:
            counts[form] += 1
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/{doc}"
            out.append({"form": form, "filed": filed, "period": period or None, "url": url})
    return out


def dcf_block(i, r):
    w = r["wacc"]
    proj = r["projection"]
    sens = r["sensitivity"]
    return {
        "price": clean(i.price), "shares_m": clean(i.shares_m), "debt_m": clean(i.debt_m),
        "cash_m": clean(i.cash_m), "minority_m": clean(i.minority_m),
        "balance_sheet_date": i.balance_sheet_date, "ttm_end": i.ttm_end,
        "last_revenue_m": clean(i.revenue[-1]), "years": config.DCF_YEARS,
        "mid_year": config.MID_YEAR, "terminal_growth": config.TERMINAL_GROWTH,
        "start_growth": clean(r["start_growth"]), "recent_margin": clean(r["recent_margin"]),
        "terminal_margin": clean(r["terminal_margin"]), "reversion_years": r["reversion_years"],
        "sales_level": clean(r["sales_level"]), "cyclical": bool(r["cyclical"]),
        "rf": clean(i.rf), "rf_source": i.rf_source, "beta_raw": clean(dcf.raw_beta(i)),
        "beta_adjusted": clean(dcf.adjusted_beta(i)), "beta_raw_weight": config.BETA_RAW_WEIGHT,
        "erp": config.EQUITY_RISK_PREMIUM, "cost_of_debt": clean(i.cost_of_debt),
        "tax_rate": clean(i.tax_rate), "cost_of_equity": clean(w["cost_equity"]),
        "weight_equity": clean(w["weight_equity"]), "wacc": clean(w["wacc"]),
        "python": {"per_share": clean(r["per_share"]), "ev": clean(r["ev"]),
                   "equity": clean(r["equity"]), "pv_fcf": clean(r["pv_fcf"]),
                   "pv_tv": clean(r["pv_tv"]), "tv_share": clean(r["tv_share"]),
                   "implied_growth": clean(r["implied_growth"]),
                   "scenarios": {k: clean(v) for k, v in r["scenarios"].items()},
                   "boom_per_share": clean(r["boom_per_share"]),
                   "projection": [{k: clean(v) for k, v in row.items()} for row in proj.to_dict("records")],
                   "sensitivity": {"wacc": [clean(x) for x in sens.index],
                                   "growth": [clean(x) for x in sens.columns],
                                   "values": [[clean(v) for v in row] for row in sens.values]}},
        "warnings": r["warnings"], "notes": i.notes,
        "hist_fcf": [clean(x) for x in r["hist_fcf"]],
    }


def peers_for(t, idx):
    me = idx.get(t)
    if not me:
        return []
    same = [r for k, r in idx.items() if k != t and r["sub"] == me["sub"] and r.get("mcap")]
    same.sort(key=lambda r: abs(math.log(r["mcap"] / me["mcap"])) if me.get("mcap") else 0)
    return [r["t"] for r in same[:8]]


def build_index():
    m = pd.read_csv(config.CACHE_DIR / f"metrics_{UNIVERSE}.csv")
    s = pd.read_csv(config.CACHE_DIR / f"scores_{UNIVERSE}.csv")[["ticker", "rank", "Composite"]]
    df = m.merge(s, on="ticker", how="left")
    cols = {"pe": "pe", "ev_ebitda": "ev_ebitda", "fcf_yield": "fcf_yield", "pb": "pb",
            "roe": "roe", "op_margin": "op_margin", "debt_to_equity": "de",
            "rev_growth": "rev_g", "eps_growth": "eps_g", "market_cap": "mcap"}
    idx = {}
    for _, r in df.iterrows():
        row = {"t": r["ticker"], "name": r["name"], "sector": r["sector"],
               "sub": r["sub_industry"], "index": r["index"],
               "rank": None if pd.isna(r["rank"]) else int(r["rank"]),
               "fin": bool(r["is_financial"])}
        for src, dst in cols.items():
            row[dst] = clean(r[src]) if pd.notna(r[src]) else None
        idx[r["ticker"]] = row
    as_of = str(df["as_of"].dropna().iloc[0]) if "as_of" in df and df["as_of"].notna().any() else ""
    return idx, as_of, int(s["rank"].max()) if len(s) else None


def export_one(t, idx):
    out = {"ticker": t, "exported": datetime.now().isoformat(timespec="minutes"),
           "profile": {}, "errors": []}
    me = idx.get(t, {})
    out["profile"].update({"name": me.get("name"), "sector": me.get("sector"),
                           "industry": me.get("sub"), "rank": me.get("rank")})
    try:
        import yfinance as yf
        info = yf.Ticker(t.replace(".", "-")).info or {}
        out["profile"].update({
            "name": out["profile"]["name"] or info.get("longName"),
            "description": info.get("longBusinessSummary"),
            "website": info.get("website"), "employees": info.get("fullTimeEmployees"),
            "yahoo_industry": info.get("industry"), "market_cap": info.get("marketCap"),
            "price": info.get("currentPrice") or info.get("regularMarketPrice"),
            "hq": ", ".join(x for x in [info.get("city"), info.get("state")] if x) or None})
    except Exception as err:
        out["errors"].append(f"Yahoo profile: {err}")
    try:
        cik = sec.get_cik(t)
        out["cik"] = cik
        facts = sec.get_facts(t)
        global SPLITS
        try:
            sp = yf.Ticker(t.replace(".", "-")).splits
            sp.index = sp.index.tz_localize(None)
            SPLITS = sp[sp > 0]
        except Exception:
            SPLITS = pd.Series(dtype=float)
        # Current share count, for market cap = live price x shares on the
        # dashboard (Google Finance's own market cap used stale share counts:
        # Micron showed $1.01T against $856B from its filings).
        sh, src = sec.shares_outstanding(facts)
        if sh:
            later = SPLITS[SPLITS.index > pd.Timestamp(src.split()[-1])]
            if len(later):
                sh *= float(later.prod())
                src += f" x {float(later.prod()):g} for split(s) since"
            out["shares_m"], out["shares_src"] = sh, "SEC " + src
        elif info.get("sharesOutstanding"):
            out["shares_m"], out["shares_src"] = info["sharesOutstanding"] / 1e6, "Yahoo"
        out["statements"], out["sources"] = statements(facts)
        out["ratios"] = ratios(out["statements"])
        out["filings"] = filings(cik)
    except Exception as err:
        out["errors"].append(f"SEC: {err}")
    try:
        i = dcf.get_inputs(t)
        r = dcf.run_dcf(i)
        out["dcf"] = dcf_block(i, r)
    except dcf.DCFRefused as err:
        out["dcf"] = None
        out["dcf_refused"] = str(err)
    except Exception as err:
        out["dcf"] = None
        out["dcf_refused"] = f"The DCF could not be built: {err}"
    out["peers"] = peers_for(t, idx)
    return out


def main(extra):
    OUT.mkdir(parents=True, exist_ok=True)
    idx, as_of, _ = build_index()
    top = sorted((r for r in idx.values() if r["rank"]), key=lambda r: r["rank"])[:TOP_N]
    wanted = list(dict.fromkeys([r["t"] for r in top] + WATCHLIST + [x.upper() for x in extra]))
    done = []
    for n, t in enumerate(wanted, 1):
        print(f"[{n}/{len(wanted)}] {t}", flush=True)
        try:
            data = export_one(t, idx)
        except Exception as err:
            print(f"   failed: {err}")
            continue
        (OUT / f"{t}.json").write_text(json.dumps(data, separators=(",", ":"), default=str))
        done.append(t)
        if data.get("errors"):
            print("   " + "; ".join(data["errors"]))
        if data.get("dcf_refused"):
            print("   no DCF: " + data["dcf_refused"][:120])
    # Keep tickers exported on earlier runs.
    have = sorted(p.stem for p in OUT.glob("*.json") if p.stem != "index")
    for t in have:
        d = json.loads((OUT / f"{t}.json").read_text())
        if t in idx and d.get("shares_m"):
            idx[t]["shares_m"], idx[t]["shares_src"] = round(d["shares_m"], 3), d.get("shares_src")
    index = {"as_of": as_of, "exported": datetime.now().isoformat(timespec="minutes"),
             "detail": have, "companies": list(idx.values())}
    (OUT / "index.json").write_text(json.dumps(index, separators=(",", ":"), default=str))
    print(f"\nDone: {len(done)} company files, index of {len(idx)} companies, in {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
