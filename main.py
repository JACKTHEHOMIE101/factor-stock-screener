"""
main.py: run the screener pipeline.

Phase 1 (this version): get the S&P 500, pull and cache data, clean it,
and print a data-quality report. Scoring comes in Phase 2.

Run from the G:\\SCREENER folder:
    .\\.venv\\Scripts\\python.exe main.py
"""


import pandas as pd

import config
import data
import export_excel
import data_audit
import sec_check
import cycle_adjust
import tracker
import scoring
from universe import get_universe


def data_quality_report(df, cleaning_log, exclusions, failures, as_of):
    """Print how complete the data is, so we know whether to trust it."""
    line = "=" * 72
    print(f"\n{line}\nDATA-QUALITY REPORT   (data as of {as_of})\n{line}")
    print(f"Stocks in universe:        {len(df)}")
    print(f"  of which banks/insurers: {int(df['is_financial'].sum())}")
    print(f"Fundamentals pull failed:  {len(failures)}")
    for t, err in failures.items():
        print(f"    {t}: {err}")

    # --- Missing by metric ------------------------------------------------
    # Only count stocks the metric APPLIES to: P/B is supposed to be blank for
    # non-financials, so it would look 90% missing otherwise.
    print("\nMissing data by metric (only stocks the metric applies to):")
    print(f"  {'Metric':<22}{'Applies to':>11}{'Missing':>9}{'% missing':>11}")
    for m, spec in config.METRICS.items():
        applies = df.apply(lambda r: m in data.applicable_metrics(r["is_financial"]), axis=1)
        n = int(applies.sum())
        miss = int(df.loc[applies, m].isna().sum())
        pct = miss / n if n else 0
        print(f"  {spec['label']:<22}{n:>11}{miss:>9}{pct:>10.0%}")

    # --- Missing by sector ------------------------------------------------
    print("\nMissing data by sector (% of applicable metric values that are blank):")
    rows = []
    for sector, g in df.groupby("sector"):
        total = missing = 0
        for _, r in g.iterrows():
            ms = data.applicable_metrics(r["is_financial"])
            total += len(ms)
            missing += int(r[ms].isna().sum())
        rows.append((sector, len(g), missing / total))
    for sector, n, pct in sorted(rows, key=lambda x: -x[2]):
        print(f"  {sector:<26}{n:>4} stocks   {pct:>5.1%} missing")

    # --- Bad values we blanked -------------------------------------------
    print(f"\nValues blanked or capped as bad data: {len(cleaning_log)}")
    if len(cleaning_log):
        for reason, n in cleaning_log["reason"].value_counts().items():
            print(f"  {n:>4}  {reason}")

    # --- Exclusions -------------------------------------------------------
    print(f"\nStocks that would be EXCLUDED from scoring: {len(exclusions)} "
          f"(of {len(df)}, leaving {len(df) - len(exclusions)})")
    for _, r in exclusions.iterrows():
        print(f"  {r['ticker']:<6} {r['sector']:<24} {r['reason']}")
    print(line)


def cycle_report(before: pd.Series, ranked: pd.DataFrame, cyc: pd.DataFrame):
    """Which cyclical companies were adjusted, and how the top 25 changed."""
    n = config.SNAPSHOT_TOP_N
    print(f"  {len(cyc)} boom-and-bust companies found; "
          f"{cyc['cycle_k'].notna().sum() if len(cyc) else 0} adjusted to a normal year.")
    old = set(before.nsmallest(n).index)
    new = set(ranked.nsmallest(n, "rank").index)
    for label, ts in (("Left the top", old - new), ("Joined the top", new - old)):
        if ts:
            print(f"  {label} {n}: " + ", ".join(
                f"{t} (#{int(before.get(t, 0))} -> #{int(ranked['rank'].get(t, 0))})"
                for t in sorted(ts, key=lambda t: ranked["rank"].get(t, 9999))))
    big = cyc[cyc["cycle_k"].notna()].sort_values("cycle_k").head(10) if len(cyc) else cyc
    for t, a in big.iterrows():
        print(f"    {t:6} normal year = {a['cycle_k']:.0%} of the latest "
              f"(FY {a['cycle_latest_fy'][:4]}; {a['cycle_why']})")


def data_as_of(prices, df) -> str:
    """When the data was PULLED, not when this script ran.

    Fundamentals come from a cache up to a week old, so "today" would overstate
    how fresh they are. We report the last price date and the oldest/newest
    fundamentals pull.
    """
    pulled = pd.to_datetime(df["pulled_at"].dropna())
    first, last = pulled.min().strftime("%Y-%m-%d"), pulled.max().strftime("%Y-%m-%d")
    fund = first if first == last else f"{first} to {last}"
    return f"prices {prices.index[-1]:%Y-%m-%d}, fundamentals {fund}"


