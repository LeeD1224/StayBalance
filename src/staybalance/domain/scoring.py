"""可解释 WTP 加权打分。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    contributions: Mapping[str, float]
    price_penalty: float


def score(
    features: Mapping[str, float],
    wtp: Mapping[str, float],
    alpha: float,
    price_percentile: float,
) -> ScoreBreakdown:
    contributions = {
        name: float(value) * float(wtp.get(name, 0.0))
        for name, value in features.items()
    }
    penalty = float(alpha) * float(price_percentile)
    return ScoreBreakdown(
        total=sum(contributions.values()) - penalty,
        contributions=contributions,
        price_penalty=penalty,
    )
