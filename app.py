"""
app.py: Streamlit dashboard for the factor screener.

Run from the G:\\SCREENER folder:
    .\\.venv\\Scripts\\python.exe -m streamlit run app.py

It only READS the results main.py saved in data/cache/. It never pulls data,
so it opens instantly and every slider move is just arithmetic.
"""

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
    if not config.SCORES_FILE.exists():
        return None, None, None
    scores = pd.read_csv(config.SCORES_FILE, index_col=0)
    metrics = pd.read_csv(config.METRICS_FILE, index_col=0)
    excl_path = config.EXCLUSIONS_FILE
    excluded = pd.read_csv(excl_path) if excl_path.exists() else pd.DataFrame()
    return scores, metrics, excluded


scores, metrics, excluded = load()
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
view = ranked[ranked["sector"].isin(chosen)]

# ---------------------------------------------------------------------------
# Main page
# ---------------------------------------------------------------------------
st.title(f"Factor Equity Screener: {config.UNIVERSE_LABEL}")
st.caption(f"Data as of {as_of} · Source: Yahoo Finance via yfinance · "
           "For research and learning only. Not investment advice.")

c1, c2, c3 = st.columns(3)
c1.metric("Stocks scored", len(scores))
c2.metric("Excluded", len(excluded))
c3.metric("Showing", len(view))

st.subheader("Rankings")
st.caption("Scores are sector-relative: 0 = sector average, +1 = one standard "
           "deviation better than sector peers. Click a column header to sort. "
           "Click a row to see that stock against its sector.")

table = view[["rank", "Change", "name", "sector"] + config.FACTORS + ["Composite"]]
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
    st.caption("A blank (—) metric was missing or treated as bad data "
               "(e.g. ROE when shareholder equity is negative). The z-score uses "
               "values capped at the 5th/95th percentile, so it can differ "
               "slightly from what the raw numbers suggest.")

# ---------------------------------------------------------------------------
# Excluded stocks: never drop anything silently
# ---------------------------------------------------------------------------
with st.expander(f"Excluded stocks ({len(excluded)}) and why"):
    st.dataframe(excluded, hide_index=True, width="stretch")
