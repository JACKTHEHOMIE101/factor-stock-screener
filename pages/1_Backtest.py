"""Backtest page: how the screener's top 25 would have done since 2014.

Reads the files backtest.py writes to data/backtest/. Every number on this
page is computed from those files; nothing is typed in by hand.
"""
import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

import config

BT = config.DATA_DIR / "backtest"
st.set_page_config(page_title="Backtest", layout="wide")

if not (BT / "returns.csv").exists():
    st.title("Backtest")
    st.info("No backtest results yet. From G:\\SCREENER run, in order: "
            "backtest_universe.py, backtest_data.py, backtest.py.")
    st.stop()

rets = pd.read_csv(BT / "returns.csv", index_col=0, parse_dates=True)
picks = pd.read_csv(BT / "picks.csv", parse_dates=["date"])
coverage = pd.read_csv(BT / "coverage.csv", parse_dates=["date"])
STRATS = [c for c in rets.columns if not c.endswith("vanished")]
LABELS = {"SPY": "SPY (S&P 500)", "RSP": "RSP (equal-weight S&P 500)"}


def stats(r: pd.Series, bench: pd.Series) -> dict:
    growth = (1 + r).cumprod()
    years = len(r) / 12
    dd = growth / growth.cummax() - 1
    return {"Yearly return": growth.iloc[-1] ** (1 / years) - 1,
            "Volatility": r.std() * np.sqrt(12),
            "Worst drop": dd.min(),
            "Beat RSP (share of months)": (np.nan if r.equals(bench)
                                            else float((r > bench).mean())),
            "$10,000 becomes": 10_000 * growth.iloc[-1]}


# ---------------------------------------------------------------------------
st.title("Backtest: would the top 25 have beaten the market?")
full = {s: stats(rets[s], rets["RSP"]) for s in ("Screener", "RSP", "SPY")}
edge = full["Screener"]["Yearly return"] - full["RSP"]["Yearly return"]
st.markdown(
    f"Every month from {rets.index[0]:%B %Y} to {rets.index[-1]:%B %Y} "
    f"(to date, {len(rets)} months), the S&P 500 is rebuilt as it stood then, every "
    f"member is scored using only SEC filings made before that day, and the "
    f"top 25 are bought in equal amounts for one month (0.1% trading cost).\n\n"
    f"**Result:** {full['Screener']['Yearly return']:.1%} a year, against "
    f"{full['RSP']['Yearly return']:.1%} for the equal-weight S&P 500 (RSP, the "
    f"fair comparison: the screener also weights its picks equally) and "
    f"{full['SPY']['Yearly return']:.1%} for the S&P 500 (SPY). "
    f"A {edge:+.1%} a year difference from RSP over {len(rets) / 12:.0f} years "
    f"is within normal noise, so the honest reading is **"
    + ("market-level, not market-beating" if abs(edge) < 0.02
       else ("ahead of the market" if edge > 0 else "behind the market"))
    + "**.")

# --- Growth of $10,000 ------------------------------------------------------
st.subheader("Growth of $10,000")
c1, c2 = st.columns([2, 3])
chosen = c1.multiselect("Show", STRATS, default=["Screener", "RSP", "SPY"],
                        format_func=lambda s: LABELS.get(s, s))
years = sorted(rets.index.year.unique())
y0, y1 = c2.select_slider("Years", options=years, value=(years[0], years[-1]))
window = rets[(rets.index.year >= y0) & (rets.index.year <= y1)]
if chosen and len(window):
    growth = 10_000 * (1 + window[chosen]).cumprod()
    long = growth.reset_index(names="date").melt("date", var_name="Strategy", value_name="Value")
    long["Strategy"] = long["Strategy"].map(lambda s: LABELS.get(s, s))
    chart = (alt.Chart(long).mark_line(strokeWidth=2)
             .encode(x=alt.X("date:T", title=None),
                     y=alt.Y("Value:Q", title="Value ($)", axis=alt.Axis(format="$,.0f")),
                     color=alt.Color("Strategy:N", legend=alt.Legend(orient="bottom")),
                     tooltip=["Strategy", alt.Tooltip("date:T", format="%b %Y"),
                              alt.Tooltip("Value:Q", format="$,.0f")])
             .properties(height=380))
    st.altair_chart(chart, use_container_width=True)
    table = pd.DataFrame({LABELS.get(s, s): stats(window[s], window["RSP"]) for s in chosen}).T
    st.dataframe(table.style.format({
        "Yearly return": "{:.1%}", "Volatility": "{:.1%}", "Worst drop": "{:.1%}",
        "Beat RSP (share of months)": "{:.0%}", "$10,000 becomes": "${:,.0f}"}, na_rep="–"),
        use_container_width=True)
    st.caption(f"For {y0}-{y1}. Volatility = how much monthly returns swing, "
               "per year. Worst drop = largest fall from a high point.")

