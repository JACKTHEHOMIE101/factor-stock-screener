"""
scoring.py: combine metric z-scores into factor scores, a composite and a rank.

  factor score    = average of that factor's metric z-scores,
                    shrunk if some metrics were missing,
                    then re-standardized within the sector
  composite score = weighted average of the four factor scores
                    (weights from config.FACTOR_WEIGHTS, equal by default)
  rank            = 1 for the highest composite score
"""

import numpy as np
import pandas as pd

import config
from data import applicable_metrics
from factors import sector_zscores, winsorize


def factor_scores(z: pd.DataFrame, is_financial: pd.Series,
                  sector: pd.Series) -> pd.DataFrame:
    """Turn metric z-scores into one score per factor, on a fair common scale.

    Step 1. Average the metric z-scores the stock actually has. Blanks are
            skipped: a missing metric means "we don't know".

    Step 2. Shrink averages built from fewer metrics than usual.
            WHY: an average of 1 number swings much further than an average of
            3, purely by chance. Altria has negative equity, so its Quality is
            operating margin alone, and it was scoring +2.7 just for being
            measured on one thing instead of three. Statistics says the spread
            of an average of k numbers is proportional to 1/sqrt(k), so we
            multiply by sqrt(k_used / k_possible). Example: 1 of 3 Quality
            metrics -> score x 0.58. A strong single metric still counts, it
            just can't outshout a stock with the full picture.

    Step 3. Re-standardize each factor within its sector (mean 0, spread 1).
            WHY: Value averages 3 metrics and Momentum averages 2, so their
            scores naturally have different spreads. Without this step "equal
            weights" wouldn't really be equal: the factor with the widest
            spread would quietly drive the composite.
    """
    out = pd.DataFrame(index=z.index)
    for factor in config.FACTORS:
        cols = [m for m, s in config.METRICS.items() if s["factor"] == factor]

        # How many metrics this stock COULD have in this factor (banks differ).
        possible = is_financial.map(
            lambda fin: sum(m in applicable_metrics(fin) for m in cols))
        used = z[cols].notna().sum(axis=1)

        avg = z[cols].mean(axis=1, skipna=True)                        # step 1
        shrunk = avg * np.sqrt(used / possible)                        # step 2
        grp = shrunk.groupby(sector)
        out[factor] = (shrunk - grp.transform("mean")) / grp.transform("std")  # step 3
        out[f"{factor}_metrics"] = used.astype(str) + "/" + possible.astype(str)
    return out


def composite(scores: pd.DataFrame, weights: dict | None = None) -> pd.Series:
    """Weighted average of the four factor scores.

    Weights are divided by their total, so they don't have to add to 1. That
    lets the dashboard sliders (Phase 4) set any mix.
    """
    weights = weights or config.FACTOR_WEIGHTS
    total = sum(weights.values())
    return sum(scores[f] * w for f, w in weights.items()) / total


def score_universe(metrics: pd.DataFrame, exclusions: pd.DataFrame):
    """Run the full scoring method on the cleaned Phase 1 data.

    Returns (ranked, extra_exclusions). ranked has one row per scored stock with
    its metric z-scores, four factor scores, composite and rank.
    """
    eligible = metrics.drop(index=exclusions["ticker"], errors="ignore")

    capped = winsorize(eligible)
    z = sector_zscores(capped)
    scores = factor_scores(z, eligible["is_financial"], eligible["sector"])

    # A factor can still come out blank if every one of its metric z-scores
    # was blanked for too few sector peers. Without all four factors the
    # composite would be built on a different recipe than everyone else's,
    # so these stocks are dropped too, and reported.
    f = scores[config.FACTORS]
    blank = f.isna().any(axis=1)
    extra = pd.DataFrame({
        "ticker": scores.index[blank],
        "name": eligible.loc[blank, "name"],
        "sector": eligible.loc[blank, "sector"],
        "reason": [f"no {', '.join(f.columns[f.loc[t].isna()])} score "
                   f"(fewer than {config.MIN_SECTOR_PEERS} sector peers)"
                   for t in scores.index[blank]],
        "missing": "",
    }).reset_index(drop=True)
    scores = scores[~blank]

    scores["Composite"] = composite(scores)
    ranked = (eligible[["name", "sector", "is_financial"]]
              .join(scores, how="inner")
              .join(z.add_prefix("z_"))
              .sort_values("Composite", ascending=False))
    ranked.insert(0, "rank", range(1, len(ranked) + 1))
    return ranked, extra
