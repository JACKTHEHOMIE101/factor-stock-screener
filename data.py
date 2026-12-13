"""
data.py: pull prices and fundamentals from Yahoo Finance (via yfinance),
cache them to disk, and turn them into one clean table of metrics.

Three steps:
  1. get_prices()        one bulk download of ~13 months of prices
  2. get_fundamentals()  one stock at a time, paused, retried, cached
  3. build_metrics()     combine both, convert units, blank out bad values
"""

import json
import os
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


def _fetch_quarters(ticker: str) -> dict:
    """The last several quarters of net income, as reported and without
    one-time items ("Normalized Income" in Yahoo's income statement).

    Used to take one-time gains and charges (an asset sale, a settlement) out
    of P/E and earnings growth. Returns lists aligned to q_dates, newest
    first, with None where Yahoo has no figure. Never raises: a stock without
    a statement simply falls back to Yahoo's own P/E and growth.
    """
    empty = {"q_dates": [], "q_net": [], "q_norm": []}
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            qi = yf.Ticker(ticker).quarterly_income_stmt
            break
        except Exception:
            time.sleep(2 ** attempt)
    else:
        return empty
    if qi is None or qi.empty or "Normalized Income" not in qi.index \
            or "Net Income Common Stockholders" not in qi.index:
        return empty

    def vals(row):
        return [None if pd.isna(v) else float(v) for v in qi.loc[row]]

    return {"q_dates": [pd.Timestamp(c).date().isoformat() for c in qi.columns],
            "q_net": vals("Net Income Common Stockholders"),
            "q_norm": vals("Normalized Income")}


# A quarter is 13 weeks; allow for 52/53-week calendars and late filers.
QUARTER_GAP_DAYS = (80, 100)
# The annual fallback is used only if the fiscal year ended within this long.
ANNUAL_FCF_MAX_AGE_DAYS = 456     # 15 months


