"""
data.py: pull prices and fundamentals from Yahoo Finance (via yfinance),
cache them to disk, and turn them into one clean table of metrics.

Three steps:
  1. get_prices()        one bulk download of ~13 months of prices
  2. get_fundamentals()  one stock at a time, paused, retried, cached
  3. build_metrics()     combine both, convert units, blank out bad values
"""

import json
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

import config

# The fields we keep from Yahoo's big "info" dictionary for each stock.
INFO_FIELDS = [
    "shortName", "trailingPE", "enterpriseToEbitda", "freeCashflow",
    "marketCap", "returnOnEquity", "operatingMargins", "debtToEquity",
    "revenueGrowth", "earningsGrowth", "priceToBook", "bookValue",
]


def _is_fresh(path, max_age_days) -> bool:
    """True if the file exists and is younger than max_age_days."""
    if not path.exists():
        return False
    age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
    return age < timedelta(days=max_age_days)


# ---------------------------------------------------------------------------
# 1. Prices
# ---------------------------------------------------------------------------
def get_prices(tickers) -> pd.DataFrame:
    """Daily adjusted closing prices: one column per stock, one row per day.

    One bulk call is much faster than 500 single calls, and far less likely
    to get us rate-limited by Yahoo.
    """
    if _is_fresh(config.PRICES_CACHE, config.PRICES_MAX_AGE_DAYS):
        prices = pd.read_csv(config.PRICES_CACHE, index_col=0, parse_dates=True)
        print(f"Prices: loaded from cache ({prices.shape[1]} stocks).")
        # Patch any blanks left by an earlier run, and save the fixed copy.
        fixed = _retry_missing_prices(prices.copy(), tickers)
        if not fixed.equals(prices):
            fixed.to_csv(config.PRICES_CACHE)
        return fixed

    print(f"Prices: downloading {config.PRICE_HISTORY_PERIOD} for "
          f"{len(tickers)} stocks in one bulk call...")
    raw = yf.download(
        list(tickers),
        period=config.PRICE_HISTORY_PERIOD,
        auto_adjust=True,   # adjust for splits and dividends, so returns are real
        progress=False,
        threads=True,
    )
    prices = raw["Close"].dropna(how="all")
    prices = _retry_missing_prices(prices, tickers)

    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    prices.to_csv(config.PRICES_CACHE)
    print(f"Prices: got {prices.shape[1]} stocks x {prices.shape[0]} days.")
    return prices


def _retry_missing_prices(prices: pd.DataFrame, tickers) -> pd.DataFrame:
    """Re-download, one at a time, any stock the bulk call came back empty for.

    The bulk download runs many requests in parallel, and they share a small
    yfinance cache file. Occasionally two collide ("database is locked") and a
    stock comes back blank even though Yahoo has its data. Retrying those few
    stocks one by one, with no parallelism, fixes it.
    """
    empty = [t for t in tickers if t not in prices.columns or prices[t].isna().all()]
    if not empty:
        return prices
    print(f"Prices: retrying {len(empty)} stock(s) one at a time: {', '.join(empty)}")
    for t in empty:
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                one = yf.download(t, period=config.PRICE_HISTORY_PERIOD,
                                  auto_adjust=True, progress=False, threads=False)
                series = one["Close"].squeeze()
                if series.dropna().empty:
                    raise ValueError("no prices returned")
                prices[t] = series.reindex(prices.index)
                break
            except Exception as err:
                if attempt == config.MAX_RETRIES:
                    print(f"  {t}: still no prices ({err}); momentum will be missing")
                time.sleep(2 ** attempt)
    return prices


def momentum(prices: pd.DataFrame) -> pd.DataFrame:
    """12-1 month return and 6 month return for each stock.

    12-1 means: the return from 12 months ago to 1 month ago. We skip the most
    recent month on purpose: research shows stocks tend to partly reverse their
    last month's move, so including it adds noise to the momentum signal.

    We use calendar dates (not "252 trading days") and take the last close on
    or before each date, so holidays don't shift the windows.
    """
    last_day = prices.index[-1]

    def price_on_or_before(days_ago):
        target = last_day - pd.Timedelta(days=days_ago)
        return prices.loc[:target].iloc[-1]

    p_now = prices.iloc[-1]
    p_1m = price_on_or_before(30)
    p_6m = price_on_or_before(182)
    p_12m = price_on_or_before(365)

    out = pd.DataFrame({
        "mom_12_1": p_1m / p_12m - 1,
        "mom_6": p_now / p_6m - 1,
    })
    out.index.name = "ticker"
    # A stock that IPO'd recently has no price 12 months ago -> NaN, which is
    # correct: we can't compute that return honestly.
    return out


