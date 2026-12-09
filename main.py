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
import sec_check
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
