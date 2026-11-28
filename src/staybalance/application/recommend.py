"""推荐用例：解析参数 → 召回 → 精排 → 可插拔残差修正。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from staybalance.application.catalog import Catalog
from staybalance.application.ports import (
    ParamsRepository,
    PriorRepository,
    RankAdjuster,
    RankContext,
    RankedItem,
    Ranker,
    RecallContext,
    RecallStrategy,
)
from staybalance.domain.params import (
    has_personal_signal,
    neutral_prior,
    resolve_alpha,
    resolve_wtp,
)


@dataclass(frozen=True)
class RecommendationResult:
    user_id: str
    destination_id: str
    destination_type: str | None
    personalized: bool
    candidate_count: int
    items: tuple[RankedItem, ...]
    applied_adjusters: tuple[str, ...] = ()


class RecommendationService:
    def __init__(
        self,
        params_repo: ParamsRepository,
        prior_repo: PriorRepository,
        recall: RecallStrategy,
        ranker: Ranker,
        *,
        adjusters: Sequence[RankAdjuster] = (),
        min_variance_reduction: float = 0.1,
        candidate_limit: int | None = None,
        personalize: bool = True,
    ) -> None:
        self._params = params_repo
        self._priors = prior_repo
        self._recall = recall
        self._ranker = ranker
        self._adjusters = tuple(adjusters)
        self._min_variance_reduction = min_variance_reduction
        self._candidate_limit = candidate_limit
        self._personalize = personalize

    def recommend(
        self,
        user_id: str,
        destination_id: str,
        catalog: Catalog,
        k: int = 10,
    ) -> RecommendationResult:
        stats = catalog.stats.get(destination_id)
        hotels = catalog.hotels_by_destination.get(destination_id, ())
        destination_type = catalog.type_by_destination.get(destination_id)
        if stats is None or not hotels or destination_type is None:
            return RecommendationResult(
                user_id=user_id,
                destination_id=destination_id,
                destination_type=destination_type,
                personalized=False,
                candidate_count=0,
                items=(),
            )

        prior = self._priors.get_prior(destination_type) or neutral_prior(destination_type)
        params = (
            self._params.get_params(user_id, destination_type)
            if self._personalize
            else None
        )
        personalized = has_personal_signal(
            params, prior, min_variance_reduction=self._min_variance_reduction
        )
        wtp = resolve_wtp(
            params, prior, min_variance_reduction=self._min_variance_reduction
        )
        alpha = resolve_alpha(
            params, prior, min_variance_reduction=self._min_variance_reduction
        )

        limit = self._candidate_limit or max(k * 30, 100)
        candidates = self._recall.recall(
            RecallContext(
                user_id=user_id,
                destination_id=destination_id,
                hotels=hotels,
                stats=stats,
                signature_by_hotel=catalog.signature_by_hotel,
                params=params,
                prior=prior,
                limit=limit,
            )
        )

        rank_ctx = RankContext(
            user_id=user_id,
            destination_id=destination_id,
            destination_type=destination_type,
            hotels=hotels,
            stats=stats,
            features_by_hotel=catalog.features_by_hotel,
            wtp=wtp,
            alpha=alpha,
            prior=prior,
            personalized=personalized,
        )
        ranked = self._ranker.rank(rank_ctx, candidates)
        applied: list[str] = []
        for adjuster in self._adjusters:
            ranked = adjuster.adjust(rank_ctx, ranked)
            applied.append(type(adjuster).__name__)

        return RecommendationResult(
            user_id=user_id,
            destination_id=destination_id,
            destination_type=destination_type,
            personalized=personalized,
            candidate_count=len(candidates),
            items=tuple(ranked[:k]),
            applied_adjusters=tuple(applied),
        )
