"""目的地类型：用目的地酒店列表自身的价格中位数做分层。

为什么用固定价格切点而不是“当前已入库目的地的分位数”：区域酒店无法一次
全量拉取，分位数会随增量入库而漂移，导致 (用户 × 目的地类型) 参数键不稳。
切点可按市场/币种通过环境变量校准；等全量清单可用后，可换成持久化的
分位数注册表（见 docs/architecture.md 的决策记录）。
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from statistics import median
from typing import Iterable, Mapping, Sequence

from .models import DestinationStats, Hotel

DEFAULT_LABELS: tuple[str, ...] = ("tier_low", "tier_mid", "tier_high")
DEFAULT_PRICE_CUTOFFS: tuple[float, ...] = (150.0, 300.0)
UNKNOWN_LABEL = "tier_unknown"


def compute_destination_stats(hotels: Iterable[Hotel]) -> dict[str, DestinationStats]:
    grouped: dict[str, list[Hotel]] = defaultdict(list)
    for hotel in hotels:
        grouped[hotel.destination_id].append(hotel)

    result: dict[str, DestinationStats] = {}
    for destination_id, items in grouped.items():
        prices = tuple(sorted(h.price_med for h in items if h.price_med is not None))
        ratings = tuple(sorted(h.rating for h in items if h.rating is not None))
        distances = tuple(sorted(h.distance_km for h in items if h.distance_km is not None))
        result[destination_id] = DestinationStats(
            destination_id=destination_id,
            prices=prices,
            ratings=ratings,
            distances=distances,
            hotel_count=len(items),
            chain_ratio=sum(1 for h in items if h.brand) / len(items),
            median_price=median(prices) if prices else None,
        )
    return dict(sorted(result.items()))


def assign_type_labels(
    stats: Mapping[str, DestinationStats],
    *,
    cutoffs: Sequence[float] = DEFAULT_PRICE_CUTOFFS,
    labels: Sequence[str] = DEFAULT_LABELS,
    unknown_label: str = UNKNOWN_LABEL,
) -> dict[str, str]:
    if len(labels) != len(cutoffs) + 1:
        raise ValueError("labels must contain len(cutoffs) + 1 entries")

    ordered_cutoffs = tuple(sorted(cutoffs))
    result: dict[str, str] = {}
    for destination_id, item in stats.items():
        if item.median_price is None:
            result[destination_id] = unknown_label
            continue
        index = min(len(labels) - 1, bisect_right(ordered_cutoffs, item.median_price))
        result[destination_id] = labels[index]
    return dict(sorted(result.items()))
