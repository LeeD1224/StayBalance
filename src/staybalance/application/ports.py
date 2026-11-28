"""端口定义：核心对外的依赖契约，适配器以结构化子类型实现。

替换点：
- HotelProvider：三方 API / 本地快照
- *Repository / CheckpointStore：SQLite / 内存 / 未来服务化存储
- RecallStrategy：属性簇 / 两塔 ANN / 混合
- Ranker、RankAdjuster：线性 WTP / 浅层残差 / 学习排序
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping, Protocol, Sequence

from staybalance.domain.models import Booking, DestinationStats, Hotel
from staybalance.domain.params import ContextParams, GroupPrior


@dataclass(frozen=True)
class HotelQuery:
    destination_id: str
    page_size: int = 100
    cursor: str | None = None
    price_min: float | None = None
    price_max: float | None = None
    stars: tuple[int, ...] = ()
    updated_since: datetime | None = None
    extra: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class HotelPage:
    hotels: Sequence[Hotel] = ()
    next_cursor: str | None = None
    total: int | None = None


@dataclass(frozen=True)
class Candidate:
    hotel_id: str
    source: str = ""
    score: float = 0.0


@dataclass(frozen=True)
class RankedItem:
    hotel_id: str
    score: float
    source: str = ""
    contributions: Mapping[str, float] = field(default_factory=dict)
    price_percentile: float = 0.5


@dataclass(frozen=True)
class RecallContext:
    user_id: str
    destination_id: str
    hotels: Sequence[Hotel]
    stats: DestinationStats
    signature_by_hotel: Mapping[str, str]
    params: ContextParams | None
    prior: GroupPrior
    limit: int


@dataclass(frozen=True)
class RankContext:
    user_id: str
    destination_id: str
    destination_type: str
    hotels: Sequence[Hotel]
    stats: DestinationStats
    features_by_hotel: Mapping[str, Mapping[str, float]]
    wtp: Mapping[str, float]
    alpha: float
    prior: GroupPrior
    personalized: bool


class HotelProvider(Protocol):
    def fetch(self, query: HotelQuery) -> HotelPage: ...


class HotelRepository(Protocol):
    def upsert_hotels(self, hotels: Sequence[Hotel]) -> int: ...

    def get_hotel(self, hotel_id: str) -> Hotel | None: ...

    def hotels_for_destination(self, destination_id: str) -> list[Hotel]: ...

    def all_hotels(self) -> list[Hotel]: ...

    def hotel_count(self) -> int: ...


class BookingRepository(Protocol):
    def upsert_bookings(self, bookings: Sequence[Booking]) -> int: ...

    def bookings_for_user(self, user_id: str) -> list[Booking]: ...

    def all_bookings(self) -> list[Booking]: ...

    def recent_bookings(self, limit: int) -> list[Booking]: ...

    def booking_count(self) -> int: ...

    def booking_user_count(self) -> int: ...


class ParamsRepository(Protocol):
    def get_params(self, user_id: str, destination_type: str) -> ContextParams | None: ...

    def put_params(self, params: ContextParams) -> None: ...

    def params_for_user(self, user_id: str) -> list[ContextParams]: ...

    def param_count(self) -> int: ...

    def clear_params(self) -> None: ...


class PriorRepository(Protocol):
    def get_prior(self, destination_type: str) -> GroupPrior | None: ...

    def put_prior(self, prior: GroupPrior) -> None: ...

    def prior_count(self) -> int: ...

    def clear_priors(self) -> None: ...


class CheckpointStore(Protocol):
    def get_checkpoint(self, key: str) -> str | None: ...

    def put_checkpoint(self, key: str, value: str) -> None: ...


class Store(
    HotelRepository,
    BookingRepository,
    ParamsRepository,
    PriorRepository,
    CheckpointStore,
    Protocol,
):
    """组合存储端口；单个适配器可以一次实现全部。"""


class RecallStrategy(Protocol):
    def recall(self, ctx: RecallContext) -> list[Candidate]: ...


class Ranker(Protocol):
    def rank(self, ctx: RankContext, candidates: Sequence[Candidate]) -> list[RankedItem]: ...


class RankAdjuster(Protocol):
    def adjust(self, ctx: RankContext, ranked: Sequence[RankedItem]) -> list[RankedItem]: ...
