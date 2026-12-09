"""
sec_check.py: compare Yahoo's numbers with the company's own SEC filings.

The screener scores every stock on Yahoo data, because it's the only free
source with ratios for 1,500 companies at once. Yahoo is usually right, but it
can lag a quarter behind, or leave out a one-time charge that the filing
includes. So the top-ranked stocks (the ones people actually look at) are
checked against their latest 10-K and 10-Q:

  P/E               price / diluted EPS over the last 4 quarters
  Operating margin  operating income / revenue, last 4 quarters AND latest quarter
  Revenue growth    latest quarter vs the same quarter a year earlier
  Earnings growth   latest quarter's diluted EPS vs a year earlier

A stock is FLAGGED where Yahoo and the filing disagree by more than the
tolerances in config.py. A flag does not mean Yahoo is wrong: it means
"read the filing before trusting this number". Nothing is changed in the
scores; the check only labels them.
"""

import pandas as pd

import config
import sec

REVENUE = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
           "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"]
OP_INCOME = ["OperatingIncomeLoss"]
EPS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]
FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}


def _days(e) -> int:
    return (pd.Timestamp(e["end"]) - pd.Timestamp(e["start"])).days


def _series(facts, tags, unit="USD") -> list:
    """The filed values of whichever tag was reported most recently.

    Companies switch tags over the years (Revenues -> RevenueFromContract...),
    so the freshest one is the one in use.
    """
    best = []
    for tag in tags:
        es = (facts.get("facts", {}).get("us-gaap", {}).get(tag, {})
              .get("units", {}).get(unit, []))
        es = [e for e in es if "start" in e and e.get("form") in FORMS]
        if es and (not best or max(e["end"] for e in es) > max(e["end"] for e in best)):
            best = es
    return best


def _quarters(entries) -> dict:
    """Quarter end date -> that quarter's value, oldest first.

    10-Qs report quarters directly (a later filing's restated figure wins).
    The fourth quarter only appears inside the annual 10-K, so it's worked out
    as full year minus the first nine months, both AS FIRST REPORTED, so that
    a later restatement (e.g. a business sold since) can't mix old and new
    numbers. Derived quarters are listed in _quarters.derived.
    """
    q = {e["end"]: e["val"] for e in sorted(entries, key=lambda e: e.get("filed", ""))
         if 80 <= _days(e) <= 100}
    first = lambda es: min(es, key=lambda e: e.get("filed", ""))
    derived = set()
    for end in {e["end"] for e in entries if 350 <= _days(e) <= 380} - set(q):
        fy = first([e for e in entries if e["end"] == end and 350 <= _days(e) <= 380])
        nine = [x for x in entries if x["start"] == fy["start"] and 260 <= _days(x) <= 285]
        if nine:
            q[end] = fy["val"] - first(nine)["val"]
            derived.add(end)
    _quarters.derived = derived
    return dict(sorted(q.items()))


def _fresh(q: dict) -> dict:
    """Empty if the latest quarter is over SEC_MAX_QUARTER_AGE_DAYS old: a
    company that stopped reporting a figure years ago can't check today's."""
    if q and (pd.Timestamp.now() - pd.Timestamp(list(q)[-1])).days > config.SEC_MAX_QUARTER_AGE_DAYS:
        return {}
    return q


def _last4(q: dict):
    """Sum of the latest 4 quarters, if they really are 4 consecutive quarters."""
    ends = list(q)[-4:]
    if len(ends) < 4 or (pd.Timestamp(ends[-1]) - pd.Timestamp(ends[0])).days > 300:
        return None
    return sum(q[e] for e in ends)


def _yoy(q: dict, derived: set):
    """Latest quarter vs the same quarter a year earlier (None if not comparable).

    Skipped when either quarter is a worked-out fourth quarter: Yahoo uses the
    filing's own restated comparison, which a derived Q4 can't reproduce."""
    if not q:
        return None
    last = list(q)[-1]
    target = pd.Timestamp(last) - pd.DateOffset(years=1)
    prev_keys = [k for k in q if abs((pd.Timestamp(k) - target).days) <= 10]
    if last in derived or any(k in derived for k in prev_keys):
        return None
    prev = [q[k] for k in prev_keys]
    return q[last] / prev[0] - 1 if prev and prev[0] > 0 else None


def _split_factor(ticker: str, since: str) -> float:
    """Stock splits since `since`. SEC EPS filed before a 2-for-1 split is
    twice today's per-share figure; Yahoo's is already adjusted."""
    try:
        import yfinance as yf
        s = yf.Ticker(ticker).splits
        s.index = s.index.tz_localize(None)
        s = s[s.index > pd.Timestamp(since)]
        return float(s.prod()) if len(s) else 1.0
    except Exception:
        return 1.0


