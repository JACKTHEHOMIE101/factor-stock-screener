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

# Columns C-L hold history and the 10 projection years; the Source and Notes
# columns sit to their right, so wide text never splits the projection.
SRC_COL = 3 + config.DCF_YEARS          # M: where each input came from
NOTE_COL = SRC_COL + 1                  # N: plain-English notes


def _cycle_sheet(wb, i, latest_rev: str) -> dict:
    """The long history (or peers) behind a boom-and-bust company's normal
    margin and normal sales level. latest_rev = the DCF sheet's latest revenue
    cell. Returns cell addresses the DCF sheet's formulas point at."""
    import dcf     # here, not at the top: dcf imports this module
    ws = wb.create_sheet("Cycle", 1)
    ws.column_dimensions["A"].width = 34
    ws["A1"] = f"{i.name}: is this a boom-and-bust business?"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (f"Flagged because: {i.cycle['why']}. Its 'normal' margin is taken "
                "across a full cycle so a boom isn't valued as if it lasts forever.")
    ws["A2"].font = Font(italic=True, color="595959")
    peers = i.cycle.get("peers")
    if peers:
        ws["A4"], ws["B4"], ws["C4"] = "Peer", "Long-run FCF margin", "Years"
        ws["D4"], ws["E4"] = "Latest sales / trend", "Trend sales growth"
        for c in ("A4", "B4", "C4", "D4", "E4"):
            ws[c].font = BOLD
        for k, (p, v) in enumerate(peers.items()):
            ws.cell(5 + k, 1, p)
            for cc, key, fmt in ((2, "margin", PCT), (4, "vs_trend", "0.00x"),
                                 (5, "trend_growth", PCT)):
                cell = ws.cell(5 + k, cc, v[key])
                cell.number_format, cell.font = fmt, BLUE
            ws.cell(5 + k, 3, v["years"])
        last = 4 + len(peers)
        rr = last + 2
        ws.cell(rr, 1, "Normal margin (median of peers)").font = BOLD
        ws.cell(rr, 2, f"=MEDIAN(B5:B{last})").number_format = PCT
        ws.cell(rr + 1, 1, "Too little of its own history (a recent spin-off), so peers' "
                "margins stand in. Their FCF uses this company's tax rate.").font = \
            Font(italic=True, color="595959")
        ws.cell(rr + 3, 1, "Normal sales / latest sales").font = BOLD
        ws.cell(rr + 3, 2, f"=1/MEDIAN(D5:D{last})").number_format = "0%"
        ws.cell(rr + 3, 3, "Assumes this company's sales sit as far from their trend as "
                "the peers' do").font = Font(italic=True, color="595959")
        ws.cell(rr + 4, 1, "Trend sales growth (peers' median)").font = BOLD
        ws.cell(rr + 4, 2, f"=MEDIAN(E5:E{last})").number_format = PCT
        return {"normal": f"Cycle!$B${rr}", "level": f"Cycle!$B${rr + 3}",
                "trend_g": f"Cycle!$B${rr + 4}"}
    h = i.cycle["history"]
    cols = [col(2 + k) for k in range(len(h["years"]))]
    ws["A4"] = "Fiscal year ending"
    ws["A4"].font = BOLD
    for c, y in zip(cols, h["years"]):
        ws[f"{c}4"] = y
        ws[f"{c}4"].font = BOLD
    for row, label, key in ((5, "Revenue", "revenue"), (6, "Operating cash flow", "ocf"),
                            (7, "Capital spending", "capex"), (8, "Interest expense", "interest"),
                            (9, "Stock-based compensation", "sbc")):
        ws.cell(row, 1, label)
        for c, v in zip(cols, h[key]):
            ws[f"{c}{row}"] = v
            ws[f"{c}{row}"].number_format, ws[f"{c}{row}"].font = M, BLUE
    ws["A10"], ws["A11"] = "Unlevered free cash flow", "FCF margin"
    ws["A10"].font = BOLD
    for c in cols:
        ws[f"{c}10"] = f"={c}6+{c}7+{c}8*(1-DCF!$B$25)-{c}9"
        ws[f"{c}10"].number_format, ws[f"{c}10"].font = M, BOLD
        ws[f"{c}11"] = f"={c}10/{c}5"
        ws[f"{c}11"].number_format = PCT
    f, l = cols[0], cols[-1]
    ws["A13"] = "Normal margin (typical year: best and worst dropped)"
    ws["A13"].font = BOLD
    rng = f"{f}11:{l}11"
    ws["B13"] = f"=(SUM({rng})-MAX({rng})-MIN({rng}))/(COUNT({rng})-2)"
    ws["B13"].number_format = PCT
    ws["C13"] = ("Each year's margin counts equally, so boom years (when revenue "
                 "is biggest) don't outweigh the busts")
    ws["C13"].font = Font(italic=True, color="595959")
    ws["A14"] = "Swing: std. dev. / average margin"
    ws["B14"] = f"=STDEV({f}11:{l}11)/ABS(AVERAGE({f}11:{l}11))"
    ws["B14"].number_format = "0.00"
    ws["C14"] = (f"{config.CYCLE_SWING} or more counts as boom-and-bust "
                 "(Motorola and Home Depot are about 0.15)")
    ws["C14"].font = Font(italic=True, color="595959")
    ws["A15"] = "SEC 10-K figures, $m. Annual years only (no trailing-12-months column)."
    ws["A15"].font = Font(italic=True, color="595959")
    ws["A12"] = "Years from first year"
    for c, t in zip(cols, dcf._span(h)):
        ws[f"{c}12"] = t
        ws[f"{c}12"].number_format = "0.00"
    ys, xs = f"{f}5:{l}5", f"{f}12:{l}12"
    ws["A17"], ws["B17"] = "Trend sales growth (per year)", f"=INDEX(LOGEST({ys},{xs}),1)-1"
    ws["A18"], ws["B18"] = "Latest point, years from first year", dcf.cycle_growth_span(i)
    ws["A19"], ws["B19"] = "Trend sales at the latest point", f"=GROWTH({ys},{xs},B18)"
    ws["A20"], ws["B20"] = "Normal sales / latest sales", f"=B19/{latest_rev}"
    for c, fmt in (("B17", PCT), ("B18", "0.00"), ("B19", M), ("B20", "0%")):
        ws[c].number_format = fmt
        ws["A" + c[1:]].font = BOLD
    ws["C17"] = "The straight line through log sales (Excel LOGEST): sales' normal pace"
    ws["C19"] = ("Where sales would be on that line today. Acquisitions bend the line "
                 "(Marathon 2018, International Seaways 2021)")
    ws["C20"] = "Sales move here within E22 years on the DCF sheet, like the margin"
    for c in ("C17", "C19", "C20"):
        ws[c].font = Font(italic=True, color="595959")
    return {"normal": "Cycle!$B$13", "rev0": f"Cycle!${f}$5", "level": "Cycle!$B$20",
            "trend_g": "Cycle!$B$17"}


