"""分页、可续传、带预算的酒店入库。

区域数据不可能一次拉全：按目的地/筛选条件分窗拉取，checkpoint 保存游标，
max_pages/max_hotels 控制单次成本，upsert 保证重复拉取幂等。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from staybalance.application.ports import (
    CheckpointStore,
    HotelProvider,
    HotelQuery,
    HotelRepository,
)


@dataclass(frozen=True)
class IngestReport:
    pages: int
    fetched: int
    upserted: int
    exhausted: bool
    next_cursor: str | None


class HotelIngestionService:
    def __init__(
        self,
        provider: HotelProvider,
        repository: HotelRepository,
        checkpoints: CheckpointStore | None = None,
        *,
        page_size: int = 100,
        max_pages: int = 50,
        max_hotels: int = 10_000,
    ) -> None:
        self._provider = provider
        self._repository = repository
        self._checkpoints = checkpoints
        self._page_size = page_size
        self._max_pages = max_pages
        self._max_hotels = max_hotels

    @staticmethod
    def _checkpoint_key(
        destination_id: str,
        price_min: float | None,
        price_max: float | None,
        stars: tuple[int, ...],
        updated_since: datetime | None,
    ) -> str:
        """Include filters so one query's cursor is never replayed for another."""
        parts = [destination_id]
        if price_min is not None:
            parts.append(f"min={price_min}")
        if price_max is not None:
            parts.append(f"max={price_max}")
        if stars:
            parts.append("stars=" + ",".join(str(star) for star in sorted(set(stars))))
        if updated_since is not None:
            parts.append(f"since={updated_since.isoformat()}")
        return "hotels:" + ":".join(parts)

    def ingest(
        self,
        destination_id: str,
        *,
        price_min: float | None = None,
        price_max: float | None = None,
        stars: tuple[int, ...] = (),
        updated_since: datetime | None = None,
        resume: bool = True,
        max_pages: int | None = None,
        max_hotels: int | None = None,
    ) -> IngestReport:
        checkpoint_key = self._checkpoint_key(
            destination_id, price_min, price_max, stars, updated_since
        )
        cursor = (
            self._checkpoints.get_checkpoint(checkpoint_key)
            if resume and self._checkpoints is not None
            else None
        ) or None

        page_budget = max_pages if max_pages is not None else self._max_pages
        hotel_budget = max_hotels if max_hotels is not None else self._max_hotels

        pages = 0
        fetched = 0
        upserted = 0
        seen_cursors: set[str] = set()

        while pages < page_budget and fetched < hotel_budget:
            page = self._provider.fetch(
                HotelQuery(
                    destination_id=destination_id,
                    page_size=self._page_size,
                    cursor=cursor,
                    price_min=price_min,
                    price_max=price_max,
                    stars=stars,
                    updated_since=updated_since,
                )
            )
            pages += 1
            fetched += len(page.hotels)
            if page.hotels:
                upserted += self._repository.upsert_hotels(page.hotels)

            cursor = page.next_cursor
            if self._checkpoints is not None:
                self._checkpoints.put_checkpoint(checkpoint_key, cursor or "")

            if not cursor:
                return IngestReport(pages, fetched, upserted, True, None)
            if cursor in seen_cursors or not page.hotels:
                break
            seen_cursors.add(cursor)

        return IngestReport(pages, fetched, upserted, False, cursor)
