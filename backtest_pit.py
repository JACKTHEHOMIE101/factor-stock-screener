"""Point-in-time company data for the backtest: only what was public then.

Every SEC number carries the date it was filed. For a month-end D, a
company's figures are rebuilt from filings made BEFORE D, so the backtest
never uses a number an investor couldn't have had.

Each company's huge SEC file is boiled down once to a small table of the
tags the screener needs (data/backtest/compact/CIK....pkl).

Simplification vs the live screener: income and cash-flow figures are the
latest full fiscal year (from the 10-K), not the trailing twelve months, so
they can be up to ~15 months old. Balance-sheet figures use the latest 10-K
or 10-Q.
"""
import bisect
import json
import pickle
from datetime import date

import numpy as np
import pandas as pd

import config
import sec

COMPACT = config.DATA_DIR / "backtest" / "compact"

ANNUAL = {
    **{k: sec.ANNUAL_TAGS[k] for k in ("revenue", "ocf", "capex", "interest", "sbc")},
    "net_income": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
    "op_income": ["OperatingIncomeLoss"],
    # Fallback for operating profit when a company doesn't report it
    # (ExxonMobil): pre-tax income plus interest.
    "pretax": sec.ANNUAL_TAGS["pretax_income"] + ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic"],
    "da": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
           "DepreciationAmortizationAndAccretionNet", "Depreciation"],
}
INSTANT = {
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "debt_total": sec.DEBT_TOTAL_TAGS,
    "debt_long": sec.DEBT_LONG_TAGS,
    "debt_current": sec.DEBT_CURRENT_TAGS,
    "debt_short": sec.DEBT_SHORT_TAGS,
    "cash_total": sec.CASH_TOTAL_TAGS,
    "cash": sec.CASH_TAGS,
    "short_invest": sec.SHORT_INVEST_TAGS,
}


def _rows(facts, tag, taxonomy="us-gaap", annual=False):
    node = facts.get("facts", {}).get(taxonomy, {}).get(tag)
    if not node:
        return []
    out = []
    for unit in node["units"].values():
        for f in unit:
            form = f.get("form", "").split("/")[0]
            if form not in ("10-K", "10-Q") or "filed" not in f:
                continue
            if annual:
                if not form.startswith("10-K") or "start" not in f:
                    continue
                days = (date.fromisoformat(f["end"]) - date.fromisoformat(f["start"])).days
                if not 350 <= days <= 380:
                    continue
            out.append((f["end"], f["filed"], float(f["val"])))
    return out


_MEMORY = {}


def compact(cik: int) -> dict | None:
    """{item: {tag: DataFrame(end, filed, val)}} for one company, cached on
    disk and in memory."""
    if cik in _MEMORY:
        return _MEMORY[cik]
    path = COMPACT / f"CIK{cik:010d}.pkl"
    if path.exists():
        _MEMORY[cik] = pickle.loads(path.read_bytes())
        return _MEMORY[cik]
    src = sec.SEC_CACHE / f"CIK{cik:010d}.json"
    if not src.exists():
        return None
    facts = json.loads(src.read_text())
    out = {"annual": {}, "instant": {}}
    for kind, items, annual in (("annual", ANNUAL, True), ("instant", INSTANT, False)):
        for item, tags in items.items():
            out[kind][item] = [(t, pd.DataFrame(_rows(facts, t, annual=annual),
                                                columns=["end", "filed", "val"]))
                               for t in tags]
    shares = _rows(facts, "EntityCommonStockSharesOutstanding", "dei")
    out["shares"] = pd.DataFrame(shares, columns=["end", "filed", "val"])
    # Backup when the cover page has no share count (Facebook): the average
    # diluted shares from the income statement.
    out["shares_wavg"] = pd.DataFrame(
        _rows(facts, "WeightedAverageNumberOfDilutedSharesOutstanding"),
        columns=["end", "filed", "val"])
    dates = set(out["shares"]["filed"]) | set(out["shares_wavg"]["filed"])
    for kind in ("annual", "instant"):
        for pairs in out[kind].values():
            for _, df in pairs:
                dates |= set(df["filed"])
    out["filings"] = sorted(dates)
    COMPACT.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(out))
    _MEMORY[cik] = out
    return out


def filing_key(c: dict, day: str) -> str:
    """The last filing date before `day`. A company's known figures only
    change when it files, so anything computed from them can be reused
    until the next filing (the speed-up that makes 150 months practical)."""
    k = bisect.bisect_left(c["filings"], day)
    return c["filings"][k - 1] if k else ""


def _known(df: pd.DataFrame, day: str) -> pd.Series:
    """{period end: value} as known on `day`: filings before it, latest filing wins."""
    d = df[df["filed"] < day]
    if d.empty:
        return pd.Series(dtype=float)
    return d.sort_values("filed").groupby("end")["val"].last()


def annual_history(c: dict, day: str, items=None) -> dict:
    """Full-year values known on `day`, per item: {fiscal year end: value}.
    Like sec.annual_history: the label with the latest year wins, and years it
    skips are filled from the other labels."""
    out = {}
    for item in items or ANNUAL:
        series = [_known(df, day) for _, df in c["annual"][item]]
        series = [s for s in series if len(s)]
        if not series:
            continue
        best = max(series, key=lambda s: s.index.max())
        merged = dict(best)
        if item in ("revenue", "ocf", "capex"):
            for s in series:
                for k, v in s.items():
                    merged.setdefault(k, v)
        out[item] = merged
    return out


def latest_instant(c: dict, item: str, day: str):
    """(period end, value) of the latest balance-sheet figure known on `day`."""
    best = None
    for _, df in c["instant"][item]:
        s = _known(df, day)
        if len(s) and (best is None or s.index.max() > best[0]):
            best = (s.index[-1], float(s.iloc[-1]))      # groupby sorts by period end
    return best


def shares(c: dict, day: str):
    """(as-of date, shares) from the latest filing's cover page before `day`.
    Companies with several share classes report one line per class: summed."""
    d = c["shares"][c["shares"]["filed"] < day]
    if d.empty:
        s = _known(c.get("shares_wavg", pd.DataFrame(columns=["end", "filed", "val"])), day)
        return (s.index[-1], float(s.iloc[-1])) if len(s) else None
    last = d[d["filed"] == d["filed"].max()]
    last = last[last["end"] == last["end"].max()]
    return last["end"].iloc[0], float(last["val"].sum())


_LH = {}


def long_history(c: dict, day: str) -> dict | None:
    """The dcf._long_history shape (lists, oldest first) as known on `day`."""
    key = (id(c), filing_key(c, day))
    if key not in _LH:
        _LH[key] = _long_history(c, day)
    return _LH[key]


def _long_history(c: dict, day: str) -> dict | None:
    h = annual_history(c, day, ("revenue", "ocf", "capex", "interest", "sbc"))
    if "revenue" not in h:
        return None
    years = sorted(h["revenue"])[-config.CYCLE_YEARS:]
    keep = [y for y in years if h["revenue"].get(y, 0) > 0
            and h.get("ocf", {}).get(y) is not None and h.get("capex", {}).get(y) is not None]
    return {"years": keep,
            "revenue": [h["revenue"][y] / 1e6 for y in keep],
            "ocf": [h["ocf"][y] / 1e6 for y in keep],
            "capex": [-abs(h["capex"][y]) / 1e6 for y in keep],
            "interest": [abs(h.get("interest", {}).get(y) or 0) / 1e6 for y in keep],
            "sbc": [abs(h.get("sbc", {}).get(y) or 0) / 1e6 for y in keep],
            "note": ""}
