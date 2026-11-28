"""共享的 JSON 载荷整形：CLI 与 Web 入站适配器使用同一套字段。

这里只做序列化与展示级截断，不改变任何业务语义。时间统一输出带 ``Z`` 的
UTC ISO 字符串，避免浏览器把 naive 时间当本地时间。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from staybalance.application.acceptance import AlphaDriftReport
from staybalance.application.evaluation import EvaluationComparison, EvaluationReport
from staybalance.application.ingest import IngestReport
from staybalance.application.residual import ResidualTrainingConfig, ResidualTrainingReport
from staybalance.timeutil import iso_z

if TYPE_CHECKING:
    from staybalance.application.estimation import EstimationReport
    from staybalance.application.recommend import RecommendationResult
    from staybalance.bootstrap import App


def catalog_payload(app: "App") -> list[dict[str, Any]]:
    return [
        {
            "destination_id": destination_id,
            "type": app.catalog.type_by_destination.get(destination_id),
            "hotels": stats.hotel_count,
            "median_price": stats.median_price,
            "chain_ratio": round(stats.chain_ratio, 4),
        }
        for destination_id, stats in app.catalog.stats.items()
    ]


def recommend_payload(app: "App", result: "RecommendationResult") -> dict[str, Any]:
    items = []
    for item in result.items:
        hotel = app.catalog.hotels_by_id.get(item.hotel_id)
        reasons = sorted(
            (
                (name, contribution)
                for name, contribution in item.contributions.items()
                if abs(contribution) > 1e-12
            ),
            key=lambda pair: abs(pair[1]),
            reverse=True,
        )[:3]
        items.append(
            {
                "hotel_id": item.hotel_id,
                "name": hotel.name if hotel else "",
                "price": hotel.price_med if hotel else None,
                "price_min": hotel.price_min if hotel else None,
                "price_med": hotel.price_med if hotel else None,
                "price_max": hotel.price_max if hotel else None,
                "star": hotel.star if hotel else None,
                "score": round(item.score, 6),
                "price_percentile": round(item.price_percentile, 4),
                "source": item.source,
                "top_reasons": [
                    [name, round(contribution, 6)] for name, contribution in reasons
                ],
            }
        )
    return {
        "user_id": result.user_id,
        "destination_id": result.destination_id,
        "destination_type": result.destination_type,
        "personalized": result.personalized,
        "candidate_count": result.candidate_count,
        "applied_adjusters": list(result.applied_adjusters),
        "items": items,
    }


def evaluation_payload(report: EvaluationReport) -> dict[str, Any]:
    return {
        "cutoff": iso_z(report.cutoff),
        "k": report.k,
        "cases": report.cases,
        "overall_ndcg": round(report.overall_ndcg, 6),
        "overall_hit": round(report.overall_hit, 6),
        "personalized_cases": report.personalized_cases,
        "buckets": [
            {
                **asdict(bucket),
                "ndcg": round(bucket.ndcg, 6),
                "hit": round(bucket.hit, 6),
            }
            for bucket in report.buckets
        ],
        "notes": list(report.notes),
    }


def estimation_payload(report: "EstimationReport") -> dict[str, Any]:
    return {
        "cutoff": iso_z(report.cutoff),
        "features": list(report.features),
        "bookings": report.bookings,
        "choice_sets": report.choice_sets,
        "groups": report.groups,
        "user_params": report.user_params,
        "personalized": report.personalized,
        "skipped": {
            "missing_hotel": report.skipped_missing_hotel,
            "missing_type": report.skipped_missing_type,
            "destination_mismatch": report.skipped_destination_mismatch,
            "short_choice": report.skipped_short_choice,
        },
        "notes": list(report.notes),
    }


def comparison_payload(comparison: EvaluationComparison) -> dict[str, Any]:
    return {
        "cutoff": iso_z(comparison.cutoff),
        "k": comparison.k,
        "cases": comparison.cases,
        "personalized": evaluation_payload(comparison.personalized),
        "group_prior": evaluation_payload(comparison.group_prior),
        "buckets": [
            {
                "label": bucket.label,
                "cases": bucket.cases,
                "personalized_ndcg": round(bucket.personalized_ndcg, 6),
                "group_prior_ndcg": round(bucket.group_prior_ndcg, 6),
                "delta_ndcg": round(bucket.delta_ndcg, 6),
                "personalized_hit": round(bucket.personalized_hit, 6),
                "group_prior_hit": round(bucket.group_prior_hit, 6),
                "delta_hit": round(bucket.delta_hit, 6),
                "personalized_cases": bucket.personalized_cases,
            }
            for bucket in comparison.buckets
        ],
        "notes": list(comparison.notes),
    }


def alpha_drift_payload(report: AlphaDriftReport) -> dict[str, Any]:
    return {
        "users_with_multiple_types": report.users_with_multiple_types,
        "pairs": len(report.pairs),
        "positive_pairs": report.positive_pairs,
        "negative_pairs": report.negative_pairs,
        "zero_pairs": report.zero_pairs,
        "observations": [
            {
                "user_id": observation.user_id,
                "destination_type": observation.destination_type,
                "alpha": round(observation.alpha, 6),
                "alpha_var": round(observation.alpha_var, 6),
                "personalized": observation.personalized,
            }
            for observation in report.observations
        ],
        "pair_rows": [
            {
                "user_id": pair.user_id,
                "low_type": pair.low_type,
                "high_type": pair.high_type,
                "low_alpha": round(pair.low_alpha, 6),
                "high_alpha": round(pair.high_alpha, 6),
                "delta": round(pair.delta, 6),
            }
            for pair in report.pairs
        ],
        "notes": list(report.notes),
    }


def ingest_payload(report: IngestReport) -> dict[str, Any]:
    return asdict(report)


def residual_payload(
    model: str,
    report: ResidualTrainingReport,
    config: ResidualTrainingConfig,
) -> dict[str, Any]:
    report_payload = asdict(report)
    report_payload["cutoff"] = iso_z(report.cutoff)
    return {"model": model, "report": report_payload, "config": asdict(config)}
