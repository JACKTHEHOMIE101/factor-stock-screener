# Factor Equity Screener: Build Plan

Hand this file to Claude Code on your computer as the project brief.

## Goal
A Python tool that screens the S&P 500 on four factors (Value, Quality, Momentum, Growth), ranks every stock, and shows the results in an Excel file and a web dashboard. A DCF module comes later. I need to be able to explain every factor and every scoring step in an interview.

## Decisions
- **Universe:** S&P 500, with tickers pulled from Wikipedia's S&P 500 list. Save a backup copy to `data/sp500_tickers.csv` and fall back to it if the pull fails.
- **Data:** yfinance in v1 (free). Upgrade to Financial Modeling Prep (FMP) or SimFin later if yfinance data has too many gaps.
- **Outputs:** Excel workbook and a Streamlit web dashboard
- **Build tool:** Claude Code, in a folder on my computer
- **Version control:** Use git, and later push to GitHub so recruiters can see the project.

## Setup
- Use a Python virtual environment and a `requirements.txt` (yfinance, pandas, numpy, openpyxl, streamlit, lxml, requests).
- Never put API keys in the code. If one is added later, store it in a `.env` file that git ignores.

## Factors

| Factor | Metrics | Better = |
|---|---|---|
| Value | P/E, EV/EBITDA, free-cash-flow yield (free cash flow ÷ market cap) | Lower P/E and EV/EBITDA, higher FCF yield |
| Quality | ROE, operating margin, debt/equity | Higher ROE and margin, lower debt |
| Momentum | 12-month return excluding the most recent month (12-1), 6-month return | Higher |
| Growth | Revenue growth (YoY), earnings growth (YoY) | Higher |

**Financials exception:** For banks and insurers, skip EV/EBITDA and debt/equity, because those metrics don't mean anything for financial companies. Use price-to-book for Value instead.

## Data handling
- **Ticker format:** Convert dots to dashes for yfinance (BRK.B → BRK-B, BF.B → BF-B).
- **Prices:** Download all prices in one bulk `yf.download` call (about 13 months), not one stock at a time.
- **Fundamentals:** Pull with a short pause between stocks, retry failures, and cache the results to disk.
- **Units:** yfinance reports debt/equity as a percent (150 = 1.5x). Convert it.
- **Bad values:** Treat these as missing:
  - a negative P/E (the company is unprofitable)
  - a negative EV/EBITDA
  - ROE when shareholder equity is negative, since buyback-heavy companies like Home Depot can show a meaningless ROE
- **Exclusions:** Drop a stock if any factor has zero usable metrics, or if more than half its metrics are missing.
- **As-of date:** Stamp every output with the date the data was pulled.

## Scoring method
1. **Winsorize:** Cap each metric at its 5th and 95th percentile so outliers can't dominate.
2. **Sector-neutral z-scores:** Compare each stock only to others in its sector.
3. **Factor score:** Average the stock's metric z-scores, flipping the sign where lower is better.
4. **Composite score:** Equal-weight average of the four factor scores. Weights live in `config.py`.
5. **Rank:** Order all stocks from 1 to about 500 by composite score.

## Outputs
**Excel workbook (`screener_results.xlsx`):**
- Sheet 1 "Top 50": rank, ticker, name, sector, the four factor scores and the composite score
- Sheet 2 "Full Universe": every stock with its raw metrics
- Sheet 3 "Sector Summary": the best stock in each sector and each sector's average scores
- Sheet 4 "Excluded": every dropped stock and the reason it was dropped
- Formatting: frozen header row, filters, color scales on score columns, and the as-of date in the header

**Streamlit dashboard:**
- Reads the cached results and does not re-pull data
- Sliders for factor weights, with rankings that update live
- A sector filter and a sortable table
- Click a stock to see its metrics compared with its sector

## Project structure
```
screener/
  config.py        # factor weights, metric list, settings
  universe.py      # get the S&P 500 ticker list
  data.py          # pull and cache data from yfinance
  factors.py       # calculate metrics, winsorize, z-score
  scoring.py       # factor scores, composite score, ranking
  export_excel.py  # build the Excel workbook
  app.py           # Streamlit dashboard
  main.py          # runs the full pipeline
  data/cache/      # saved data so reruns are fast
  requirements.txt
  README.md        # how the model works, in plain English
```

## Build phases
1. **Data:** Get the S&P 500 list, then pull and cache all metrics. Print a data-quality report showing missing data by metric and by sector.
2. **Scoring:** Factors, z-scores, the composite score and a printed top 25. Spot-check 3 stocks by hand against Yahoo Finance.
3. **Excel:** The four-sheet formatted workbook.
4. **Dashboard:** The Streamlit app with live weight sliders.
5. **Later:** A DCF module for any stock in the top 25, then a backtest. Note for the backtest: using today's S&P 500 list to test the past makes results look too good (survivorship bias), so use historical index members if possible.

## Rules for Claude Code
- Comment the code in plain English and explain *why*, not just *what*.
- After each phase, stop and explain what was built so I understand it before moving on.
- Never silently drop stocks. Print how many were excluded and why.
- This is for learning and research, not investment advice.
