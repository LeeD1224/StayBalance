"""目的地目录：一次构建统计量、类型、特征与簇签名。

目录是进程内快照；入库后重建即可。参数键由固定价格切点决定，因此增量
入库不会导致已有用户参数失配。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping, Sequence

from staybalance.domain.destination_typing import (
    DEFAULT_LABELS,
    DEFAULT_PRICE_CUTOFFS,
    UNKNOWN_LABEL,
    assign_type_labels,
    compute_destination_stats,
)
from staybalance.domain.features import build_features, cluster_signature
from staybalance.domain.models import DestinationStats, Hotel


@dataclass(frozen=True)
class Catalog:
    stats: Mapping[str, DestinationStats]
    type_by_destination: Mapping[str, str]
    hotels_by_id: Mapping[str, Hotel]
    hotels_by_destination: Mapping[str, tuple[Hotel, ...]]
    features_by_hotel: Mapping[str, Mapping[str, float]]
    signature_by_hotel: Mapping[str, str]

    @classmethod
    def build(
        cls,
        hotels: Sequence[Hotel],
        *,
        cutoffs: Sequence[float] = DEFAULT_PRICE_CUTOFFS,
        labels: Sequence[str] = DEFAULT_LABELS,
        unknown_label: str = UNKNOWN_LABEL,
    ) -> "Catalog":
        stats = compute_destination_stats(hotels)
        types = assign_type_labels(
            stats, cutoffs=cutoffs, labels=labels, unknown_label=unknown_label
        )

        grouped: dict[str, list[Hotel]] = defaultdict(list)
        features: dict[str, Mapping[str, float]] = {}
        signatures: dict[str, str] = {}
        for hotel in hotels:
            destination_stats = stats.get(hotel.destination_id)
            if destination_stats is None:
                continue
            grouped[hotel.destination_id].append(hotel)
            feature_values = build_features(hotel, destination_stats)
            features[hotel.hotel_id] = feature_values
            signatures[hotel.hotel_id] = cluster_signature(feature_values)

        return cls(
            stats=stats,
            type_by_destination=types,
            hotels_by_id={hotel.hotel_id: hotel for hotel in hotels},
            hotels_by_destination={
                destination_id: tuple(sorted(items, key=lambda h: h.hotel_id))
                for destination_id, items in grouped.items()
            },
            features_by_hotel=features,
            signature_by_hotel=signatures,
        )

    def destination_type(self, destination_id: str) -> str | None:
        return self.type_by_destination.get(destination_id)
