"""本地 JSON provider：离线演练与契约测试，不承担全量数据职责。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from staybalance.adapters.providers.http_json import _hotel_from_item, FieldMap
from staybalance.application.ports import HotelPage, HotelQuery
from staybalance.timeutil import as_naive_utc


class LocalJsonProvider:
    def __init__(self, path: str | Path, field_map: FieldMap | None = None) -> None:
        self._path = Path(path)
        self._field_map = field_map or FieldMap(
            items="items",
            next_cursor=None,
            total=None,
        )

    def fetch(self, query: HotelQuery) -> HotelPage:
        payload: Any = json.loads(self._path.read_text(encoding="utf-8"))
        items = payload.get("items", payload) if isinstance(payload, Mapping) else payload
        if not isinstance(items, list):
            raise ValueError(f"expected a hotel list in {self._path}")

        hotels = [
            _hotel_from_item(item, self._field_map, query.destination_id)
            for item in items
            if isinstance(item, Mapping)
        ]
        hotels = [hotel for hotel in hotels if hotel.destination_id == query.destination_id]
        if query.price_min is not None:
            hotels = [
                h
                for h in hotels
                if h.price_med is not None and h.price_med >= query.price_min
            ]
        if query.price_max is not None:
            hotels = [
                h
                for h in hotels
                if h.price_med is not None and h.price_med <= query.price_max
            ]
        if query.stars:
            wanted = set(query.stars)
            hotels = [h for h in hotels if h.star is not None and int(round(h.star)) in wanted]
        if query.updated_since is not None:
            cutoff = as_naive_utc(query.updated_since)
            hotels = [h for h in hotels if h.updated_at is None or h.updated_at >= cutoff]
        hotels.sort(key=lambda h: h.hotel_id)

        start = int(query.cursor or 0)
        page = hotels[start : start + query.page_size]
        next_cursor = (
            str(start + len(page)) if start + len(page) < len(hotels) else None
        )
        return HotelPage(hotels=tuple(page), next_cursor=next_cursor, total=len(hotels))
