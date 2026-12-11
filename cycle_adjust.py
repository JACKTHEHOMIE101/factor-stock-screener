"""Judge boom-and-bust companies on a normal year, not today's.

At the top of a boom, record profits make a cyclical stock look cheap (low
P/E), high quality (high ROE and margins) and fast-growing, all at once. In
December 2026 that put Sandisk, International Seaways and Micron at #1-3:
the classic value trap, cheapest on paper just before profits fall.

For each boom-and-bust company this works out a "normal year" factor:

    k = normal free cash flow / latest free cash flow
      = (typical-year FCF margin x trend-line sales) / latest 10-K FCF

using the same rules as the DCF (dcf._normal_margin, dcf._trend; see the
README's boom-and-bust section). Then, before scoring:

    Value    P/E and EV/EBITDA divided by k, FCF yield times k
    Quality  ROE times k; operating margin times (normal / latest margin)
    Growth   sales and earnings growth: the sales trend line's, if lower

k is kept within CYCLE_K_RANGE, whose top is 1.0: this only ever removes a
boom's flattery, it never pushes a stock up.
A company in a bust (latest FCF zero or negative) is left unadjusted: its
cheapness isn't flattered by a boom.

Who is checked: every stock in a cyclical industry or CYCLICAL_TICKERS, plus
the top CYCLE_CHECK_TOP_N of a first, unadjusted scoring pass (the margin-
swing test needs 10 years of SEC history, too slow for all 1,500).
"""
import numpy as np
import pandas as pd

import config
import dcf
import sec

TAX = 0.21   # only used to add back after-tax interest; close enough for a ratio


def _live_history(ticker: str) -> dict | None:
    try:
        facts = sec.get_facts(ticker)
    except Exception:
        facts = None
    return dcf._long_history(facts, ticker)


def _assess(ticker: str, sub_industry: str, history=None, asof=None) -> dict | None:
    """Cycle facts for one company, or None if it isn't cyclical (or there
    isn't enough SEC history to tell). The backtest passes `history` (a
    function giving the history known on a past date) and `asof`; it uses
    no peers, since peers were chosen with today's knowledge."""
    h = (history or _live_history)(ticker)
    asof = pd.Timestamp(asof) if asof is not None else pd.Timestamp.today()
    if not h or not h["years"] or (asof - pd.Timestamp(h["years"][-1])).days > config.CYCLE_MAX_AGE_DAYS:
        return None
    if len(h["years"]) < config.CYCLE_MIN_YEARS:
        return None if history else _from_peers(ticker, h)
    swing = dcf._swing(h, TAX)
    why = []
    if sub_industry in config.CYCLICAL_SUB_INDUSTRIES:
        why.append("industry")
    if ticker in config.CYCLICAL_TICKERS:
        why.append("listed")
    if swing is not None and swing >= config.CYCLE_SWING and dcf._had_bust(h, TAX):
        why.append(f"margin swings {swing:.1f}x")
    if not why:
        return None
    fcf = dcf._fcf_list(h, TAX)
    basis = ""
    if fcf[-1] <= 0 < h["ocf"][-1]:
        # Cash came in, but one large purchase (Royal Gold's $1.2bn of mining
        # royalties in 2025) pushed free cash flow below zero. That isn't a
        # bust: measure the cycle on operating cash flow instead.
        h = {**h, "capex": [0.0] * len(h["years"])}
        fcf = dcf._fcf_list(h, TAX)
        basis = "operating cash flow (latest capex unusually large)"
    latest_margin = fcf[-1] / h["revenue"][-1]
    normal_margin = dcf._normal_margin(h, TAX)
    normal_fcf = normal_margin * dcf._trend(h, dcf._span(h)[-1])
    out = {"cycle_why": ", ".join(why), "cycle_latest_fy": h["years"][-1],
           "cycle_trend_growth": dcf._trend_growth(h)}
    if fcf[-1] <= 0 or normal_fcf <= 0:
        return {**out, "cycle_k": np.nan, "cycle_margin_k": np.nan,
                "cycle_note": "in a bust or loss-making: left unadjusted"}
    lo, hi = config.CYCLE_K_RANGE
    return {**out,
            "cycle_k": float(np.clip(normal_fcf / fcf[-1], lo, hi)),
            "cycle_margin_k": float(np.clip(normal_margin / latest_margin, lo, hi)),
            "cycle_note": "; ".join(x for x in (basis, h.get("note", "")) if x)}


