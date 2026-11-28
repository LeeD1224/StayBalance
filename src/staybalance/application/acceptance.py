"""验收辅助：α 情境漂移诊断。

基线 A/B 对比在 evaluation.OfflineEvaluator.compare；这里只检查参数层是否
出现了业务预期的方向性差异，不替代指标验收。只有个性化后验才参与比较；
收缩回先验的单元不携带个体信号。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from staybalance.application.ports import Store
from staybalance.domain.params import has_personal_signal


@dataclass(frozen=True)
class AlphaObservation:
    user_id: str
    destination_type: str
    alpha: float
    alpha_var: float
    personalized: bool


@dataclass(frozen=True)
class AlphaPair:
    user_id: str
    low_type: str
    high_type: str
    low_alpha: float
    high_alpha: float
    delta: float


@dataclass(frozen=True)
class AlphaDriftReport:
    observations: tuple[AlphaObservation, ...]
    pairs: tuple[AlphaPair, ...]
    users_with_multiple_types: int
    positive_pairs: int
    negative_pairs: int
    zero_pairs: int
    notes: tuple[str, ...]


def alpha_drift_report(
    store: Store,
    type_order: Sequence[str],
    *,
    tolerance: float = 1e-9,
) -> AlphaDriftReport:
    """按用户比较最便宜与最贵目的地类型上的 alpha。

    正 delta 表示高价格类型上的价格敏感度更高，与方案假设一致。
    """
    order = {label: index for index, label in enumerate(type_order)}
    users = sorted({booking.user_id for booking in store.all_bookings()})
    observations: list[AlphaObservation] = []
    pairs: list[AlphaPair] = []
    users_with_multiple_types = 0

    for user_id in users:
        by_type: dict[str, AlphaObservation] = {}
        for params in store.params_for_user(user_id):
            if params.destination_type not in order:
                continue
            prior = store.get_prior(params.destination_type)
            personalized = (
                has_personal_signal(params, prior) if prior is not None else False
            )
            observation = AlphaObservation(
                user_id=user_id,
                destination_type=params.destination_type,
                alpha=params.alpha.mean,
                alpha_var=params.alpha.var,
                personalized=personalized,
            )
            observations.append(observation)
            if personalized:
                by_type[params.destination_type] = observation

        if len(by_type) < 2:
            continue
        users_with_multiple_types += 1
        ordered = sorted(by_type.values(), key=lambda item: order[item.destination_type])
        low = ordered[0]
        high = ordered[-1]
        pairs.append(
            AlphaPair(
                user_id=user_id,
                low_type=low.destination_type,
                high_type=high.destination_type,
                low_alpha=low.alpha,
                high_alpha=high.alpha,
                delta=high.alpha - low.alpha,
            )
        )

    positive = sum(1 for pair in pairs if pair.delta > tolerance)
    negative = sum(1 for pair in pairs if pair.delta < -tolerance)
    zero = len(pairs) - positive - negative
    return AlphaDriftReport(
        observations=tuple(observations),
        pairs=tuple(pairs),
        users_with_multiple_types=users_with_multiple_types,
        positive_pairs=positive,
        negative_pairs=negative,
        zero_pairs=zero,
        notes=(
            "only personalized posteriors participate in pair comparisons",
            "positive delta means higher alpha in the more expensive destination type",
            "descriptive check; the direction still needs real multi-type users",
        ),
    )