def write_dcf_workbook(i, r, comps_result=None, ff_rows=None, png=None) -> str:
    """i = dcf.Inputs, r = dcf.run_dcf() result, c = comps.run_comps() result
    (or None), ff_rows/png = football.make() output. Returns the saved path."""
    wb = Workbook()
    ws = wb.active
    ws.title = "DCF"
    ws.column_dimensions["A"].width = 34
    for c in range(2, SRC_COL):
        ws.column_dimensions[col(c)].width = 13
    ws.column_dimensions[col(SRC_COL)].width = 44
    ws.column_dimensions[col(NOTE_COL)].width = 60

    def header(row, text):
        ws.cell(row, 1, text).font = HEAD
        for c in range(1, NOTE_COL + 1):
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
            ws.cell(row, NOTE_COL, note).font = Font(italic=True, color="595959")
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
    ttm = getattr(i, "ttm_end", None)
    for k, y in enumerate(i.years):
        ws.cell(6, 2 + k, f"12m to {y}" if ttm and k == n_hist - 1 else y).font = BOLD
        ws.cell(6, 2 + k).alignment = Alignment(horizontal="right")
    rows = {"Revenue": (7, i.revenue), "Operating cash flow": (8, i.ocf),
            "Capital spending": (9, i.capex), "Interest expense": (10, i.interest),
            "Stock-based compensation": (11, i.sbc)}
    for label, (row, vals) in rows.items():
        ws.cell(row, 1, label)
        for k, v in enumerate(vals):
            c = ws.cell(row, 2 + k, v)
            c.number_format, c.font = M, BLUE
    ws.cell(9, NOTE_COL, "Negative = cash spent").font = Font(italic=True, color="595959")

    # Assumption rows are referenced by history formulas, so fix their addresses now.
    A = {k: f"$B${row}" for k, row in {
        "price": 16, "shares": 17, "debt": 18, "cash": 19, "minority": 20,
        "rf": 21, "beta": 22, "erp": 23, "kd": 24, "tax": 25, "g": 26,
        "g0": 27, "m0": 28, "m_long": 29, "rev": 30, "m_end": 31}.items()}

    ws.cell(12, 1, "Unlevered free cash flow").font = BOLD
    ws.cell(13, 1, "FCF margin")
    ws.cell(14, 1, "Revenue growth")
    for k, c in enumerate(hc):
        ws[f"{c}12"] = f"={c}8+{c}9+{c}10*(1-{A['tax']})-{c}11"
        ws[f"{c}12"].number_format, ws[f"{c}12"].font = M, BOLD
        ws[f"{c}12"].border = TOP
        ws[f"{c}13"] = f"={c}12/{c}7"
        ws[f"{c}13"].number_format = PCT
        if k:
            ws[f"{c}14"] = f"={c}7/{hc[k - 1]}7-1"
            ws[f"{c}14"].number_format = PCT
    ws.cell(11, NOTE_COL, "Paid in shares: no cash left, but shareholders were diluted, "
                   "so it's treated as a cost").font = Font(italic=True, color="595959")
    ws.cell(12, NOTE_COL, "OCF + capex + interest x (1 - tax) - stock pay: cash for lenders AND "
                   "shareholders").font = Font(italic=True, color="595959")

    # ---------------- Assumptions ----------------
    n = config.DCF_YEARS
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
        "Extra return demanded for stocks over Treasuries. Damodaran's implied "
        "S&P 500 premium (4.42% on 1 Jul 2026)")
    put(24, "Pre-tax cost of debt", i.cost_of_debt, PCT2, True,
        "Latest interest expense / total debt")
    put(25, "Tax rate", i.tax_rate, PCT, True,
        "Effective rate: total tax / total pretax income over the history")
    put(26, "Terminal growth", config.TERMINAL_GROWTH, PCT, True,
        f"Growth forever after year {n}; keep at or below long-run GDP growth")
    # Scenario switch: type Bear, Base or Bull in E16.
    ws["D16"], ws["E16"] = "Scenario", r["scenario"]
    ws["D16"].font, ws["E16"].font, ws["E16"].fill = BOLD, Font(bold=True, color="0000FF"), KEY_FILL
    from openpyxl.worksheet.datavalidation import DataValidation
    dv = DataValidation(type="list", formula1='"' + ",".join(config.SCENARIOS) + '"')
    ws.add_data_validation(dv)
    dv.add("E16")
    ws["D17"], ws["E17"], ws["F17"] = "", "Growth shift", "Margin x"
    for cc in ("E17", "F17"):
        ws[cc].font = BOLD
    for k, (name, sc) in enumerate(config.SCENARIOS.items()):
        rr = 18 + k
        ws[f"D{rr}"] = name
        ws[f"E{rr}"], ws[f"F{rr}"] = sc["growth_shift"], sc["margin_scale"]
        ws[f"E{rr}"].number_format, ws[f"F{rr}"].number_format = '+0%;-0%;0%', '0.00'
        ws[f"E{rr}"].font = ws[f"F{rr}"].font = BLUE
    pick = lambda c: f"INDEX(${c}$18:${c}$20,MATCH($E$16,$D$18:$D$20,0))"
    ws["G16"] = "Pick one in E16"
    ws["G16"].font = Font(italic=True, color="595959")

    n_span = r.get("growth_span", n_hist - 1)   # real years; a TTM column isn't 1 yr after the last FY
    cyc = r.get("cyclical")
    own_cyc = cyc and r.get("cycle_growth_span")
    cyc_cells = _cycle_sheet(wb, i, f"DCF!${last}$7") if cyc else {}
    g_first = hc[getattr(i, "growth_from", 0)]   # after a big acquisition, if any
    hist_g = f"({last}7/{g_first}7)^(1/{n_span})-1"
    if own_cyc:
        long_g = f"({last}7/{cyc_cells['rev0']})^(1/{r['cycle_growth_span']})-1"
        g_formula, g_desc = f"MIN({hist_g},{long_g},{cyc_cells['trend_g']})", (
            f"Boom-and-bust: the lowest of {n_span:g}-yr and {r['cycle_growth_span']:g}-yr "
            "compound growth and the sales trend line's growth (Cycle sheet)")
    elif cyc:
        g_formula, g_desc = f"MIN({hist_g},{cyc_cells['trend_g']})", (
            f"Boom-and-bust: the lower of {n_span:g}-yr compound growth and the peers' "
            "sales trend growth (Cycle sheet)")
    else:
        g_formula, g_desc = hist_g, f"{n_span:g}-yr compound growth"
    put(27, "Starting revenue growth",
        f"=MAX({config.MIN_START_GROWTH},MIN({config.MAX_START_GROWTH},"
        f"{g_formula}))+{pick('E')}", PCT, False,
        f"{g_desc}, capped at {config.MIN_START_GROWTH:.0%} to "
        f"{config.MAX_START_GROWTH:.0%}, plus the scenario's shift. Type a number to override.")
    k = config.RECENT_MARGIN_YEARS
    r0 = hc[-k]
    put(28, f"Recent FCF margin (last {k} yrs)",
        f"=SUM({r0}12:{last}12)/SUM({r0}7:{last}7)", PCT, False,
        "Where the margin is now: year 1 of the projection starts here")
    if cyc:
        put(29, "Normal FCF margin (whole cycle)", f"={cyc_cells['normal']}", PCT, False,
            "Boom-and-bust business: the margin across a full cycle (Cycle sheet), "
            "not just the last 4 years")
    else:
        put(29, "Long-run FCF margin (all years)",
            f"=SUM({first}12:{last}12)/SUM({first}7:{last}7)", PCT, False,
            "Total FCF / total revenue across all years: smooths out booms and busts")
    put(30, "Margin reversion by final year", r.get("margin_reversion", config.MARGIN_REVERSION),
        '0%', True,
        "Share of the gap closed: 0% = recent margin forever, 100% = all the way to B29"
        + (" (100% for boom-and-bust businesses)" if cyc else ""))
    ws["D22"], ws["E22"] = "Years to reach terminal margin", r.get("reversion_years", n - 1)
    ws["D22"].font, ws["E22"].font = BOLD, BLUE
    ws["G22"] = (f"{config.CYCLE_REVERSION_YEARS} for boom-and-bust businesses (a boom "
                 f"rarely lasts), {n - 1} (the whole projection) otherwise")
    ws["G22"].font = Font(italic=True, color="595959")
    ws["D23"], ws["E23"] = "Normal sales / today's", f"={cyc_cells['level']}" if cyc else 1
    ws["D23"].font, ws["E23"].font, ws["E23"].number_format = BOLD, BLUE, "0%"
    ws["G23"] = ("Boom-and-bust: sales move to their normal level (Cycle sheet) over E22 "
                 "years, like the margin. 100% = no change")
    ws["G23"].font = Font(italic=True, color="595959")
    put(31, "Terminal FCF margin",
        f"=({A['m0']}+({A['m_long']}-{A['m0']})*{A['rev']})*{pick('F')}",
        PCT, False, f"Reached in year {n} and carried forever, times the scenario's "
        "margin factor. Type a number here to override.")

    w_raw = config.BETA_RAW_WEIGHT
    raw = f"MAX({A['beta']},{config.CYCLE_MIN_BETA})" if cyc else A["beta"]
    put(32, "Adjusted beta", f"={w_raw}*{raw}+{round(1 - w_raw, 2)}*1", "0.00",
        note=f"Bloomberg/Blume: {w_raw} x raw + {round(1 - w_raw, 2)} x 1.0. Betas drift toward 1.0"
        + (f". Boom-and-bust: raw beta at least {config.CYCLE_MIN_BETA}" if cyc else ""))

    # ---------------- WACC ----------------
    header(33, "DISCOUNT RATE (WACC)")
    put(34, "Cost of equity", f"={A['rf']}+B32*{A['erp']}", PCT2,
        note="CAPM: risk-free + adjusted beta x equity risk premium")
    put(35, "After-tax cost of debt", f"={A['kd']}*(1-{A['tax']})", PCT2, note="Interest is tax-deductible")
    put(36, "Market value of equity", f"={A['price']}*{A['shares']}", M)
    put(37, "Equity weight", f"=B36/(B36+{A['debt']})", PCT)
    put(38, "Debt weight", "=1-B37", PCT)
    wacc = put(39, "WACC", "=B37*B34+B38*B35", PCT2, bold=True,
               note="Blended return lenders and shareholders demand")
    ws["B39"].fill = KEY_FILL

    # ---------------- Projection ----------------
    pc = [col(3 + k) for k in range(n)]               # projection columns C..L
    note_col = NOTE_COL
    header(41, "PROJECTION ($m)")
    for c in range(1, note_col + 1):                  # stretch the header bar
        ws.cell(41, c).fill = HEAD_FILL
    ws.cell(42, 1, "Year").font = BOLD
    ws.cell(42, 2, f"Base {i.years[-1][:4]}").font = BOLD
    for k, c in enumerate(pc):
        ws[f"{c}42"] = k + 1
        ws[f"{c}42"].font = BOLD
    for row, label in ((43, "Revenue growth"), (44, "Revenue"), (45, "FCF margin"),
                       (46, "Unlevered free cash flow"), (47, "Discount factor"),
                       (48, "Present value of FCF")):
        ws.cell(row, 1, label)
    ws["A46"].font = BOLD
    ws["B44"] = f"={last}7"
    ws["B44"].number_format = M
    prev = "B"
    for c in pc:
        ws[f"{c}43"] = f"={A['g0']}+({A['g']}-{A['g0']})*({c}42-1)/{n - 1}"
        settle = lambda cc: f"(1+($E$23-1)*MIN(1,({cc}42-1)/$E$22))"
        ws[f"{c}44"] = (f"={prev}44*(1+{c}43)" if prev == "B" else
                        f"={prev}44*(1+{c}43)*{settle(c)}/{settle(prev)}")
        ws[f"{c}45"] = f"={A['m0']}+({A['m_end']}-{A['m0']})*MIN(1,({c}42-1)/$E$22)"
        ws[f"{c}46"] = f"={c}44*{c}45"
        ws[f"{c}47"] = f"=1/(1+{wacc})^({c}42-{config.DISCOUNT_SHIFT})"
        ws[f"{c}48"] = f"={c}46*{c}47"
        for rr, fmt in ((43, PCT), (44, M), (45, PCT), (46, M), (47, "0.000"), (48, M)):
            ws[f"{c}{rr}"].number_format = fmt
        ws[f"{c}46"].font = BOLD
        prev = c
    grey = Font(italic=True, color="595959")
    ws.cell(43, note_col, "Fades in a straight line from starting growth (year 1) to "
                          "terminal growth (final year)").font = grey
    ws.cell(45, note_col, "Moves in a straight line from the recent margin to the "
                          "terminal margin, reached after E22 years").font = grey
    ws.cell(47, note_col, "1 / (1 + WACC) ^ (year - 0.5): what $1 in that year is worth "
                          "today, counted from mid-year (cash arrives through the year)"
            if config.MID_YEAR else
            "1 / (1 + WACC) ^ year: what $1 in that year is worth today").font = grey
    fc, lc = pc[0], pc[-1]

    # ---------------- Valuation ----------------
    header(50, "VALUATION ($m)")
    put(51, f"Present value of {n}-year FCF", f"=SUM({fc}48:{lc}48)", M)
    put(52, f"Terminal value (in year {n})",
        f"={lc}46*(1+{A['g']})/({wacc}-{A['g']})", M,
        note="Gordon growth: next year's FCF / (WACC - growth)")
    put(53, "Present value of terminal value", f"=B52*{lc}47", M)
    put(54, "Enterprise value", "=B51+B53", M, bold=True)
    put(55, "Less: debt", f"=-{A['debt']}", M)
    put(56, "Plus: cash", f"={A['cash']}", M)
    put(57, "Less: minority interest", f"=-{A['minority']}", M)
    put(58, "Equity value", "=SUM(B54:B57)", M, bold=True)
    put(59, "Value per share", f"=B58/{A['shares']}", PRICE, bold=True)
    ws["B59"].fill = KEY_FILL
    put(60, "Current share price", f"={A['price']}", PRICE)
    put(61, "Upside / (downside)", "=B59/B60-1", '+0%;-0%;0%', bold=True)
    put(62, "Terminal value share of EV", "=B53/B54", PCT,
        note=f"Over ~75% means the answer depends mostly on the years after {n}")
    ig = r.get("implied_growth")
    put(63, "Reverse DCF: growth the price implies",
        ig if ig is not None else "outside -30% to +60%",
        PCT if ig is not None else None, bold=True,
        note=("Starting growth (B27) that makes value = price, all else fixed. A value "
              "from Python, not a formula: to redo it, Data > What-If Analysis > Goal "
              "Seek: set B61 to 0 by changing B27"))

    # ---------------- Sensitivity ----------------
    header(65, "SENSITIVITY: VALUE PER SHARE")
    ws["A66"] = ("Rows: WACC. Columns: terminal growth. Projected cash flows held "
                 "fixed; only the discount rate and terminal growth change.")
    ws["A66"].font = Font(italic=True, color="595959")
    ws["B67"] = "WACC \\ g"
    ws["B67"].font = BOLD
    steps = (-2, -1, 0, 1, 2)
    gcols = [col(3 + k) for k in range(5)]
    for k, c in zip(steps, gcols):
        ws[f"{c}67"] = f"={A['g']}+{k}*{config.SENS_GROWTH_STEP}"
        ws[f"{c}67"].number_format, ws[f"{c}67"].font = PCT, BOLD
    for j, k in enumerate(steps):
        row = 68 + j
        ws[f"B{row}"] = f"={wacc}+{k}*{config.SENS_WACC_STEP}"
        ws[f"B{row}"].number_format, ws[f"B{row}"].font = PCT, BOLD
        for c in gcols:
            w_, g_ = f"$B{row}", f"{c}$67"
            ws[f"{c}{row}"] = (
                f'=IF({w_}<={g_},"n/a",(SUMPRODUCT(${fc}$46:${lc}$46/(1+{w_})^(${fc}$42:${lc}$42-{config.DISCOUNT_SHIFT}))'
                f"+${lc}$46*(1+{g_})/({w_}-{g_})/(1+{w_})^({n}-{config.DISCOUNT_SHIFT})"
                f"-{A['debt']}+{A['cash']}-{A['minority']})/{A['shares']})")
            ws[f"{c}{row}"].number_format = PRICE
    ws["E70"].fill = KEY_FILL      # centre = base case

    # ---------------- Source column ----------------
    # Where every input came from: SEC filing (and the exact XBRL label), or
    # Yahoo. Nothing is mixed in silently.
    src_style = Font(size=9, color="595959")
    ws.cell(6, SRC_COL, "Source").font = BOLD
    ws.cell(15, SRC_COL, "Source").font = BOLD
    for row, item in ((7, "revenue"), (8, "ocf"), (9, "capex"), (10, "interest"), (11, "sbc"),
                      (16, "price"), (17, "shares"), (18, "debt"), (19, "cash"),
                      (20, "minority"), (22, "beta")):
        ws.cell(row, SRC_COL, i.sources.get(item, "")).font = src_style
    ws.cell(25, SRC_COL, "From SEC 10-K tax & pretax income" if
            str(i.sources.get("tax_provision", "")).startswith("SEC") else
            "From Yahoo tax & pretax income").font = src_style

    ws.freeze_panes = "B4"

    cr = comps_result      # not 'c': that name is the column loop variable above
    comps_cells = _comps_sheet(wb, i, cr) if cr else {}
    if ff_rows:
        _football_sheet(wb, i, ff_rows, comps_cells, png)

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
        f"  - FCF margin moves from the last {config.RECENT_MARGIN_YEARS} years' level "
        f"{config.MARGIN_REVERSION:.0%} of the way back to the all-year average; it is not "
        "built up from costs.",
        ("  - Cash flows, and the terminal value, are discounted from mid-year "
         "(mid-year convention)." if config.MID_YEAR else
         "  - Cash flows are discounted at year-end (no mid-year convention)."),
        "  - Stock-based compensation is treated as a cash cost (subtracted from FCF).",
        "  - Leases and pensions are not adjusted for.",
        "",
        "Scenarios (switch in DCF!E16): " + "; ".join(
            f"{k} = growth {v['growth_shift']:+.0%} pts, terminal margin x{v['margin_scale']:g}"
            for k, v in config.SCENARIOS.items()) + ". Values per share: " + ", ".join(
            f"{k} ${v:,.2f}" for k, v in r["scenarios"].items()) + ".",
        "",
        "Comps: " + (f"peers chosen from {cr['how']}. All comps figures, the target's "
                     "included, are Yahoo's trailing 12 months, so both sides of each "
                     "multiple are measured the same way." if cr else "not available."),
        *([f"  - {x}" for x in cr["notes"]] if cr else []),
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