def _cap(x):
    return None if x is None else max(-config.GROWTH_CAP, min(config.GROWTH_CAP, x))


def check_one(ticker: str, row: pd.Series, price: float) -> dict:
    """Compare one stock. Returns {"sec_check": OK/FLAG/Not checked, "sec_detail": text}."""
    try:
        facts = sec.get_facts(ticker)
    except Exception as err:
        why = "no SEC ID on file" if "not found" in str(err) or "403" in str(err) else "SEC unavailable"
        return {"sec_check": "Not checked", "sec_detail": f"{why} (see README: SEC_USER_AGENT)",
                "sec_through": None}

    rev_q = _fresh(_quarters(_series(facts, REVENUE))); rev_d = _quarters.derived
    op_q = _fresh(_quarters(_series(facts, OP_INCOME)))
    eps_q = _fresh(_quarters(_series(facts, EPS, "USD/shares"))); eps_d = _quarters.derived
    through = list(rev_q)[-1] if rev_q else (list(eps_q)[-1] if eps_q else None)

    flags, ok = [], []

    # P/E
    eps_12m = _last4(eps_q)
    if eps_12m is not None and eps_q:
        eps_12m /= _split_factor(ticker, list(eps_q)[-1]) if pd.notna(row["pe"]) else 1.0
        if pd.notna(row["pe"]):
            if eps_12m <= 0:
                flags.append(f"P/E: Yahoo {row['pe']:.1f}x, but SEC filings show a loss "
                             f"over the last 4 quarters (EPS {eps_12m:.2f})")
            else:
                pe_sec = price / eps_12m
                gap = abs(row["pe"] / pe_sec - 1)
                (flags if gap > config.SEC_PE_TOLERANCE else ok).append(
                    f"P/E: Yahoo {row['pe']:.1f}x vs SEC {pe_sec:.1f}x")

    # Operating margin
    # Only quarters with BOTH figures, so the two sums cover the same months.
    both = [e for e in rev_q if e in op_q]
    rev_b, op_b = {e: rev_q[e] for e in both}, {e: op_q[e] for e in both}
    rev_12m, op_12m = _last4(rev_b), _last4(op_b)
    last = both[-1] if both else None
    if last and last != list(rev_q)[-1]:      # operating income not filed for the latest quarter
        rev_12m = None
    if pd.notna(row["op_margin"]) and rev_12m and op_12m is not None and rev_q[last] > 0:
        m12 = op_12m / rev_12m
        mq = op_q[last] / rev_q[last]
        if min(abs(row["op_margin"] - m12), abs(row["op_margin"] - mq)) > config.SEC_MARGIN_TOLERANCE:
            flags.append(f"Operating margin: Yahoo {row['op_margin']:.0%}, SEC "
                         f"{m12:.0%} over 12 months and {mq:.0%} in the latest quarter")
        else:
            ok.append(f"Operating margin: Yahoo {row['op_margin']:.0%} vs SEC {m12:.0%} (12m)")

    # Growth
    for col, q, d, label in (("rev_growth", rev_q, rev_d, "Revenue growth"),
                             ("eps_growth", eps_q, eps_d, "Earnings growth")):
        sec_g = _cap(_yoy(q, d))
        if pd.notna(row[col]) and sec_g is not None:
            gap = abs(row[col] - sec_g)
            (flags if gap > config.SEC_GROWTH_TOLERANCE else ok).append(
                f"{label}: Yahoo {row[col]:+.0%} vs SEC {sec_g:+.0%}")

    if not flags and not ok:
        return {"sec_check": "Not checked", "sec_detail": "no comparable SEC figures",
                "sec_through": through}
    return {"sec_check": "FLAG" if flags else "OK",
            "sec_detail": "; ".join(flags + ok), "sec_through": through}


def add_checks(ranked: pd.DataFrame, metrics: pd.DataFrame) -> pd.DataFrame:
    """Add sec_check / sec_detail / sec_through columns to the ranked table.

    Only the top SEC_CHECK_TOP_N are checked; the rest say so.
    """
    prices = pd.read_csv(config.PRICES_CACHE, index_col=0, parse_dates=True)
    top = ranked.nsmallest(config.SEC_CHECK_TOP_N, "rank").index
    out = pd.DataFrame({"sec_check": "Not checked",
                        "sec_detail": f"outside the top {config.SEC_CHECK_TOP_N}",
                        "sec_through": None}, index=ranked.index)
    for k, t in enumerate(top, 1):
        price = prices[t].dropna().iloc[-1] if t in prices else float("nan")
        res = check_one(t, metrics.loc[t], price)
        out.loc[t, list(res)] = list(res.values())
        if k % 25 == 0 or k == len(top):
            print(f"  SEC cross-check {k}/{len(top)}")
    return ranked.join(out)
