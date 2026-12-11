"""Download what the backtest needs: SEC filings for every company that was
in the S&P 500 since 2014, and monthly prices for each, plus SPY and RSP.

SEC data is cached in the same folder the screener uses (data/cache/sec).
Prices go to data/backtest/prices_close.csv (as traded, for market value)
and prices_adj.csv (adjusted for splits and dividends, for returns).
"""
import time

import pandas as pd
import yfinance as yf

import config
import sec

BT = config.DATA_DIR / "backtest"
BENCHMARKS = ["SPY", "RSP"]


def members() -> pd.DataFrame:
    m = pd.read_csv(BT / "members.csv")
    # The first two quarters' tables had no CIK column: borrow it from later
    # quarters for the same ticker.
    known = m.dropna(subset=["cik"]).drop_duplicates("ticker", keep="first").set_index("ticker")["cik"]
    m["cik"] = m["cik"].fillna(m["ticker"].map(known))
    # Prices are looked up by the company's ticker TODAY, found from its SEC
    # ID: Facebook's 2015 rows need META's prices, and a company that left the
    # S&P 500 but still trades keeps its history. Falls back to the old ticker.
    sec_map = {}
    try:
        for row in sec._cached_json(sec.SEC_CACHE / "company_tickers.json",
                                    "https://www.sec.gov/files/company_tickers.json").values():
            sec_map.setdefault(int(row["cik_str"]), row["ticker"].upper().replace(".", "-"))
    except sec.SECUnavailable:
        pass
    latest = m.sort_values("quarter").dropna(subset=["cik"]).groupby("cik")["ticker"].last()
    m["price_ticker"] = [sec_map.get(int(c)) if pd.notna(c) and int(c) in sec_map
                         else latest.get(c, t) if pd.notna(c) else t
                         for c, t in zip(m["cik"], m["ticker"])]
    return m


def download_sec(ciks):
    ok = fail = 0
    for k, cik in enumerate(sorted(set(int(c) for c in ciks)), 1):
        path = sec.SEC_CACHE / f"CIK{cik:010d}.json"
        fresh = path.exists()
        try:
            sec._cached_json(path, f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
            ok += 1
        except sec.SECUnavailable:
            fail += 1
        if not fresh:
            time.sleep(0.15)          # the SEC allows 10 requests a second
        if k % 100 == 0:
            print(f"  SEC: {k} companies ({fail} unavailable)", flush=True)
    print(f"  SEC: {ok} downloaded or cached, {fail} unavailable", flush=True)


def download_prices(tickers):
    closes, adjs, splits = [], [], []
    tickers = sorted(set(tickers)) + BENCHMARKS
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        d = yf.download(chunk, start="2012-12-01", auto_adjust=False, progress=False,
                        group_by="column", threads=True, actions=True)
        closes.append(d["Close"]); adjs.append(d["Adj Close"])
        if "Stock Splits" in d:
            sp = d["Stock Splits"].stack()
            splits.append(sp[sp > 0])
        print(f"  prices: {min(i + 100, len(tickers))} of {len(tickers)}", flush=True)
        time.sleep(2)
    close = pd.concat(closes, axis=1).resample("ME").last()
    adj = pd.concat(adjs, axis=1).resample("ME").last()
    close.to_csv(BT / "prices_close.csv"); adj.to_csv(BT / "prices_adj.csv")
    # Yahoo's "Close" is already divided by every LATER split (Apple's 2019
    # close shows as ~$49, not ~$197), so market values need the split list.
    sp = pd.concat(splits) if splits else pd.Series(dtype=float)
    sp.rename_axis(["date", "ticker"]).rename("ratio").reset_index().to_csv(BT / "splits.csv", index=False)
    have = adj.notna().any()
    print(f"  prices: {int(have.sum())} of {len(tickers)} tickers found on Yahoo", flush=True)


def retry_missing(min_months: int = 12):
    """Re-download, one at a time, tickers whose prices came back (nearly)
    empty: Yahoo rate-limits big batches and silently drops some (AES, EA).
    Companies that were bought out or went bankrupt stay empty: Yahoo
    deletes a delisted ticker's whole history."""
    close = pd.read_csv(BT / "prices_close.csv", index_col=0, parse_dates=True)
    adj = pd.read_csv(BT / "prices_adj.csv", index_col=0, parse_dates=True)
    sp = pd.read_csv(BT / "splits.csv", parse_dates=["date"])
    thin = [t for t in close.columns if close[t].notna().sum() < min_months]
    got = 0
    for t in thin:
        try:
            d = yf.download(t, start="2012-12-01", auto_adjust=False, progress=False, actions=True)
        except Exception:
            continue
        if d is None or d.empty:
            continue
        d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
        c_m = d["Close"].resample("ME").last()
        if c_m.notna().sum() < min_months:
            continue
        close[t] = c_m.reindex(close.index)
        adj[t] = d["Adj Close"].resample("ME").last().reindex(adj.index)
        if "Stock Splits" in d:
            s_ = d["Stock Splits"][d["Stock Splits"] > 0]
            sp = pd.concat([sp[sp["ticker"] != t], pd.DataFrame(
                {"date": s_.index, "ticker": t, "ratio": s_.values})])
        got += 1
        time.sleep(1)
    close.to_csv(BT / "prices_close.csv"); adj.to_csv(BT / "prices_adj.csv")
    sp.to_csv(BT / "splits.csv", index=False)
    print(f"  retried {len(thin)} thin tickers, recovered {got}", flush=True)


if __name__ == "__main__":
    m = members()
    download_prices(set(m["price_ticker"]) | set(m["ticker"]))
    retry_missing()
    download_sec(m["cik"].dropna().unique())
