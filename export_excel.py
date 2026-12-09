"""
export_excel.py: build screener_results_<universe>.xlsx from the scored data.

Four sheets:
  Top 50          the best 50 by composite score
  Full Universe   every stock (scored or not) with its raw metrics
  Sector Summary  the best stock in each sector and each sector's averages
  Excluded        every dropped stock and why

pandas writes the numbers; openpyxl then adds the formatting (frozen header,
filters, number formats, colour scales). Keeping those two jobs separate
keeps each one simple.
"""

import pandas as pd
from openpyxl import load_workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import config

OUTPUT = config.EXCEL_FILE

# Rows 1-2 hold the title and as-of date; the table header is row 4.
HEADER_ROW = 4
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")

# How each column should look. Anything not listed is left as-is.
PCT = "0.0%"
MULT = '0.0"x"'
SCORE = "+0.00;-0.00;0.00"
FORMATS = {
    "P/E": MULT, "EV/EBITDA": MULT, "Price/Book": MULT, "Debt/Equity": "0.00\"x\"",
    "FCF yield": PCT, "ROE": PCT, "Operating margin": PCT,
    "12-1 month return": PCT, "6 month return": PCT,
    "Revenue growth YoY": PCT, "Earnings growth YoY": PCT,
    "Value": SCORE, "Quality": SCORE, "Momentum": SCORE, "Growth": SCORE,
    "Composite": SCORE, "Market cap ($B)": "#,##0.0",
}
SCORE_COLUMNS = config.FACTORS + ["Composite"]


def _metric_labels() -> dict:
    """metric code -> readable column name, e.g. 'pe' -> 'P/E'."""
    return {m: spec["label"] for m, spec in config.METRICS.items()}


def build_sheets(metrics: pd.DataFrame, ranked: pd.DataFrame,
                 exclusions: pd.DataFrame) -> dict:
    """Build the four tables as plain DataFrames (no formatting yet)."""
    score_cols = ["rank", "name", "sector"] + SCORE_COLUMNS

    # --- Top 50 ---------------------------------------------------------
    top = ranked[score_cols].head(50).reset_index()
    top = top[["rank", "ticker"] + [c for c in top.columns if c not in ("rank", "ticker")]]

    # --- Full Universe ----------------------------------------------------
    # Every stock in the S&P 500, including excluded ones, so nothing vanishes.
    full = metrics[["name", "sector", "sub_industry", "is_financial"]].copy()
    full["Market cap ($B)"] = metrics["market_cap"] / 1e9
    full = full.join(metrics[list(config.METRICS)].rename(columns=_metric_labels()))
    full = full.join(ranked[["rank"] + SCORE_COLUMNS +
                            [f"{f}_metrics" for f in config.FACTORS]])
    full["Status"] = "Scored"
    full.loc[full["rank"].isna(), "Status"] = "Excluded (see Excluded sheet)"
    full["is_financial"] = full["is_financial"].map({True: "Bank/insurer", False: ""})
    full = full.rename(columns={"is_financial": "Type", "sub_industry": "Sub-industry",
                                **{f"{f}_metrics": f"{f} metrics used"
                                   for f in config.FACTORS}})
    full = full.sort_values("rank", na_position="last").reset_index()
    lead = ["rank", "ticker", "name", "sector", "Sub-industry", "Type", "Status"]
    full = full[lead + [c for c in full.columns if c not in lead]]

    # --- Sector Summary -----------------------------------------------------
    # Note: the AVERAGE SCORE of each sector is always 0, by construction:
    # scores are measured against the sector's own average. So instead of
    # printing a column of zeros, we show each sector's typical RAW metrics
    # (median, which one extreme stock can't drag around). That answers the
    # useful question: what does "normal" look like in this sector?
    best = ranked.reset_index().sort_values("rank").groupby("sector").first()
    scored = metrics.loc[ranked.index]
    medians = (scored.groupby("sector")[list(config.METRICS)].median()
               .rename(columns=_metric_labels()).add_prefix("Median "))
    summary = pd.DataFrame({
        "Stocks scored": ranked.groupby("sector").size(),
        "Best stock": best["ticker"] + "  " + best["name"],
        "Best stock rank": best["rank"],
        "Best composite": best["Composite"],
    }).join(medians)
    # P/B is only used for banks/insurers; drop the column if it's all blank.
    summary = summary.dropna(axis=1, how="all")
    summary = summary.sort_values("Best stock rank").reset_index()

    # --- Excluded -----------------------------------------------------------
    excluded = exclusions.rename(columns={"missing": "missing metrics"})

    return {"Top 50": top, "Full Universe": full,
            "Sector Summary": summary, "Excluded": excluded}