def run():
    universe = get_universe()
    tickers = universe["ticker"].tolist()

    prices = data.get_prices(tickers)
    mom = data.momentum(prices)

    fundamentals, failures = data.get_fundamentals(tickers)
    df, cleaning_log = data.build_metrics(universe, fundamentals, mom)
    as_of = data_as_of(prices, df)
    exclusions = data.find_exclusions(df)

    # Mark stocks whose fundamentals pull failed outright, so the reason is clear.
    for t, err in failures.items():
        exclusions.loc[exclusions["ticker"] == t, "reason"] = "fundamentals pull failed"

    # Save everything Phase 2 needs. The as-of stamp travels with the data.
    df["as_of"] = as_of
    df.to_csv(config.METRICS_FILE)
    cleaning_log.to_csv(config.CLEANING_LOG_FILE, index=False)
    exclusions.to_csv(config.EXCLUSIONS_FILE, index=False)

    data_quality_report(df, cleaning_log, exclusions, failures, as_of)
    print(f"\nSaved: {config.METRICS_FILE}")

    # --- Phase 2: scoring ------------------------------------------------
    ranked, extra = scoring.score_universe(df, exclusions)

    # Boom-and-bust companies are re-scored on a normal year (cycle_adjust.py):
    # at a cycle's peak, record profits make them look cheap, high quality and
    # fast-growing all at once.
    print("\nChecking boom-and-bust companies against a normal year...")
    check = (set(df.index[df["sub_industry"].isin(config.CYCLICAL_SUB_INDUSTRIES)])
             | set(config.CYCLICAL_TICKERS)
             | set(ranked.nsmallest(config.CYCLE_CHECK_TOP_N, "rank").index))
    before = ranked["rank"].copy()
    scored_df, cyc = cycle_adjust.adjust(df, check)
    ranked, extra = scoring.score_universe(scored_df, exclusions)
    ranked = ranked.join(cyc[["cycle_k", "cycle_why"]]) if len(cyc) else ranked
    # Cyclical-industry stocks with no usable SEC history were not adjusted:
    # mark them, so the dashboard shows "not checked" instead of a silent pass.
    unchecked = cycle_adjust.no_history(df, cyc)
    ranked["cycle_unchecked"] = ranked.index.isin(unchecked)
    cycle_report(before, ranked, cyc)
    if len(extra):
        print(f"\nAlso dropped during scoring: {len(extra)}")
        for _, r in extra.iterrows():
            print(f"  {r['ticker']:<6} {r['sector']:<24} {r['reason']}")
        exclusions = pd.concat([exclusions, extra], ignore_index=True)
        exclusions.to_csv(config.EXCLUSIONS_FILE, index=False)

    # --- SEC cross-check of the top-ranked stocks -------------------------
    print()
    print(f"Checking the top {config.SEC_CHECK_TOP_N} against their SEC filings...")
    ranked = sec_check.add_checks(ranked, df)
    flagged = ranked[ranked["sec_check"] == "FLAG"]
    print(f"  {len(flagged)} flagged, "
          f"{(ranked['sec_check'] == 'OK').sum()} agree, "
          f"{(ranked['sec_check'] == 'ONE-TIME').sum()} agree apart from a one-time item, "
          f"{(ranked.nsmallest(config.SEC_CHECK_TOP_N, 'rank')['sec_check'] == 'Not checked').sum()} could not be checked")
    for t, r in flagged.sort_values("rank").iterrows():
        print(f"  #{int(r['rank']):<4} {t:<6} {r['sec_detail'].split('; ')[0]}")

    # --- Input audit against SEC filings, every run (data_audit.py) --------
    # Catches a metric whose source has quietly gone wrong, the way Yahoo's
    # free cash flow field did. Prints agreement rates and the worst gaps.
    try:
        data_audit.run(df, prices)
    except Exception as err:
        print(f"\nData audit could not run: {err}")

    ranked["as_of"] = as_of
    ranked.to_csv(config.SCORES_FILE)
    print_top(ranked, as_of)
    print(f"\nScored {len(ranked)} stocks, excluded {len(exclusions)} "
          f"(total {len(ranked) + len(exclusions)}). Saved: {config.SCORES_FILE}")

    # Save today's top picks so tracker.py can later check how they did.
    try:
        tracker.log_screener(ranked, prices.ffill().iloc[-1])
        print(f"Top {config.SNAPSHOT_TOP_N} logged to {config.SCREENER_LOG.name}.")
    except PermissionError:
        print(f"Could not log the top picks: close {config.SCREENER_LOG.name} and re-run.")

    # --- Phase 3: Excel ----------------------------------------------------
    try:
        path = export_excel.export(df, ranked, exclusions, as_of)
        print(f"Excel workbook saved: {path}")
    except PermissionError:
        # Windows locks a file while Excel has it open.
        print(f"Could not save {config.EXCEL_FILE.name}: close it in Excel and re-run.")


def print_top(ranked, as_of):
    n = config.TOP_N_PRINT
    print(f"\nTOP {n} BY COMPOSITE SCORE   (data as of {as_of})")
    print("Scores are sector-relative z-scores: 0 = sector average, +1 = one "
          "standard deviation better.")
    cols = ["rank", "name", "sector"] + config.FACTORS + ["Composite"]
    top = ranked[cols].head(n).copy()
    top["name"] = top["name"].str.slice(0, 26)
    print(top.to_string(float_format=lambda x: f"{x:+.2f}"))
    print("\nFor research and learning only. Not investment advice.")


if __name__ == "__main__":
    pd.set_option("display.width", 120)
    run()
