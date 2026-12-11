"""Industry betas: the median beta of each industry's S&P 1500 stocks.

One stock's measured beta is noisy: Yahoo had Johnson & Johnson and AbbVie
at 0.20, which made their discount rate barely above Treasuries. The median
of every stock in the same industry is far steadier, and is what valuation
textbooks call a "bottom-up" beta. The DCF uses it in place of the stock's
own (see dcf.raw_beta).

Each stock's beta: 5 years of weekly returns against SPY (at least
BETA_MIN_WEEKS). An industry needs INDUSTRY_MIN_STOCKS measured stocks;
smaller ones use their sector's median.

Run (rebuild yearly):  .\\.venv\\Scripts\\python.exe industry_betas.py
Out:                   data\\industry_betas.csv
"""
import pandas as pd
import yfinance as yf

import config


def main():
    u = pd.concat([pd.read_csv(config.DATA_DIR / f"sp{n}_tickers.csv") for n in (500, 400, 600)])
    u = u.drop_duplicates("ticker").set_index("ticker")
    tickers = [t.replace(".", "-") for t in u.index]
    px = yf.download(tickers + [config.BENCHMARK], period="5y", interval="1wk",
                     auto_adjust=True, progress=False, threads=True)["Close"]
    r = px.pct_change(fill_method=None)
    m = r[config.BENCHMARK]
    betas = {}
    for t in tickers:
        if t not in r:
            continue
        both = pd.concat([r[t], m], axis=1).dropna()
        if len(both) >= config.BETA_MIN_WEEKS:
            betas[t.replace("-", ".")] = both.iloc[:, 0].cov(both.iloc[:, 1]) / both.iloc[:, 1].var()
    u["beta"] = pd.Series(betas)
    sector = u.groupby("sector")["beta"].median()
    g = u.groupby("sub_industry")["beta"].agg(["median", "count"]).join(
        u.groupby("sub_industry")["sector"].first())
    g["industry_beta"] = [row["median"] if row["count"] >= config.INDUSTRY_MIN_STOCKS
                          else sector[row["sector"]] for _, row in g.iterrows()]
    g["basis"] = ["industry" if c >= config.INDUSTRY_MIN_STOCKS else "sector"
                  for c in g["count"]]
    out = g.rename(columns={"median": "own_median", "count": "stocks"}).round(3)
    out.to_csv(config.INDUSTRY_BETAS_FILE)
    print(f"Measured {len(betas)} of {len(tickers)} stocks; "
          f"{len(out)} industries ({(out['basis'] == 'sector').sum()} use the sector median).")
    print(out.sort_values("industry_beta").to_string())
    print(f"\nSaved: {config.INDUSTRY_BETAS_FILE}")


if __name__ == "__main__":
    main()