def _format_sheet(ws, df: pd.DataFrame, title: str, as_of: str):
    """Title, as-of date, header style, freeze, filter, formats, colour scales."""
    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (f"Data as of {as_of}  |  Source: Yahoo Finance via yfinance  |  "
                "For research and learning only. Not investment advice.")
    ws["A2"].font = Font(italic=True, color="595959")

    n_rows = len(df)
    last_row = HEADER_ROW + n_rows
    last_col = get_column_letter(len(df.columns))

    for cell in ws[HEADER_ROW]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")

    # Freeze everything above the first data row, plus the first two columns
    # (rank and ticker) so they stay visible while scrolling right.
    ws.freeze_panes = ws.cell(row=HEADER_ROW + 1, column=3)
    if n_rows:
        ws.auto_filter.ref = f"A{HEADER_ROW}:{last_col}{last_row}"

    for i, col in enumerate(df.columns, start=1):
        letter = get_column_letter(i)
        header = str(col)
        # Column width: fit the longest of header / sample values, within limits.
        sample = df[col].head(200).map(lambda v: len(str(v))).max() if n_rows else 0
        ws.column_dimensions[letter].width = min(max(len(header), sample or 0, 6) + 2, 45)

        fmt = (FORMATS.get(header.removeprefix("Median "))
               or (SCORE if header == "Best composite" else None))
        if fmt and n_rows:
            for row in ws.iter_rows(min_row=HEADER_ROW + 1, max_row=last_row,
                                    min_col=i, max_col=i):
                row[0].number_format = fmt

        # Red -> white -> green on score columns: green is better. The
        # midpoint is fixed at 0 (= sector average), not the column median,
        # so white always means "average" and colour means "better/worse".
        is_score = header in SCORE_COLUMNS or header == "Best composite"
        if is_score and n_rows:
            ws.conditional_formatting.add(
                f"{letter}{HEADER_ROW + 1}:{letter}{last_row}",
                ColorScaleRule(start_type="num", start_value=-2, start_color="F8696B",
                               mid_type="num", mid_value=0, mid_color="FFFFFF",
                               end_type="num", end_value=2, end_color="63BE7B"))
    ws.row_dimensions[HEADER_ROW].height = 32


def export(metrics: pd.DataFrame, ranked: pd.DataFrame,
           exclusions: pd.DataFrame, as_of: str) -> str:
    sheets = build_sheets(metrics, ranked, exclusions)
    titles = {
        "Top 50": "Top 50 stocks by composite factor score",
        "Full Universe": f"Full {config.UNIVERSE_LABEL} universe ({len(metrics)} stocks) with raw metrics",
        "Sector Summary": "Best stock and average scores by sector",
        "Excluded": f"Excluded stocks ({len(exclusions)}) and why",
    }

    with pd.ExcelWriter(OUTPUT, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name, index=False, startrow=HEADER_ROW - 1)

    wb = load_workbook(OUTPUT)
    for name, df in sheets.items():
        _format_sheet(wb[name], df, titles[name], as_of)
    wb.save(OUTPUT)
    return str(OUTPUT)
