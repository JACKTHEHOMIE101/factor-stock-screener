# Factor Equity Screener

Screens the S&P 500, MidCap 400, SmallCap 600, or all 1,500 together, on four factors (Value, Quality, Momentum, Growth) and ranks every stock.
For learning and research only. Not investment advice.

**Status:** Complete: data, scoring, the Excel workbook, the dashboard and a DCF module.

**Not built, on purpose: a backtest.** Yahoo only gives *today's* fundamentals. Testing the strategy on past years would score 2022 stocks with 2026 numbers (look-ahead bias) and make the results look far better than they could have been. An honest backtest needs point-in-time fundamentals, which are a paid dataset.

## What it looks like

**Football field:** each valuation method's range of value per share against today's price. Motorola Solutions trades at about its peers' EV/EBITDA, well above what its own cash flows support.

![Football field chart for Motorola Solutions](docs/images/football_field.png)

**The dashboard:** sliders re-weight the four factors and re-rank every stock live.

![Screener dashboard](docs/images/dashboard.png)

**The Excel DCF model:** blue cells are inputs, black cells are live formulas; the Bear/Base/Bull switch is cell E16.

![Excel DCF model: history, assumptions and WACC](docs/images/dcf_model.png)

![Excel DCF model: 10-year projection and valuation](docs/images/dcf_projection.png)

*Figures as of December 2026. For research and learning only. Not investment advice.*

## How to run (Windows PowerShell)

First time only, from the `G:\SCREENER` folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Every time:

```powershell
.\.venv\Scripts\python.exe main.py
```

**Which stocks:** set `UNIVERSE` near the top of `config.py` to `"sp500"` (default), `"sp400"` (mid caps), `"sp600"` (small caps) or `"sp1500"` (all three). Each universe keeps its own results (`data/cache/metrics_sp400.csv`, `screener_results_sp400.xlsx`, ...), and the dashboard and DCF read whichever one is set. Stocks are scored against their own sector *within the chosen universe*.

The first run takes about 10 minutes for the S&P 500 (30-40 for all 1,500) because it pauses between stocks so Yahoo doesn't block it.
Later runs read from the cache in `data/cache/` and finish in seconds. Fundamentals are re-pulled after 7 days and prices after 1 day.

## How the data works (Phase 1)

1. **Universe.** The index member lists come from Wikipedia, using the official GICS sectors. A backup of each is saved to `data/sp500_tickers.csv`, `sp400_tickers.csv` and `sp600_tickers.csv` in case Wikipedia is down.
2. **Prices.** About 13 months of split- and dividend-adjusted prices, all pulled in one bulk download.
   - **12-1 momentum** is the return from 12 months ago to 1 month ago. The last month is skipped because short-term moves tend to partly reverse.
   - **6-month momentum** is the plain 6-month return.
3. **Fundamentals.** Pulled from Yahoo one stock at a time, and each stock is saved to disk as soon as it arrives.
4. **Cleaning.**
   - Debt/equity is converted from Yahoo's percent to a multiple (150 becomes 1.5x).
   - These values are treated as missing, not as numbers:
     - a negative P/E (losing money)
     - a negative EV/EBITDA
     - ROE, debt/equity and P/B when shareholder equity is negative
     - a P/B under 0.1 (a Yahoo data error)
   - Revenue and earnings growth are **capped at ±100%**. Yahoo compares the latest quarter with the same quarter a year earlier, so a company coming off a near-zero quarter shows numbers like +13,005% (Air Products). Past "more than doubled", the number mostly measures how bad last year was.
   - **P/E, ROE and earnings growth leave out one-time items** (since December 9, 2026). A one-time gain such as a property sale makes P/E look cheap, ROE look high and growth look huge. LTC Properties ranked #1 on a P/E of 4.5 and an ROE of 37%; with a $324M property-sale gain taken out they are about 22 and 7%. Yahoo's quarterly income statement gives earnings both as reported and without one-time items ("normalized income": gains and charges on sales, settlements, impairments, and discontinued operations). So:
     - **P/E** = Yahoo's P/E × (reported earnings ÷ earnings without one-time items), over the last 4 quarters. Scaling Yahoo's own ratio keeps its share count and currency handling. If the profit disappears without the one-time items, P/E is blanked as unprofitable.
     - **ROE** is scaled by the same ratio, since it is the same trailing earnings divided by equity.
     - **Earnings growth** = Yahoo's per-share growth (latest quarter vs a year earlier), with each of the two quarters' earnings adjusted the same way. Per share on purpose: a first version used total earnings, and companies that bought another company with new shares (Pinnacle Financial, SM Energy) looked like they had doubled.
     - **Consistency check first** (`PE_CONSISTENCY`, 25%). Scaling only works if Yahoo's ratio rests on the same earnings as its statement, and sometimes it doesn't. Middleby's P/E is 28.5, but market cap ÷ its statement's earnings is several times that; scaled anyway, it would have become 4.3. So P/E and ROE are adjusted only when market cap ÷ statement earnings is within 25% of Yahoo's P/E, and growth only when Yahoo's figure is within 25% of what the statement's two quarters give. When growth fails the check, it is **blanked** rather than kept (Etsy: Yahoo says +2,254%, its statement about 11x, without one-time items about +7%).
     - Where Yahoo has no statement, the 4 quarters aren't all there, or a quarter was a loss, the stock keeps Yahoo's own figure. Columns `pe_basis`, `roe_basis` and `growth_basis` in the metrics file say which was used, and `pe_reported`, `roe_reported` and `eps_growth_reported` keep Yahoo's originals. The dashboard says so on the stock's detail page. The SEC cross-check compares the originals, because the filings include one-time items too.
     - On the December 9 run: P/E adjusted for 749 stocks, ROE for 729, growth for 730; growth blanked for 40.
     - What counts as "one-time" is Yahoo's judgement, not checked against the filings for every stock.
   - Every blanked or capped value is logged in `data/cache/cleaning_log_<universe>.csv`.
