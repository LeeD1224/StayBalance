"""参数层估计：从预订选择中反推 WTP、价格敏感度与簇频次。

每次预订被展开为一个条件 logit 选择集：已订酒店 vs 同一目的地内确定性
抽样的未订酒店。群体先验按目的地类型汇总，用户参数按“用户 × 目的地类型”
估计并向群体先验收缩。所有数据严格限定在 cutoff 之前、未取消的预订。
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping, Sequence

from staybalance.application.catalog import Catalog
from staybalance.application.ports import (
    BookingRepository,
    ParamsRepository,
    PriorRepository,
)
from staybalance.domain.choice_model import (
    Alternative,
    ChoiceEstimate,
    ChoiceSet,
    ConditionalLogitModel,
)
from staybalance.domain.features import FEATURE_NAMES
from staybalance.domain.models import Booking, DestinationStats, Hotel
from staybalance.domain.params import (
    ContextParams,
    GroupPrior,
    NormalPosterior,
    has_personal_signal,
)
from staybalance.timeutil import as_naive_utc


@dataclass(frozen=True)
class EstimatorConfig:
    feature_names: tuple[str, ...] = FEATURE_NAMES
    max_alternatives: int | None = 10
    l2: float = 0.1
    max_iterations: int = 50
    tolerance: float = 1e-6
    min_user_choice_sets: int = 1
    prior_var_floor: float = 0.01
    min_variance_reduction: float = 0.1
    random_seed: int = 42

    def __post_init__(self) -> None:
        unknown = set(self.feature_names) - set(FEATURE_NAMES)
        if unknown:
            raise ValueError(
                f"unknown estimator features: {sorted(unknown)}; "
                f"available: {list(FEATURE_NAMES)}"
            )
        if self.max_alternatives is not None and self.max_alternatives < 2:
            raise ValueError("max_alternatives must be at least 2 or None")
        if self.min_user_choice_sets < 1:
            raise ValueError("min_user_choice_sets must be at least 1")
        if self.prior_var_floor <= 0.0:
            raise ValueError("prior_var_floor must be positive")


@dataclass(frozen=True)
class EstimationReport:
    cutoff: datetime
    features: tuple[str, ...]
    bookings: int
    choice_sets: int
    groups: int
    user_params: int
    personalized: int
    skipped_missing_hotel: int
    skipped_missing_type: int
    skipped_destination_mismatch: int
    skipped_short_choice: int
    notes: tuple[str, ...] = ()


class WtpEstimator:
    def __init__(
        self,
        bookings: BookingRepository,
        params: ParamsRepository,
        priors: PriorRepository,
        catalog: Catalog,
        *,
        config: EstimatorConfig | None = None,
    ) -> None:
        self._bookings = bookings
        self._params = params
        self._priors = priors
        self._catalog = catalog
        self._config = config or EstimatorConfig()
        self._model = ConditionalLogitModel(
            self._config.feature_names,
            l2=self._config.l2,
            max_iterations=self._config.max_iterations,
            tolerance=self._config.tolerance,
        )

    def run(self, cutoff: datetime, *, replace: bool = True) -> EstimationReport:
        normalized_cutoff = as_naive_utc(cutoff)
        if replace:
            self._params.clear_params()
            self._priors.clear_priors()

        by_type: dict[str, list[ChoiceSet]] = defaultdict(list)
        by_user_type: dict[tuple[str, str], list[ChoiceSet]] = defaultdict(list)
        cluster_counts_by_type: dict[str, Counter[str]] = defaultdict(Counter)
        cluster_counts_by_user_type: dict[tuple[str, str], Counter[str]] = defaultdict(
            Counter
        )
        skipped_missing_hotel = 0
        skipped_missing_type = 0
        skipped_mismatch = 0
        skipped_short = 0
        eligible = 0

        for booking in self._bookings.all_bookings():
            if booking.cancelled or as_naive_utc(booking.booked_at) >= normalized_cutoff:
                continue
            hotel = self._catalog.hotels_by_id.get(booking.hotel_id)
            if hotel is None:
                skipped_missing_hotel += 1
                continue
            if hotel.destination_id != booking.destination_id:
                skipped_mismatch += 1
                continue
            destination_type = self._catalog.type_by_destination.get(booking.destination_id)
            stats = self._catalog.stats.get(booking.destination_id)
            if destination_type is None or stats is None:
                skipped_missing_type += 1
                continue

            try:
                choice_set = self._choice_set(booking, hotel, stats)
            except ValueError:
                skipped_short += 1
                continue

            key = (booking.user_id, destination_type)
            by_type[destination_type].append(choice_set)
            by_user_type[key].append(choice_set)
            signature = self._catalog.signature_by_hotel.get(booking.hotel_id, "none")
            cluster_counts_by_type[destination_type][signature] += 1
            cluster_counts_by_user_type[key][signature] += 1
            eligible += 1

        user_estimates: dict[tuple[str, str], ChoiceEstimate] = {}
        for key, sets in sorted(by_user_type.items()):
            try:
                user_estimates[key] = self._model.fit(sets)
            except (ArithmeticError, ValueError):
                continue

        groups = 0
        user_params = 0
        personalized = 0
        for destination_type in sorted(by_type):
            sets = by_type[destination_type]
            try:
                pooled = self._model.fit(sets)
            except (ArithmeticError, ValueError):
                continue

            group_estimates = [
                estimate
                for (user_id, group_type), estimate in user_estimates.items()
                if group_type == destination_type
            ]
            prior = self._build_prior(
                destination_type,
                pooled,
                group_estimates,
                len(sets),
                cluster_counts_by_type[destination_type],
            )
            self._priors.put_prior(prior)
            groups += 1

            for key, user_sets in sorted(by_user_type.items()):
                user_id, group_type = key
                if group_type != destination_type:
                    continue
                if len(user_sets) < self._config.min_user_choice_sets:
                    continue
                estimate = user_estimates.get(key)
                if estimate is None:
                    continue
                params = self._context_params(
                    user_id,
                    destination_type,
                    estimate,
                    prior,
                    cluster_counts_by_user_type[key],
                )
                self._params.put_params(params)
                user_params += 1
                if has_personal_signal(
                    params,
                    prior,
                    min_variance_reduction=self._config.min_variance_reduction,
                ):
                    personalized += 1

        return EstimationReport(
            cutoff=cutoff,
            features=self._config.feature_names,
            bookings=eligible,
            choice_sets=eligible,
            groups=groups,
            user_params=user_params,
            personalized=personalized,
            skipped_missing_hotel=skipped_missing_hotel,
            skipped_missing_type=skipped_missing_type,
            skipped_destination_mismatch=skipped_mismatch,
            skipped_short_choice=skipped_short,
            notes=(
                "only pre-cutoff, non-cancelled bookings are used",
                "negative alternatives are sampled deterministically from the same destination",
                "alpha = max(0, -price_coefficient); prior variance is empirical Bayes with a floor",
            ),
        )

    def _choice_set(
        self, booking: Booking, hotel: Hotel, stats: DestinationStats
    ) -> ChoiceSet:
        hotels = self._catalog.hotels_by_destination.get(booking.destination_id, ())
        if len(hotels) < 2:
            raise ValueError("destination has fewer than two hotels")

        limit = self._config.max_alternatives
        if limit is None or len(hotels) <= limit:
            alternatives = [self._alternative(item, stats) for item in hotels]
            chosen_index = next(
                index
                for index, item in enumerate(hotels)
                if item.hotel_id == hotel.hotel_id
            )
        else:
            others = sorted(
                (item for item in hotels if item.hotel_id != hotel.hotel_id),
                key=lambda item: item.hotel_id,
            )
            rng = random.Random(
                f"{self._config.random_seed}:{booking.booking_id}:{booking.hotel_id}"
            )
            sampled = rng.sample(others, limit - 1)
            alternatives = [self._alternative(hotel, stats)] + [
                self._alternative(item, stats) for item in sampled
            ]
            chosen_index = 0

        return ChoiceSet(tuple(alternatives), chosen_index)

    def _alternative(self, hotel: Hotel, stats: DestinationStats) -> Alternative:
        features = self._catalog.features_by_hotel.get(hotel.hotel_id, {})
        return Alternative(
            hotel_id=hotel.hotel_id,
            features=tuple(
                features.get(name, 0.0) for name in self._config.feature_names
            ),
            price_percentile=stats.price_percentile(hotel.price_med),
        )

    def _build_prior(
        self,
        destination_type: str,
        pooled: ChoiceEstimate,
        users: Sequence[ChoiceEstimate],
        observations: int,
        cluster_counts: Mapping[str, int],
    ) -> GroupPrior:
        wtp: dict[str, NormalPosterior] = {}
        for name in self._config.feature_names:
            mean = pooled.coefficients.get(name, 0.0)
            variance = self._prior_variance(
                [estimate.coefficients.get(name, 0.0) for estimate in users],
                [estimate.coefficient_vars.get(name, 1.0) for estimate in users],
                pooled.coefficient_vars.get(name, 1.0),
            )
            wtp[name] = NormalPosterior(mean=mean, var=variance)

        alpha_mean = max(0.0, -pooled.price_coefficient)
        alpha_variance = self._prior_variance(
            [max(0.0, -estimate.price_coefficient) for estimate in users],
            [estimate.price_var for estimate in users],
            pooled.price_var,
        )
        total = sum(cluster_counts.values())
        weights = {
            signature: count / total
            for signature, count in sorted(cluster_counts.items())
        } if total else {}
        return GroupPrior(
            destination_type=destination_type,
            wtp=wtp,
            alpha=NormalPosterior(mean=alpha_mean, var=alpha_variance),
            cluster_weights=weights,
            observations=observations,
            feature_names=self._config.feature_names,
        )

    def _prior_variance(
        self,
        values: Sequence[float],
        variances: Sequence[float],
        fallback: float,
    ) -> float:
        if len(values) >= 2:
            between = statistics.variance(values)
            noise = statistics.fmean(variances)
            return max(between - noise, self._config.prior_var_floor)
        if len(values) == 1:
            return max(_positive(variances[0]), self._config.prior_var_floor)
        return max(_positive(fallback), self._config.prior_var_floor)

    def _context_params(
        self,
        user_id: str,
        destination_type: str,
        estimate: ChoiceEstimate,
        prior: GroupPrior,
        cluster_counts: Mapping[str, int],
    ) -> ContextParams:
        wtp = {
            name: _shrink(
                prior.wtp[name],
                estimate.coefficients.get(name, 0.0),
                estimate.coefficient_vars.get(name, 1.0),
            )
            for name in self._config.feature_names
        }
        alpha = _shrink(
            prior.alpha,
            max(0.0, -estimate.price_coefficient),
            estimate.price_var,
        )
        alpha = NormalPosterior(mean=max(0.0, alpha.mean), var=alpha.var)
        return ContextParams(
            user_id=user_id,
            destination_type=destination_type,
            wtp=wtp,
            alpha=alpha,
            cluster_freq={
                signature: int(count)
                for signature, count in sorted(cluster_counts.items())
            },
        )


def _shrink(
    prior: NormalPosterior, observed_mean: float, observed_var: float
) -> NormalPosterior:
    variance = _positive(observed_var)
    precision = prior.precision + 1.0 / variance
    mean = (prior.mean * prior.precision + observed_mean / variance) / precision
    return NormalPosterior(mean=mean, var=1.0 / precision)


def _positive(value: float) -> float:
    return value if math.isfinite(value) and value > 0.0 else 1e-6
