"""Backtest: would the screener's top 25 have beaten the market since 2014?

Each month-end it rebuilds the S&P 500 as it stood then (backtest_universe),
scores every member using only filings made before that day (backtest_pit),
with the same scoring and boom-and-bust rules as the live screener, buys the
top 25 in equal amounts, and holds them for a month. Trading costs:
COST_PER_TRADE on every dollar bought or sold.

Run order (from G:\\SCREENER):
    python backtest_universe.py     # who was in the S&P 500 each quarter
    python backtest_data.py         # prices and SEC filings
    python backtest.py              # this file

Outputs in data/backtest/: returns.csv (monthly returns of each strategy and
benchmark), picks.csv (every month's top 25), coverage.csv (how many members
could be scored each month) and summary.csv.

Known limits, stated in the README: stocks that left the index are often
missing from Yahoo's prices; income figures are the latest fiscal year
rather than trailing twelve months; S&P 500 only.
"""
import numpy as np
import pandas as pd

import backtest_data
import backtest_pit as pit
import config
import cycle_adjust
import data
import scoring

BT = config.DATA_DIR / "backtest"
TOP_N = 25
COST_PER_TRADE = 0.001          # 0.1% of each dollar traded
START = "2014-06-30"            # first rebalance: needs 12 months of prices before it
STALE_DAYS = 550                # ignore a fiscal year that ended this long before the date

SECTOR_NAMES = {"Telecommunications Services": "Communication Services",
                "Telecommunication Services": "Communication Services",
                "Communications Services": "Communication Services"}
# Old GICS names for banks and lenders, in tables before today's names.
OLD_FINANCIAL = {"Thrifts & Mortgage Finance", "Banks", "Other Diversified Financial Services"}


def _load():
    m = backtest_data.members()
    m["sector"] = m["sector"].replace(SECTOR_NAMES)
    # One sector per company: its latest. Sectors were redrawn in 2016 (real
    # estate) and 2018 (communication services); scoring each company in the
    # sector today's screener uses keeps the method the same throughout.
    last = m.sort_values("quarter").dropna(subset=["cik"]).groupby("cik").last()
    m["sector"] = m["cik"].map(last["sector"]).fillna(m["sector"])
    m["sub_industry"] = m["cik"].map(last["sub_industry"]).fillna(m["sub_industry"])
    m["is_financial"] = (m["sub_industry"].isin(config.FINANCIAL_SUB_INDUSTRIES | OLD_FINANCIAL)
                         | m["ticker"].isin(config.FINANCIAL_TICKERS))
    close = pd.read_csv(BT / "prices_close.csv", index_col=0, parse_dates=True)
    adj = pd.read_csv(BT / "prices_adj.csv", index_col=0, parse_dates=True)
    global SPLITS
    SPLITS = pd.read_csv(BT / "splits.csv", parse_dates=["date"])
    return m, close, adj


SPLITS = None


def _splits_after(t: str, day: pd.Timestamp) -> float:
    """Product of all stock splits after `day` (4.0 for Apple before Aug 2020)."""
    s = SPLITS[(SPLITS["ticker"] == t) & (SPLITS["date"] > day)]["ratio"]
    return float(s.prod()) if len(s) else 1.0


def _latest(series: dict, day: pd.Timestamp):
    """(value, prior-year value) of the newest fiscal year, if fresh enough."""
    if not series:
        return None, None
    ends = sorted(series)
    if (day - pd.Timestamp(ends[-1])).days > STALE_DAYS:
        return None, None
    prior = [e for e in ends[:-1]
             if 300 <= (pd.Timestamp(ends[-1]) - pd.Timestamp(e)).days <= 430]
    return series[ends[-1]], (series[prior[-1]] if prior else None)


def _debt(c, day):
    total = pit.latest_instant(c, "debt_total", day)
    parts = [pit.latest_instant(c, k, day) for k in ("debt_long", "debt_current", "debt_short")]
    parts = [p for p in parts if p]
    if total and (not parts or total[0] >= max(p[0] for p in parts)):
        return total[1]
    if not parts:
        return 0.0
    newest = max(p[0] for p in parts)
    return sum(p[1] for p in parts if p[0] == newest)


def _cash(c, day):
    total = pit.latest_instant(c, "cash_total", day)
    if total:
        return total[1]
    cash = pit.latest_instant(c, "cash", day)
    inv = pit.latest_instant(c, "short_invest", day)
    return (cash[1] if cash else 0.0) + (inv[1] if inv and cash and inv[0] == cash[0] else 0.0)


_FUND = {}     # (cik, last filing date) -> figures known then; see pit.filing_key


