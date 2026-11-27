"""Fixed-parameter chronological evaluation. No fitting, shuffling of prices or selection."""

import numpy as np
import pandas as pd


def windows(start, validation_start, holdout_start, end, train_days, test_days):
    points = [pd.Timestamp(x) for x in (start, validation_start, holdout_start, end)]
    if (
        any(x.tzinfo is None for x in points)
        or not all(a < b for a, b in zip(points, points[1:]))
        or any(type(x) is not int or x < 1 for x in (train_days, test_days))
    ):
        raise ValueError(
            "Require ordered aware boundaries and positive whole-day windows"
        )
    start, valid, holdout, end = points
    yield "development", start, valid
    cursor = valid
    fold = 0
    while cursor < holdout:
        right = min(holdout, cursor + pd.Timedelta(days=test_days))
        yield (
            f"train-{fold}",
            max(start, cursor - pd.Timedelta(days=train_days)),
            cursor,
        )
        yield f"forward-{fold}", cursor, right
        cursor = right
        fold += 1
    yield "holdout", holdout, end


def sequence_risk(pnl, capital, seed):
    """Reorder net closed outcomes only. Conditional drawdown, NOT a return forecast."""
    if len(pnl) < 30:
        return {"status": "insufficient observations", "minimum": 30}
    rng = np.random.default_rng(seed)
    losses = []
    for _ in range(500):
        equity = np.r_[capital, capital + np.cumsum(rng.permutation(pnl))]
        losses.append(float(np.max(np.maximum.accumulate(equity) - equity)))
    return {
        "drawdown_p50": float(np.percentile(losses, 50)),
        "drawdown_p95": float(np.percentile(losses, 95)),
        "permutations": 500,
        "seed": seed,
    }
