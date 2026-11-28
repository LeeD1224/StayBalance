"""酒店属性向量与属性簇签名。

维度控制在 11 个二值变量；连续属性按目的地内分位数离散化。
缺失值统一记为 0（文档中记录该处理，避免模型把缺失当成偏好信号）。
"""

from __future__ import annotations

import math
from typing import Mapping

from .models import DestinationStats, Hotel, quantile

FEATURE_NAMES: tuple[str, ...] = (
    "star_1_2",
    "star_3",
    "star_4",
    "star_5",
    "rating_top_quartile",
    "rating_bottom_quartile",
    "chain_brand",
    "free_cancellation",
    "breakfast_included",
    "distance_near",
    "distance_far",
)


def build_features(hotel: Hotel, stats: DestinationStats) -> dict[str, float]:
    values = dict.fromkeys(FEATURE_NAMES, 0.0)

    if hotel.star is not None:
        star = max(1, min(5, int(math.floor(hotel.star + 0.5))))
        values["star_1_2" if star <= 2 else f"star_{star}"] = 1.0

    if hotel.rating is not None and stats.ratings:
        top = quantile(stats.ratings, 0.75)
        bottom = quantile(stats.ratings, 0.25)
        if top is not None and hotel.rating >= top:
            values["rating_top_quartile"] = 1.0
        elif bottom is not None and hotel.rating <= bottom:
            values["rating_bottom_quartile"] = 1.0

    if hotel.brand:
        values["chain_brand"] = 1.0
    if hotel.free_cancellation:
        values["free_cancellation"] = 1.0
    if hotel.breakfast:
        values["breakfast_included"] = 1.0

    if hotel.distance_km is not None and stats.distances:
        near = quantile(stats.distances, 1 / 3)
        far = quantile(stats.distances, 2 / 3)
        if near is not None and hotel.distance_km <= near:
            values["distance_near"] = 1.0
        elif far is not None and hotel.distance_km >= far:
            values["distance_far"] = 1.0

    return values


def cluster_signature(features: Mapping[str, float]) -> str:
    """召回用的属性簇键：当前实现为激活属性名的组合（确定、无需训练）。

    ponytail: 组合数可能超过 5–10 个目标簇；若候选供给过薄，升级为
    目的地内 k-means/k-medoids，并保持返回值仍是稳定签名。
    """
    active = [name for name in FEATURE_NAMES if features.get(name, 0.0) > 0.0]
    return "|".join(active) if active else "none"