5. **Banks, lenders and insurers** skip EV/EBITDA and debt/equity, because a bank's "debt" is customer deposits. They use price-to-book instead.
   - They are picked by exact GICS sub-industry (lists in `config.py`): banks, brokers, consumer and mortgage lenders, insurers.
   - Asset managers (BlackRock, Blackstone) and insurance brokers (Aon, Marsh) are **not** treated as banks: they are fee businesses. The exceptions, scored as financials, are the custody banks (BNY, State Street, Northern Trust) and managers that own an insurer or bank (Apollo, KKR, Ameriprise).
   - A Financials sub-industry that is in neither list prints a warning, so a GICS rename can't silently change how a stock is scored.
6. **Exclusions.** A stock is dropped if any factor has no usable metrics, or if more than half its metrics are missing. The list and the reasons are saved to `data/cache/exclusions_<universe>.csv`.

## How the scoring works (Phase 2)

1. **Winsorize.** Cap each metric at its 5th and 95th percentile across all stocks, so one extreme number (a P/E of 900) can't stretch the scale.
2. **Sector-neutral z-scores.** For each metric: `(stock's value - sector average) / sector standard deviation`.
   - A score of 0 means average for its sector, and +1 means one standard deviation better.
   - The sign is flipped for metrics where lower is better (P/E, EV/EBITDA, P/B, debt/equity), so positive always means better.
   - Comparing within sectors stops utilities from always looking "high debt" and banks from always looking "cheap".
   - If fewer than 5 peers in a sector report a metric, the z-score is left blank, because an average of 3 stocks isn't meaningful.
3. **Factor score**, in three sub-steps:
   - **Average** the stock's available metric z-scores in that factor. Missing metrics are skipped, not counted as zero.
   - **Shrink** the average if metrics were missing: multiply it by `sqrt(metrics used / metrics possible)`.
     - Why: an average of 1 number swings much further than an average of 3, purely by chance. Without this, a stock with negative equity (so no ROE or debt/equity) got an extreme Quality score from operating margin alone.
     - Example: 1 of 3 Quality metrics means the score is multiplied by 0.58.
     - The number of metrics used is saved as `Quality_metrics` (e.g. "1/3").
   - **Re-standardize** each factor within its sector, back to an average of 0 and a spread of 1.
     - Why: Value averages 3 metrics and Momentum averages 2, so their raw spreads differ. Without this step, "equal weights" would quietly let the widest factor drive the composite.
4. **Composite score.** A weighted average of the four factor scores. The weights are in `config.py` and start equal at 25% each.
5. **Rank.** 1 is the best composite score.

Ranked results are saved in `data/cache/scores_<universe>.csv`. `SPOT_CHECK.md` compares 3 stocks against the Yahoo Finance website.

### SEC cross-check of the top 100 (`sec_check.py`)

The scores run on Yahoo's ratios, because no free source has SEC-quality ratios for 1,500 companies at once. Yahoo is usually right, but it can be a quarter behind, or leave out a one-time charge or gain that the filing includes. So after ranking, the top 100 (`SEC_CHECK_TOP_N`) are checked against each company's own latest 10-K and 10-Q:

| Metric | SEC version | Flagged when they differ by more than |
|---|---|---|
| P/E | price ÷ diluted EPS over the last 4 quarters (adjusted for later stock splits) | 25% (`SEC_PE_TOLERANCE`) |
| Operating margin | operating income ÷ revenue, last 4 quarters **and** latest quarter | 10 points from both (`SEC_MARGIN_TOLERANCE`) |
| Revenue growth | latest quarter vs. the same quarter a year earlier | 10 points (`SEC_GROWTH_TOLERANCE`) |
| Earnings growth | latest quarter's diluted EPS vs. a year earlier | 10 points |

The fourth quarter is not filed on its own, so it is worked out as the full year minus the first nine months, both as first reported. Growth comparisons that would rest on such a worked-out quarter are skipped, and so is any SEC figure whose latest quarter is more than 200 days old (`SEC_MAX_QUARTER_AGE_DAYS`).

**A flag changes no score.** It labels the stock "⚠ check filing" in the dashboard, with both numbers side by side, meaning: read the 10-Q before trusting this metric.

**One-time items get their own label.** Yahoo's operating margin leaves out one-time gains and charges; the filing's operating income keeps them in. So before an operating-margin gap is flagged, the check takes Yahoo's quarterly statement, which shows both the as-reported figure and Yahoo's version without one-time items. It confirms the as-reported figure matches the filing (within 2%), takes the difference as the one-time item, and recomputes the SEC margin without it. If that closes the gap, the stock is labelled "ℹ one-time item" with the amounts, not flagged. On the December 9 run this explained three of the old flags:

| Stock | One-time item in the latest quarter | SEC margin (12m) | Without it | Yahoo |
|---|---|---|---|---|
| Liquidia (LQDA) | about $390M lawsuit settlement (a charge) | -16% | 47% | 47% |
| Dorian LPG (LPG) | $64M gain on selling ships (plus $28M the quarter before) | 72% | 59% | 59% |
| Yum Brands (YUM) | $1.68B gain on selling Pizza Hut businesses | 49% | 30% | 32% |

