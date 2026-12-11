"""
app.py: Streamlit dashboard for the factor screener.

Run from the G:\\SCREENER folder:
    .\\.venv\\Scripts\\python.exe -m streamlit run app.py

It only READS the results main.py saved in data/cache/. It never pulls data,
so it opens instantly and every slider move is just arithmetic. Where there
is no data/cache/ (the hosted site), it reads published/ instead.
"""

import json

import pandas as pd
import streamlit as st

import config
from scoring import composite

st.set_page_config(page_title="Factor Equity Screener", layout="wide")

LABELS = {m: spec["label"] for m, spec in config.METRICS.items()}
PCT_METRICS = {"fcf_yield", "roe", "op_margin", "mom_12_1", "mom_6",
               "rev_growth", "eps_growth"}


# ---------------------------------------------------------------------------
# Load the cached results (once; Streamlit keeps them in memory after that)
# ---------------------------------------------------------------------------
@st.cache_data
def load():
    """The latest run on this computer (data/cache/), or, where there is none
    (the hosted site), the weekly copy publish.py puts in published/."""
    if config.SCORES_FILE.exists():
        files = (config.SCORES_FILE, config.METRICS_FILE, config.EXCLUSIONS_FILE)
        info = {"label": config.UNIVERSE_LABEL, "published": None}
    elif (config.PUBLISHED_DIR / "scores.csv").exists():
        d = config.PUBLISHED_DIR
        files = (d / "scores.csv", d / "metrics.csv", d / "exclusions.csv")
        info = json.loads((d / "info.json").read_text())
    else:
        return None, None, None, None
    scores = pd.read_csv(files[0], index_col=0)
    metrics = pd.read_csv(files[1], index_col=0)
    excluded = pd.read_csv(files[2]) if files[2].exists() else pd.DataFrame()
    return scores, metrics, excluded, info


scores, metrics, excluded, info = load()
if scores is None:
    st.error("No results yet. Run `.\\.venv\\Scripts\\python.exe main.py` first.")
    st.stop()

as_of = scores["as_of"].iloc[0]

# ---------------------------------------------------------------------------
# Sidebar: factor weights and sector filter
# ---------------------------------------------------------------------------
st.sidebar.header("Factor weights")
st.sidebar.caption("Weights are rescaled to add to 100%, so only their "
                   "relative sizes matter.")
weights = {}
for f in config.FACTORS:
    default = int(config.FACTOR_WEIGHTS[f] * 100)
    weights[f] = st.sidebar.slider(f, 0, 100, default, step=5)

total = sum(weights.values())
if total == 0:
    st.sidebar.error("All weights are zero. Raise at least one.")
    st.stop()
st.sidebar.caption("Effective mix: " + ", ".join(
    f"{f} {w / total:.0%}" for f, w in weights.items()))

st.sidebar.header("Filter")
sectors = sorted(scores["sector"].unique())
chosen = st.sidebar.multiselect("Sectors", sectors, default=sectors)

# ---------------------------------------------------------------------------
# Re-rank with the chosen weights
# ---------------------------------------------------------------------------
# The factor scores never change; only the blend does. Ranking happens across
# the WHOLE universe first, then the sector filter is applied, so a rank of 12
# always means "12th of all 499", not "12th of what's on screen".
ranked = scores.copy()
ranked["Composite"] = composite(ranked, weights)
ranked = ranked.sort_values("Composite", ascending=False)
ranked["rank"] = range(1, len(ranked) + 1)
ranked["Default rank"] = scores["rank"]
ranked["Change"] = ranked["Default rank"] - ranked["rank"]
# SEC cross-check label (older results files don't have the column)
ICON = {"OK": "✓ agrees", "FLAG": "⚠ check filing", "ONE-TIME": "ℹ one-time item",
        "Not checked": "–"}
if "sec_check" not in ranked:
    ranked["sec_check"], ranked["sec_detail"] = "Not checked", "run main.py again"
ranked["SEC"] = ranked["sec_check"].map(ICON).fillna("–")
# Boom-and-bust companies are scored on a normal year (cycle_adjust.py).
# The column shows normal profits as a share of the latest year's.
ranked["Cycle"] = (ranked["cycle_k"].map(lambda k: "–" if pd.isna(k) else f"{k:.0%}")
                   if "cycle_k" in ranked else "–")
if "cycle_unchecked" in ranked:
    ranked.loc[ranked["cycle_unchecked"].fillna(False).astype(bool), "Cycle"] = "? too little history"
