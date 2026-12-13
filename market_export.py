"""
market_export.py: end-of-day option chains and earnings dates for the dashboard.

Writes two files next to the research data (research_export.OUT):
  options.json   for each watchlist stock, the next few expirations with every
                 strike within +/-30% of the price: bid, ask, last, implied
                 volatility, volume and open interest, as Yahoo shows them
  earnings.json  the next earnings date Yahoo lists for each stock

Both are end-of-day snapshots, stamped with when they were pulled. Yahoo's
option data is free but thin for small stocks (wide spreads, zero bids), and
its earnings dates are often estimates until the company confirms them, so
the dashboard labels both.

Run:  .\\.venv\\Scripts\\python.exe market_export.py            (watchlist)
      .\\.venv\\Scripts\\python.exe market_export.py NVDA COST  (plus extras)
Then ask Claude to publish the dashboard data.
"""

import json
import math
import sys
from datetime import date, datetime

import yfinance as yf

from research_export import OUT, WATCHLIST

EXPIRATIONS = 4        # nearest expirations kept per stock
STRIKE_BAND = 0.30     # strikes within +/-30% of the current price
MIN_DAYS = 2           # skip expirations closer than this (too little time to learn from)


def num(x, d=4):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, d)


def chain_for(t):
    tk = yf.Ticker(t.replace(".", "-"))
    info = tk.fast_info
    price = num(info.get("lastPrice") or info.get("last_price"), 2)
    if not price:
        raise ValueError("no price")
    exps = [e for e in (tk.options or []) if (date.fromisoformat(e) - date.today()).days >= MIN_DAYS]
    out = []
    for e in exps[:EXPIRATIONS]:
        oc = tk.option_chain(e)
        rows = []
        for kind, df in (("call", oc.calls), ("put", oc.puts)):
            df = df[(df["strike"] >= price * (1 - STRIKE_BAND)) & (df["strike"] <= price * (1 + STRIKE_BAND))]
            for _, r in df.iterrows():
                rows.append({"k": num(r["strike"], 2), "type": kind, "bid": num(r.get("bid"), 2),
                             "ask": num(r.get("ask"), 2), "last": num(r.get("lastPrice"), 2),
                             "iv": num(r.get("impliedVolatility")), "vol": int(r["volume"]) if num(r.get("volume")) else 0,
                             "oi": int(r["openInterest"]) if num(r.get("openInterest")) else 0})
        out.append({"exp": e, "days": (date.fromisoformat(e) - date.today()).days, "rows": rows})
    return {"price": price, "expirations": out}


def earnings_for(t):
    tk = yf.Ticker(t.replace(".", "-"))
    cal = tk.calendar or {}
    dates = cal.get("Earnings Date") if isinstance(cal, dict) else None
    dates = [d for d in (dates or []) if isinstance(d, date)]
    if not dates:
        return None
    nxt = min(dates)
    return {"date": nxt.isoformat(), "range_end": max(dates).isoformat() if len(dates) > 1 else None,
            "eps_estimate": num(cal.get("Earnings Average"), 2)}


def main(extra):
    tickers = list(dict.fromkeys(WATCHLIST + [x.upper() for x in extra]))
    pulled = datetime.now().isoformat(timespec="minutes")
    chains, earnings = {}, {}
    for n, t in enumerate(tickers, 1):
        print(f"[{n}/{len(tickers)}] {t}", flush=True)
        try:
            chains[t] = chain_for(t)
            print(f"   {sum(len(e['rows']) for e in chains[t]['expirations'])} contracts, "
                  f"{len(chains[t]['expirations'])} expirations")
        except Exception as err:
            print(f"   options: {err}")
        try:
            e = earnings_for(t)
            if e:
                earnings[t] = e
        except Exception as err:
            print(f"   earnings: {err}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "options.json").write_text(json.dumps(
        {"pulled": pulled, "source": "Yahoo Finance, end of day", "chains": chains}, separators=(",", ":")))
    (OUT / "earnings.json").write_text(json.dumps(
        {"pulled": pulled, "source": "Yahoo Finance; dates may be estimates until confirmed",
         "earnings": earnings}, separators=(",", ":")))
    print(f"\nDone: {len(chains)} option chains, {len(earnings)} earnings dates, in {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:])