def _from_peers(ticker: str, h: dict) -> dict | None:
    """Too little history of its own (Sandisk, spun off in 2025): use the
    peers in CYCLE_PEERS for the normal margin and for how far sales sit
    above their trend, applied to this company's latest year."""
    peers = []
    for p in config.CYCLE_PEERS.get(ticker, []):
        try:
            ph = dcf._long_history(sec.get_facts(p), p)
        except Exception:
            continue
        if ph and len(ph["years"]) >= config.CYCLE_MIN_YEARS:
            peers.append((dcf._normal_margin(ph, TAX),
                          ph["revenue"][-1] / dcf._trend(ph, dcf._span(ph)[-1]),
                          dcf._trend_growth(ph)))
    if not peers:
        return None
    margin, vs_trend, growth = (float(np.median([x[k] for x in peers])) for k in range(3))
    fcf = dcf._fcf_list(h, TAX)[-1]
    normal_fcf = margin * h["revenue"][-1] / vs_trend
    out = {"cycle_why": "peers " + ", ".join(config.CYCLE_PEERS[ticker]),
           "cycle_latest_fy": h["years"][-1], "cycle_trend_growth": growth}
    if fcf <= 0 or normal_fcf <= 0:
        return {**out, "cycle_k": np.nan, "cycle_margin_k": np.nan,
                "cycle_note": "in a bust or loss-making: left unadjusted"}
    lo, hi = config.CYCLE_K_RANGE
    return {**out, "cycle_k": float(np.clip(normal_fcf / fcf, lo, hi)),
            "cycle_margin_k": float(np.clip(margin / (fcf / h["revenue"][-1]), lo, hi)),
            "cycle_note": ""}


def no_history(metrics: pd.DataFrame, found: pd.DataFrame) -> list:
    """Stocks in a cyclical industry the adjustment couldn't check (no usable
    10-year SEC history), so the reader knows they were NOT adjusted."""
    cyc = metrics.index[(metrics["sub_industry"].isin(config.CYCLICAL_SUB_INDUSTRIES)
                         | metrics.index.isin(list(config.CYCLICAL_TICKERS)))
                        & ~metrics["is_financial"].astype(bool)]
    return sorted(set(cyc) - set(found.index))


def adjust(metrics: pd.DataFrame, check: set, history=None, asof=None
           ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Returns (adjusted copy of metrics, one row per cyclical company found).
    Only non-financial companies are checked. history/asof: see _assess."""
    m = metrics.copy()
    rows = {}
    for t in sorted(check):
        if t not in m.index or m.at[t, "is_financial"]:
            continue
        a = _assess(t, m.at[t, "sub_industry"], history, asof)
        if a is not None:
            rows[t] = a
    found = pd.DataFrame.from_dict(rows, orient="index")
    if found.empty:
        return m, found
    for t, a in found.iterrows():
        k, km = a["cycle_k"], a["cycle_margin_k"]
        if not np.isnan(k):
            for col in ("pe", "ev_ebitda"):
                if pd.notna(m.at[t, col]) and m.at[t, col] > 0:
                    m.at[t, col] = m.at[t, col] / k
            for col in ("fcf_yield", "roe"):
                if pd.notna(m.at[t, col]):
                    m.at[t, col] = m.at[t, col] * k
            if pd.notna(m.at[t, "op_margin"]):
                m.at[t, "op_margin"] = m.at[t, "op_margin"] * km
        for col in ("rev_growth", "eps_growth"):
            if pd.isna(m.at[t, col]) or a["cycle_trend_growth"] < m.at[t, col]:
                m.at[t, col] = a["cycle_trend_growth"]
    return m, found
