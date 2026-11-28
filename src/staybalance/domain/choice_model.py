"""条件 logit（McFadden 离散选择）的纯 Python 实现。

每次预订是一个选择集：已订酒店 vs 同目的地未订酒店。效用

    U_j = sum_k beta_k * x_jk + gamma * price_percentile_j + noise

通过带 L2 的极大似然估计 beta（属性级 WTP）和 gamma（价格系数，
alpha = -gamma）。没有第三方依赖，便于离线批处理与后续替换。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class Alternative:
    hotel_id: str
    features: tuple[float, ...]
    price_percentile: float

    def __post_init__(self) -> None:
        if not 0.0 <= self.price_percentile <= 1.0:
            raise ValueError("price_percentile must be within [0, 1]")


@dataclass(frozen=True)
class ChoiceSet:
    alternatives: tuple[Alternative, ...]
    chosen_index: int = 0

    def __post_init__(self) -> None:
        if len(self.alternatives) < 2:
            raise ValueError("a choice set needs at least two alternatives")
        if not 0 <= self.chosen_index < len(self.alternatives):
            raise ValueError("chosen_index is outside alternatives")
        width = len(self.alternatives[0].features)
        if any(len(alt.features) != width for alt in self.alternatives):
            raise ValueError("all alternatives must have the same feature width")


@dataclass(frozen=True)
class ChoiceEstimate:
    feature_names: tuple[str, ...]
    coefficients: Mapping[str, float]
    coefficient_vars: Mapping[str, float]
    price_coefficient: float
    price_var: float
    log_likelihood: float
    iterations: int
    converged: bool
    choice_sets: int


class ConditionalLogitModel:
    """Pooled conditional logit with ridge-regularized Newton updates."""

    def __init__(
        self,
        feature_names: Sequence[str],
        *,
        l2: float = 0.1,
        max_iterations: int = 50,
        tolerance: float = 1e-6,
        ridge: float = 1e-9,
    ) -> None:
        if l2 < 0.0:
            raise ValueError("l2 must be non-negative")
        if max_iterations < 1:
            raise ValueError("max_iterations must be at least 1")
        if tolerance <= 0.0:
            raise ValueError("tolerance must be positive")
        if ridge <= 0.0:
            raise ValueError("ridge must be positive")
        self.feature_names = tuple(feature_names)
        self.l2 = l2
        self.max_iterations = max_iterations
        self.tolerance = tolerance
        self.ridge = ridge

    def fit(self, choice_sets: Sequence[ChoiceSet]) -> ChoiceEstimate:
        sets = tuple(choice_sets)
        if not sets:
            raise ValueError("cannot fit without choice sets")
        width = len(self.feature_names)
        for choice_set in sets:
            for alt in choice_set.alternatives:
                if len(alt.features) != width:
                    raise ValueError("alternative feature width does not match feature_names")

        dimensions = width + 1
        theta = [0.0] * dimensions
        converged = False
        iterations = 0

        for iterations in range(1, self.max_iterations + 1):
            log_likelihood, gradient, hessian = self._evaluate(theta, sets)
            penalized_gradient = [
                gradient[i] - self.l2 * theta[i] for i in range(dimensions)
            ]
            if max(abs(value) for value in penalized_gradient) <= self.tolerance:
                converged = True
                break

            system = self._system(hessian)
            step = _solve(system, penalized_gradient)
            if step is None:
                break
            if max(abs(value) for value in step) <= self.tolerance:
                converged = True
                break

            current = log_likelihood - 0.5 * self.l2 * _dot(theta, theta)
            armijo_slope = _dot(penalized_gradient, step)
            scale = 1.0
            candidate: list[float] | None = None
            for _ in range(30):
                trial = [theta[i] + scale * step[i] for i in range(dimensions)]
                trial_likelihood = self._mean_log_likelihood(trial, sets)
                trial_objective = trial_likelihood - 0.5 * self.l2 * _dot(trial, trial)
                if trial_objective >= current + 1e-4 * scale * armijo_slope:
                    candidate = trial
                    break
                scale *= 0.5
            if candidate is None:
                break
            theta = candidate

        log_likelihood, gradient, hessian = self._evaluate(theta, sets)
        final_gradient = [gradient[i] - self.l2 * theta[i] for i in range(dimensions)]
        if max(abs(value) for value in final_gradient) <= self.tolerance:
            converged = True

        covariance = _inverse(self._system(hessian))
        diagonal = (
            [covariance[i][i] for i in range(dimensions)]
            if covariance is not None
            else [1.0 / self.ridge] * dimensions
        )

        coefficients = {
            name: theta[i] for i, name in enumerate(self.feature_names)
        }
        coefficient_vars = {
            name: _positive(diagonal[i], self.ridge)
            for i, name in enumerate(self.feature_names)
        }
        return ChoiceEstimate(
            feature_names=self.feature_names,
            coefficients=coefficients,
            coefficient_vars=coefficient_vars,
            price_coefficient=theta[-1],
            price_var=_positive(diagonal[-1], self.ridge),
            log_likelihood=log_likelihood,
            iterations=iterations,
            converged=converged,
            choice_sets=len(sets),
        )

    def _system(self, hessian: Sequence[Sequence[float]]) -> list[list[float]]:
        dimensions = len(hessian)
        return [
            [
                -hessian[i][j]
                + (self.l2 + self.ridge if i == j else 0.0)
                for j in range(dimensions)
            ]
            for i in range(dimensions)
        ]

    def _mean_log_likelihood(
        self, theta: Sequence[float], sets: Sequence[ChoiceSet]
    ) -> float:
        total = 0.0
        for choice_set in sets:
            utilities = [
                _dot(theta, list(alt.features) + [alt.price_percentile])
                for alt in choice_set.alternatives
            ]
            total += _chosen_log_probability(utilities, choice_set.chosen_index)
        return total / len(sets)

    def _evaluate(
        self, theta: Sequence[float], sets: Sequence[ChoiceSet]
    ) -> tuple[float, list[float], list[list[float]]]:
        dimensions = len(theta)
        gradient = [0.0] * dimensions
        hessian = [[0.0] * dimensions for _ in range(dimensions)]
        total_likelihood = 0.0

        for choice_set in sets:
            vectors = [
                list(alt.features) + [alt.price_percentile]
                for alt in choice_set.alternatives
            ]
            utilities = [_dot(theta, vector) for vector in vectors]
            probabilities = _softmax(utilities)
            chosen = vectors[choice_set.chosen_index]
            total_likelihood += _chosen_log_probability(
                utilities, choice_set.chosen_index
            )

            expected = [
                sum(probabilities[j] * vectors[j][k] for j in range(len(vectors)))
                for k in range(dimensions)
            ]
            for k in range(dimensions):
                gradient[k] += chosen[k] - expected[k]

            for a in range(dimensions):
                for b in range(a, dimensions):
                    second = sum(
                        probabilities[j] * vectors[j][a] * vectors[j][b]
                        for j in range(len(vectors))
                    )
                    value = -(second - expected[a] * expected[b])
                    hessian[a][b] += value
                    if a != b:
                        hessian[b][a] += value

        count = len(sets)
        return (
            total_likelihood / count,
            [value / count for value in gradient],
            [[value / count for value in row] for row in hessian],
        )


def _softmax(utilities: Sequence[float]) -> list[float]:
    maximum = max(utilities)
    exponentials = [math.exp(value - maximum) for value in utilities]
    total = sum(exponentials)
    return [value / total for value in exponentials]


def _chosen_log_probability(utilities: Sequence[float], chosen_index: int) -> float:
    maximum = max(utilities)
    total = sum(math.exp(value - maximum) for value in utilities)
    return utilities[chosen_index] - (maximum + math.log(total))


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def _positive(value: float, floor: float) -> float:
    return value if math.isfinite(value) and value > floor else floor


def _solve(matrix: Sequence[Sequence[float]], rhs: Sequence[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting."""
    n = len(matrix)
    augmented = [list(matrix[i]) + [rhs[i]] for i in range(n)]
    for column in range(n):
        pivot = max(range(column, n), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            return None
        if pivot != column:
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        for row in range(column + 1, n):
            factor = augmented[row][column] / divisor
            if factor == 0.0:
                continue
            for k in range(column, n + 1):
                augmented[row][k] -= factor * augmented[column][k]

    solution = [0.0] * n
    for row in range(n - 1, -1, -1):
        value = augmented[row][n]
        for k in range(row + 1, n):
            value -= augmented[row][k] * solution[k]
        solution[row] = value / augmented[row][row]
    return solution


def _inverse(matrix: Sequence[Sequence[float]]) -> list[list[float]] | None:
    n = len(matrix)
    inverse: list[list[float]] = []
    for column in range(n):
        basis = [1.0 if i == column else 0.0 for i in range(n)]
        solution = _solve(matrix, basis)
        if solution is None:
            return None
        inverse.append(solution)
    return [
        [inverse[column][row] for column in range(n)] for row in range(n)
    ]
