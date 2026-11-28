"""排序指标（下一个预订视为唯一相关项）。"""

from __future__ import annotations

import math
from typing import Iterable, Mapping, Sequence


def _dcg(gains: Iterable[float]) -> float:
    return sum(gain / math.log2(index + 2) for index, gain in enumerate(gains))


def ndcg_at_k(ranked: Sequence[str], gains: Mapping[str, float], k: int = 10) -> float:
    if k <= 0:
        raise ValueError("k must be positive")
    actual = _dcg([gains.get(item, 0.0) for item in ranked[:k]])
    ideal = _dcg(sorted(gains.values(), reverse=True)[:k])
    return actual / ideal if ideal > 0.0 else 0.0


def recall_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int = 10) -> float:
    if k <= 0:
        raise ValueError("k must be positive")
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    return len(relevant_set.intersection(ranked[:k])) / len(relevant_set)