Yahoo's margin is then the better guide to the ongoing business, but the item is real money. A one-time gain also flatters P/E on both Yahoo and the SEC, which this check can't see because they agree; the scores now take one-time items out of P/E, ROE and earnings growth (see Cleaning above).

**REITs skip the margin comparison.** Many real estate trusts file NOI (rent minus property costs, before depreciation, interest and overhead) under the operating-income label. LTC Properties' 54% "operating margin" in its filing is NOI; Yahoo's 26% is a real operating margin. Comparing the two flagged LTC for the wrong reason.

On the 1,500-stock run (December 9, 2026, after the one-time-items change below reshuffled the top 100), the top 100 came out: **92 agree, 2 agree apart from a one-time item (Liquidia, Dorian LPG), 5 flagged, 1 not checked.** The flags that remain are real differences:
- **Sezzle:** Yahoo's 60% margin appears to leave out its provision for credit losses (about $38M a quarter). For a lender those losses are a core cost, so the filing's 42% is the better number.
- **Marriott:** its filed revenue includes costs hotel owners pay back (about $5B a quarter). Yahoo leaves them out, giving 59% against 16%. Neither is wrong, but Yahoo's makes it look like a far higher-margin business than other consumer companies.
- **Griffon, HPE, Hecla:** Yahoo's P/E is far from the SEC figure.

A stock can't be checked when it has no SEC ID on file (most S&P 400 names, unless `SEC_USER_AGENT` is set: see below) or when its filings don't report the figures in a comparable form (Cinemark on the December 9 run). With `SEC_USER_AGENT` unset, the same run left 16 of the top 100 unchecked.

## DCF valuation (Phase 5)

Value any US-listed, US-dollar-reporting company (not just the S&P 500), from `G:\SCREENER`:

```powershell
.\.venv\Scripts\python.exe dcf.py MPC
```

To choose the comparable companies yourself, list them after the ticker (no spaces):

```powershell
.\.venv\Scripts\python.exe dcf.py MSI CSCO,HPE,ZBRA,CIEN,UI,ANET
```

The script prints a summary and saves `dcf\MPC_dcf.xlsx`, an Excel model with **live formulas**, plus `dcf\MPC_football_field.png`.

**Excel sheets:** DCF · Football Field · Comps · Notes. Blue cells are inputs: change beta or terminal growth and the value per share and the sensitivity table recalculate. The Excel formulas and the Python numbers are checked against each other and match.

**How it works:**
1. **History:** 4 years of revenue, operating cash flow, capital spending and interest from the company's **10-K filings on SEC EDGAR** (see below).
   - **The newest point is the last 12 months** whenever a quarterly report (10-Q) is newer than the last 10-K: last full year + this year so far − the same months a year earlier. Otherwise a December run of a December-year company works from numbers up to 11 months old. International Seaways' 2025 10-K showed $843M of revenue; the 12 months to September 2026 had $1,544M. The fiscal year it overlaps is dropped so no month counts twice, and growth is measured over the real time span (3.75 years, not 3). An item the filings don't give for the last 12 months comes from the sum of Yahoo's last four quarters, labeled in the Source column. If revenue, operating cash flow or capital spending can't be found either way, the model stays on annual figures and says so. The Excel column is headed "12m to <date>".
2. **Unlevered FCF:** operating cash flow + capital spending (a negative number) + interest × (1 − tax rate) − stock-based compensation.
   - Interest is added back so the cash belongs to lenders *and* shareholders.
   - **Stock-based pay is subtracted.** Operating cash flow adds it back because no cash left, but employees were still paid, in new shares that dilute every shareholder. It's 2-15% of cash flow for most companies and more for tech.