def _style_header(ws, row, labels):
    for k, text in enumerate(labels, start=1):
        cell = ws.cell(row, k, text)
        cell.font, cell.fill = HEAD, HEAD_FILL
        cell.alignment = Alignment(horizontal="center", wrap_text=True)


def _comps_sheet(wb, i, c) -> dict:
    """Peers, their multiples, quartiles and the implied price, all as live
    formulas over the peers' raw figures. Returns the addresses the football
    field needs."""
    ws = wb.create_sheet("Comps")
    widths = [9, 30, 13, 13, 13, 11, 9, 11, 9]
    for k, w in enumerate(widths, start=1):
        ws.column_dimensions[col(k)].width = w
    ws["A1"] = f"{i.ticker}: comparable companies"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = (f"Peers: {c['how']}. Yahoo Finance, trailing 12 months, $ millions except "
                "per-share. Negative multiples left blank (a loss isn't 'cheap').")
    ws["A2"].font = Font(italic=True, color="595959")
    ws["A3"] = "Blue = input you can change: edit a peer's figures, or delete a row."
    ws["A3"].font = BLUE

    _style_header(ws, 5, ["Ticker", "Name", "Market cap", "Enterprise value", "EBITDA",
                          "Price", "EPS", "EV/EBITDA", "P/E"])
    peers = c["peers"]
    first = 6
    last = first + len(peers) - 1
    for k, (t, row) in enumerate(peers.iterrows()):
        rr = first + k
        ws.cell(rr, 1, t)
        ws.cell(rr, 2, row["name"])
        for cc, key, fmt in ((3, "market_cap", M), (4, "ev", M), (5, "ebitda", M),
                             (6, "price", PRICE), (7, "eps", '0.00')):
            v = row[key]
            cell = ws.cell(rr, cc, None if v != v else float(v))   # NaN -> blank
            cell.number_format, cell.font = fmt, BLUE
        ws.cell(rr, 8, f'=IF(AND(ISNUMBER(D{rr}),ISNUMBER(E{rr}),E{rr}>0),D{rr}/E{rr},"")'
                ).number_format = '0.0"x"'
        ws.cell(rr, 9, f'=IF(AND(ISNUMBER(F{rr}),ISNUMBER(G{rr}),G{rr}>0),F{rr}/G{rr},"")'
                ).number_format = '0.0"x"'

    n_min = config.COMPS_MIN_PEERS
    s0 = last + 2
    stats = (("25th percentile", "QUARTILE({r},1)"), ("Median", "MEDIAN({r})"),
             ("75th percentile", "QUARTILE({r},3)"))
    for k, (label, f) in enumerate(stats):
        rr = s0 + k
        ws.cell(rr, 2, label).font = BOLD
        for cc in ("H", "I"):
            rng = f"{cc}{first}:{cc}{last}"
            ws[f"{cc}{rr}"] = f'=IF(COUNT({rng})>={n_min},{f.format(r=rng)},"n/a")'
            ws[f"{cc}{rr}"].number_format, ws[f"{cc}{rr}"].font = '0.0"x"', BOLD
    ws.cell(s0 + 3, 2, "Peers with a usable multiple")
    for cc in ("H", "I"):
        ws[f"{cc}{s0 + 3}"] = f"=COUNT({cc}{first}:{cc}{last})"
    ws.cell(s0 + 3, 2).font = Font(italic=True, color="595959")

    t = c["target"]
    t0 = s0 + 5
    ws.cell(t0, 1, f"{i.ticker} (Yahoo, LTM)").font = BOLD
    tgt = {}
    for k, (label, key, fmt) in enumerate((
            ("Share price", "price", PRICE), ("Market cap", "market_cap", M),
            ("Enterprise value", "ev", M), ("EBITDA", "ebitda", M), ("EPS", "eps", '0.00'))):
        rr = t0 + 1 + k
        ws.cell(rr, 2, label)
        cell = ws.cell(rr, 3, float(t[key]))
        cell.number_format, cell.font = fmt, BLUE
        tgt[key] = f"$C${rr}"
    rr = t0 + 6
    ws.cell(rr, 2, "Net debt (EV - market cap)")
    ws.cell(rr, 3, f"={tgt['ev']}-{tgt['market_cap']}").number_format = M
    tgt["net_debt"] = f"$C${rr}"
    rr = t0 + 7
    ws.cell(rr, 2, "Shares (market cap / price, m)")
    ws.cell(rr, 3, f"={tgt['market_cap']}/{tgt['price']}").number_format = '#,##0.0'
    tgt["shares"] = f"$C${rr}"

    i0 = t0 + 9
    _style_header(ws, i0, ["", "Implied value per share", "25th pct", "Median", "75th pct"])
    out = {}
    for k, (name, mcol) in enumerate((("EV/EBITDA", "H"), ("P/E", "I"))):
        rr = i0 + 1 + k
        ws.cell(rr, 2, f"At peers' {name}").font = BOLD
        for j, cc in enumerate(("C", "D", "E")):
            mult = f"${mcol}${s0 + j}"
            if name == "EV/EBITDA":
                f = (f'=IF(AND(ISNUMBER({mult}),{tgt["ebitda"]}>0),({mult}*{tgt["ebitda"]}'
                     f'-{tgt["net_debt"]})/{tgt["shares"]},"n/a")')
            else:
                f = f'=IF(AND(ISNUMBER({mult}),{tgt["eps"]}>0),{mult}*{tgt["eps"]},"n/a")'
            ws[f"{cc}{rr}"] = f
            ws[f"{cc}{rr}"].number_format = PRICE
        ws[f"D{rr}"].fill = KEY_FILL
        out[name] = {"low": f"Comps!$C${rr}", "high": f"Comps!$E${rr}",
                     "mid": f"Comps!$D${rr}"}
    ws.cell(i0 + 3, 2, "EV/EBITDA: (multiple x EBITDA - net debt) / shares.  "
                       "P/E: multiple x EPS.").font = Font(italic=True, color="595959")
    ws.freeze_panes = "A6"
    return out


