"""S&P 500 membership as it stood each quarter since 2014.

Testing on today's members would leave out every company that collapsed and
was dropped (survivorship bias). Wikipedia keeps every past version of its
"List of S&P 500 companies" page, and each version's table lists the members
with their GICS sector, sub-industry and SEC ID (CIK) at the time. This reads
the version in force at the start of each quarter.

Output: data/backtest/members.csv, one row per (quarter, ticker).
"""
import time
from io import StringIO

import pandas as pd
import requests

import config

OUT = config.DATA_DIR / "backtest" / "members.csv"
API = "https://en.wikipedia.org/w/api.php"
PAGE = "https://en.wikipedia.org/w/index.php"
UA = {"User-Agent": "Mozilla/5.0 (factor-screener research script)"}
START = "2014-01-01"


def _revision_on(day: str) -> int:
    """The id of the page version in force on `day`."""
    r = requests.get(API, headers=UA, timeout=30, params={
        "action": "query", "prop": "revisions", "titles": "List of S&P 500 companies",
        "rvlimit": 1, "rvstart": f"{day}T00:00:00Z", "rvdir": "older",
        "rvprop": "ids|timestamp", "format": "json"}).json()
    page = next(iter(r["query"]["pages"].values()))
    return page["revisions"][0]["revid"]


def _table(revid: int) -> pd.DataFrame:
    html = requests.get(PAGE, headers=UA, timeout=60, params={"oldid": revid}).text
    tables = pd.read_html(StringIO(html), flavor="lxml")
    t = next(t for t in tables if any("Symbol" in str(c) or "Ticker" in str(c) for c in t.columns))
    t.columns = [str(c) for c in t.columns]
    pick = lambda *names: next((c for c in t.columns if any(n in c for n in names)), None)
    out = pd.DataFrame({
        "ticker": t[pick("Symbol", "Ticker")].astype(str).str.strip().str.replace(".", "-", regex=False),
        "name": t[pick("Security", "Company")].astype(str),
        "sector": t[pick("GICS Sector")].astype(str) if pick("GICS Sector") else None,
        "sub_industry": t[pick("Sub-Industry", "Sub Industry")].astype(str) if pick("Sub-Industry", "Sub Industry") else None,
        "cik": pd.to_numeric(t[pick("CIK")], errors="coerce") if pick("CIK") else None,
    })
    for c in ("ticker", "name"):
        out[c] = out[c].str.replace(r"\[\d+\]", "", regex=True).str.strip()
    return out


def build() -> pd.DataFrame:
    quarters = pd.date_range(START, pd.Timestamp.today(), freq="QS")
    have = pd.read_csv(OUT) if OUT.exists() else pd.DataFrame(columns=["quarter"])
    done = set(have["quarter"].astype(str))
    rows = [have] if len(have) else []
    for q in quarters:
        day = q.strftime("%Y-%m-%d")
        if day in done:
            continue
        rev = _revision_on(day)
        t = _table(rev)
        t.insert(0, "quarter", day)
        t["revid"] = rev
        rows.append(t)
        print(f"  {day}: {len(t)} members (version {rev})")
        time.sleep(1)
    out = pd.concat(rows, ignore_index=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT, index=False)
    return out


if __name__ == "__main__":
    m = build()
    print(f"{m['quarter'].nunique()} quarters, {m['ticker'].nunique()} different companies.")
    print("Missing CIK:", int(m["cik"].isna().sum()), "rows; missing sector:", int(m["sector"].isna().sum()))