3. **Projection, 10 years:**
   - Revenue growth fades in a straight line from the 3-year average (capped between −10% and +20%) to 4.0% terminal growth (see Calibration below).
   - FCF margin starts at the last 2 years' level and moves halfway back to the all-history average by year 10 (`MARGIN_REVERSION`). A cyclical peak is still pulled down; a real improvement keeps half its gain.
   - **Boom-and-bust businesses are valued at a normal margin.** Four years of history can sit entirely inside a boom. A company counts as cyclical if its industry is on the list in `config.py` (refiners, oil producers, shipping, steel, metals, commodity chemicals, homebuilders, airlines) or its yearly free-cash margin swings by at least half its average over up to 10 years (`CYCLE_SWING`). Micron swings 2.9x, Motorola and Home Depot about 0.15x. For these:
     - the "normal" margin is the typical year over up to 10 years of 10-K history (the **Cycle** sheet in Excel): each year's margin counts equally, with the single best and worst years dropped. Not total FCF ÷ total revenue, because revenue is biggest in a boom, so boom years outweigh the busts (Micron: 19.6% that way, 9.2% this way). Dropping the extremes keeps one freak year from setting the answer;
     - **sales go back to normal too.** A refiner's sales rise and fall with oil prices, a memory maker's with chip prices, so a normal margin on boom-level sales still overvalues it. The normal sales level is the trend line through up to 10 years of 10-K sales (least squares on the log, Excel's `GROWTH`), read at the latest point. Micron's 12 months of sales are about 2.8x that line, so they move to 36% of today's level;
     - margin and sales go *all* the way to normal within 3 years (`CYCLE_REVERSION_YEARS`), not halfway over 10;
     - starting growth is the lowest of the 3-year average, the 10-year average and the trend line's own growth. Each catches a different trap: the 3 years can be all boom, the 10-year span can include an acquisition (Marathon bought Andeavor in 2018, which reads as 9.6% a year), and both end at boom-level sales;
     - **raw beta is at least 1.0** (`CYCLE_MIN_BETA`): a boom-and-bust business is at least as risky as the market, whatever its recent stock moves say. Marathon measured 0.57 and International Seaways 0.46, which gave discount rates of 7%;
     - with under 6 years of its own history (Sandisk, spun off in 2025), the peers listed in `CYCLE_PEERS` stand in: Micron's normal margin, its trend growth, and its distance above its own sales trend. Western Digital was dropped as a peer: after the spin-off its 10-Ks restated 2023-2024 without flash, so its history breaks in the middle;
     - the printout also shows the value "if today's margins mostly last", so both stories are visible.

     | Stock | Price (11 Dec 2026) | If the boom lasts | Normal sales and margin |
     |---|---|---|---|
     | International Seaways | $98 | $293 | **$38** |
     | Sandisk | $86 | $182 | **$34** |
     | Micron | $758 | $729 | **$155** |
     | Marathon Petroleum | $344 | $876 | **$443** |
     | Nucor (steel, in a slump) | $251 | $118 | **$115** |

     The trend line has a known weakness: acquisitions bend it. Marathon's (Andeavor, 2018) and International Seaways' (Diamond S, 2021) lines start low and rise steeply, which puts "normal" sales on the high side, so their values are, if anything, generous.
     | Motorola, Home Depot | | | unchanged (not cyclical) |
4. **WACC:**
   - Cost of equity = 10-year Treasury + **adjusted beta** × 4.4% equity risk premium (Damodaran's implied S&P 500 premium, 4.42% on 1 Jul 2026; re-check yearly).
   - **Industry beta, not the stock's own.** One stock's measured beta is noisy: Yahoo had Johnson & Johnson and AbbVie at 0.20, which put their cost of equity barely above Treasuries. `industry_betas.py` measures every S&P 1500 stock's beta (5 years of weekly returns against SPY) and saves each GICS sub-industry's median (`data/industry_betas.csv`; under 5 stocks → the sector median). This is the textbook "bottom-up" beta. Rebuild it yearly. Stocks outside the S&P 1500 keep their own beta.
   - Adjusted beta = 0.67 × raw + 0.33 × 1.0, Bloomberg's standard, because measured betas drift toward 1.0.
   - **When Yahoo has no beta** (recently listed stocks), it is measured from the stock's own weekly returns against SPY over up to 5 years, given at least 52 weeks (`BETA_MIN_WEEKS`). Before this, a missing beta became 1.0 (market average). Sandisk, spun off in February 2025, then came out worth $193 against a $93 price (+106%). Its measured beta is about 2.8, which raises the discount rate from 9.3% to 14.7% and gives $109 (+16%), in line with Micron, its closest peer, which the model calls fairly valued. With under 52 weeks of history it still falls back to 1.0, with a warning that the value is probably overstated.
   - Cost of debt = interest ÷ debt, after tax. Equity and debt are weighted by market value.
5. **Discounting and terminal value:**
   - **Mid-year convention:** each year's cash is discounted from the middle of the year (year 1 at 0.5 years), because it arrives through the year, not on 31 December. Standard in banking models.
   - **Terminal value:** Gordon growth, year-10 FCF × (1 + g) ÷ (WACC − g), discounted the same way.
   - **Capital-spending surge warning:** when capital spending is 2x or more what it was two periods earlier (`CAPEX_SURGE`), the printout says today's free cash flow probably understates the business. Microsoft's went from $28bn to $136bn a year for AI data centres.
6. **Bridge:** enterprise value − debt + cash − minority interest = equity value, then ÷ shares = value per share.
   - **Listed subsidiaries** (`LISTED_SUBSIDIARIES`): when outside owners hold part of a *listed* subsidiary, their stake is worth its market value, not the book value on the balance sheet. Marathon owns about 64% of MPLX; the other 36% was worth about $21bn in December 2026 against $6.6bn of book minority interest. The model subtracts the larger. The 36% is typed in `config.py`: re-check it yearly in the 10-K.
7. **Sensitivity:** value per share across WACC ±2% and terminal growth ±1%.
8. **Bull / base / bear scenarios:** bear = starting growth 5 points lower and terminal margin × 0.85; bull = the reverse. Switch between them in cell E16 of the DCF sheet (or edit the shifts in E18:F20); the printout and the football field show all three. They're round stress tests, not forecasts: change them in `config.py` (`SCENARIOS`) to your own view.
9. **Reverse DCF:** the starting revenue growth today's price implies, holding everything else fixed. "The price assumes 21% growth; the company has grown 9%" is usually more useful than "44% overvalued".

**Calibration (December 2026, `calibrate.py`).** The equity risk premium is Damodaran's *implied* premium: the return that makes the S&P 500's price add up when long-run growth is about the Treasury rate. Pairing it with 2.5% terminal growth was inconsistent, and it valued the typical large company 28% below its price, so steady businesses (Microsoft, Coca-Cola, Motorola) all read as "overvalued" for no reason of their own. `calibrate.py` runs the DCF on 45 large, steady S&P 500 companies at terminal growth from 2.5% to 4.5%:

| Terminal growth | 2.5% | 3.0% | 3.5% | 4.0% | 4.5% |
|---|---|---|---|---|---|
| Median value vs price | −28% | −22% | −15% | **−6%** | +4% |
| Within ±30% of price | 42% | 38% | 44% | 44% | 44% |

4.0% was chosen: close to the market, a little under the 4.9% Treasury rate. This corrects a mismatch between two inputs; it isn't tuning for a nicer answer.

**What calibration can't fix.** Even calibrated, only 44% of those 45 stocks land within 30% of their price: UnitedHealth +278%, Booking +169%, Eli Lilly −76%, Texas Instruments −75%, Walmart −61%. A DCF built automatically from four years of history can't see a new drug, a factory build-out or a bad year. **Use the DCF to see what you'd have to believe, not as a buy or sell signal**, and check any company you write about by hand. `audit.py` runs the DCF on the screener's top 25 plus steady controls and flags results to check by hand (see `audit/`).

10. **Comparable companies** (`comps.py`): up to 8 peers from the same Yahoo industry, closest in market cap, or your own list. Their trailing-12-month EV/EBITDA and P/E (negative ones left out) give a 25th-to-75th-percentile range, turned into a value per share:
   - EV/EBITDA: (peer multiple × company's EBITDA − net debt) ÷ shares
   - P/E: peer multiple × company's EPS
   - All comps figures, the company's own included, are Yahoo's, so both sides of every multiple are measured the same way. Needs at least 3 peers with a positive multiple.
   - Automatic peers are only as good as Yahoo's industry labels (Motorola Solutions gets Lumentum and a satellite startup). Check the list and pass your own when it's off.
11. **Football field** (`football.py`): one chart with the value range from each method (52-week trading range, comps, DCF scenarios, DCF sensitivity) against today's price. The sensitivity bar is WACC ±1% and terminal growth ±0.5%.

**It refuses, with the reason, when a DCF would be dishonest:**
- banks and insurers
- GM and Ford, whose car-loan arms make their debt a lender's, not the company's
- negative average free cash flow, or a terminal margin heading below zero
- funds and ETFs, and companies that report in a currency other than US dollars
- fewer than 3 years of complete statements

It warns when WACC is within 1% of terminal growth, when debt is over half the capital structure, when terminal value is over 85% of enterprise value, and whenever it had to substitute an assumption for bad data. The **Notes** sheet in each model lists every substitution plus the model's known limits.

### Where the DCF's numbers come from (`sec.py`)
| Data | Source |
|---|---|
| Revenue, cash flow, capital spending, interest, tax, pretax income | SEC 10-K filings (EDGAR XBRL "company facts") |
| Debt, cash, minority interest | SEC, from the latest 10-Q or 10-K balance sheet |
| Shares outstanding | SEC filing cover page, adjusted for any stock split since |
| Share price, beta | Yahoo Finance (the SEC doesn't publish these) |

- **Companies label the same item differently**, so each item has a list of known XBRL labels to try. Whichever label was used is printed in the Excel model's **Source** column.
- **If an item isn't in the filings, Yahoo fills that item only,** and the Source column and Notes sheet say so.
- **SEC vs Yahoo cross-check:** a gap over 15% on revenue, cash flow, capex, debt or cash is flagged as a warning.
- **Debt excludes operating leases, on purpose.** Yahoo's "Total Debt" includes them; MGM, for example, has $5.7B of borrowings but $29.4B with its casino leases. Operating cash flow is already after rent, so counting leases as debt too would charge the company twice.
- **Reliability test:** on 20 random non-financial S&P 500 stocks, about 95% of inputs came straight from SEC filings, and all five large debt gaps against Yahoo traced back to leases.

The SEC data is cached in `data/cache/sec/` for 7 days.

### Checked by hand against the filings (December 2026)

To make sure `sec.py` reads the right lines, I took three companies from different industries and compared every figure the DCF uses against the filing documents themselves, as published on EDGAR. The full-year items come from the latest 10-K. Debt, cash and minority interest come from the latest 10-Q balance sheet, and shares from the 10-Q cover page. All figures are in $ millions except shares.

| Item | Motorola Solutions (MSI) | AbbVie (ABBV) | Home Depot (HD) |
|---|---|---|---|
| Filing used | 10-K FY2025, 10-Q Oct 3 2026 | 10-K FY2025, 10-Q Sep 30 2026 | 10-K FY ended Feb 1 2026, 10-Q Nov 1 2026 |
| Revenue | 11,682 ✓ | 61,160 ✓ | 164,683 ✓ |
| Operating cash flow | 2,837 ✓ | 19,030 ✓ | 16,325 ✓ |
| Capital spending | 265 ✓ | 1,214 ✓ | 3,679 ✓ |
| Interest expense (gross) | 360 ✓ ¹ | 2,893 ✓ | 2,412 ✓ |
| Income tax | 652 ✓ | 2,364 ✓ | 4,446 ✓ |
| Pretax income | 2,812 ✓ | 6,597 ✓ | 18,602 ✓ |
| Stock-based pay | 293 ✓ | 955 ✓ | 522 ✓ |
| Debt | 10,111 ✓ (9,361 long-term + 750 short-term) | 80,903 ✓ (72,230 + 8,673 current + 0 short-term) | 52,483 ✓ (42,929 + 3,945 current + 5,609 short-term) |
| Cash | 774 ✓ | 10,774 ✓ ² | 1,968 ✓ |
| Minority interest | 17 ✓ | 45 ✓ | 0 ✓ (none reported) |
| Shares outstanding (millions) | 165.33 ✓ | 1,767.62 ✓ | 997.85 ✓ |

**Result: 33 of 33 figures match the filings exactly.**

1. Motorola's income statement shows interest expense *net* of interest income ($302M). The model deliberately uses the gross figure ($360M, from the notes), because the cost of debt is what lenders charge, not what is left after the interest the company earns on its cash.
2. AbbVie's 10-Q also shows $791M of "short-term investments", but that line is in the note on an acquisition (assets of a company it bought), not on AbbVie's own balance sheet, so leaving it out of cash is correct.

**Companies outside the S&P 500:** the SEC ID number (CIK) comes from the saved S&P 500, 400 and 600 lists (all 600 small caps and about a third of the 400 mid caps carry one on Wikipedia). For anything else, the SEC's own lookup file is only served to requests that identify a person with an email, so without it those companies run on Yahoo figures alone (the model says so in its notes). To enable it, run this once in PowerShell with your own name and email, then open a new PowerShell window:

```powershell
setx SEC_USER_AGENT "Your Name your@email.com"
```

It is stored in your Windows account settings, not in the code, so it never reaches GitHub.

## The dashboard (Phase 4)

Run `main.py` first, then, from `G:\SCREENER`:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

It opens in your browser at http://localhost:8501. Press Ctrl+C in PowerShell to stop it.

- **It reads the saved results only.** It never pulls data, so it's instant.
- **Weight sliders.** Moving one re-blends the four factor scores and re-ranks all 499 stocks. "Δ vs equal weights" shows how far each stock moved. Ranks are always out of the whole universe, even when the sector filter is on.
- **Sector filter, and sortable columns** (click a column header).
- **Click a row** to see that stock's metrics against its sector: its value, the sector median, the share of sector peers it beats, and its z-score.
- **Prediction tracker** at the bottom of the page: the same scorecard, DCF calls and screener snapshots as `tracker.py` (below), with prices refreshed at most once an hour.

## The Excel workbook (Phase 3)

`main.py` writes `screener_results_<universe>.xlsx` (e.g. `screener_results_sp500.xlsx`) to the project folder. Close it in Excel before re-running, because Windows locks open files.

| Sheet | What's on it |
|---|---|
| Top 50 | Rank, ticker, name, sector, the four factor scores and the composite |
| Full Universe | All 503 stocks: raw metrics, scores, how many metrics each factor used, and whether the stock was scored or excluded |
| Sector Summary | The best stock in each sector, plus the sector's median raw metrics |
| Excluded | Every dropped stock and the reason |

- Every sheet has the data date and a not-advice line in its header, a frozen header row, and filters.
- Score columns are colored red to white to green. White is pinned at 0 (sector average), so a color always means better or worse than peers.
- **Why Sector Summary shows medians, not average scores:** scores are measured against each sector's own average, so a sector's average score is always exactly 0. The sector's median P/E, ROE and so on show what "normal" looks like there.

## Metrics

| Factor | Metrics | Better = |
|---|---|---|
| Value | P/E, EV/EBITDA, FCF yield (P/B for banks and insurers) | Lower P/E, EV/EBITDA and P/B; higher FCF yield |
| Quality | ROE, operating margin, debt/equity | Higher ROE and margin, lower debt |
| Momentum | 12-1 month return, 6-month return | Higher |
| Growth | Revenue growth YoY, earnings growth YoY | Higher |

## Prediction tracker (`tracker.py`)

A backtest isn't possible with free data (see the top of this page), so the models are tested going forward instead: every call is written down when it's made, and checked later against what prices actually did.

- **Every DCF run** adds a row to `tracker/dcf_predictions.csv`: date, price, bear/base/bull value, upside, WACC, the growth the price implies, screener rank, data source and SEC check.
- **Every screener run** adds its top 25 (`SNAPSHOT_TOP_N`) with prices to `tracker/screener_snapshots.csv`.
- A snapshot is dated by the market day its closing prices are from, not the clock, so a run the next morning still measures from the right close.
- A re-run on the same day replaces that day's rows; earlier rows are never edited. Both logs are committed to git, so the commit history shows when each call was made.

To see how the calls have done:

```powershell
.\.venv\Scripts\python.exe tracker.py
```

It prints a scorecard and builds `tracker/prediction_tracker.xlsx`: the scorecard, every DCF call with its return since, every screener snapshot against the S&P 500, and a chart per stock of its price against its bear/base/bull values.

**Daily snapshots, monthly average.** With the automatic run (below) there is a snapshot every market day, but consecutive top-25s are mostly the same stocks: ten in a row are one bet counted ten times. So only snapshots at least 30 days apart (`SNAPSHOT_SPACING_DAYS`) count toward the scorecard's average. Every snapshot is still shown, with a "Counts in average" column.

**How a call is judged.** Returns include dividends and are compared with SPY (an S&P 500 fund) over exactly the same days. A DCF call is *right* if a stock called undervalued beat SPY, or a stock called overvalued lagged it. Calls younger than 90 days (`TRACKER_MIN_DAYS`) are shown but not judged, and hit rates and averages stay blank until 10 calls (`TRACKER_MIN_CALLS`) stand behind them: a hit rate built on three calls over three weeks would be noise. Stock splits since a call are detected and the DCF values rescaled.

**Expect it to take a while.** Prices can take years to move toward a DCF value. After a year and 30+ calls the scorecard starts to mean something; before that, treat it as a diary.

## Running it automatically (`daily.py`)

A Windows Task Scheduler task, "Factor screener daily", runs `daily.py` every weekday at 3:45 pm Central, 45 minutes after the US market closes at 4:00 pm Eastern. It runs the 1,500-stock screener (logging that day's top 25) and then the tracker, and writes everything to `data/daily_log.txt`.

- **It decides whether there's anything to do.** While the market is open it skips. If the latest market day is already logged (a holiday, or a second run) it skips. If the PC was off or asleep at 3:45, it runs when it's next on.
- **Your PC must be on and you logged in.** The run takes a few minutes most days, longer once a week when company data refreshes (`FUNDAMENTALS_MAX_AGE_DAYS`).
- **It never commits or pushes.** The snapshot log grows on your computer; commit it when you choose.
- **Run it by hand:** double-click `run_daily.bat`, or `.\.venv\Scripts\python.exe daily.py` (`--force` re-runs a day already logged).

Create the task (once, from PowerShell):

```powershell
$a = New-ScheduledTaskAction -Execute "G:\SCREENER\.venv\Scripts\pythonw.exe" -Argument "daily.py" -WorkingDirectory "G:\SCREENER"
$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At "3:45PM"
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3)
Register-ScheduledTask -TaskName "Factor screener daily" -Action $a -Trigger $t -Settings $s
```

Remove it: `Unregister-ScheduledTask -TaskName "Factor screener daily"`.

## Known limitations

- **Free data.** Yahoo's figures are sometimes wrong. They are cleaned, logged in `cleaning_log.csv`, and cross-checked against SEC filings for the DCF and for the top 100 ranked stocks (see SEC cross-check), but not for every stock.
- **Growth is one quarter against the same quarter last year.** The ±100% cap stops the absurd cases, but a bounce-back quarter still scores well.
- **Cyclical peaks rank high.** Memory-chip makers (Sandisk, Micron) sit near the top at peak earnings: cheap on today's profits, which may not last. A value trap the screener can't see.
- **REITs are judged on ordinary earnings.** Real estate trusts are normally valued on funds from operations (FFO), because depreciation and one-off property sales distort their earnings. A small healthcare REIT (LTC Properties) ranked #1 on a P/E of 4.5 from a $324M property-sale gain. Taking one-time items out (see Cleaning) moved it to #9, but it still ranks high on 69% revenue growth and momentum. Treat high-ranked REITs with suspicion.
- **One-time items are Yahoo's judgement.** P/E, ROE and earnings growth leave them out using Yahoo's "normalized income", which isn't checked against the filings for every stock. Where Yahoo's ratios and its own statement disagree, the stock keeps Yahoo's P/E and ROE (still including any one-time item), and its earnings growth is blanked.
- **A blanked growth figure can lift a stock.** Missing metrics are left out of the average, so a stock whose untrustworthy growth figure was negative rises when it's blanked. On December 9, SM Energy (-71%) and Coeur Mining (-74%) each rose about 170 places this way. Both had big stock-for-stock mergers, so per-share and total earnings tell different stories, and the honest answer is "unknown".
- **Tracker snapshots before December 9, 2026 used as-reported P/E, ROE and growth**, so picks from before and after that date were ranked on different rules. Across the 1,500-stock list the change moved the median stock 19 places; 89 of the top 100 stayed in the top 100.
- **Small caps dominate the top of the combined list** (24 of the top 50 in `sp1500`). Their numbers swing more, so they reach the extremes more often; that is partly real opportunity and partly noise.
- **Cyclical revenue isn't normalized, only the margin.** A boom raises prices as well as margins, so revenue at a peak starts the projection too high. Marathon Petroleum still comes out at $677 against a $366 price: refining revenue is near a high and its discount rate is a low 7%. Averaging revenue as well would wrongly shrink a company that has really grown (Micron's revenue is 6x its 2017 level). Read cyclicals' values as a range between the two figures printed, not a point.
- **The cyclical list and thresholds are judgement calls.** A steady company in a listed industry is still treated as cyclical, and its margin pulled to its 10-year average. Peers for short histories are set by hand (`CYCLE_PEERS`).
- **DCF calls before December 9, 2026 used annual 10-K figures only, without the cyclical treatment**, so Marathon's December 8 call ($280) was made on different rules from later ones.
- **The DCF is mechanical.** Revenue is projected from history, not from guidance or segments, and most stocks read as overvalued at standard discount rates (see Calibration above).

## Files

| File | What it does |
|---|---|
| `config.py` | All settings: metrics, weights, pauses, thresholds |
| `universe.py` | Gets the S&P 500 / 400 / 600 member lists |
| `data.py` | Pulls, caches and cleans the data |
| `factors.py` | Winsorizes metrics and turns them into sector z-scores |
| `scoring.py` | Builds factor scores, the composite score and the rank |
| `export_excel.py` | Builds the formatted four-sheet Excel workbook |
| `dcf.py` | DCF: pulls statements, runs the model, applies guardrails |
| `sec.py` | Reads official reported financials from SEC EDGAR for the DCF |
| `sec_check.py` | Compares the top 100's Yahoo metrics with their latest SEC filings and flags disagreements |
| `daily.py` | The weekday automatic run: screener + tracker after the close, logged to `data/daily_log.txt` (`run_daily.bat` runs it by hand) |
| `tracker.py` | Logs every DCF and screener call, then scores them against what prices did |
| `tracker/` | The two prediction logs (committed) and the generated tracker workbook |
| `dcf_excel.py` | Writes the formula-driven Excel model (DCF, comps, football field) |
| `comps.py` | Picks peer companies and values the stock on their multiples |
| `football.py` | Draws the football field chart |
| `app.py` | Streamlit dashboard |
| `main.py` | Runs the pipeline, prints the data-quality report and the top 25 |


## Boom-and-bust companies in the screener (added 2026-12-11)

At the top of a boom, record profits make a cyclical stock look cheap, high
quality and fast-growing all at once. Before this change Sandisk,
International Seaways and Micron ranked #1-3 of the S&P 1500 for that reason.

`cycle_adjust.py` now re-scores boom-and-bust companies on a normal year,
using the same rules as the DCF (typical-year margin times trend-line sales):

- **Who:** a cyclical industry, `CYCLICAL_TICKERS`, or margins that swing a
  lot *and* had a boom followed by a bust in the last
  `CYCLE_RECENT_BUST_YEARS` (so a company whose profits simply improved,
  like Halozyme, isn't counted). Checked: every cyclical-industry stock plus
  the top `CYCLE_CHECK_TOP_N` of a first scoring pass.
- **How:** normal-year factor k = normal FCF / latest FCF, kept between 0.2
  and 1.0. P/E and EV/EBITDA are divided by k, FCF yield and ROE multiplied
  by it, operating margin scaled to the normal margin, and growth replaced
  by the sales trend line's if that is lower. It only ever removes a boom's
  flattery; it never pushes a stock up.
- **Dashboard:** the "Normal year" column shows k. "? too little history" means
  a cyclical company the check could not run on, usually because a capex or
  revenue label is missing from its SEC data. Its value score is not
  adjusted: treat it with suspicion.

**The tracker's history changes method on 2026-12-11.** Snapshots before
that date used unadjusted scores.

Filling gaps: where a company switched SEC labels mid-history, the years
are merged across labels (revenue, operating cash flow, capex). Where a
line exists only under the company's own custom label, which the SEC's free
feed leaves out (Phillips 66 and Valero capex, APA and ExxonMobil revenue),
Yahoo's last ~4 annual reports fill those years; Yahoo capex is scaled to
match the SEC's where the two disagree (Valero: x2.1). Companies with only
Yahoo's 4 years use `CYCLE_PEERS`. If a big purchase makes the latest free
cash flow negative while operating cash flow is positive (Royal Gold's 2025
royalty purchases), the cycle is measured on operating cash flow.

Known gaps (Dec 2026): Cactus, Worthington Steel, Kodiak Gas, Noble and
Atlas Energy show "? too little history": recent listings or spin-offs with
under 6 years of filings and no peers set.

## Backtest (added 2026-12-11)

Would the screener's top 25 have beaten the market? `backtest.py` replays it
every month since mid-2014 on the S&P 500 as it stood at the time:

1. **Membership:** `backtest_universe.py` reads Wikipedia's past versions of
   the S&P 500 list, one per quarter, so companies later dropped are included.
2. **No look-ahead:** `backtest_pit.py` rebuilds each company's figures from
   SEC filings dated *before* each month-end. Market values use the share
   count from the latest filing and Yahoo prices, corrected for later stock
   splits. Companies are priced by their current ticker (found from their SEC
   ID), so renames like FB to META don't drop out.
3. **Same method as live:** the same metrics, scoring and boom-and-bust rules
   (`cycle_adjust.adjust` with a point-in-time history; no hand-picked peers).
4. **Portfolio:** top 25, equal weights, held one month, 0.1% cost per trade.
   Also tested: each factor's top 25 alone, and the screener without the
   boom-and-bust fix. Benchmarks: SPY and RSP (equal-weight S&P 500, the fair
   comparison).

Run from `G:\SCREENER`, in order (about 45 minutes the first time):

```
.\.venv\Scripts\python.exe backtest_universe.py
.\.venv\Scripts\python.exe backtest_data.py
.\.venv\Scripts\python.exe backtest.py
```

`backtest_data.py` needs the SEC_USER_AGENT environment variable, like the DCF.
Results go to `data/backtest/` (returns, picks, coverage, summary) and show on
the dashboard's **Backtest** page.

**Result (July 2014 to December 2026):** 10.5% a year, against 10.3% for RSP
and 12.6% for SPY. That's market-level, not market-beating: a +0.2% a year edge
over 12 years is noise. Value alone (13.1%) and momentum alone (12.4%) did better
than the four factors combined; the boom-and-bust fix made little overall
difference (10.8% without it), helping when booms ended (2015, 2018, 2023) and
hurting when they ran on (2022, 2026). The live weights stay equal on purpose:
reweighting toward this one stretch's winners would be overfitting.

**Limits:** Yahoo deletes the price history of companies that were bought
out or went bankrupt, so only 74% of 2014's members could be tested (97% by
2026). Leaving them out usually flatters a backtest. Income and cash flow use
the latest fiscal year, not trailing twelve months. S&P 500 only: there's no
free membership history for the S&P 400 and 600.

## Online dashboard (added 2026-12-11)

The dashboard is hosted on Streamlit Community Cloud, straight from this
repo. The live cache (`data/cache/`) is not on GitHub, so the hosted site
reads `published/`: a weekly copy of the latest S&P 1500 results.

**Weekly refresh** (after the daily run has finished), from `G:\SCREENER`:

```
.\.venv\Scripts\python.exe publish.py
```

It copies the latest results into `published/`, checks that your email
(from SEC_USER_AGENT) is in none of the files, and commits and pushes
`published/` and the two tracker logs, nothing else. The hosted site picks
up the change within a minute or two.

On your own computer the dashboard still reads `data/cache/` first, so it
always shows your latest run.
