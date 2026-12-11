"""Audit the DCF: run it on the screener's latest top 25 plus a few steady
control stocks, and flag every result that looks suspicious.

Nothing is logged to the prediction tracker and no Excel is written: this
is a check of the model, not a set of calls. The point is to catch bad
inputs and bad assumptions BEFORE a number gets published.

Run:  .\\.venv\\Scripts\\python.exe audit.py
Out:  audit\\audit_<date>.csv  (one row per stock, flags spelled out)
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

import config
import dcf

# Steady, well-known businesses. If the model is badly off on these, the
# problem is the method, not a cycle.
CONTROLS = ["HD", "MSFT", "KO", "PG", "JNJ", "MSI", "ABBV"]

# Flag thresholds. Each one is a reason to look by hand, not a verdict.
MAX_GAP = 0.50            # model value more than 50% above or below price
MAX_ANALYST_GAP = 0.50    # model more than 50% away from analysts' average target
BETA_RANGE = (0.6, 2.5)   # raw betas outside this are usually noise
MAX_MINORITY = 0.10       # minority interest over 10% of equity value
MAX_JUMP = 0.50           # sales or operating cash flow moving 50%+ in a year
MAX_TV_SHARE = 0.85       # terminal value over 85% of enterprise value

OUT_DIR = Path(__file__).parent / "audit"


def top25() -> list:
    s = pd.read_csv(config.SCREENER_LOG)
    s = s[s["universe"] == "sp1500"]
    latest = s["date"].max()
    return list(s[s["date"] == latest].sort_values("rank")["ticker"])


def jumps(vals: list) -> float:
    """Largest year-to-year change, as a share of the earlier year."""
    out = 0.0
    for a, b in zip(vals, vals[1:]):
        if a and abs(a) > 0:
            out = max(out, abs(b / a - 1))
    return out


def audit_one(t: str) -> dict:
    row = {"ticker": t}
    try:
        i = dcf.get_inputs(t)
        r = dcf.run_dcf(i)
    except dcf.DCFRefused as e:
        return {**row, "status": "refused", "flags": f"model refused: {e}"}
    except Exception as e:                      # a crash is itself a finding
        return {**row, "status": "error", "flags": f"crashed: {type(e).__name__}: {e}"}

    info = {}
    try:
        info = yf.Ticker(t).info or {}
    except Exception:
        pass
    target = info.get("targetMeanPrice")
    equity = r["equity"]
    flags = []
    if abs(r["upside"]) > MAX_GAP:
        flags.append(f"value {r['upside']:+.0%} vs price")
    if target and abs(r["per_share"] / target - 1) > MAX_ANALYST_GAP:
        flags.append(f"value {r['per_share'] / target - 1:+.0%} vs analysts' ${target:.0f}")
    if not BETA_RANGE[0] <= i.beta <= BETA_RANGE[1]:
        flags.append(f"raw beta {i.beta:.2f}")
    if equity > 0 and i.minority_m / equity > MAX_MINORITY:
        flags.append(f"minority interest {i.minority_m / equity:.0%} of equity")
    if equity <= 0:
        flags.append("equity value negative")
    if jumps(i.revenue) > MAX_JUMP:
        flags.append(f"sales jump {jumps(i.revenue):.0%}")
    if jumps(i.ocf) > MAX_JUMP:
        flags.append(f"cash flow jump {jumps(i.ocf):.0%}")
    yahoo = [k for k in ("revenue", "ocf", "capex", "debt", "cash", "shares")
             if not str(i.sources.get(k, "")).startswith("SEC")]
    if yahoo:
        flags.append("not from SEC: " + ", ".join(yahoo))
    if r["tv_share"] > MAX_TV_SHARE:
        flags.append(f"terminal value {r['tv_share']:.0%} of EV")
    flags += [n for n in i.notes if n.startswith("WARNING")]

    return {**row, "status": "ok", "name": i.name, "sector": i.sector,
            "cyclical": r["cyclical"], "price": round(i.price, 2),
            "value": round(r["per_share"], 2), "upside": round(r["upside"], 3),
            "boom_value": None if r["boom_per_share"] is None else round(r["boom_per_share"], 2),
            "analyst_target": target, "raw_beta": round(i.beta, 2),
            "wacc": round(r["wacc"]["wacc"], 4), "start_growth": round(r["start_growth"], 3),
            "terminal_margin": round(r["terminal_margin"], 3),
            "sales_level": round(r["sales_level"], 2), "tv_share": round(r["tv_share"], 2),
            "n_flags": len(flags), "flags": " | ".join(flags)}


def main():
    tickers = top25() + [c for c in CONTROLS if c not in top25()]
    if len(sys.argv) > 1:
        tickers = [a.upper() for a in sys.argv[1:]]
    rows = []
    for k, t in enumerate(tickers, 1):
        print(f"[{k}/{len(tickers)}] {t}", flush=True)
        rows.append(audit_one(t))
    df = pd.DataFrame(rows)
    df["group"] = ["control" if t in CONTROLS else "top 25" for t in df["ticker"]]
    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / f"audit_{date.today().isoformat()}.csv"
    df.to_csv(path, index=False)

    pd.set_option("display.width", 220, "display.max_colwidth", 120)
    ok = df[df["status"] == "ok"]
    print(f"\nAUDIT: {len(df)} stocks, {len(ok)} valued, "
          f"{(df['status'] != 'ok').sum()} refused or crashed, "
          f"{(ok['n_flags'] > 0).sum()} valued with flags")
    print(ok[["ticker", "group", "price", "value", "upside", "analyst_target", "raw_beta",
              "wacc", "n_flags"]].to_string(index=False))
    print("\nFlags:")
    for _, r in df[df["flags"].fillna("") != ""].iterrows():
        print(f"  {r['ticker']:6} {r['flags']}")
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