# --- Year by year -----------------------------------------------------------
st.subheader("Year by year")
yearly = (1 + rets[STRATS]).groupby(rets.index.year).prod() - 1
yearly.index.name = "Year"
yearly = yearly.rename(columns=LABELS)


def colour(v, rsp):
    if pd.isna(v):
        return ""
    return "color: #1a7f37" if v > rsp else "color: #c62828"


styled = yearly.style.format("{:.1%}").apply(
    lambda row: [colour(v, row[LABELS["RSP"]]) if c != LABELS["RSP"] else ""
                 for c, v in row.items()], axis=1)
st.dataframe(styled, use_container_width=True)
st.caption(f"Green = beat RSP that year, red = behind it. {rets.index[-1].year} is "
           "the year to date.")

# --- Which factors work -----------------------------------------------------
st.subheader("Which parts of the screener work?")
st.markdown("Each factor's top 25 on its own, and the screener with and without "
            "the boom-and-bust fix (added December 2026).")
parts = pd.DataFrame({LABELS.get(s, s): stats(rets[s], rets["RSP"]) for s in STRATS}).T
parts = parts.sort_values("Yearly return", ascending=False)
bar = (alt.Chart(parts.reset_index(names="Strategy"))
       .mark_bar()
       .encode(x=alt.X("Yearly return:Q", axis=alt.Axis(format=".0%")),
               y=alt.Y("Strategy:N", sort="-x", title=None),
               color=alt.condition(alt.datum.Strategy == LABELS["RSP"],
                                   alt.value("#9e9e9e"), alt.value("#1f77b4")),
               tooltip=["Strategy", alt.Tooltip("Yearly return:Q", format=".1%"),
                        alt.Tooltip("Worst drop:Q", format=".1%")])
       .properties(height=300))
st.altair_chart(bar, use_container_width=True)
st.caption("Caution: picking the best-looking factor from this one stretch of "
           "history and reweighting the screener toward it is overfitting. "
           "The live weights are left equal on purpose.")

# --- Pick explorer ----------------------------------------------------------
st.subheader("Pick explorer")
months = sorted(picks["date"].unique(), reverse=True)
month = st.selectbox("Month", months, format_func=lambda d: pd.Timestamp(d).strftime("%B %Y"))
p = picks[picks["date"] == month].copy()
p["Normal year"] = p["cycle_k"].map(lambda k: "–" if pd.isna(k) else f"{k:.0%}")
avg = p["next_month_return"].mean()
st.dataframe(p[["rank", "ticker", "name", "sector", "Normal year", "next_month_return"]]
             .rename(columns={"rank": "Rank", "ticker": "Ticker", "name": "Name",
                              "sector": "Sector", "next_month_return": "Next month"})
             .style.format({"Next month": "{:+.1%}"}, na_rep="–"),
             hide_index=True, use_container_width=True)
st.caption(f"The top 25 as scored at the close on {pd.Timestamp(month):%B %d, %Y}; "
           f"average return the following month {avg:+.1%} (before trading costs).")

# --- Honesty panel ----------------------------------------------------------
st.subheader("How much to trust this")
cov = coverage.assign(year=coverage["date"].dt.year,
                      share=coverage["scored"] / coverage["members"])
cov_y = cov.groupby("year")["share"].mean()
st.markdown(
    f"- **Members that could be tested:** {cov_y.iloc[0]:.0%} in {cov_y.index[0]}, "
    f"rising to {cov_y.iloc[-1]:.0%} in {cov_y.index[-1]}. Yahoo deletes the whole "
    "price history of a company once it is bought out or goes bankrupt, so "
    "those can't be tested. Leaving them out usually flatters a backtest "
    "(survivorship bias): treat the result as a little better than reality.\n"
    "- **No look-ahead:** each month uses only SEC filings dated before it, and "
    "the S&P 500 membership in force then (from Wikipedia's page history).\n"
    "- **Simplified figures:** income and cash flow are the latest fiscal year, "
    "not the trailing twelve months the live screener uses.\n"
    "- **S&P 500 only:** there is no free history of S&P 400 and 600 "
    "membership, so the smaller-company half of the live screener is untested.\n"
    "- **One stretch of history:** 2014-2026 was mostly a strong market for "
    "large growth companies. A different decade could rank the factors differently.")
st.caption("For research and learning only. Not investment advice.")
