"""用户 × 目的地类型的参数容器与分层收缩原语。

批量估计器在 application.estimation 直接写入这类参数；在线单条预订
通过 PreferenceObservation 调用 application.updates 做共轭更新。
本层只保证：正态共轭更新、稀疏时回退群体先验、簇频次计数。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Mapping, Sequence

from .features import FEATURE_NAMES


@dataclass(frozen=True)
class NormalPosterior:
    mean: float
    var: float

    def __post_init__(self) -> None:
        if self.var <= 0.0:
            raise ValueError("variance must be positive")

    @property
    def precision(self) -> float:
        return 1.0 / self.var

    def observe(self, value: float, noise_var: float) -> "NormalPosterior":
        if noise_var <= 0.0:
            raise ValueError("noise_var must be positive")
        precision = self.precision + 1.0 / noise_var
        mean = (self.mean * self.precision + value / noise_var) / precision
        return NormalPosterior(mean=mean, var=1.0 / precision)

    def observe_many(self, values: Sequence[float], noise_var: float) -> "NormalPosterior":
        posterior = self
        for value in values:
            posterior = posterior.observe(value, noise_var)
        return posterior


@dataclass(frozen=True)
class GroupPrior:
    destination_type: str
    wtp: Mapping[str, NormalPosterior]
    alpha: NormalPosterior
    cluster_weights: Mapping[str, float]
    observations: int = 0
    feature_names: tuple[str, ...] = FEATURE_NAMES


@dataclass(frozen=True)
class ContextParams:
    user_id: str
    destination_type: str
    wtp: Mapping[str, NormalPosterior]
    alpha: NormalPosterior
    cluster_freq: Mapping[str, int]

    def with_cluster(self, signature: str, count: int = 1) -> "ContextParams":
        freq = dict(self.cluster_freq)
        freq[signature] = freq.get(signature, 0) + count
        return replace(self, cluster_freq=freq)


def neutral_prior(
    destination_type: str,
    *,
    feature_names: Sequence[str] = FEATURE_NAMES,
    wtp_sd: float = 0.5,
    alpha_mean: float = 0.3,
    alpha_sd: float = 0.5,
) -> GroupPrior:
    """退化先验，仅用于群体估计尚未接入时的管线自检。

    alpha_mean=0.3 表示弱“偏好更低价格”；一旦群体先验入库即被替换。
    """
    wtp = {name: NormalPosterior(mean=0.0, var=wtp_sd**2) for name in feature_names}
    return GroupPrior(
        destination_type=destination_type,
        wtp=wtp,
        alpha=NormalPosterior(mean=alpha_mean, var=alpha_sd**2),
        cluster_weights={},
        feature_names=tuple(feature_names),
    )


def is_informative(
    prior: NormalPosterior,
    posterior: NormalPosterior | None,
    min_variance_reduction: float = 0.1,
) -> bool:
    """后验方差相对先验下降不足阈值时，个性化没有信息增益。"""
    if posterior is None:
        return False
    return posterior.var <= prior.var * (1.0 - min_variance_reduction)


def resolve_wtp(
    params: ContextParams | None,
    prior: GroupPrior,
    *,
    feature_names: Sequence[str] = FEATURE_NAMES,
    min_variance_reduction: float = 0.1,
) -> dict[str, float]:
    resolved: dict[str, float] = {}
    for name in feature_names:
        base = prior.wtp.get(name, NormalPosterior(mean=0.0, var=0.25))
        posterior = params.wtp.get(name) if params is not None else None
        resolved[name] = (
            posterior.mean
            if is_informative(base, posterior, min_variance_reduction)
            else base.mean
        )
    return resolved


def resolve_alpha(
    params: ContextParams | None,
    prior: GroupPrior,
    *,
    min_variance_reduction: float = 0.1,
) -> float:
    posterior = params.alpha if params is not None else None
    return (
        posterior.mean
        if is_informative(prior.alpha, posterior, min_variance_reduction)
        else prior.alpha.mean
    )


def has_personal_signal(
    params: ContextParams | None,
    prior: GroupPrior,
    *,
    min_variance_reduction: float = 0.1,
) -> bool:
    if params is None:
        return False
    if is_informative(prior.alpha, params.alpha, min_variance_reduction):
        return True
    return any(
        is_informative(
            prior.wtp.get(name, NormalPosterior(mean=0.0, var=0.25)),
            posterior,
            min_variance_reduction,
        )
        for name, posterior in params.wtp.items()
    )
