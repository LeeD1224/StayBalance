"""PU 感知的负采样与浅层残差精排。

设计边界：
- 负例只从同目的地（因而同目的地类型）的未预订酒店中抽取。
- 未预订不是确定负例。SCAR 先验下用 ``positive_prior`` 表示未标记样本
  中可能为正的比例；线性分差越高，越可能是“未曝光但会被选中”的隐藏正例，
  负例权重越低。
- 硬负例来自属性相似的未订酒店，弱负例来自其余候选；两者权重不同。
- 残差模型只有一层 tanh 隐层，输出被 ``residual_scale`` 限幅，关闭时不
  改变阶段 1 的任何排序。
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Mapping, Sequence

from staybalance.application.catalog import Catalog
from staybalance.application.ports import (
    BookingRepository,
    ParamsRepository,
    PriorRepository,
    RankContext,
    RankedItem,
)
from staybalance.domain.features import FEATURE_NAMES
from staybalance.domain.models import Booking, Hotel
from staybalance.domain.params import (
    GroupPrior,
    neutral_prior,
    resolve_alpha,
    resolve_wtp,
)
from staybalance.domain.scoring import score
from staybalance.timeutil import as_naive_utc


@dataclass
class ResidualModel:
    feature_names: tuple[str, ...]
    type_labels: tuple[str, ...]
    hidden: int
    residual_scale: float
    input_weights: list[list[float]]
    hidden_bias: list[float]
    output_weights: list[float]
    output_bias: float

    def __post_init__(self) -> None:
        self.feature_names = tuple(self.feature_names)
        self.type_labels = tuple(self.type_labels)
        if self.hidden < 1:
            raise ValueError("hidden must be at least 1")
        if self.residual_scale <= 0.0:
            raise ValueError("residual_scale must be positive")
        expected = self.input_dim
        if len(self.input_weights) != self.hidden or any(
            len(row) != expected for row in self.input_weights
        ):
            raise ValueError("input_weights shape does not match input_dim")
        if len(self.hidden_bias) != self.hidden:
            raise ValueError("hidden_bias shape does not match hidden")
        if len(self.output_weights) != self.hidden:
            raise ValueError("output_weights shape does not match hidden")

    @property
    def input_dim(self) -> int:
        return 2 * len(self.feature_names) + 2 + len(self.type_labels)

    def predict(self, vector: Sequence[float]) -> float:
        if len(vector) != self.input_dim:
            raise ValueError("residual vector width does not match model")
        hidden = self._hidden(vector)
        raw = sum(weight * value for weight, value in zip(self.output_weights, hidden))
        raw += self.output_bias
        return self.residual_scale * math.tanh(raw)

    def _hidden(self, vector: Sequence[float]) -> list[float]:
        result: list[float] = []
        for row, bias in zip(self.input_weights, self.hidden_bias):
            total = bias + sum(weight * value for weight, value in zip(row, vector))
            result.append(math.tanh(total))
        return result


@dataclass(frozen=True)
class ResidualTrainingConfig:
    feature_names: tuple[str, ...] = FEATURE_NAMES
    type_labels: tuple[str, ...] = ()
    hidden: int = 8
    epochs: int = 100
    learning_rate: float = 0.05
    l2: float = 1e-4
    negatives_per_booking: int = 4
    hard_fraction: float = 0.5
    positive_prior: float = 0.3
    temperature: float = 0.5
    residual_scale: float = 0.5
    seed: int = 42

    def __post_init__(self) -> None:
        unknown = set(self.feature_names) - set(FEATURE_NAMES)
        if unknown:
            raise ValueError(f"unknown residual features: {sorted(unknown)}")
        if self.hidden < 1:
            raise ValueError("hidden must be at least 1")
        if self.epochs < 1:
            raise ValueError("epochs must be at least 1")
        if self.learning_rate <= 0.0:
            raise ValueError("learning_rate must be positive")
        if self.l2 < 0.0:
            raise ValueError("l2 must be non-negative")
        if self.negatives_per_booking < 1:
            raise ValueError("negatives_per_booking must be at least 1")
        if not 0.0 <= self.hard_fraction <= 1.0:
            raise ValueError("hard_fraction must be within [0, 1]")
        if not 0.0 < self.positive_prior <= 1.0:
            raise ValueError("positive_prior must be within (0, 1]")
        if self.temperature <= 0.0:
            raise ValueError("temperature must be positive")
        if self.residual_scale <= 0.0:
            raise ValueError("residual_scale must be positive")


@dataclass(frozen=True)
class ResidualTrainingReport:
    cutoff: datetime
    bookings: int
    examples: int
    positives: int
    negatives: int
    hidden: int
    epochs: int
    loss: float
    notes: tuple[str, ...]


@dataclass(frozen=True)
class _TrainingExample:
    vector: tuple[float, ...]
    label: float
    weight: float


class ResidualTrainer:
    def __init__(
        self,
        bookings: BookingRepository,
        params: ParamsRepository,
        priors: PriorRepository,
        catalog: Catalog,
        *,
        config: ResidualTrainingConfig | None = None,
    ) -> None:
        self._bookings = bookings
        self._params = params
        self._priors = priors
        self._catalog = catalog
        self._config = config or ResidualTrainingConfig()

    def train(
        self, cutoff: datetime
    ) -> tuple["ResidualRanker", ResidualTrainingReport]:
        normalized_cutoff = as_naive_utc(cutoff)
        examples, bookings_used = self._examples(normalized_cutoff)
        if not examples:
            raise ValueError("no residual training examples before cutoff")
        model = _init_model(
            self._config.feature_names,
            self._config.type_labels,
            self._config.hidden,
            self._config.seed,
            self._config.residual_scale,
        )
        loss = _fit_model(
            model,
            examples,
            epochs=self._config.epochs,
            learning_rate=self._config.learning_rate,
            l2=self._config.l2,
            seed=self._config.seed,
        )
        positives = sum(1 for example in examples if example.label > 0.5)
        return (
            ResidualRanker(model),
            ResidualTrainingReport(
                cutoff=cutoff,
                bookings=bookings_used,
                examples=len(examples),
                positives=positives,
                negatives=len(examples) - positives,
                hidden=self._config.hidden,
                epochs=self._config.epochs,
                loss=loss,
                notes=(
                    "negatives are same-destination unbooked hotels",
                    "unlabelled negatives are weighted by the PU positive prior and the linear score gap",
                    "this model only adjusts the linear score; omitted adjuster is the exact phase 1 path",
                ),
            ),
        )

    def _examples(
        self, cutoff: datetime
    ) -> tuple[list[_TrainingExample], int]:
        data = list(self._bookings.all_bookings())
        examples: list[_TrainingExample] = []
        bookings_used = 0
        context_cache: dict[tuple[str, str], tuple[Mapping[str, float], float, GroupPrior]] = {}

        for booking in data:
            if booking.cancelled or as_naive_utc(booking.booked_at) >= cutoff:
                continue
            hotel = self._catalog.hotels_by_id.get(booking.hotel_id)
            if hotel is None:
                continue
            stats = self._catalog.stats.get(booking.destination_id)
            destination_type = self._catalog.type_by_destination.get(booking.destination_id)
            if stats is None or destination_type is None:
                continue
            candidates = [
                item
                for item in self._catalog.hotels_by_destination.get(
                    booking.destination_id, ()
                )
                if item.hotel_id != hotel.hotel_id
            ]
            if not candidates:
                continue

            cache_key = (booking.user_id, destination_type)
            if cache_key not in context_cache:
                prior = self._priors.get_prior(destination_type) or neutral_prior(
                    destination_type,
                    feature_names=self._config.feature_names,
                )
                params = self._params.get_params(booking.user_id, destination_type)
                wtp = resolve_wtp(
                    params,
                    prior,
                    feature_names=self._config.feature_names,
                )
                alpha = resolve_alpha(params, prior)
                context_cache[cache_key] = (wtp, alpha, prior)
            wtp, alpha, _ = context_cache[cache_key]

            chosen_features = self._catalog.features_by_hotel.get(hotel.hotel_id, {})
            chosen_percentile = stats.price_percentile(hotel.price_med)
            chosen_score = score(chosen_features, wtp, alpha, chosen_percentile).total
            examples.append(
                _TrainingExample(
                    vector=residual_vector(
                        wtp=wtp,
                        alpha=alpha,
                        features=chosen_features,
                        price_percentile=chosen_percentile,
                        destination_type=destination_type,
                        feature_names=self._config.feature_names,
                        type_labels=self._config.type_labels,
                    ),
                    label=1.0,
                    weight=1.0,
                )
            )
            bookings_used += 1

            similarities = [
                (
                    _cosine(chosen_features, self._catalog.features_by_hotel.get(item.hotel_id, {}), self._config.feature_names),
                    item,
                )
                for item in candidates
            ]
            ranked = sorted(similarities, key=lambda pair: (-pair[0], pair[1].hotel_id))
            count = min(self._config.negatives_per_booking, len(ranked))
            hard_count = min(count, max(0, int(round(count * self._config.hard_fraction))))
            selected = [item for _, item in ranked[:hard_count]]
            remaining = [item for _, item in ranked[hard_count:]]
            if len(selected) < count and remaining:
                rng = random.Random(
                    f"{self._config.seed}:{booking.booking_id}:{booking.hotel_id}"
                )
                selected.extend(
                    rng.sample(remaining, min(count - len(selected), len(remaining)))
                )
            hard_ids = {item.hotel_id for item in selected[:hard_count]}

            for candidate in selected:
                candidate_features = self._catalog.features_by_hotel.get(
                    candidate.hotel_id, {}
                )
                candidate_percentile = stats.price_percentile(candidate.price_med)
                candidate_score = score(
                    candidate_features, wtp, alpha, candidate_percentile
                ).total
                hidden_positive = self._config.positive_prior * _sigmoid(
                    (candidate_score - chosen_score) / self._config.temperature
                )
                base_weight = 1.5 if candidate.hotel_id in hard_ids else 1.0
                weight = base_weight * max(0.05, 1.0 - hidden_positive)
                examples.append(
                    _TrainingExample(
                        vector=residual_vector(
                            wtp=wtp,
                            alpha=alpha,
                            features=candidate_features,
                            price_percentile=candidate_percentile,
                            destination_type=destination_type,
                            feature_names=self._config.feature_names,
                            type_labels=self._config.type_labels,
                        ),
                        label=0.0,
                        weight=weight,
                    )
                )

        return examples, bookings_used


class ResidualRanker:
    """RankAdjuster：只修正线性分数，不改变召回或后端评分契约。"""

    def __init__(self, model: ResidualModel) -> None:
        self.model = model

    def adjust(
        self, ctx: RankContext, ranked: Sequence[RankedItem]
    ) -> list[RankedItem]:
        hotels = {hotel.hotel_id: hotel for hotel in ctx.hotels}
        adjusted: list[RankedItem] = []
        for item in ranked:
            hotel = hotels.get(item.hotel_id)
            if hotel is None:
                adjusted.append(item)
                continue
            residual = self.model.predict(
                residual_vector(
                    wtp=ctx.wtp,
                    alpha=ctx.alpha,
                    features=ctx.features_by_hotel.get(hotel.hotel_id, {}),
                    price_percentile=ctx.stats.price_percentile(hotel.price_med),
                    destination_type=ctx.destination_type,
                    feature_names=self.model.feature_names,
                    type_labels=self.model.type_labels,
                )
            )
            contributions = dict(item.contributions)
            contributions["residual"] = residual
            adjusted.append(
                replace(
                    item,
                    score=item.score + residual,
                    contributions=contributions,
                )
            )
        adjusted.sort(key=lambda item: (-item.score, item.hotel_id))
        return adjusted

    def save(self, path: str | Path) -> None:
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(asdict(self.model), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: str | Path) -> "ResidualRanker":
        try:
            data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
            model = ResidualModel(
                feature_names=tuple(data["feature_names"]),
                type_labels=tuple(data.get("type_labels", ())),
                hidden=int(data["hidden"]),
                residual_scale=float(data["residual_scale"]),
                input_weights=[
                    [float(value) for value in row] for row in data["input_weights"]
                ],
                hidden_bias=[float(value) for value in data["hidden_bias"]],
                output_weights=[float(value) for value in data["output_weights"]],
                output_bias=float(data["output_bias"]),
            )
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"cannot load residual model {path}: {exc}") from exc
        return cls(model)


def residual_vector(
    *,
    wtp: Mapping[str, float],
    alpha: float,
    features: Mapping[str, float],
    price_percentile: float,
    destination_type: str,
    feature_names: Sequence[str],
    type_labels: Sequence[str],
) -> tuple[float, ...]:
    values = [float(wtp.get(name, 0.0)) for name in feature_names]
    values.extend(float(features.get(name, 0.0)) for name in feature_names)
    values.extend((float(alpha), float(price_percentile)))
    values.extend(1.0 if destination_type == label else 0.0 for label in type_labels)
    return tuple(values)


def _init_model(
    feature_names: Sequence[str],
    type_labels: Sequence[str],
    hidden: int,
    seed: int,
    residual_scale: float,
) -> ResidualModel:
    names = tuple(feature_names)
    labels = tuple(type_labels)
    input_dim = 2 * len(names) + 2 + len(labels)
    rng = random.Random(seed)
    limit = 1.0 / math.sqrt(input_dim)
    return ResidualModel(
        feature_names=names,
        type_labels=labels,
        hidden=hidden,
        residual_scale=residual_scale,
        input_weights=[
            [rng.uniform(-limit, limit) for _ in range(input_dim)]
            for _ in range(hidden)
        ],
        hidden_bias=[0.0] * hidden,
        output_weights=[rng.uniform(-limit, limit) for _ in range(hidden)],
        output_bias=0.0,
    )


def _fit_model(
    model: ResidualModel,
    examples: Sequence[_TrainingExample],
    *,
    epochs: int,
    learning_rate: float,
    l2: float,
    seed: int,
) -> float:
    rng = random.Random(seed)
    order = list(range(len(examples)))
    total_weight = sum(example.weight for example in examples)
    losses: list[float] = []

    for _ in range(epochs):
        rng.shuffle(order)
        loss = 0.0
        for index in order:
            example = examples[index]
            vector = example.vector
            hidden = model._hidden(vector)
            raw = model.output_bias + sum(
                weight * value for weight, value in zip(model.output_weights, hidden)
            )
            probability = _sigmoid(raw)
            loss += example.weight * -(
                example.label * math.log(max(probability, 1e-12))
                + (1.0 - example.label) * math.log(max(1.0 - probability, 1e-12))
            )
            gradient_out = example.weight * (probability - example.label)
            output_weights = model.output_weights
            input_weights = model.input_weights
            output_gradients = [
                gradient_out * value for value in hidden
            ]
            hidden_gradients = [
                gradient_out
                * output_weights[j]
                * (1.0 - hidden[j] * hidden[j])
                for j in range(model.hidden)
            ]
            model.output_bias -= learning_rate * gradient_out
            for j in range(model.hidden):
                model.output_weights[j] -= learning_rate * (
                    output_gradients[j] + l2 * output_weights[j]
                )
                model.hidden_bias[j] -= learning_rate * hidden_gradients[j]
                row = input_weights[j]
                for k in range(model.input_dim):
                    row[k] -= learning_rate * (
                        hidden_gradients[j] * vector[k] + l2 * row[k]
                    )
        losses.append(loss / total_weight if total_weight else 0.0)
    return losses[-1] if losses else 0.0


def _sigmoid(value: float) -> float:
    if value >= 0.0:
        return 1.0 / (1.0 + math.exp(-value))
    exponential = math.exp(value)
    return exponential / (1.0 + exponential)


def _cosine(
    left: Mapping[str, float],
    right: Mapping[str, float],
    names: Sequence[str],
) -> float:
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for name in names:
        a = float(left.get(name, 0.0))
        b = float(right.get(name, 0.0))
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)
