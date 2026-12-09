"""
football.py: the "football field", the one chart every valuation ends with.

Each method's range of value per share is a horizontal bar; a dashed line
marks today's price. If the price sits to the right of most bars, the
methods say the stock is expensive; to the left, cheap. Bars that don't
overlap mean the methods disagree, which is worth explaining, not hiding.

Rows, top to bottom:
  52-week trading range   what the market itself has paid this past year
  Comps: EV/EBITDA        25th to 75th percentile of peers' multiples
  Comps: P/E              same
  DCF scenarios           bear to bull (config.SCENARIOS), base marked
  DCF                     WACC +/-1% and terminal growth +/-0.5%
                          (the middle 3x3 of the sensitivity table)

For research and learning only. Not investment advice.
"""

import matplotlib
matplotlib.use("Agg")          # draw to a file; no window needed
import matplotlib.pyplot as plt

import config

NAVY, GOLD, GREY = "#1F3864", "#C9A227", "#595959"


def ranges(i, r, c: dict | None) -> list[dict]:
    """The bars: label, low, high and a mid marker (None if there isn't one)."""
    rows = []
    lo52, hi52 = i.yahoo.get("fiftyTwoWeekLow"), i.yahoo.get("fiftyTwoWeekHigh")
    if lo52 and hi52:
        rows.append({"label": "52-week trading range", "low": lo52, "high": hi52,
                     "mid": None})
    for name in ("EV/EBITDA", "P/E"):
        if c and name in c["multiples"]:
            m = c["multiples"][name]
            rows.append({"label": f"Comps: {name}\n{m['q1']:.1f}x to {m['q3']:.1f}x",
                         "low": m["price_q1"], "high": m["price_q3"],
                         "mid": m["price_median"]})
    sc = r["scenarios"]
    rows.append({"label": "DCF scenarios\nbear to bull", "low": min(sc.values()),
                 "high": max(sc.values()), "mid": sc["Base"]})
    inner = r["sensitivity"].iloc[1:4, 1:4]     # WACC +/-1%, g +/-0.5%
    rows.append({"label": "DCF\nWACC ±1%, growth ±0.5%",
                 "low": float(inner.min().min()), "high": float(inner.max().max()),
                 "mid": r["per_share"]})
    return rows


def draw(i, rows: list[dict], path) -> str:
    fig, ax = plt.subplots(figsize=(9, 1.1 + 0.75 * len(rows)), dpi=150)
    for y, row in enumerate(reversed(rows)):
        lo, hi = row["low"], row["high"]
        ax.barh(y, hi - lo, left=lo, height=0.5, color=NAVY)
        ax.text(lo, y, f"${lo:,.0f} ", va="center", ha="right", fontsize=8, color=GREY)
        ax.text(hi, y, f" ${hi:,.0f}", va="center", ha="left", fontsize=8, color=GREY)
        if row["mid"] is not None:
            ax.plot([row["mid"]] * 2, [y - 0.25, y + 0.25], color=GOLD, lw=2.5)
    ax.axvline(i.price, color="#C00000", ls="--", lw=1.2)
    ax.text(i.price, len(rows) - 0.45, f" Price ${i.price:,.2f}", color="#C00000",
            fontsize=8, va="bottom")
    ax.set_yticks(range(len(rows)), [r["label"] for r in reversed(rows)], fontsize=8.5)
    ax.set_ylim(-0.6, len(rows) - 0.2)
    lo_all = min(min(r["low"] for r in rows), i.price)
    hi_all = max(max(r["high"] for r in rows), i.price)
    pad = (hi_all - lo_all) * 0.12
    ax.set_xlim(lo_all - pad, hi_all + pad)
    ax.xaxis.set_major_formatter(lambda v, _: f"${v:,.0f}")
    ax.tick_params(axis="x", labelsize=8, colors=GREY)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.set_title(f"{i.ticker}: value per share by method", loc="left",
                 fontsize=11, fontweight="bold", color=NAVY)
    used_sec = any(str(v).startswith("SEC") for v in i.sources.values())
    data = "SEC filings, Yahoo Finance" if used_sec else "Yahoo Finance"
    fig.text(0.01, 0.01, f"Gold tick = median / base case. Data: {data}, "
             f"as of {i.balance_sheet_date[:10]} balance sheet. "
             "For research and learning only. Not investment advice.",
             fontsize=6.5, color=GREY)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path)
    plt.close(fig)
    return str(path)


def make(i, r, c) -> tuple[list, str]:
    config.DCF_DIR.mkdir(exist_ok=True)
    rows = ranges(i, r, c)
    return rows, draw(i, rows, config.DCF_DIR / f"{i.ticker}_football_field.png")
