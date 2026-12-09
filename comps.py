"""
comps.py: comparable-company valuation ("comps"), the second half of how a
banker values a company. The DCF asks "what is the cash worth?"; comps ask
"what are investors paying for similar companies right now?"

Steps:
  1. Peers     companies in the same Yahoo industry, closest in size (market
               cap), up to COMPS_MAX_PEERS. Or pass your own list.
  2. Multiples for each peer, trailing 12 months (LTM):
                 EV/EBITDA = enterprise value / EBITDA
                 P/E       = share price / earnings per share
               Negative multiples (losses) are left out, not counted as cheap.
  3. Range     25th percentile, median and 75th percentile of each multiple.
               Quartiles, not the full range: one odd peer can't stretch it.
  4. Implied   price per share for the target at those multiples:
                 EV/EBITDA: (multiple x target EBITDA - net debt) / shares
                 P/E:       multiple x target EPS

Every figure here is Yahoo's, for the target AND the peers, on purpose: a
multiple only means something if both sides of the comparison are measured
the same way. (Yahoo's enterprise value counts leases as debt; the DCF's SEC
numbers don't. Mixing them would make the target look cheaper or dearer than
it is.)

For research and learning only. Not investment advice.
"""

import json
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

import config

PEER_CACHE = config.CACHE_DIR / "peers"
PEER_FIELDS = ["shortName", "longName", "quoteType", "financialCurrency", "marketCap",
               "enterpriseValue", "ebitda", "trailingEps", "currentPrice",
               "regularMarketPrice"]


class CompsUnavailable(Exception):
    """Raised when there aren't enough usable peers for an honest comparison."""


def _peer_info(ticker: str) -> dict:
    """Yahoo's figures for one company, cached on disk for COMPS_CACHE_DAYS."""
    path = config.ticker_file(PEER_CACHE, ticker)
    if path.exists():
        age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
        if age < timedelta(days=config.COMPS_CACHE_DAYS):
            return json.loads(path.read_text())
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}
    data = {k: info.get(k) for k in PEER_FIELDS}
    data["pulled_at"] = datetime.now().isoformat(timespec="seconds")
    PEER_CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    time.sleep(config.PAUSE_SECONDS)       # be polite to Yahoo
    return data


def find_peers(target: str, industry_key: str | None, target_mcap: float,
               manual: list | None = None) -> tuple[list, str]:
    """Return (peer tickers, how they were chosen)."""
    if manual:
        peers = [p.upper().replace(".", "-") for p in manual if p.upper() != target]
        return peers, "your list"
    if not industry_key:
        raise CompsUnavailable("Yahoo gives no industry for this company, so peers "
                               "can't be picked automatically. Pass your own list.")
    try:
        top = yf.Industry(industry_key).top_companies
    except Exception as err:
        raise CompsUnavailable(f"Yahoo's industry list failed ({err}).")
    if top is None or top.empty:
        raise CompsUnavailable(f"Yahoo lists no companies in '{industry_key}'.")
    candidates = [t.replace(".", "-") for t in top.index if t.replace(".", "-") != target]

    rows = []
    for t in candidates:
        d = _peer_info(t)
        if (d.get("quoteType") == "EQUITY" and d.get("financialCurrency") == "USD"
                and d.get("marketCap")):
            rows.append((t, d["marketCap"]))
    if not rows:
        raise CompsUnavailable("No US-dollar peers found in the industry.")
    # Closest in size: distance in log terms, so 2x bigger and 2x smaller
    # count as equally far away.
    rows.sort(key=lambda r: abs(np.log(r[1] / target_mcap)))
    peers = [t for t, _ in rows[:config.COMPS_MAX_PEERS]]
    return peers, f"Yahoo industry '{industry_key}', the {len(peers)} closest in market cap"