view = ranked[ranked["sector"].isin(chosen)]

# ---------------------------------------------------------------------------
# Main page
# ---------------------------------------------------------------------------
st.title(f"Factor Equity Screener: {info['label']}")
st.caption(f"Data as of {as_of}"
           + (f" · published {info['published']}, refreshed weekly" if info.get("published") else "")
           + " · Sources: SEC EDGAR filings and Yahoo Finance · "
           "For research and learning only. Not investment advice.")

with st.expander("About this project", expanded=bool(info.get("published"))):
    st.markdown(
        "A student-built factor screener for the S&P Composite 1500 (large, mid "
        "and small US companies), written in Python.\n\n"
        "- **How stocks are scored:** eleven measures in four groups (value, "
        "quality, momentum, growth). Each stock is compared only with its own "
        "sector, extreme values are capped, and the four groups are weighted "
        "equally by default: change the weights in the sidebar.\n"
        "- **Boom-and-bust companies** (memory chips, refiners, shipping...) are "
        "judged on a normal year rather than a peak year, so a boom can't make "
        "them look cheap. See the *Normal year* column.\n"
        "- **Checked against filings:** the top stocks' numbers are compared with "
        "their latest SEC 10-K/10-Q (*SEC check* column).\n"
        "- **Tested honestly:** the *Backtest* page replays the screener monthly "
        "since 2014 using only data public at the time. Result: about "
        "market-level, not market-beating, with the limits spelled out.\n"
        "- **Tracked live:** every day's top 25 is logged and checked against the "
        "S&P 500 below.")
    st.page_link("pages/1_Backtest.py", label="Open the backtest", icon="📈")

c1, c2, c3, c4 = st.columns(4)
c1.metric("Stocks scored", len(scores))
c2.metric("Excluded", len(excluded))
c3.metric("Showing", len(view))
n_flag = int((scores.get("sec_check") == "FLAG").sum()) if "sec_check" in scores else 0
c4.metric("SEC flags", n_flag,
          help=f"The top {config.SEC_CHECK_TOP_N} stocks (default weights) are checked "
               "against their own latest 10-K/10-Q. A flag means Yahoo's number and "
               "the filing disagree: read the filing before trusting that metric. "
               "Stocks whose only gap is a one-time gain or charge are labelled "
               "'one-time item' instead and not counted here.")

st.subheader("Rankings")
st.caption("Scores are sector-relative: 0 = sector average, +1 = one standard "
           "deviation better than sector peers. Click a column header to sort. "
           "Click a row to see that stock against its sector.")

table = view[["rank", "Change", "name", "sector"] + config.FACTORS + ["Composite", "Cycle", "SEC"]]
event = st.dataframe(
    table,
    width="stretch",
    height=420,
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "rank": st.column_config.NumberColumn("Rank", width="small"),
        "Change": st.column_config.NumberColumn(
            "Δ vs equal weights", format="%+d",
            help="Places moved compared with the default equal-weight ranking"),
        "name": "Name",
        "sector": "Sector",
        **{c: st.column_config.NumberColumn(c, format="%+.2f")
           for c in config.FACTORS + ["Composite"]},
        "Cycle": st.column_config.TextColumn(
            "Normal year", width="small",
            help="Boom-and-bust companies only: normal-year profits as a share of the "
                 "latest year's. Their value, quality and growth are scored on that "
                 "normal year, so a boom can't make them look cheap. – = not adjusted. "
                 "? = a cyclical industry, but too few years of history (a recent listing or spin-off) to "
                 "check: treat its value score with suspicion."),
        "SEC": st.column_config.TextColumn(
            "SEC check", width="small",
            help=f"Top {config.SEC_CHECK_TOP_N} only. ✓ = Yahoo agrees with the latest "
                 "SEC filing; ℹ = they agree once a one-time gain or charge is set "
                 "aside; ⚠ = they disagree, see the stock's detail; – = not checked."),
    },
)

# ---------------------------------------------------------------------------
# Stock detail: its metrics against its sector
# ---------------------------------------------------------------------------
rows = event.selection.rows
if not rows:
    st.info("Select a row in the table to compare that stock with its sector.")
