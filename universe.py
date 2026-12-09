"""
universe.py: get the list of stocks to screen (S&P 500, 400, 600 or all three).

Pulls the live list from Wikipedia. If that fails (no internet, Wikipedia
changes its page), it falls back to the last good copy saved on disk, so the
screener still runs.
"""

from io import StringIO

import pandas as pd
import requests

import config


def _cik_from_links(html: str) -> pd.Series:
    """The S&P 400 page has no CIK column, but each row's "SEC filings" link
    carries the CIK (https://www.sec.gov/edgar/browse/?CIK=6201). A few links
    use the ticker instead of a number; those come back blank."""
    linked = pd.read_html(StringIO(html), attrs={"id": "constituents"},
                          extract_links="body")[0]
    col = [c for c in linked.columns if "SEC" in str(c)][0]
    href = linked[col].map(lambda cell: cell[1] if isinstance(cell, tuple) else None)
    return pd.to_numeric(href.str.extract(r"CIK=(\d+)")[0], errors="coerce")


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
    # Wikipedia footnote markers ("TXCP[35]") are not part of the ticker or name.
    for c in ("ticker", "name"):
        df[c] = df[c].str.replace(r"\[\d+\]", "", regex=True).str.strip()

    return _flag_financials(df).reset_index(drop=True)


def _flag_financials(df: pd.DataFrame) -> pd.DataFrame:
    """Mark banks and insurers, which get different Value/Quality metrics.

    Run on the backup file too, so a change to the rules in config.py takes
    effect even when Wikipedia is down.
    """
    df = df.copy()
    df["is_financial"] = (df["sub_industry"].isin(config.FINANCIAL_SUB_INDUSTRIES)
                          | df["ticker"].isin(config.FINANCIAL_TICKERS))
    known = config.FINANCIAL_SUB_INDUSTRIES | config.NON_FINANCIAL_SUB_INDUSTRIES
    unknown = df.loc[(df["sector"] == "Financials") & ~df["sub_industry"].isin(known),
                     "sub_industry"].unique()
    if len(unknown):
        print(f"WARNING: Financials sub-industries not in config.py, scored as "
              f"non-banks: {', '.join(unknown)}. Add each to one of the two lists.")
    return df


def get_index(index: str) -> pd.DataFrame:
    """One index's members from Wikipedia, or the saved backup if that fails.

    We use Wikipedia's GICS sectors rather than Yahoo's, because GICS is the
    official S&P classification. Yahoo uses its own names (e.g. "Consumer
    Cyclical"), which wouldn't match how the index is actually built.
    """
    name, _, expected = config.INDEXES[index]
    backup = config.ticker_backup(index)
    try:
        # Wikipedia blocks requests with no browser-like User-Agent.
        resp = requests.get(
            config.wiki_url(index),
            headers={"User-Agent": "Mozilla/5.0 (factor-screener research script)"},
            timeout=20,
        )
        resp.raise_for_status()
        table = pd.read_html(StringIO(resp.text), attrs={"id": "constituents"})[0]
        if "CIK" not in table.columns:
            table["CIK"] = _cik_from_links(resp.text).values
        df = _clean(table)

        # Guard against a half-broken page quietly giving us 50 stocks.
        if len(df) < 0.9 * expected:
            raise ValueError(f"only {len(df)} rows found, expected about {expected}")

        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        df.to_csv(backup, index=False)
        print(f"Universe: {len(df)} {name} stocks from Wikipedia (backup saved).")

    except Exception as err:
        if not backup.exists():
            raise RuntimeError(
                f"Could not get the {name} list from Wikipedia ({err}) "
                "and there is no backup file yet."
            ) from err
        df = _flag_financials(pd.read_csv(backup))
        print(f"Universe: Wikipedia failed for {name} ({err}). "
              f"Using backup copy with {len(df)} stocks.")
    df["index"] = name
    return df


def get_universe() -> pd.DataFrame:
    """Every stock in the chosen universe (config.UNIVERSE): ticker, name,
    sector, sub_industry, cik, is_financial, index."""
    df = pd.concat([get_index(i) for i in config.UNIVERSE_PARTS], ignore_index=True)
    # A stock can briefly sit in two lists while S&P moves it between indexes.
    dupes = df["ticker"].duplicated()
    if dupes.any():
        print(f"Universe: {dupes.sum()} stock(s) listed in two indexes; kept once.")
    return df[~dupes].reset_index(drop=True)


if __name__ == "__main__":
    print(get_universe().head(10))
