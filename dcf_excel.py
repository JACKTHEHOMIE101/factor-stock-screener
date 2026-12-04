"""
dcf_excel.py: write the DCF as an Excel model with LIVE formulas.

Banking convention: blue = an input you can change, black = a formula. Change
any blue cell (say beta, or terminal growth) and the value per share and the
sensitivity table recalculate. Python's numbers in dcf.py and Excel's must
match; the test run checks that they do.

Layout (one sheet, top to bottom): History -> Assumptions -> WACC ->
Projection -> Valuation -> Sensitivity. A second sheet lists sources and
every assumption the model had to make.
"""

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as col

import config

BLUE = Font(color="0000FF")
BOLD = Font(bold=True)
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
KEY_FILL = PatternFill("solid", fgColor="FFF2CC")
TOP = Border(top=Side(style="thin"))

M = '#,##0;(#,##0)'          # $ millions, negatives in brackets
PCT = '0.0%'
PCT2 = '0.00%'
PRICE = '$#,##0.00'


def write_dcf_workbook(i, r) -> str:
    """i = dcf.Inputs, r = dcf.run_dcf() result. Returns the saved path."""
    wb = Workbook()
    ws = wb.active
    ws.title = "DCF"
    ws.column_dimensions["A"].width = 34
    for c in range(2, 9):
        ws.column_dimensions[col(c)].width = 13
    ws.column_dimensions["I"].width = 60

    def header(row, text):
        ws.cell(row, 1, text).font = HEAD
        for c in range(1, 9):
            ws.cell(row, c).fill = HEAD_FILL

    def put(row, label, value, fmt=None, blue=False, note=None, bold=False, cell_col=2):
        ws.cell(row, 1, label).font = BOLD if bold else Font()
        c = ws.cell(row, cell_col, value)
        c.number_format = fmt or "General"
        if blue:
            c.font = BLUE
        elif bold:
            c.font = BOLD
        if note:
            ws.cell(row, 9, note).font = Font(italic=True, color="595959")
        return f"${col(cell_col)}${row}"

    ws["A1"] = f"{i.ticker}: {i.name}: discounted cash flow model"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (f"{i.sector} · $ millions except per-share · balance sheet as of "
                f"{i.balance_sheet_date} · Sources: SEC filings + Yahoo Finance (see Source column) · "
                "For research and learning only. Not investment advice.")
    ws["A2"].font = Font(italic=True, color="595959")
    ws["A3"] = "Blue = input you can change. Black = formula."
    ws["A3"].font = BLUE

    # ---------------- History ----------------
    n_hist = len(i.years)
    hc = [col(2 + k) for k in range(n_hist)]          # history columns
    first, last = hc[0], hc[-1]
    header(5, "HISTORY ($m)")
    ws.cell(6, 1, "Fiscal year ending").font = BOLD
    for k, y in enumerate(i.years):
        ws.cell(6, 2 + k, y).font = BOLD
        ws.cell(6, 2 + k).alignment = Alignment(horizontal="right")
    rows = {"Revenue": (7, i.revenue), "Operating cash flow": (8, i.ocf),
            "Capital spending": (9, i.capex), "Interest expense": (10, i.interest)}
    for label, (row, vals) in rows.items():
        ws.cell(row, 1, label)
        for k, v in enumerate(vals):
            c = ws.cell(row, 2 + k, v)
            c.number_format, c.font = M, BLUE
    ws.cell(9, 9, "Negative = cash spent").font = Font(italic=True, color="595959")

    # Assumption rows are referenced by history formulas, so fix their addresses now.
    A = {k: f"$B${row}" for k, row in {
        "price": 16, "shares": 17, "debt": 18, "cash": 19, "minority": 20,
        "rf": 21, "beta": 22, "erp": 23, "kd": 24, "tax": 25, "g": 26,
        "g0": 27, "margin": 28}.items()}

    ws.cell(11, 1, "Unlevered free cash flow").font = BOLD
    ws.cell(12, 1, "FCF margin")
    ws.cell(13, 1, "Revenue growth")
    for k, c in enumerate(hc):
        ws[f"{c}11"] = f"={c}8+{c}9+{c}10*(1-{A['tax']})"
        ws[f"{c}11"].number_format, ws[f"{c}11"].font = M, BOLD
        ws[f"{c}11"].border = TOP
        ws[f"{c}12"] = f"={c}11/{c}7"
        ws[f"{c}12"].number_format = PCT
        if k:
            ws[f"{c}13"] = f"={c}7/{hc[k - 1]}7-1"
            ws[f"{c}13"].number_format = PCT
    ws.cell(11, 9, "OCF + capex + interest x (1 - tax): cash for lenders AND "
                   "shareholders").font = Font(italic=True, color="595959")

    # ---------------- Assumptions ----------------
    header(15, "ASSUMPTIONS")
    put(16, "Share price", i.price, PRICE, True, "Latest Yahoo price")
    put(17, "Shares outstanding (m)", i.shares_m, '#,##0.0', True)
    put(18, "Total debt", i.debt_m, M, True, f"Balance sheet {i.balance_sheet_date}")
    put(19, "Cash & short-term investments", i.cash_m, M, True)
    put(20, "Minority interest", i.minority_m, M, True,
        "Share of subsidiaries owned by outsiders: not ours to value")
    put(21, "10-year Treasury yield (risk-free)", i.rf, PCT2, True, i.rf_source)
    put(22, "Raw beta", i.beta, "0.00", True,
        "How much the stock moved with the market over 5 years (1.0 = in line)")
    put(23, "Equity risk premium", config.EQUITY_RISK_PREMIUM, PCT, True,
        "Extra return demanded for stocks over Treasuries (4-6% is the usual range)")
    put(24, "Pre-tax cost of debt", i.cost_of_debt, PCT2, True,
        "Latest interest expense / total debt")
    put(25, "Tax rate", i.tax_rate, PCT, True,
        "Effective rate: total tax / total pretax income over the history")
    put(26, "Terminal growth", config.TERMINAL_GROWTH, PCT, True,
        "Growth forever after year 5; keep at or below long-run GDP growth")
    n_span = n_hist - 1
    put(27, "Starting revenue growth",
        f"=MAX({config.MIN_START_GROWTH},MIN({config.MAX_START_GROWTH},"
        f"({last}7/{first}7)^(1/{n_span})-1))", PCT, False,
        f"{n_span}-yr compound growth, capped at {config.MIN_START_GROWTH:.0%} to "
        f"{config.MAX_START_GROWTH:.0%}. Type a number here to override.")
    put(28, "FCF margin", f"=SUM({first}11:{last}11)/SUM({first}7:{last}7)", PCT, False,
        "Total FCF / total revenue across all years: smooths out booms and busts. "
        "Type a number here to override.")

    w_raw = config.BETA_RAW_WEIGHT
    put(29, "Adjusted beta", f"={w_raw}*{A['beta']}+{round(1 - w_raw, 2)}*1", "0.00",
        note=f"Bloomberg/Blume: {w_raw} x raw + {round(1 - w_raw, 2)} x 1.0. Betas drift toward 1.0")

    # ---------------- WACC ----------------
    header(30, "DISCOUNT RATE (WACC)")
    put(31, "Cost of equity", f"={A['rf']}+B29*{A['erp']}", PCT2,
        note="CAPM: risk-free + adjusted beta x equity risk premium")
    put(32, "After-tax cost of debt", f"={A['kd']}*(1-{A['tax']})", PCT2, note="Interest is tax-deductible")
    put(33, "Market value of equity", f"={A['price']}*{A['shares']}", M)
    put(34, "Equity weight", f"=B33/(B33+{A['debt']})", PCT)
    put(35, "Debt weight", "=1-B34", PCT)
    wacc = put(36, "WACC", "=B34*B31+B35*B32", PCT2, bold=True,
               note="Blended return lenders and shareholders demand")
    ws["B36"].fill = KEY_FILL

    # ---------------- Projection ----------------
    n = config.DCF_YEARS
    pc = [col(3 + k) for k in range(n)]               # projection columns C..
    header(38, "PROJECTION ($m)")
    ws.cell(39, 1, "Year").font = BOLD
    ws.cell(39, 2, f"Base {i.years[-1][:4]}").font = BOLD
    for k, c in enumerate(pc):
        ws[f"{c}39"] = k + 1
        ws[f"{c}39"].font = BOLD
    ws.cell(40, 1, "Revenue growth")
    ws.cell(41, 1, "Revenue")
    ws.cell(42, 1, "Unlevered free cash flow").font = BOLD
    ws.cell(43, 1, "Discount factor")
    ws.cell(44, 1, "Present value of FCF")
    ws["B41"] = f"={last}7"
    ws["B41"].number_format = M
    prev = "B"
    for c in pc:
        ws[f"{c}40"] = f"={A['g0']}+({A['g']}-{A['g0']})*({c}39-1)/{n - 1}"
        ws[f"{c}41"] = f"={prev}41*(1+{c}40)"
        ws[f"{c}42"] = f"={c}41*{A['margin']}"
        ws[f"{c}43"] = f"=1/(1+{wacc})^{c}39"
        ws[f"{c}44"] = f"={c}42*{c}43"
        for rr, fmt in ((40, PCT), (41, M), (42, M), (43, "0.000"), (44, M)):
            ws[f"{c}{rr}"].number_format = fmt
        ws[f"{c}42"].font = BOLD
        prev = c
    ws.cell(40, 9, "Fades in a straight line from starting growth (year 1) to "
                   "terminal growth (final year)").font = Font(italic=True, color="595959")
    ws.cell(43, 9, "1 / (1 + WACC) ^ year: what $1 in that year is worth today"
            ).font = Font(italic=True, color="595959")
    fc, lc = pc[0], pc[-1]

    # ---------------- Valuation ----------------
    header(46, "VALUATION ($m)")
    put(47, "Present value of 5-year FCF", f"=SUM({fc}44:{lc}44)", M)
    put(48, "Terminal value (in year 5)",
        f"={lc}42*(1+{A['g']})/({wacc}-{A['g']})", M,
        note="Gordon growth: next year's FCF / (WACC - growth)")
    put(49, "Present value of terminal value", f"=B48*{lc}43", M)
    put(50, "Enterprise value", "=B47+B49", M, bold=True)
    put(51, "Less: debt", f"=-{A['debt']}", M)
    put(52, "Plus: cash", f"={A['cash']}", M)
    put(53, "Less: minority interest", f"=-{A['minority']}", M)
    put(54, "Equity value", "=SUM(B50:B53)", M, bold=True)
    put(55, "Value per share", f"=B54/{A['shares']}", PRICE, bold=True)
    ws["B55"].fill = KEY_FILL
    put(56, "Current share price", f"={A['price']}", PRICE)
    put(57, "Upside / (downside)", "=B55/B56-1", '+0%;-0%;0%', bold=True)
    put(58, "Terminal value share of EV", "=B49/B50", PCT,
        note="Over ~75% means the answer depends mostly on the years after 5")

    # ---------------- Sensitivity ----------------
    header(60, "SENSITIVITY: VALUE PER SHARE")
    ws["A61"] = ("Rows: WACC. Columns: terminal growth. Projected cash flows held "
                 "fixed; only the discount rate and terminal growth change.")
    ws["A61"].font = Font(italic=True, color="595959")
    ws["B62"] = "WACC \\ g"
    ws["B62"].font = BOLD
    steps = (-2, -1, 0, 1, 2)
    gcols = [col(3 + k) for k in range(5)]
    for k, c in zip(steps, gcols):
        ws[f"{c}62"] = f"={A['g']}+{k}*{config.SENS_GROWTH_STEP}"
        ws[f"{c}62"].number_format, ws[f"{c}62"].font = PCT, BOLD
    for j, k in enumerate(steps):
        row = 63 + j
        ws[f"B{row}"] = f"={wacc}+{k}*{config.SENS_WACC_STEP}"
        ws[f"B{row}"].number_format, ws[f"B{row}"].font = PCT, BOLD
        for c in gcols:
            w_, g_ = f"$B{row}", f"{c}$62"
            ws[f"{c}{row}"] = (
                f'=IF({w_}<={g_},"n/a",(SUMPRODUCT(${fc}$42:${lc}$42/(1+{w_})^${fc}$39:${lc}$39)'
                f"+${lc}$42*(1+{g_})/({w_}-{g_})/(1+{w_})^{n}"
                f"-{A['debt']}+{A['cash']}-{A['minority']})/{A['shares']})")
            ws[f"{c}{row}"].number_format = PRICE
    ws["E65"].fill = KEY_FILL      # centre = base case

    # ---------------- Source column ----------------
    # Where every input came from: SEC filing (and the exact XBRL label), or
    # Yahoo. Nothing is mixed in silently.
    ws.column_dimensions["H"].width = 44
    src_style = Font(size=9, color="595959")
    ws["H6"], ws["H15"] = "Source", "Source"
    ws["H6"].font = ws["H15"].font = BOLD
    for row, item in ((7, "revenue"), (8, "ocf"), (9, "capex"), (10, "interest"),
                      (16, "price"), (17, "shares"), (18, "debt"), (19, "cash"),
                      (20, "minority"), (22, "beta")):
        ws.cell(row, 8, i.sources.get(item, "")).font = src_style
    ws.cell(25, 8, "From SEC 10-K tax & pretax income" if
            str(i.sources.get("tax_provision", "")).startswith("SEC") else
            "From Yahoo tax & pretax income").font = src_style

    ws.freeze_panes = "B4"

    # ---------------- Notes sheet ----------------
    ns = wb.create_sheet("Notes")
    ns.column_dimensions["A"].width = 110
    lines = [
        f"{i.ticker} DCF: sources and assumptions",
        "",
        "Sources: financial statements, debt, cash, minority interest and shares from "
        "the company's SEC filings (EDGAR XBRL), with Yahoo Finance only where an "
        "item was missing (see the Source column). Share price and beta: Yahoo "
        f"Finance. Risk-free rate: {i.rf_source}.",
        "",
        "Source of each input:",
        *[f"  - {k}: {v}" for k, v in i.sources.items()],
        f"Screener rank: {i.rank if i.rank else 'not ranked'}.",
        "",
        "Assumptions the model had to make:",
        *([f"  - {x}" for x in r["warnings"]] or ["  - none"]),
        "",
        "Known limits of this mechanical DCF:",
        "  - Revenue is projected from history, not built up by segment or from guidance.",
        "  - FCF margin is held flat at the historical average for all five years.",
        "  - Cash flows are discounted at year-end (no mid-year convention), which "
        "slightly understates value.",
        "  - Leases, pensions and stock-based compensation are not adjusted for.",
        "",
        "For research and learning only. Not investment advice.",
    ]
    for k, text in enumerate(lines, start=1):
        ns.cell(k, 1, text)
    ns["A1"].font = Font(bold=True, size=13)

    config.DCF_DIR.mkdir(exist_ok=True)
    path = config.DCF_DIR / f"{i.ticker}_dcf.xlsx"
    wb.save(path)
    return str(path)
