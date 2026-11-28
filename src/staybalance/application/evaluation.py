"""离线验收：时间切分 + 按用户历史预订数分桶。

硬约束：禁止随机切分；取消预订暂不作为正样本（辅助任务留到阶段 2）。
参数必须只用 cutoff 之前的历史构建，否则指标会泄漏。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from staybalance.application.catalog import Catalog
from staybalance.application.ports import BookingRepository
from staybalance.application.recommend import RecommendationService
from staybalance.domain.metrics import ndcg_at_k
from staybalance.timeutil import as_naive_utc

BUCKETS: tuple[tuple[int, int | None, str], ...] = (
    (0, 0, "0"),
    (1, 3, "1-3"),
    (4, 10, "4-10"),
    (11, 50, "11-50"),
    (51, None, "51+"),
)


def bucket_for(count: int) -> str:
    for low, high, label in BUCKETS:
        if count >= low and (high is None or count <= high):
            return label
    return BUCKETS[-1][2]


@dataclass(frozen=True)
class BucketResult:
    label: str
    cases: int
    ndcg: float
    hit: float
    personalized_cases: int


@dataclass(frozen=True)
class EvaluationReport:
    cutoff: datetime
    k: int
    cases: int
    overall_ndcg: float
    overall_hit: float
    personalized_cases: int
    buckets: tuple[BucketResult, ...]
    notes: tuple[str, ...]


class OfflineEvaluator:
    def __init__(
        self,
        recommender: RecommendationService,
        bookings: BookingRepository,
        catalog: Catalog,
    ) -> None:
        self._recommender = recommender
        self._bookings = bookings
        self._catalog = catalog

    def run(self, cutoff: datetime, k: int = 10) -> EvaluationReport:
        normalized_cutoff = as_naive_utc(cutoff)
        all_bookings = [b for b in self._bookings.all_bookings() if not b.cancelled]
        history = [
            b for b in all_bookings if as_naive_utc(b.booked_at) < normalized_cutoff
        ]
        future = [
            b for b in all_bookings if as_naive_utc(b.booked_at) >= normalized_cutoff
        ]
        history_counts = Counter(b.user_id for b in history)

        totals: dict[str, float] = defaultdict(float)
        hits: dict[str, float] = defaultdict(float)
        cases: Counter[str] = Counter()
        personalized: Counter[str] = Counter()

        for booking in future:
            if booking.hotel_id not in self._catalog.hotels_by_id:
                continue
            result = self._recommender.recommend(
                booking.user_id, booking.destination_id, self._catalog, k=k
            )
            ranked_ids = [item.hotel_id for item in result.items]
            ndcg = ndcg_at_k(ranked_ids, {booking.hotel_id: 1.0}, k)
            hit = 1.0 if booking.hotel_id in ranked_ids[:k] else 0.0
            label = bucket_for(history_counts[booking.user_id])
            cases[label] += 1
            totals[label] += ndcg
            hits[label] += hit
            if result.personalized:
                personalized[label] += 1

        total_cases = sum(cases.values())
        bucket_results = tuple(
            BucketResult(
                label=label,
                cases=cases[label],
                ndcg=totals[label] / cases[label] if cases[label] else 0.0,
                hit=hits[label] / cases[label] if cases[label] else 0.0,
                personalized_cases=personalized[label],
            )
            for _, _, label in BUCKETS
        )

        return EvaluationReport(
            cutoff=cutoff,
            k=k,
            cases=total_cases,
            overall_ndcg=sum(totals.values()) / total_cases if total_cases else 0.0,
            overall_hit=sum(hits.values()) / total_cases if total_cases else 0.0,
            personalized_cases=sum(personalized.values()),
            buckets=bucket_results,
            notes=(
                "cancelled bookings excluded",
                "parameters must be estimated from pre-cutoff history only",
            ),
        )
