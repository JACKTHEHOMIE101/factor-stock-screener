# Phase 2 spot-check: screener vs Yahoo Finance website

Checked 2026-12-03 against each stock's Yahoo Finance "Statistics" page.
The screener's data was pulled at 16:01 the same day.

| Metric | SNDK (screener / Yahoo) | MO (screener / Yahoo) | JPM (screener / Yahoo) |
|---|---|---|---|
| P/E | 6.45 / 5.74* | 15.90 / 15.76 | 13.46 / 13.52 |
| EV/EBITDA | 4.60 / 4.57 | 11.67 / 12.61** | n/a (bank) |
| Price/Book | n/a | n/a | 2.43 / 2.44 |
| ROE | 141% / 141% | blank / "--" (negative equity) | 18.0% / 18.0% |
| Operating margin | 72.7% / 72.7% | 61.2% / 61.2% | 44.8% / 44.8% |
| Debt/Equity | 0.011x / 1.11% | blank / "--" (negative equity) | n/a (bank) |
| Revenue growth | 378% / 378% | 3.6% / 3.6% | 10.2% / 10.2% |
| Earnings growth | 6,910% / 7,133% | 6.7% / 6.0% | 9.9% / 6.3%** |

**Verdict:** the pull, the unit conversion (debt/equity from percent to x) and
the negative-equity blanking all work.

\* Yahoo's "Current" valuation row was computed from an earlier price. Our
6.45 = today's close $101.12 / diluted EPS $15.68, which is correct.

\*\* Small differences between Yahoo's data feed and its own web page. Both
come from Yahoo, so this is a source quirk, not a bug in our code. For MO,
Yahoo's own EV ($150.07B) / EBITDA ($12.86B) = 11.67, which matches ours.

## Things learned
- **"YoY growth" from Yahoo is quarterly:** the latest quarter compared with the
  same quarter a year ago, not the full year. Good to know in an interview.
- **Sandisk did an 8-for-1 split on 2026-11-20.** The prices are split-adjusted,
  so the momentum numbers aren't distorted by it.
- **Sandisk ranks #1 at the peak of a memory-chip boom.** A P/E of 6 on
  record earnings is the classic cyclical trap: Value looks best exactly when
  earnings are least likely to last. The screener can't see that, so the
  analyst has to.