# ---------------------------------------------------------------------------
# 2. Fundamentals
# ---------------------------------------------------------------------------
def _fetch_one(ticker: str) -> dict:
    """Pull one stock's fundamentals, retrying on failure.

    Waits longer after each failure (2s, 4s, 8s...) because the usual cause is
    Yahoo rate-limiting us, and hammering it again immediately makes that worse.
    """
    last_err = None
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            info = yf.Ticker(ticker).info
            # Yahoo sometimes returns an almost-empty dict instead of an error.
            if not info or info.get("marketCap") is None:
                raise ValueError("empty or missing market cap")
            return {k: info.get(k) for k in INFO_FIELDS}
        except Exception as err:
            last_err = err
            time.sleep(2 ** attempt)
    raise RuntimeError(f"{ticker}: failed after {config.MAX_RETRIES} tries ({last_err})")


def get_fundamentals(tickers) -> tuple[pd.DataFrame, dict]:
    """Fundamentals for every stock, using the disk cache where it's fresh.

    Each stock is saved to its own JSON file right after it's pulled. If the
    run crashes at stock 300, the next run picks up from 301 instead of
    starting over.

    Returns (table, failures) where failures maps ticker -> error message.
    """
    config.FUNDAMENTALS_CACHE.mkdir(parents=True, exist_ok=True)
    rows, failures = {}, {}
    to_pull = [t for t in tickers
               if not _is_fresh(config.ticker_file(config.FUNDAMENTALS_CACHE, t),
                                config.FUNDAMENTALS_MAX_AGE_DAYS)]
    print(f"Fundamentals: {len(tickers) - len(to_pull)} cached, "
          f"{len(to_pull)} to pull.")

    for i, t in enumerate(to_pull, 1):
        try:
            data = _fetch_one(t)
            data["pulled_at"] = datetime.now().isoformat(timespec="seconds")
            config.ticker_file(config.FUNDAMENTALS_CACHE, t).write_text(json.dumps(data))
        except Exception as err:
            failures[t] = str(err)
        if i % 50 == 0 or i == len(to_pull):
            print(f"  pulled {i}/{len(to_pull)} ({len(failures)} failed so far)")
        time.sleep(config.PAUSE_SECONDS)

    for t in tickers:
        path = config.ticker_file(config.FUNDAMENTALS_CACHE, t)
        if path.exists() and t not in failures:
            rows[t] = json.loads(path.read_text())

    table = pd.DataFrame.from_dict(rows, orient="index")
    table.index.name = "ticker"
    return table, failures


