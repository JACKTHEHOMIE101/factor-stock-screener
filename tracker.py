"""
tracker.py: was the model right? Compare past calls with what prices did.

Two logs are written automatically and never edited:
  tracker/dcf_predictions.csv     one row per DCF run (dcf.py)
  tracker/screener_snapshots.csv  the top 25 of every screener run (main.py)

Run this file any time to see how those calls have done so far:
    .\\.venv\\Scripts\\python.exe tracker.py

It builds tracker/prediction_tracker.xlsx: a scorecard, every DCF call with
its return since, every screener snapshot against the S&P 500, and a price
chart per stock with its bear/base/bull values drawn on it.

How a call is judged
--------------------
Returns include dividends and are compared with SPY (an S&P 500 fund) over
exactly the same days. A DCF call is RIGHT if the stock called undervalued
beat SPY, or the stock called overvalued lagged it. Calls younger than
TRACKER_MIN_DAYS are shown but not judged, and averages are only printed
once there are TRACKER_MIN_CALLS calls behind them: a hit rate built on
three calls and three weeks is noise, not evidence.
"""

from datetime import date

import numpy as np
import pandas as pd

import config


# ---------------------------------------------------------------------------
# Writing the logs (called by dcf.py and main.py)
# ---------------------------------------------------------------------------
def _append(path, new: pd.DataFrame, same: list):
    """Add rows to a log. A re-run on the same day replaces that day's rows
    (rows matching on `same`); earlier days are never touched."""
    config.TRACKER_DIR.mkdir(exist_ok=True)
    if path.exists():
        old = pd.read_csv(path, dtype={"date": str})
        keys = new[same].astype(str).agg("|".join, axis=1)
        old = old[~old[same].astype(str).agg("|".join, axis=1).isin(keys)]
        new = pd.concat([old, new], ignore_index=True)
    for c in ("rank", "screener_rank"):          # whole numbers, not 16.0
        if c in new:
            new[c] = pd.to_numeric(new[c], errors="coerce").astype("Int64")
    new.to_csv(path, index=False)


def _sec_check(ticker: str):
    """The screener's SEC cross-check result for this stock, if it has one."""
    try:
        s = pd.read_csv(config.SCORES_FILE, index_col=0)
        return s.at[ticker, "sec_check"] if "sec_check" in s and ticker in s.index else None
    except Exception:
        return None


def log_dcf(i, r):
    """Record one DCF result: what it said, on what day, at what price."""
    sc = r["scenarios"]
    row = pd.DataFrame([{
        "date": date.today().isoformat(), "ticker": i.ticker, "name": i.name,
        "sector": i.sector, "price": round(i.price, 2),
        "bear": round(sc["Bear"], 2), "base": round(sc["Base"], 2),
        "bull": round(sc["Bull"], 2), "upside_base": round(r["upside"], 4),
        "wacc": round(r["wacc"]["wacc"], 4),
        "start_growth": round(r["start_growth"], 4),
        "implied_growth": None if r["implied_growth"] is None else round(r["implied_growth"], 4),
        "screener_rank": i.rank,
        "data_source": "SEC" if str(i.sources.get("revenue", "")).startswith("SEC") else "Yahoo",
        "sec_check": _sec_check(i.ticker),
    }])
    _append(config.DCF_LOG, row, ["date", "ticker"])


def log_screener(ranked: pd.DataFrame, prices: pd.Series):
    """Record the screener's top picks with their latest closing prices.

    Dated by the market day those prices are from (prices.name), not the
    clock: a run the morning after would otherwise stamp yesterday's closes
    with today's date, and the tracker would measure from the wrong day."""
    top = ranked.nsmallest(config.SNAPSHOT_TOP_N, "rank")
    day = pd.Timestamp(prices.name).date() if prices.name is not None else date.today()
    rows = pd.DataFrame({
        "date": day.isoformat(), "universe": config.UNIVERSE,
        "rank": top["rank"].astype(int), "ticker": top.index, "name": top["name"],
        "sector": top["sector"], "composite": top["Composite"].round(3),
        "price": [round(float(prices.get(t, np.nan)), 2) for t in top.index],
        "sec_check": top["sec_check"] if "sec_check" in top else None,
    })
    _append(config.SCREENER_LOG, rows, ["date", "universe"])


