"""领域模型与目的地统计。

酒店字段是“建议维度”的规范形态；第三方字段由 provider 适配器映射到这里。
所有价格分位计算都在目的地内进行，避免跨城市价格水平污染。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping


@dataclass(frozen=True)
class Hotel:
    hotel_id: str
    destination_id: str
    name: str = ""
    price_min: float | None = None
    price_med: float | None = None
    price_max: float | None = None
    star: float | None = None
    rating: float | None = None
    brand: str | None = None
    free_cancellation: bool | None = None
    breakfast: bool | None = None
    distance_km: float | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Booking:
    booking_id: str
    user_id: str
    hotel_id: str
    destination_id: str
    price: float
    booked_at: datetime
    cancelled: bool = False
    nights: int = 1


@dataclass(frozen=True)
class DestinationStats:
    """单个目的地的可计算统计量。prices/ratings/distances 必须已排序。

    prices 只收有效 price_med；price_min/max 只用于价格带/过滤。
    """

    destination_id: str
    prices: tuple[float, ...] = ()
    ratings: tuple[float, ...] = ()
    distances: tuple[float, ...] = ()
    hotel_count: int = 0
    chain_ratio: float = 0.0
    median_price: float | None = None

    def price_percentile(self, price: float | None) -> float:
        if price is None:
            return 0.5
        return ecdf(self.prices, price)


def ecdf(values: tuple[float, ...], value: float) -> float:
    """mid-rank 经验分布：并列值取中位，结果在 (0, 1)。空集退化为 0.5。"""
    if not values:
        return 0.5
    lo = bisect_left(values, value)
    hi = bisect_right(values, value)
    return (lo + 0.5 * (hi - lo)) / len(values)


def quantile(values: tuple[float, ...], q: float) -> float | None:
    """最近秩分位数；values 需已排序。"""
    if not values:
        return None
    if not 0.0 <= q <= 1.0:
        raise ValueError("q must be within [0, 1]")
    index = min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))
    return values[index]