def metrics_on(day: pd.Timestamp, members: pd.DataFrame, close, adj) -> tuple[pd.DataFrame, dict]:
    """Every member's screener metrics as known at the close on `day`."""
    ds = day.strftime("%Y-%m-%d")
    p_now, a_now = close.loc[day], adj.loc[day]
    a_1m, a_6m, a_12m = (adj.loc[:day - pd.DateOffset(months=k)].iloc[-1] for k in (1, 6, 12))
    rows, cover = {}, {"members": len(members), "no_sec": 0, "no_price": 0, "no_shares": 0}
    for _, r in members.drop_duplicates("cik").iterrows():
        label, t = r["ticker"], r["price_ticker"]
        if t not in close.columns or pd.isna(p_now.get(t)):
            t = label                     # today's ticker has no price then: try the old one
        if t not in close.columns or pd.isna(p_now.get(t)) or pd.isna(a_now.get(t)):
            cover["no_price"] += 1
            continue
        c = pit.compact(int(r["cik"])) if pd.notna(r["cik"]) else None
        if c is None:
            cover["no_sec"] += 1
            continue
        fk = (int(r["cik"]), pit.filing_key(c, ds))
        if fk not in _FUND:
            _FUND[fk] = (pit.shares(c, ds), pit.annual_history(c, ds),
                         pit.latest_instant(c, "equity", ds), _debt(c, ds), _cash(c, ds))
        sh, ann, eq, debt, cash = _FUND[fk]
        if sh is None:
            cover["no_shares"] += 1
            continue
        # Yahoo's Close is divided by every split after it, and the share
        # count is from the last filing's cover page. Both fixed at once:
        #   market value = shares then x Yahoo close now x splits after the share date
        mcap = sh[1] * p_now[t] * _splits_after(t, pd.Timestamp(sh[0]))
        if not mcap > 0:
            cover["no_shares"] += 1
            continue
        ni, ni_prev = _latest(ann.get("net_income"), day)
        rev, rev_prev = _latest(ann.get("revenue"), day)
        op, _ = _latest(ann.get("op_income"), day)
        if op is None:
            pre, _ = _latest(ann.get("pretax"), day)
            intr, _ = _latest(ann.get("interest"), day)
            op = pre + abs(intr or 0) if pre is not None else None
        da, _ = _latest(ann.get("da"), day)
        ocf, _ = _latest(ann.get("ocf"), day)
        capex, _ = _latest(ann.get("capex"), day)
        eq = eq[1] if eq else None
        ebitda = (op + (da or 0)) if op is not None else None
        pos = lambda x: x is not None and x > 0
        cap = config.GROWTH_CAP
        rows[label] = {
            "name": r["name"], "sector": r["sector"], "sub_industry": r["sub_industry"],
            "is_financial": bool(r["is_financial"]), "cik": int(r["cik"]), "price_ticker": t,
            "market_cap": mcap,
            "pe": mcap / ni if pos(ni) else np.nan,
            "ev_ebitda": (mcap + debt - cash) / ebitda if pos(ebitda) else np.nan,
            "fcf_yield": (ocf - abs(capex)) / mcap if ocf is not None and capex is not None else np.nan,
            "pb": mcap / eq if pos(eq) else np.nan,
            "roe": ni / eq if pos(eq) and ni is not None else np.nan,
            "op_margin": op / rev if op is not None and pos(rev) else np.nan,
            "debt_to_equity": debt / eq if pos(eq) else np.nan,
            "rev_growth": float(np.clip(rev / rev_prev - 1, -cap, cap)) if pos(rev) and pos(rev_prev) else np.nan,
            "eps_growth": float(np.clip(ni / ni_prev - 1, -cap, cap)) if ni is not None and pos(ni_prev) else np.nan,
            "mom_12_1": a_1m[t] / a_12m[t] - 1 if pd.notna(a_1m.get(t)) and pd.notna(a_12m.get(t)) else np.nan,
            "mom_6": a_now[t] / a_6m[t] - 1 if pd.notna(a_6m.get(t)) else np.nan,
        }
    df = pd.DataFrame.from_dict(rows, orient="index")
    # Same metric sets as the live screener: banks get P/B, not EV/EBITDA or debt/equity.
    fin = df["is_financial"]
    df.loc[fin, list(config.FINANCIAL_SKIP)] = np.nan
    df.loc[~fin, list(config.NON_FINANCIAL_SKIP)] = np.nan
    return df, cover