# ---------------------------------------------------------------------------
# Measuring the calls
# ---------------------------------------------------------------------------
def _history(tickers, start):
    """Daily prices since `start`: Close (split-adjusted, for charts against
    the DCF values) and Adj Close (also dividend-adjusted: total return)."""
    import yfinance as yf
    d = yf.download(sorted(set(tickers)), start=start, auto_adjust=False,
                    progress=False, threads=True)
    return d["Close"], d["Adj Close"]


def _on_or_before(series: pd.Series, day):
    s = series.dropna()
    s = s[s.index <= pd.Timestamp(day)]
    return s.iloc[-1] if len(s) else np.nan


def _ret(adj: pd.DataFrame, t: str, day):
    """Total return of t from the close on (or before) `day` to the latest close."""
    if t not in adj:
        return np.nan
    start, end = _on_or_before(adj[t], day), adj[t].dropna().iloc[-1]
    return end / start - 1 if start and pd.notna(start) else np.nan


def score_dcf(log: pd.DataFrame, close, adj) -> pd.DataFrame:
    out = log.copy()
    last_day = adj.index[-1]
    out["days"] = [(last_day - pd.Timestamp(d)).days for d in out["date"]]
    out["return"] = [_ret(adj, t, d) for t, d in zip(out["ticker"], out["date"])]
    out["spy_return"] = [_ret(adj, config.BENCHMARK, d) for d in out["date"]]
    out["excess"] = out["return"] - out["spy_return"]
    out["price_now"] = [close[t].dropna().iloc[-1] if t in close else np.nan for t in out["ticker"]]

    # A split since the call changes the price scale; rescale the DCF values.
    def split_factor(t, d, p):
        then = _on_or_before(close[t], d) if t in close else np.nan
        f = p / then if then and pd.notna(then) else 1.0
        return round(f) if f > 1.5 else (1 / round(1 / f) if f < 0.67 else 1.0)
    out["split_factor"] = [split_factor(t, d, p) for t, d, p in
                           zip(out["ticker"], out["date"], out["price"])]
    for c in ("bear", "base", "bull"):
        out[c + "_now_scale"] = out[c] / out["split_factor"]
    then_gap = (out["price"] - out["base"]).abs()
    now_gap = (out["price_now"] - out["base_now_scale"]).abs() * out["split_factor"]
    out["toward_base"] = np.where(now_gap < then_gap, "closer", "further")

    out["call"] = np.where(out["base"] > out["price"], "Undervalued", "Overvalued")
    right = ((out["call"] == "Undervalued") & (out["excess"] > 0)) | \
            ((out["call"] == "Overvalued") & (out["excess"] < 0))
    out["verdict"] = np.where(out["days"] < config.TRACKER_MIN_DAYS, "Too early",
                              np.where(out["excess"].isna(), "No price data",
                                       np.where(right, "Right", "Wrong")))
    return out


def score_screener(log: pd.DataFrame, adj) -> pd.DataFrame:
    """One row per snapshot: equal-weight return of its picks vs SPY."""
    rows = []
    last_day = adj.index[-1]
    for (d, uni), g in log.groupby(["date", "universe"]):
        rets = [_ret(adj, t, d) for t in g["ticker"]]
        picks = float(np.nanmean(rets)) if np.isfinite(rets).any() else np.nan
        spy = _ret(adj, config.BENCHMARK, d)
        days = (last_day - pd.Timestamp(d)).days
        rows.append({"date": d, "universe": uni, "picks": len(g), "days": days,
                     "picks_return": picks, "spy_return": spy, "excess": picks - spy,
                     "verdict": "Too early" if days < config.TRACKER_MIN_DAYS else
                                ("Beat SPY" if picks > spy else "Lagged SPY")})
    out = pd.DataFrame(rows)
    if len(out):
        out = out.sort_values(["universe", "date"]).reset_index(drop=True)
        out["counted"] = _spaced(out)
    return out


def _spaced(scr: pd.DataFrame) -> list:
    """Which snapshots count toward the scorecard average: per universe, the
    first one, then each one at least SNAPSHOT_SPACING_DAYS after the last
    counted. Daily top-25s barely change, so ten in a row are one bet counted
    ten times; spacing them a month apart keeps the average honest."""
    keep, last = [], {}
    for d, uni in zip(scr["date"], scr["universe"]):
        d = pd.Timestamp(d)
        ok = uni not in last or (d - last[uni]).days >= config.SNAPSHOT_SPACING_DAYS
        if ok:
            last[uni] = d
        keep.append(ok)
    return keep


