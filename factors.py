"""
factors.py: turn raw metrics into comparable scores.

Raw metrics can't be averaged directly: a P/E of 20 and an ROE of 0.25 are on
completely different scales. So each metric goes through two steps:

  1. winsorize()        cap extreme values so one outlier can't dominate
  2. sector_zscores()   express each value as "how many standard deviations
                        above or below its sector's average"

After step 2 every metric is on the same scale (0 = sector average, +1 = one
standard deviation better than average), so they can be averaged.
"""

import numpy as np
import pandas as pd

import config


def winsorize(df: pd.DataFrame) -> pd.DataFrame:
    """Cap each metric at its 5th and 95th percentile across the whole universe.

    Example: if one company has a P/E of 900 because its earnings nearly hit
    zero, without capping it would stretch the scale so much that every other
    stock's P/E would look "about average". Capping pulls it in to the 95th
    percentile value: still the most expensive, but no longer distorting.

    Percentiles are taken over the stocks the metric applies to; blanks are
    ignored and stay blank.
    """
    out = df.copy()
    for m in config.METRICS:
        lo = out[m].quantile(config.WINSOR_LOWER)
        hi = out[m].quantile(config.WINSOR_UPPER)
        out[m] = out[m].clip(lower=lo, upper=hi)
    return out


def sector_zscores(df: pd.DataFrame) -> pd.DataFrame:
    """Z-score each metric within its GICS sector, flipped so higher = better.

    Why sector-neutral: utilities always have more debt than software
    companies, and banks always trade at lower P/Es than tech. Compared to the
    whole market, every utility would look "low quality" and every tech stock
    "expensive". Comparing each stock only to its own sector asks the useful
    question: is this the cheap / high-quality / fast-growing one *among its peers*?

    z = (stock's value - sector average) / sector standard deviation

    For metrics where lower is better (P/E, EV/EBITDA, P/B, debt/equity) we
    multiply by -1, so for every metric a positive z means "better than peers".
    """
    z = pd.DataFrame(index=df.index)
    for m, spec in config.METRICS.items():
        grouped = df.groupby("sector")[m]
        mean = grouped.transform("mean")
        std = grouped.transform("std")
        peers = grouped.transform("count")

        score = (df[m] - mean) / std
        # Too few peers, or all peers identical (std = 0): no honest z-score.
        score[(peers < config.MIN_SECTOR_PEERS) | (std == 0)] = np.nan
        if not spec["higher_is_better"]:
            score = -score
        z[m] = score
    return z
