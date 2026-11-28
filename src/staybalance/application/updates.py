"""预订触发的参数增量更新。

估计器离线产出 PreferenceObservation（WTP/α 观测 + 噪声方差），这里只做
用户 × 目的地类型单元的后验更新与簇计数。检索和精排骨干不重训。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping

from staybalance.application.ports import ParamsRepository, PriorRepository
from staybalance.domain.params import (
    ContextParams,
    NormalPosterior,
    neutral_prior,
)


@dataclass(frozen=True)
class PreferenceObservation:
    user_id: str
    destination_type: str
    wtp: Mapping[str, float] = field(default_factory=dict)
    wtp_noise_var: float = 1.0
    alpha: float | None = None
    alpha_noise_var: float = 1.0
    cluster_signature: str | None = None
    observed_at: datetime | None = None


class PreferenceUpdateService:
    def __init__(
        self,
        params_repo: ParamsRepository,
        prior_repo: PriorRepository,
    ) -> None:
        self._params = params_repo
        self._priors = prior_repo

    def apply(self, observation: PreferenceObservation) -> ContextParams:
        prior = self._priors.get_prior(observation.destination_type) or neutral_prior(
            observation.destination_type
        )
        current = self._params.get_params(
            observation.user_id, observation.destination_type
        )
        if current is None:
            current = ContextParams(
                user_id=observation.user_id,
                destination_type=observation.destination_type,
                wtp=dict(prior.wtp),
                alpha=prior.alpha,
                cluster_freq={},
            )

        wtp = dict(current.wtp)
        for name, value in observation.wtp.items():
            base = wtp.get(
                name, prior.wtp.get(name, NormalPosterior(mean=0.0, var=0.25))
            )
            wtp[name] = base.observe(value, observation.wtp_noise_var)

        alpha = current.alpha
        if observation.alpha is not None:
            alpha = alpha.observe(observation.alpha, observation.alpha_noise_var)

        cluster_freq = dict(current.cluster_freq)
        if observation.cluster_signature:
            cluster_freq[observation.cluster_signature] = (
                cluster_freq.get(observation.cluster_signature, 0) + 1
            )

        updated = ContextParams(
            user_id=current.user_id,
            destination_type=current.destination_type,
            wtp=wtp,
            alpha=alpha,
            cluster_freq=cluster_freq,
        )
        self._params.put_params(updated)
        return updated