# ---------------------------------------------------------------------------
# 3. Clean metrics
# ---------------------------------------------------------------------------
def build_metrics(universe: pd.DataFrame, fundamentals: pd.DataFrame,
                  mom: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Combine everything into one row per stock with the 11 metrics.

    Returns (metrics, cleaning_log). The log records every value we blanked
    out and why, so nothing disappears silently.
    """
    f = fundamentals.reindex(universe["ticker"])
    df = universe.set_index("ticker").copy()
    log = []

    def blank(mask, column, reason):
        """Set df[column] to NaN where mask is True, and log each one."""
        mask = mask.fillna(False)
        for t in df.index[mask & df[column].notna()]:
            log.append({"ticker": t, "metric": column,
                        "bad_value": df.at[t, column], "reason": reason})
        df.loc[mask, column] = np.nan

    # Raw metrics straight from Yahoo
    df["pe"] = f["trailingPE"]
    df["ev_ebitda"] = f["enterpriseToEbitda"]
    df["fcf_yield"] = f["freeCashflow"] / f["marketCap"]
    df["pb"] = f["priceToBook"]
    df["roe"] = f["returnOnEquity"]
    df["op_margin"] = f["operatingMargins"]
    # Yahoo reports debt/equity as a percent (150 means 1.5x). Convert to x.
    df["debt_to_equity"] = f["debtToEquity"] / 100
    df["rev_growth"] = f["revenueGrowth"]
    df["eps_growth"] = f["earningsGrowth"]
    df = df.join(mom)
    df["market_cap"] = f["marketCap"]
    df["pulled_at"] = f["pulled_at"]

    # Force numbers: Yahoo occasionally sends "Infinity" or text.
    for col in config.METRICS:
        df[col] = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan)

    # --- Bad values -> missing -------------------------------------------
    # Negative P/E: the company lost money. A P/E of -20 isn't "cheaper" than
    # a P/E of 15, it's a different situation entirely, so ranking it would mislead.
    blank(df["pe"] <= 0, "pe", "negative P/E (unprofitable)")
    # Negative EV/EBITDA: either EBITDA is negative or the company holds more
    # cash than its market cap + debt. Either way the ratio means nothing.
    blank(df["ev_ebitda"] <= 0, "ev_ebitda", "negative EV/EBITDA")
    # Negative equity (book value below zero): heavy buybacks can push equity
    # under zero, so ROE and debt/equity become meaningless or flip sign.
    neg_equity = pd.to_numeric(f["bookValue"], errors="coerce") <= 0
    blank(neg_equity, "roe", "negative shareholder equity")
    blank(neg_equity, "debt_to_equity", "negative shareholder equity")
    blank(neg_equity, "pb", "negative shareholder equity")
    # Implausibly tiny P/B: a Yahoo data error (see config.MIN_PLAUSIBLE_PB).
    blank(df["pb"] < config.MIN_PLAUSIBLE_PB, "pb", "implausible P/B (data error)")

    # Growth off a depressed base: cap, don't blank. "Earnings more than
    # doubled" is real information; "+13,005%" is mostly last year's collapse.
    for col in ("rev_growth", "eps_growth"):
        over = df[col].abs() > config.GROWTH_CAP
        for t in df.index[over]:
            log.append({"ticker": t, "metric": col, "bad_value": df.at[t, col],
                        "reason": f"capped at +/-{config.GROWTH_CAP:.0%} "
                                  "(growth off a depressed base)"})
        df[col] = df[col].clip(-config.GROWTH_CAP, config.GROWTH_CAP)

    # --- Metrics that don't apply ----------------------------------------
    # These aren't "missing", they're "not used" for that kind of company.
    # We blank them so they can't sneak into a score, but we don't log them as
    # data problems.
    fin = df["is_financial"]
    for col in config.FINANCIAL_SKIP:
        df.loc[fin, col] = np.nan
    for col in config.NON_FINANCIAL_SKIP:
        df.loc[~fin, col] = np.nan

    return df, pd.DataFrame(log, columns=["ticker", "metric", "bad_value", "reason"])


def applicable_metrics(is_financial: bool) -> list[str]:
    """Which metrics a stock is scored on, depending on whether it's a financial."""
    skip = config.FINANCIAL_SKIP if is_financial else config.NON_FINANCIAL_SKIP
    return [m for m in config.METRICS if m not in skip]


def find_exclusions(df: pd.DataFrame) -> pd.DataFrame:
    """Stocks that can't be scored fairly, with the reason.

    Rule from the build plan: drop a stock if any factor has zero usable
    metrics, or if more than half its applicable metrics are missing.
    """
    out = []
    for t, row in df.iterrows():
        metrics = applicable_metrics(row["is_financial"])
        missing = [m for m in metrics if pd.isna(row[m])]
        reasons = []
        for factor in config.FACTORS:
            in_factor = [m for m in metrics if config.METRICS[m]["factor"] == factor]
            if all(m in missing for m in in_factor):
                reasons.append(f"no usable {factor} metrics")
        if len(missing) / len(metrics) > config.MAX_MISSING_SHARE:
            reasons.append(f"{len(missing)} of {len(metrics)} metrics missing")
        if reasons:
            out.append({"ticker": t, "name": row["name"], "sector": row["sector"],
                        "reason": "; ".join(reasons),
                        "missing": ", ".join(missing)})
    return pd.DataFrame(out, columns=["ticker", "name", "sector", "reason", "missing"])
