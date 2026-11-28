"""线性 WTP 精排：可解释、参数驱动、无需重训。"""

from __future__ import annotations

from typing import Sequence

from staybalance.application.ports import Candidate, RankContext, RankedItem
from staybalance.domain.scoring import score


class LinearWtpRanker:
    def rank(self, ctx: RankContext, candidates: Sequence[Candidate]) -> list[RankedItem]:
        hotels = {hotel.hotel_id: hotel for hotel in ctx.hotels}
        items: list[RankedItem] = []
        for candidate in candidates:
            hotel = hotels.get(candidate.hotel_id)
            if hotel is None:
                continue
            price_percentile = ctx.stats.price_percentile(hotel.price_med)
            breakdown = score(
                ctx.features_by_hotel.get(hotel.hotel_id, {}),
                ctx.wtp,
                ctx.alpha,
                price_percentile,
            )
            items.append(
                RankedItem(
                    hotel_id=hotel.hotel_id,
                    score=breakdown.total,
                    source=candidate.source,
                    contributions=breakdown.contributions,
                    price_percentile=price_percentile,
                )
            )
        items.sort(key=lambda item: (-item.score, item.hotel_id))
        return items