def _football_sheet(wb, i, rows, comps_cells, png):
    """The football field's numbers as formulas, plus the chart picture."""
    from openpyxl.drawing.image import Image
    ws = wb.create_sheet("Football Field", 1)
    for k, w in enumerate((34, 13, 13, 13), start=1):
        ws.column_dimensions[col(k)].width = w
    ws["A1"] = f"{i.ticker}: value per share by method"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = ("The table recalculates with the DCF and Comps sheets. The picture "
                "below is drawn by Python when the model is built and does not.")
    ws["A2"].font = Font(italic=True, color="595959")
    _style_header(ws, 4, ["Method", "Low", "High", "Median / base"])
    for k, row in enumerate(rows):
        rr = 5 + k
        label = row["label"].replace("\n", ", ")
        ws.cell(rr, 1, label)
        if label.startswith("52-week"):
            vals = (row["low"], row["high"], None)
            for cc, v in zip("BCD", vals):
                if v is not None:
                    ws[f"{cc}{rr}"], ws[f"{cc}{rr}"].font = v, BLUE
        elif label.startswith("DCF scenarios"):
            vals = (row["low"], row["high"], row["mid"])
            for cc, v in zip("BCD", vals):
                ws[f"{cc}{rr}"], ws[f"{cc}{rr}"].font = v, BLUE
            ws.cell(rr, 5, "Values from Python (each scenario is a full model run); "
                           "switch DCF!E16 to see one live").font = Font(italic=True, color="595959")
        elif label.startswith("Comps"):
            ref = comps_cells["EV/EBITDA" if "EV/EBITDA" in label else "P/E"]
            ws[f"B{rr}"], ws[f"C{rr}"], ws[f"D{rr}"] = (
                f"={ref['low']}", f"={ref['high']}", f"={ref['mid']}")
        else:      # DCF: the middle 3x3 of the sensitivity table
            ws[f"B{rr}"], ws[f"C{rr}"], ws[f"D{rr}"] = (
                "=MIN(DCF!$D$69:$F$71)", "=MAX(DCF!$D$69:$F$71)", "=DCF!$B$59")
        for cc in "BCD":
            ws[f"{cc}{rr}"].number_format = PRICE
    rr = 5 + len(rows)
    ws.cell(rr, 1, "Current share price").font = BOLD
    ws[f"B{rr}"] = "=DCF!$B$16"
    ws[f"B{rr}"].number_format, ws[f"B{rr}"].font = PRICE, BOLD
    if png:
        img = Image(png)
        img.width, img.height = img.width * 0.5, img.height * 0.5
        ws.add_image(img, f"A{rr + 2}")