def scorecard(dcf: pd.DataFrame | None, scr: pd.DataFrame | None) -> list:
    """(label, value, explanation) rows. Values stay blank until there is
    enough evidence to mean something; the explanation says what is missing."""
    need = config.TRACKER_MIN_CALLS
    rows = []

    def avg(series, label, what):
        n = int(series.notna().sum())
        if n >= need:
            rows.append((label, f"{series.mean():+.1%}", f"average over {n} {what}"))
        else:
            rows.append((label, "not enough yet", f"needs {need}+ judged {what}, has {n}"))

    if dcf is not None and len(dcf):
        judged = dcf[dcf["verdict"].isin(["Right", "Wrong"])]
        rows += [("DCF calls logged", str(len(dcf)),
                  f"{dcf['ticker'].nunique()} stocks, first on {dcf['date'].min()}"),
                 ("DCF calls old enough to judge", str(len(judged)),
                  f"{config.TRACKER_MIN_DAYS}+ days old")]
        if len(judged) >= need:
            rows.append(("DCF hit rate", f"{(judged['verdict'] == 'Right').mean():.0%}",
                         "share of calls where 'undervalued' beat SPY or 'overvalued' lagged it; "
                         "50% is a coin flip"))
        else:
            rows.append(("DCF hit rate", "not enough yet",
                         f"needs {need}+ judged calls, has {len(judged)}"))
        avg(judged.loc[judged["call"] == "Undervalued", "excess"],
            "Undervalued calls vs SPY", "undervalued calls")
        avg(judged.loc[judged["call"] == "Overvalued", "excess"],
            "Overvalued calls vs SPY", "overvalued calls")
    if scr is not None and len(scr):
        judged = scr[(scr["verdict"] != "Too early") & scr["counted"]]
        rows.append(("Screener snapshots logged", str(len(scr)),
                     f"top {config.SNAPSHOT_TOP_N} each, first on {scr['date'].min()}; "
                     f"{int(scr['counted'].sum())} at least {config.SNAPSHOT_SPACING_DAYS} "
                     "days apart count toward the average"))
        avg(judged["excess"], "Screener picks vs SPY",
            f"snapshots {config.SNAPSHOT_SPACING_DAYS}+ days apart")
    return rows


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _chart(t, rows, close, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    p = close[t].dropna()
    first = pd.Timestamp(rows["date"].min()) - pd.Timedelta(days=30)
    p = p[p.index >= first]
    latest = rows.iloc[-1]
    fig, ax = plt.subplots(figsize=(7.5, 3.4), dpi=110)
    ax.plot(p.index, p.values, color="#1f3864", lw=1.6, label="Share price")
    for c, col, ls in (("bull", "#2e7d32", ":"), ("base", "#c55a11", "--"), ("bear", "#b71c1c", ":")):
        v = latest[c + "_now_scale"]
        ax.axhline(v, color=col, ls=ls, lw=1.2, label=f"DCF {c} ${v:,.0f}")
    for d in rows["date"]:
        ax.axvline(pd.Timestamp(d), color="#999999", lw=0.8, alpha=0.6)
    ax.set_title(f"{t}: price vs DCF value (latest call {latest['date']}, grey = call dates)",
                 fontsize=9, loc="left")
    ax.legend(fontsize=7, loc="best", frameon=False)
    ax.tick_params(labelsize=7)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def write_workbook(card, dcf, scr, snap_log, close):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Font, PatternFill, Alignment

    head_fill, bold = PatternFill("solid", fgColor="1F3864"), Font(bold=True, color="FFFFFF")
    wb = Workbook()

    def table(ws, df, pct=(), money=(), start_row=1):
        for c, name in enumerate(df.columns, 1):
            cell = ws.cell(start_row, c, name)
            cell.font, cell.fill = bold, head_fill
        for r, row in enumerate(df.itertuples(index=False), start_row + 1):
            for c, v in enumerate(row, 1):
                v = None if (isinstance(v, float) and np.isnan(v)) else v
                cell = ws.cell(r, c, v)
                name = df.columns[c - 1]
                if name in pct:
                    cell.number_format = "+0.0%;-0.0%;0.0%"
                elif name in money:
                    cell.number_format = "$#,##0.00"
        for c, name in enumerate(df.columns, 1):
            ws.column_dimensions[ws.cell(1, c).column_letter].width = max(10, min(32, len(str(name)) + 4))
        ws.freeze_panes = ws.cell(start_row + 1, 1)

    ws = wb.active
    ws.title = "Scorecard"
    ws["A1"] = "Prediction tracker"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (f"Prices through {close.index[-1]:%Y-%m-%d}. Returns include dividends and are "
                f"compared with {config.BENCHMARK} over the same days. Calls under "
                f"{config.TRACKER_MIN_DAYS} days old are not judged. Not investment advice.")
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A2:C2")
    ws.row_dimensions[2].height = 45
    for c, h in enumerate(["Measure", "Value", "What it means"], 1):
        cell = ws.cell(4, c, h)
        cell.font, cell.fill = bold, head_fill
    for r, (a, b, e) in enumerate(card, 5):
        ws.cell(r, 1, a), ws.cell(r, 2, b), ws.cell(r, 3, e)
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 32, 16
    ws.column_dimensions["C"].width = 80

    if dcf is not None and len(dcf):
        cols = ["date", "ticker", "name", "call", "price", "bear", "base", "bull",
                "upside_base", "price_now", "days", "return", "spy_return", "excess",
                "toward_base", "verdict", "screener_rank", "data_source", "sec_check"]
        cols = [c for c in cols if c in dcf]      # older logs may lack a column
        table(wb.create_sheet("DCF calls"), dcf[cols].sort_values(["date", "ticker"]),
              pct=("upside_base", "return", "spy_return", "excess"),
              money=("price", "bear", "base", "bull", "price_now"))
    if scr is not None and len(scr):
        table(wb.create_sheet("Screener snapshots"), scr,
              pct=("picks_return", "spy_return", "excess"))
        table(wb.create_sheet("Snapshot picks"), snap_log, money=("price",))

    if dcf is not None and len(dcf):
        wc = wb.create_sheet("Charts")
        chart_dir = config.TRACKER_DIR / "charts"
        chart_dir.mkdir(exist_ok=True)
        row = 1
        for t, rows in dcf.sort_values("date").groupby("ticker"):
            if t not in close:
                continue
            png = chart_dir / f"{t}.png"
            _chart(t, rows, close, png)
            wc.add_image(Image(str(png)), f"A{row}")
            row += 20
    wb.save(config.TRACKER_FILE)


def compute(quiet: bool = False):
    """Score every logged call against prices since. Returns
    (card, dcf, scr, snap_log, close, as_of), or None if nothing is logged.
    Used by run() below and by the dashboard's tracker section."""
    dcf_log = pd.read_csv(config.DCF_LOG, dtype={"date": str}) if config.DCF_LOG.exists() else None
    snap_log = pd.read_csv(config.SCREENER_LOG, dtype={"date": str}) if config.SCREENER_LOG.exists() else None
    if dcf_log is None and snap_log is None:
        return None
    tickers = [config.BENCHMARK]
    dates = []
    for log in (dcf_log, snap_log):
        if log is not None:
            tickers += list(log["ticker"])
            dates += list(log["date"])
    start = (pd.Timestamp(min(dates)) - pd.Timedelta(days=45)).date().isoformat()
    if not quiet:
        print(f"Downloading prices for {len(set(tickers))} tickers since {start}...")
    close, adj = _history(tickers, start)

    dcf = score_dcf(dcf_log, close, adj) if dcf_log is not None else None
    scr = score_screener(snap_log, adj) if snap_log is not None else None
    card = scorecard(dcf, scr)
    return card, dcf, scr, snap_log, close, adj.index[-1]


def run():
    result = compute()
    if result is None:
        print("Nothing logged yet. Run dcf.py or main.py first; each run is logged automatically.")
        return
    card, dcf, scr, snap_log, close, as_of = result

    print(f"\nPREDICTION TRACKER   (prices through {as_of:%Y-%m-%d})")
    for a, b, e in card:
        print(f"  {a:<32} {b:<16} {e}")
    if dcf is not None:
        print("\nDCF calls:")
        for _, r in dcf.sort_values(["date", "ticker"]).iterrows():
            print(f"  {r['date']}  {r['ticker']:<6} {r['call']:<11} price ${r['price']:>8.2f} -> "
                  f"${r['price_now']:>8.2f}   return {r['return']:+.1%} vs SPY "
                  f"{r['spy_return']:+.1%}   {r['verdict']}")
    try:
        write_workbook(card, dcf, scr, snap_log, close)
        print(f"\nTracker workbook saved: {config.TRACKER_FILE}")
    except PermissionError:
        print(f"\nCould not save {config.TRACKER_FILE.name}: close it in Excel and re-run.")


if __name__ == "__main__":
    run()