def peer_table(peers: list) -> pd.DataFrame:
    """One row per peer, $ millions except per-share figures."""
    rows = []
    for t in peers:
        d = _peer_info(t)
        price = d.get("currentPrice") or d.get("regularMarketPrice")
        m = lambda v: v / 1e6 if v else np.nan
        rows.append({"ticker": t, "name": d.get("shortName") or d.get("longName") or t,
                     "market_cap": m(d.get("marketCap")),
                     "ev": m(d.get("enterpriseValue")), "ebitda": m(d.get("ebitda")),
                     "price": price or np.nan, "eps": d.get("trailingEps") or np.nan})
    df = pd.DataFrame(rows).set_index("ticker")
    df["ev_ebitda"] = np.where(df["ebitda"] > 0, df["ev"] / df["ebitda"], np.nan)
    df["pe"] = np.where(df["eps"] > 0, df["price"] / df["eps"], np.nan)
    return df


def _quartiles(s: pd.Series) -> dict | None:
    s = s.dropna()
    if len(s) < config.COMPS_MIN_PEERS:
        return None
    # pandas' default ("linear") quantile = Excel's QUARTILE, so the two agree.
    return {"q1": s.quantile(0.25), "median": s.median(), "q3": s.quantile(0.75),
            "n": len(s)}


def run_comps(i, peers: list, how: str) -> dict:
    """i = dcf.Inputs (its .yahoo dict holds the target's LTM figures)."""
    y = i.yahoo
    price = y.get("currentPrice") or y.get("regularMarketPrice") or i.price
    mcap, ev = (y.get("marketCap") or 0) / 1e6, (y.get("enterpriseValue") or 0) / 1e6
    ebitda, eps = (y.get("ebitda") or 0) / 1e6, y.get("trailingEps") or 0
    shares = mcap / price if price else 0
    net_debt = ev - mcap          # Yahoo's definition, same as the peers'

    table = peer_table(peers)
    out = {"peers": table, "how": how, "target": {
        "price": price, "market_cap": mcap, "ev": ev, "ebitda": ebitda, "eps": eps,
        "net_debt": net_debt, "shares": shares}, "multiples": {}, "notes": []}

    ev_q, pe_q = _quartiles(table["ev_ebitda"]), _quartiles(table["pe"])
    if ev_q and ebitda > 0 and shares > 0 and ev:
        out["multiples"]["EV/EBITDA"] = {
            **ev_q, **{f"price_{k}": (ev_q[k] * ebitda - net_debt) / shares
                       for k in ("q1", "median", "q3")}}
    else:
        out["notes"].append("EV/EBITDA comps skipped: " + (
            "fewer than %d peers with positive EBITDA." % config.COMPS_MIN_PEERS
            if not ev_q else "the company's own EBITDA is negative or missing."))
    if pe_q and eps > 0:
        out["multiples"]["P/E"] = {
            **pe_q, **{f"price_{k}": pe_q[k] * eps for k in ("q1", "median", "q3")}}
    else:
        out["notes"].append("P/E comps skipped: " + (
            "fewer than %d peers with positive earnings." % config.COMPS_MIN_PEERS
            if not pe_q else "the company's own earnings are negative or missing."))
    if not out["multiples"]:
        raise CompsUnavailable(" ".join(out["notes"]))
    return out


def print_comps(c: dict):
    t = c["target"]
    print(f"\nComparable companies ({c['how']}), trailing 12 months, Yahoo figures:")
    show = c["peers"][["name", "market_cap", "ev_ebitda", "pe"]].copy()
    show["name"] = show["name"].str[:28]
    print(show.to_string(float_format=lambda v: f"{v:,.1f}",
                         header=["Name", "Mkt cap $m", "EV/EBITDA", "P/E"]))
    for name, mlt in c["multiples"].items():
        print(f"  {name:9} 25th {mlt['q1']:5.1f}x  median {mlt['median']:5.1f}x  "
              f"75th {mlt['q3']:5.1f}x  ({mlt['n']} peers)  -> implied "
              f"${mlt['price_q1']:,.2f} to ${mlt['price_q3']:,.2f}, "
              f"median ${mlt['price_median']:,.2f}  vs price ${t['price']:,.2f}")
    for n in c["notes"]:
        print(f"  - {n}")
