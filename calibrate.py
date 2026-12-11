"""Calibrate long-run (terminal) growth against the market itself.

The equity risk premium (config.EQUITY_RISK_PREMIUM) is Damodaran's
*implied* premium: the return that makes the S&P 500's price add up, given
his growth assumptions. Pairing it with a terminal growth rate far below his
called the whole market 25-35% overvalued, so steady companies (Microsoft,
Coca-Cola, Motorola) all came out "overvalued" for no reason of their own.

This runs the DCF on large, steady, non-financial S&P 500 companies at
several terminal growth rates and prints the median value vs price. The
rate where the median is closest to zero is the one that values the
typical stock at its price; individual stocks are then judged against that.

Run:  .\\.venv\\Scripts\\python.exe calibrate.py
"""
import time

import numpy as np
import pandas as pd

import config
import dcf

# 50 of the largest S&P 500 companies, leaving out banks, insurers and REITs
# (the DCF refuses those) and the boom-and-bust industries (valued on a
# normal cycle, so not a test of the steady case).
SAMPLE = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "AVGO", "TSLA", "LLY", "UNH",
          "XOM", "JNJ", "PG", "HD", "COST", "ABBV", "MRK", "KO", "PEP", "WMT",
          "ORCL", "CRM", "ADBE", "CSCO", "ACN", "MCD", "TMO", "ABT", "DHR", "TXN",
          "QCOM", "INTU", "AMGN", "HON", "UNP", "LOW", "IBM", "CAT", "GE", "SBUX",
          "NKE", "LMT", "MDT", "ISRG", "BKNG", "ADP", "SYK", "MSI", "TJX", "PM"]
RATES = [0.025, 0.03, 0.035, 0.04, 0.045]


def main():
    inputs = {}
    for k, t in enumerate(SAMPLE, 1):
        for attempt in range(3):
            try:
                inputs[t] = dcf.get_inputs(t)
                break
            except dcf.DCFRefused as e:
                print(f"[{k}] {t}: refused ({str(e)[:60]})")
                break
            except Exception as e:
                print(f"[{k}] {t}: {type(e).__name__}, retry in 60s")
                time.sleep(60)
        print(f"[{k}/{len(SAMPLE)}] {t}", flush=True)
    old = config.TERMINAL_GROWTH
    rows = []
    for g in RATES:
        config.TERMINAL_GROWTH = g
        for t, i in inputs.items():
            if dcf.is_cyclical(i):
                continue
            try:
                rows.append({"g": g, "ticker": t, "upside": dcf.run_dcf(i)["upside"]})
            except dcf.DCFRefused:
                pass
    config.TERMINAL_GROWTH = old
    df = pd.DataFrame(rows)
    piv = df.pivot(index="ticker", columns="g", values="upside")
    print("\nValue vs price by terminal growth (steady companies only):")
    print(piv.map(lambda v: f"{v:+.0%}").to_string())
    s = df.groupby("g")["upside"].agg(
        median="median", share_over=lambda u: (u > 0).mean(),
        within_30=lambda u: (u.abs() <= 0.30).mean(), stocks="count")
    print("\nSummary:")
    print(s.to_string(float_format=lambda v: f"{v:+.1%}" if abs(v) < 5 else f"{v:.0f}"))
    best = s["median"].abs().idxmin()
    print(f"\nClosest to the market: terminal growth {best:.1%} "
          f"(median {s.loc[best, 'median']:+.1%}). Risk-free rate is the ceiling.")
    piv.to_csv(config.ROOT / "audit" / "calibration.csv")


if __name__ == "__main__":
    main()
