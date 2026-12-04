"""
universe.py: get the list of S&P 500 stocks.

Pulls the live list from Wikipedia. If that fails (no internet, Wikipedia
changes its page), it falls back to the last good copy saved on disk, so the
screener still runs.
"""

from io import StringIO

import pandas as pd
import requests

import config


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    """Keep the columns we need and fix tickers for yfinance."""
    df = df.rename(columns={
        "Symbol": "ticker",
        "Security": "name",
        "GICS Sector": "sector",
        "GICS Sub-Industry": "sub_industry",
        "CIK": "cik",   # the company's SEC ID number, used by the DCF (sec.py)
    })
    df = df[[c for c in ["ticker", "name", "sector", "sub_industry", "cik"] if c in df.columns]]

    # Wikipedia writes Berkshire as BRK.B; Yahoo expects BRK-B.
    df["ticker"] = df["ticker"].str.strip().str.replace(".", "-", regex=False)

    # Banks and insurers get different Value/Quality metrics (see config.py).
    pattern = "|".join(config.FINANCIAL_SUB_INDUSTRY_WORDS)
    df["is_financial"] = df["sub_industry"].str.contains(pattern, case=False, na=False)
    return df.reset_index(drop=True)


def get_sp500() -> pd.DataFrame:
    """Return one row per stock: ticker, name, sector, sub_industry, is_financial.

    We use Wikipedia's GICS sectors rather than Yahoo's, because GICS is the
    official S&P classification. Yahoo uses its own names (e.g. "Consumer
    Cyclical"), which wouldn't match how the index is actually built.
    """
    try:
        # Wikipedia blocks requests with no browser-like User-Agent.
        resp = requests.get(
            config.SP500_URL,
            headers={"User-Agent": "Mozilla/5.0 (factor-screener research script)"},
            timeout=20,
        )
        resp.raise_for_status()
        table = pd.read_html(StringIO(resp.text), attrs={"id": "constituents"})[0]
        df = _clean(table)

        # Guard against a half-broken page quietly giving us 50 stocks.
        if len(df) < 450:
            raise ValueError(f"only {len(df)} rows found, expected about 500")

        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(config.TICKER_BACKUP, index=False)
        print(f"Universe: {len(df)} stocks from Wikipedia (backup saved).")
        return df

    except Exception as err:
        if config.TICKER_BACKUP.exists():
            df = pd.read_csv(config.TICKER_BACKUP)
            print(f"Universe: Wikipedia failed ({err}). "
                  f"Using backup copy with {len(df)} stocks.")
            return df
        raise RuntimeError(
            f"Could not get the S&P 500 list from Wikipedia ({err}) "
            "and there is no backup file yet."
        ) from err


if __name__ == "__main__":
    print(get_sp500().head(10))
