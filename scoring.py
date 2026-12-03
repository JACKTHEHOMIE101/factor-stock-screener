"""
scoring.py: combine metric z-scores into factor scores, a composite and a rank.

  factor score    = average of that factor's metric z-scores
  composite score = weighted average of the four factor scores
                    (weights from config.FACTOR_WEIGHTS, equal by default)
  rank            = 1 for the highest composite score
"""

import pandas as pd

import config
from factors import sector_zscores, winsorize


def factor_scores(z: pd.DataFrame) -> pd.DataFrame:
    """Average each stock's available metric z-scores within each factor.

    Blanks are skipped, not counted as zero. A missing metric means "we don't
    know", and treating it as zero would quietly call the stock "exactly
    average" on something we never measured.
    """
    out = pd.DataFrame(index=z.index)
    for factor in config.FACTORS:
        cols = [m for m, s in config.METRICS.items() if s["factor"] == factor]
        out[factor] = z[cols].mean(axis=1, skipna=True)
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
    scores = factor_scores(z)

    # A factor can still come out blank if every one of its metric z-scores
    # was blanked for too few sector peers. Without all four factors the
    # composite would be built on a different recipe than everyone else's,
    # so these stocks are dropped too, and reported.
    blank = scores.isna().any(axis=1)
    extra = pd.DataFrame({
        "ticker": scores.index[blank],
        "name": eligible.loc[blank, "name"],
        "sector": eligible.loc[blank, "sector"],
        "reason": [f"no {', '.join(scores.columns[scores.loc[t].isna()])} score "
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