else:
    ticker = table.index[rows[0]]
    stock = metrics.loc[ticker]
    sector = stock["sector"]
    peers = metrics.loc[scores.index[scores["sector"] == sector]]  # scored peers only
    s = ranked.loc[ticker]

    st.subheader(f"{ticker} · {stock['name']}")
    st.caption(f"{sector} · {stock['sub_industry']}"
               + (" · scored as a bank/insurer" if stock["is_financial"] else "")
               + f" · rank {int(s['rank'])} of {len(ranked)}")

    # SEC cross-check result for this stock
    chk, detail = s["sec_check"], str(s.get("sec_detail") or "")
    through = s.get("sec_through")
    when = f" (filings through {through})" if isinstance(through, str) else ""
    NL = chr(10)
    parts = NL.join(f"- {d}" for d in detail.split("; ") if d)
    if chk == "FLAG":
        st.warning(f"**SEC cross-check: Yahoo and the company's filings disagree**{when}. "
                   "Yahoo may leave out a one-time charge or gain, or be a quarter "
                   "behind. Read the 10-Q before relying on these metrics."
                   + NL + NL + parts)
    elif chk == "ONE-TIME":
        st.info(f"**SEC cross-check: agrees once a one-time item is set aside**{when}. "
                "The filing's operating income includes a one-time gain or charge "
                "(an asset sale, a settlement, a divestiture) that Yahoo leaves out. "
                "Yahoo's margin is the better guide to the ongoing business, but the "
                "item is real money: check whether it also inflates P/E."
                + NL + NL + parts)
    elif chk == "OK":
        st.success(f"**SEC cross-check: Yahoo agrees with the filings**{when}"
                   + NL + NL + parts)
    else:
        st.caption(f"SEC cross-check: not checked ({detail}).")

    cols = st.columns(5)
    for col, f in zip(cols, config.FACTORS + ["Composite"]):
        if f in config.FACTORS:
            used = s[f + "_metrics"]
            col.metric(f"{f} · {used}", f"{s[f]:+.2f}",
                       help=f"Built from {used} of this factor's metrics. Fewer "
                            "metrics means the score is shrunk toward 0.")
        else:
            col.metric(f, f"{s[f]:+.2f}")

    def fmt(m, v):
        if pd.isna(v):
            return "—"
        return f"{v:.1%}" if m in PCT_METRICS else f"{v:.2f}x"

    rows_out = []
    for m, spec in config.METRICS.items():
        if pd.isna(stock[m]) and peers[m].isna().all():
            continue  # metric doesn't apply to this kind of company
        peer_vals = peers[m].dropna()
        if pd.notna(stock[m]) and len(peer_vals):
            # Share of sector peers this stock beats on this metric.
            if spec["higher_is_better"]:
                beats = (peer_vals < stock[m]).mean()
            else:
                beats = (peer_vals > stock[m]).mean()
            beats_txt = f"{beats:.0%}"
        else:
            beats_txt = "—"
        z = s.get(f"z_{m}")
        rows_out.append({
            "Factor": spec["factor"],
            "Metric": spec["label"],
            "Better if": "higher" if spec["higher_is_better"] else "lower",
            "This stock": fmt(m, stock[m]),
            "Sector median": fmt(m, peer_vals.median() if len(peer_vals) else None),
            "Beats % of sector": beats_txt,
            "z-score": "—" if pd.isna(z) else f"{z:+.2f}",
        })
    st.dataframe(pd.DataFrame(rows_out), hide_index=True, width="stretch")
    # Say when P/E or earnings growth were rebuilt without one-time items.
    basis = []
    if stock.get("pe_basis") == "excl. one-time items":
        basis.append(f"P/E is {fmt('pe', stock['pe'])} on earnings without one-time "
                     f"items; as reported it is {fmt('pe', stock.get('pe_reported'))}.")
    elif stock.get("pe_basis") == "loss without one-time items":
        basis.append(f"P/E is blank: the reported {fmt('pe', stock.get('pe_reported'))} "
                     "rests on one-time items, and without them the company lost money.")
    g_rep = stock.get("eps_growth_reported")
    g_rep = min(max(g_rep, -config.GROWTH_CAP), config.GROWTH_CAP) if pd.notna(g_rep) else g_rep
    if (stock.get("growth_basis") == "excl. one-time items" and pd.notna(stock["eps_growth"])
            and (pd.isna(g_rep) or abs(stock["eps_growth"] - g_rep) > 0.05)):
        basis.append(f"Earnings growth is {fmt('eps_growth', stock['eps_growth'])} on "
                     "earnings without one-time items; as reported it is "
                     f"{fmt('eps_growth', stock.get('eps_growth_reported'))}.")
    if stock.get("growth_basis") == "Yahoo's growth doesn't match its statement":
        basis.append(f"Earnings growth is blank: Yahoo's "
                     f"{fmt('eps_growth', stock.get('eps_growth_reported'))} doesn't match "
                     "its own quarterly statement, so it can't be trusted.")
    if stock.get("roe_basis") == "excl. one-time items" and pd.notna(stock["roe"]):
        basis.append(f"ROE is {fmt('roe', stock['roe'])} without one-time items; as "
                     f"reported it is {fmt('roe', stock.get('roe_reported'))}.")
    if basis:
        st.info(" ".join(basis))
    st.caption("A blank (—) metric was missing or treated as bad data "
               "(e.g. ROE when shareholder equity is negative). The z-score uses "
               "values capped at the 5th/95th percentile, so it can differ "
               "slightly from what the raw numbers suggest.")