def _fetch_cashflow(ticker: str) -> dict:
    """Free cash flow = operating cash flow - capital spending, trailing 12 months.

    Built from Yahoo's cash flow statement, not its "freeCashflow" summary
    field: that field is a data vendor's "levered" estimate that disagreed
    with the SEC filings by over 1 point of yield for 60% of stocks (Microsoft
    showed 0.09% against 1.8% in its filings; Harley-Davidson showed 92%).
    This is also the definition the backtest scores (backtest.py).

    First choice: the four latest quarters, only if they are consecutive
    (Yahoo sometimes skips a quarter, and four non-adjacent quarters are not a
    year). Fallback: the latest fiscal year, if it ended within 15 months.
    Otherwise nothing: a blank is scored as missing rather than guessed.
    Never raises.
    """
    out = {"fcf_ttm": None, "fcf_end": None, "fcf_basis": "no cash flow statement"}

    def pull(attr):
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                return getattr(yf.Ticker(ticker), attr)
            except Exception:
                time.sleep(2 ** attempt)
        return None

    def rows(cf):
        if cf is None or cf.empty or "Operating Cash Flow" not in cf.index                 or "Capital Expenditure" not in cf.index:
            return []
        cf = cf.loc[["Operating Cash Flow", "Capital Expenditure"]].T.dropna()
        cf.index = pd.to_datetime(cf.index)
        return [(d, r["Operating Cash Flow"], r["Capital Expenditure"])
                for d, r in cf.sort_index(ascending=False).iterrows()]

    q = rows(pull("quarterly_cashflow"))[:4]
    if len(q) == 4 and all(QUARTER_GAP_DAYS[0] <= (q[i][0] - q[i + 1][0]).days
                           <= QUARTER_GAP_DAYS[1] for i in range(3)):
        ocf, capex = sum(r[1] for r in q), sum(r[2] for r in q)
        return {"fcf_ttm": float(ocf - abs(capex)), "fcf_end": q[0][0].date().isoformat(),
                "fcf_basis": "last 4 quarters"}

    a = rows(pull("cashflow"))
    if a and (pd.Timestamp.now() - a[0][0]).days <= ANNUAL_FCF_MAX_AGE_DAYS:
        d, ocf, capex = a[0]
        return {"fcf_ttm": float(ocf - abs(capex)), "fcf_end": d.date().isoformat(),
                "fcf_basis": "latest fiscal year"}
    if q or a:
        out["fcf_basis"] = "quarters not consecutive and no recent fiscal year"
    return out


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
            data.update(_fetch_quarters(t))
            data.update(_fetch_cashflow(t))
            data["pulled_at"] = datetime.now().isoformat(timespec="seconds")
            config.ticker_file(config.FUNDAMENTALS_CACHE, t).write_text(json.dumps(data))
        except Exception as err:
            failures[t] = str(err)
        if i % 50 == 0 or i == len(to_pull):
            print(f"  pulled {i}/{len(to_pull)} ({len(failures)} failed so far)")
        time.sleep(config.PAUSE_SECONDS)

    # Files cached before quarterly earnings were added: fetch just those and
    # merge them in, keeping the file's age so the rest still expires on time.
    older = [t for t in tickers if t not in to_pull
             and "q_dates" not in json.loads(
                 config.ticker_file(config.FUNDAMENTALS_CACHE, t).read_text())]
    if older:
        print(f"Quarterly earnings: {len(older)} cached stocks to top up.")
    for i, t in enumerate(older, 1):
        path = config.ticker_file(config.FUNDAMENTALS_CACHE, t)
        stamp = path.stat().st_mtime
        data = json.loads(path.read_text())
        data.update(_fetch_quarters(t))
        path.write_text(json.dumps(data))
        os.utime(path, (stamp, stamp))
        if i % 100 == 0 or i == len(older):
            print(f"  topped up {i}/{len(older)}")
        time.sleep(config.PAUSE_SECONDS)

    # Same for files cached before free cash flow came from the statements.
    no_cf = [t for t in tickers if t not in to_pull and t not in failures
             and config.ticker_file(config.FUNDAMENTALS_CACHE, t).exists()
             and "fcf_basis" not in json.loads(
                 config.ticker_file(config.FUNDAMENTALS_CACHE, t).read_text())]
    if no_cf:
        print(f"Cash flow statements: {len(no_cf)} cached stocks to top up.")
    for i, t in enumerate(no_cf, 1):
        path = config.ticker_file(config.FUNDAMENTALS_CACHE, t)
        stamp = path.stat().st_mtime
        data = json.loads(path.read_text())
        data.update(_fetch_cashflow(t))
        path.write_text(json.dumps(data))
        os.utime(path, (stamp, stamp))
        if i % 100 == 0 or i == len(no_cf):
            print(f"  topped up {i}/{len(no_cf)}")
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
def clean_earnings(pe_reported, dates, net, norm, growth_reported=None,
                   market_cap=None) -> dict:
    """P/E and earnings growth with one-time items taken out.

    dates/net/norm are newest first: quarterly net income as reported and
    without one-time items ("normalized"), from Yahoo's income statement.

    P/E: Yahoo's own P/E scaled by (reported earnings / normalized earnings)
    over the last 4 quarters. Scaling Yahoo's ratio rather than dividing
    market cap by earnings keeps Yahoo's share count and currency handling.
    Only when Yahoo's P/E is positive and the 4 quarters are all there.
    If earnings without one-time items are zero or negative, P/E becomes -1
    so the usual "unprofitable" rule blanks it: the profit was the one-off.

    Growth: Yahoo's per-share growth (latest quarter vs a year earlier) with
    each quarter's earnings multiplied by (normalized / reported). Only when
    both quarters are profitable both ways; otherwise Yahoo's figure stays.

    Scale: normalized / reported earnings over the same 4 quarters, for any
    other ratio built on trailing net income (ROE is scaled by it).

    Consistency checks, because Yahoo's ratios and its statement don't always
    describe the same earnings (Middleby, Dec 2026: P/E 28.5, yet market cap /
    statement earnings was several times that). Scaling a ratio only works if
    it rests on the statement's numbers, so:
      - P/E and ROE are adjusted only if market cap / reported 4-quarter
        earnings is within 25% (PE_CONSISTENCY) of Yahoo's P/E.
      - Growth is adjusted only if Yahoo's growth is within 25% of what the
        statement's own two quarters give (on a 1 + growth basis). If not,
        growth is blanked ("growth_blank"): Yahoo's figure can't be trusted
        and there is no sound per-share figure to replace it with. Etsy's
        +2,254% (statement: about 11x) is the example.

    Returns {"pe", "pe_basis", "growth", "growth_blank", "scale"}.
    """
    out = {"pe": None, "pe_basis": "reported", "growth": None, "growth_blank": False,
           "scale": None}
    q = [(pd.Timestamp(d), n, m) for d, n, m in zip(dates or [], net or [], norm or [])
         if n is not None and m is not None]
    if not q:
        return out

    def close(a, b):
        return a > 0 and b > 0 and abs(a / b - 1) <= config.PE_CONSISTENCY

    last4 = q[:4]
    span = (last4[0][0] - last4[-1][0]).days if len(last4) == 4 else None
    if span is not None and 250 <= span <= 300:        # 4 consecutive quarters
        ni, nn = sum(x[1] for x in last4), sum(x[2] for x in last4)
        consistent = (pd.notna(pe_reported) and pd.notna(market_cap) and ni > 0
                      and close(market_cap / ni, pe_reported))
        if consistent and abs(ni - nn) > 0.01 * abs(ni):
            out["scale"] = nn / ni
            if pd.notna(pe_reported) and pe_reported > 0:
                if nn <= 0:
                    out["pe"], out["pe_basis"] = -1.0, "loss without one-time items"
                else:
                    out["pe"], out["pe_basis"] = pe_reported * ni / nn, "excl. one-time items"

    # Growth: Yahoo's per-share growth with the one-time items taken out of
    # both quarters. Per share, so a merger paid in new shares doesn't count
    # as growth (total earnings would double; earnings per share needn't).
    d0, n0, m0 = q[0]
    ago = [x for x in q if abs((x[0] - (d0 - pd.DateOffset(years=1))).days) <= 20]
    if ago and pd.notna(growth_reported) and n0 > 0 and ago[0][1] > 0 and m0 > 0 and ago[0][2] > 0:
        adj_now, adj_ago = m0 / n0, ago[0][2] / ago[0][1]
        if abs(adj_now - 1) > 0.01 or abs(adj_ago - 1) > 0.01:
            if close(1 + growth_reported, n0 / ago[0][1]):
                out["growth"] = (1 + growth_reported) * adj_now / adj_ago - 1
            else:
                out["growth_blank"] = True
    return out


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
    df["pe_reported"] = pd.to_numeric(f["trailingPE"], errors="coerce")
    df["eps_growth_reported"] = pd.to_numeric(f["earningsGrowth"], errors="coerce")
    df["ev_ebitda"] = f["enterpriseToEbitda"]
    # Free cash flow from the cash flow statement (see _fetch_cashflow).
    # Yahoo's own "freeCashflow" is kept beside it only for comparison.
    fcf = pd.to_numeric(f["fcf_ttm"], errors="coerce") if "fcf_ttm" in f         else pd.Series(np.nan, index=f.index)
    df["fcf_yield"] = fcf / pd.to_numeric(f["marketCap"], errors="coerce")
    df["fcf_basis"] = f["fcf_basis"] if "fcf_basis" in f else "not pulled yet"
    df["fcf_end"] = f["fcf_end"] if "fcf_end" in f else None
    df["fcf_yield_yahoo"] = pd.to_numeric(f["freeCashflow"], errors="coerce") /         pd.to_numeric(f["marketCap"], errors="coerce")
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

    # --- One-time items out of P/E, ROE and earnings growth ----------------
    # A one-time gain (a property sale, a divestiture) makes P/E look cheap
    # and growth look huge: LTC Properties showed a P/E of 4.5 on a $324M
    # gain. Yahoo's statement has earnings without such items ("normalized");
    # P/E and growth are rebuilt on those where the quarters are there.
    # ROE is trailing net income / equity, so it carries the same items and
    # is scaled the same way (LTC's 37% ROE was mostly the gain).
    df["roe_reported"] = df["roe"]
    df["pe_basis"], df["growth_basis"], df["roe_basis"] = "reported", "reported", "reported"
    has_q = f["q_dates"].apply(lambda v: isinstance(v, list)) if "q_dates" in f else \
        pd.Series(False, index=f.index)
    for t in df.index[has_q.reindex(df.index, fill_value=False)]:
        clean = clean_earnings(df.at[t, "pe"], f.at[t, "q_dates"],
                               f.at[t, "q_net"], f.at[t, "q_norm"], df.at[t, "eps_growth"],
                               pd.to_numeric(df.at[t, "market_cap"], errors="coerce"))
        if clean["pe"] is not None:
            df.at[t, "pe"], df.at[t, "pe_basis"] = clean["pe"], clean["pe_basis"]
        if clean["growth"] is not None:
            df.at[t, "eps_growth"], df.at[t, "growth_basis"] = clean["growth"], "excl. one-time items"
        elif clean["growth_blank"]:
            df.at[t, "growth_basis"] = "Yahoo's growth doesn't match its statement"
        if clean["scale"] is not None and pd.notna(df.at[t, "roe"]):
            df.at[t, "roe"] *= clean["scale"]
            df.at[t, "roe_basis"] = "excl. one-time items"

    # --- Bad values -> missing -------------------------------------------
    # Negative P/E: the company lost money. A P/E of -20 isn't "cheaper" than
    # a P/E of 15, it's a different situation entirely, so ranking it would mislead.
    blank(df["pe_basis"] == "loss without one-time items", "pe",
          "unprofitable once one-time items are taken out")
    blank(df["pe"] <= 0, "pe", "negative P/E (unprofitable)")
    blank(df["growth_basis"] == "Yahoo's growth doesn't match its statement", "eps_growth",
          "Yahoo's earnings growth doesn't match its own quarterly statement")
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