def score(df: pd.DataFrame, day: pd.Timestamp, cycle: bool = True):
    """(ranked, cycle rows) with the live screener's method on `day`."""
    excl = data.find_exclusions(df)
    ranked, _ = scoring.score_universe(df, excl)
    if not cycle:
        return ranked, pd.DataFrame()
    ds = day.strftime("%Y-%m-%d")
    ciks = df["cik"]
    check = (set(df.index[df["sub_industry"].isin(config.CYCLICAL_SUB_INDUSTRIES)])
             | (set(config.CYCLICAL_TICKERS) & set(df.index))
             | set(ranked.nsmallest(config.CYCLE_CHECK_TOP_N, "rank").index))
    history = lambda t: pit.long_history(pit.compact(int(ciks[t])), ds)
    adj_df, cyc = cycle_adjust.adjust(df, check, history=history, asof=day)
    ranked, _ = scoring.score_universe(adj_df, excl)
    return ranked, cyc


def run():
    m, close, adj = _load()
    months = [d for d in close.index if pd.Timestamp(START) <= d < close.index[-1]]
    quarters = sorted(m["quarter"].unique())
    strategies = ["Screener"] + ["Screener (no cycle fix)"] + [f"{f} only" for f in config.FACTORS]
    held = {s: pd.Series(dtype=float) for s in strategies}
    rets, picks, coverage = [], [], []
    for i, day in enumerate(months):
        q = max(x for x in quarters if x <= day.strftime("%Y-%m-%d"))
        df, cover = metrics_on(day, m[m["quarter"] == q], close, adj)
        ranked, cyc = score(df, day)
        plain, _ = score(df, day, cycle=False)
        cover.update(date=day.date(), scored=len(ranked), cyclicals_adjusted=int(cyc["cycle_k"].notna().sum()) if len(cyc) else 0)
        coverage.append(cover)
        nxt = close.index[close.index.get_loc(day) + 1]
        r_px = adj.loc[nxt] / adj.loc[day] - 1
        r_next = df["price_ticker"].map(r_px)          # by each stock's label
        r_next = pd.concat([r_next, r_px[backtest_data.BENCHMARKS]])
        row = {"date": nxt.date()}
        books = {"Screener": ranked.nsmallest(TOP_N, "rank").index,
                 "Screener (no cycle fix)": plain.nsmallest(TOP_N, "rank").index}
        for f in config.FACTORS:
            books[f"{f} only"] = ranked[f].nlargest(TOP_N).index
        for s, names in books.items():
            w = pd.Series(1 / len(names), index=names)
            # A stock with no price a month later left the market (bought out
            # or bankrupt). Its return is unknown: counted as 0%, and tallied.
            r = r_next.reindex(names)
            gone = int(r.isna().sum())
            turnover = w.sub(held[s], fill_value=0).abs().sum()
            row[s] = float((w * r.fillna(0)).sum() - turnover * COST_PER_TRADE)
            row[f"{s} vanished"] = gone
            held[s] = w
        for b in backtest_data.BENCHMARKS:
            row[b] = float(r_next[b])
        rets.append(row)
        for k, t in enumerate(books["Screener"], 1):
            picks.append({"date": day.date(), "rank": k, "ticker": t, "name": ranked.at[t, "name"],
                          "sector": ranked.at[t, "sector"],
                          "cycle_k": cyc["cycle_k"].get(t) if len(cyc) else np.nan,
                          "next_month_return": r_next.get(t)})
        print(f"  {day.date()}: {len(ranked)} scored of {cover['members']}; "
              f"screener {row['Screener']:+.1%} vs RSP {row['RSP']:+.1%}", flush=True)
    rets = pd.DataFrame(rets).set_index("date")
    rets.to_csv(BT / "returns.csv")
    pd.DataFrame(picks).to_csv(BT / "picks.csv", index=False)
    pd.DataFrame(coverage).to_csv(BT / "coverage.csv", index=False)
    s = summary(rets)
    s.to_csv(BT / "summary.csv")
    print(s.to_string())
    return rets, s


def _stats(r: pd.Series, bench: pd.Series) -> dict:
    growth = (1 + r).cumprod()
    years = len(r) / 12
    dd = growth / growth.cummax() - 1
    return {"Yearly return": growth.iloc[-1] ** (1 / years) - 1,
            "Volatility": r.std() * np.sqrt(12),
            "Worst drop": dd.min(),
            "Beat RSP (months)": float((r > bench).mean()),
            "$10,000 becomes": 10_000 * growth.iloc[-1]}


def summary(rets: pd.DataFrame) -> pd.DataFrame:
    cols = [c for c in rets.columns if not c.endswith("vanished")]
    return pd.DataFrame({c: _stats(rets[c], rets["RSP"]) for c in cols}).T


if __name__ == "__main__":
    run()