# ---------------------------------------------------------------------------
# Excluded stocks: never drop anything silently
# ---------------------------------------------------------------------------
with st.expander(f"Excluded stocks ({len(excluded)}) and why"):
    st.dataframe(excluded, hide_index=True, width="stretch")

# ---------------------------------------------------------------------------
# Prediction tracker: were past calls right? (same numbers as tracker.py)
# ---------------------------------------------------------------------------
st.divider()
st.subheader("Prediction tracker")
st.caption("Every DCF run and every screener run is logged with that day's price. "
           f"Here each call is checked against what the stock has done since, next to "
           f"the S&P 500 (SPY) over the same days. A call is judged only once it is "
           f"{config.TRACKER_MIN_DAYS}+ days old, and averages appear only after "
           f"{config.TRACKER_MIN_CALLS}+ judged calls: before that it is noise, not evidence.")


@st.cache_data(ttl=3600, show_spinner="Downloading prices for the tracker...")
def load_tracker():
    import tracker
    return tracker.compute(quiet=True)


try:
    tr = load_tracker()
except Exception as err:          # no internet, Yahoo down: say so, don't crash the page
    tr = None
    st.warning(f"Tracker prices could not be downloaded ({err}). Try again later.")

if tr is not None:
    card, tdcf, tscr, _, _, t_asof = tr
    st.caption(f"Prices through {t_asof:%Y-%m-%d}.")
    st.dataframe(pd.DataFrame(card, columns=["Measure", "Result", "What it means"]),
                 hide_index=True, width="stretch")
    if tdcf is not None and len(tdcf):
        st.markdown("**DCF calls**")
        show = tdcf.sort_values(["date", "ticker"], ascending=[False, True])[
            ["date", "ticker", "call", "price", "base", "price_now", "return",
             "spy_return", "excess", "verdict"]]
        st.dataframe(show, hide_index=True, width="stretch", column_config={
            "date": "Called on", "ticker": "Stock", "call": "Model said",
            "price": st.column_config.NumberColumn("Price then", format="$%.2f"),
            "base": st.column_config.NumberColumn("Model value", format="$%.2f"),
            "price_now": st.column_config.NumberColumn("Price now", format="$%.2f"),
            "return": st.column_config.NumberColumn("Stock return", format="percent"),
            "spy_return": st.column_config.NumberColumn("S&P 500 return", format="percent"),
            "excess": st.column_config.NumberColumn("Beat S&P by", format="percent"),
            "verdict": "Verdict"})
    if tscr is not None and len(tscr):
        st.markdown(f"**Screener top {config.SNAPSHOT_TOP_N} picks**, equal amounts in each")
        st.dataframe(tscr.sort_values("date", ascending=False)[
            ["date", "universe", "picks", "picks_return", "spy_return", "excess", "verdict",
             "counted"]],
            hide_index=True, width="stretch", column_config={
                "date": "Snapshot", "universe": "Universe", "picks": "Stocks",
                "picks_return": st.column_config.NumberColumn("Picks return", format="percent"),
                "spy_return": st.column_config.NumberColumn("S&P 500 return", format="percent"),
                "excess": st.column_config.NumberColumn("Beat S&P by", format="percent"),
                "verdict": "Verdict",
                "counted": st.column_config.CheckboxColumn(
                    "Counts in average",
                    help=f"Only snapshots {config.SNAPSHOT_SPACING_DAYS}+ days apart count: "
                         "daily top-25s overlap, so counting each would count one bet many times")})
elif tr is None and not (config.DCF_LOG.exists() or config.SCREENER_LOG.exists()):
    st.info("Nothing logged yet. Run dcf.py or main.py; each run is logged automatically.")
