"""通用分页 JSON provider。

供应商差异集中在 FieldMap / HttpProviderConfig / 环境变量，不改核心。
接口按目的地、价格、星级、更新时间筛选，避免一次拉取全区全量。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Mapping

from staybalance.application.ports import HotelPage, HotelQuery
from staybalance.domain.models import Hotel
from staybalance.timeutil import parse_iso


class ProviderError(RuntimeError):
    pass


@dataclass(frozen=True)
class FieldMap:
    items: str = "data.hotels"
    next_cursor: str | None = "data.next_cursor"
    total: str | None = "data.total"
    hotel_id: str = "hotel_id"
    destination_id: str | None = "destination_id"
    name: str = "name"
    price: str | None = "price"
    price_min: str | None = "price_min"
    price_med: str | None = "price_med"
    price_max: str | None = "price_max"
    star: str = "star"
    rating: str = "rating"
    brand: str = "brand"
    free_cancellation: str = "free_cancellation"
    breakfast: str = "breakfast"
    distance_km: str = "distance_km"
    updated_at: str | None = "updated_at"


DEFAULT_PARAM_NAMES: Mapping[str, str] = {
    "page_size": "page_size",
    "cursor": "cursor",
    "price_min": "min_price",
    "price_max": "max_price",
    "stars": "stars",
    "updated_since": "updated_since",
}


@dataclass(frozen=True)
class HttpProviderConfig:
    endpoint: str
    headers: Mapping[str, str] = field(default_factory=dict)
    static_params: Mapping[str, str] = field(default_factory=dict)
    param_names: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_PARAM_NAMES))
    field_map: FieldMap = field(default_factory=FieldMap)
    timeout: float = 15.0
    max_retries: int = 2


def load_field_map(path: str | Path) -> FieldMap:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    allowed = {item.name for item in fields(FieldMap)}
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"unknown field map keys: {sorted(unknown)}")
    return FieldMap(**data)


def _json_path(payload: Any, path: str | None) -> Any:
    if not path:
        return None
    current = payload
    for part in path.split("."):
        if not isinstance(current, Mapping):
            return None
        current = current.get(part)
    return current


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


_TRUE_VALUES = {
    "true",
    "1",
    "yes",
    "y",
    "free",
    "included",
    "free cancellation",
    "free_cancellation",
}
_FALSE_VALUES = {
    "false",
    "0",
    "no",
    "n",
    "paid",
    "not included",
    "excluded",
    "not free",
    "non-refundable",
    "non_refundable",
}


def _to_bool(value: Any) -> bool | None:
    """三态布尔：无法识别的值返回 None（unknown），不能当 false。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    text = str(value).strip().lower()
    if text in _TRUE_VALUES:
        return True
    if text in _FALSE_VALUES:
        return False
    return None


def _to_str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _price_trio(item: Mapping[str, Any], fm: FieldMap) -> tuple[
    float | None, float | None, float | None
]:
    """显式三属性优先；不完整/非法时退回单价格；仍缺失则整体 unknown。"""
    explicit = (
        _to_float(_json_path(item, fm.price_min)),
        _to_float(_json_path(item, fm.price_med)),
        _to_float(_json_path(item, fm.price_max)),
    )
    if (
        all(value is not None for value in explicit)
        and 0 < explicit[0] <= explicit[1] <= explicit[2]
    ):
        return explicit

    fallback = _to_float(_json_path(item, fm.price))
    if fallback is not None and fallback > 0:
        return fallback, fallback, fallback
    return None, None, None


def _hotel_from_item(item: Mapping[str, Any], fm: FieldMap, fallback_destination: str) -> Hotel:
    hotel_id = _to_str(_json_path(item, fm.hotel_id))
    if hotel_id is None:
        raise ProviderError("provider item is missing hotel id")
    destination_id = _to_str(_json_path(item, fm.destination_id)) if fm.destination_id else None
    raw: Any = _json_path(item, fm.updated_at) if fm.updated_at else None
    updated_at = parse_iso(raw) if isinstance(raw, str) and raw else None
    price_min, price_med, price_max = _price_trio(item, fm)
    return Hotel(
        hotel_id=hotel_id,
        destination_id=destination_id or fallback_destination,
        name=_to_str(_json_path(item, fm.name)) or "",
        price_min=price_min,
        price_med=price_med,
        price_max=price_max,
        star=_to_float(_json_path(item, fm.star)),
        rating=_to_float(_json_path(item, fm.rating)),
        brand=_to_str(_json_path(item, fm.brand)),
        free_cancellation=_to_bool(_json_path(item, fm.free_cancellation)),
        breakfast=_to_bool(_json_path(item, fm.breakfast)),
        distance_km=_to_float(_json_path(item, fm.distance_km)),
        raw=dict(item),
        updated_at=updated_at,
    )


class HttpJsonProvider:
    def __init__(self, config: HttpProviderConfig) -> None:
        self._config = config

    def fetch(self, query: HotelQuery) -> HotelPage:
        params = dict(self._config.static_params)
        names = self._config.param_names
        params[names["page_size"]] = str(query.page_size)
        if query.cursor:
            params[names["cursor"]] = query.cursor
        if query.price_min is not None:
            params[names["price_min"]] = f"{query.price_min:g}"
        if query.price_max is not None:
            params[names["price_max"]] = f"{query.price_max:g}"
        if query.stars:
            params[names["stars"]] = ",".join(str(star) for star in query.stars)
        if query.updated_since is not None:
            params[names["updated_since"]] = query.updated_since.isoformat()
        params.update(query.extra)

        separator = "&" if "?" in self._config.endpoint else "?"
        url = f"{self._config.endpoint}{separator}{urllib.parse.urlencode(params)}"
        payload = self._request(url)

        items = _json_path(payload, self._config.field_map.items)
        if not isinstance(items, list):
            raise ProviderError(
                f"provider response has no list at '{self._config.field_map.items}'"
            )
        hotels = tuple(
            _hotel_from_item(item, self._config.field_map, query.destination_id)
            for item in items
            if isinstance(item, Mapping)
        )
        next_cursor = _json_path(payload, self._config.field_map.next_cursor)
        total = _json_path(payload, self._config.field_map.total)
        return HotelPage(
            hotels=hotels,
            next_cursor=str(next_cursor) if next_cursor not in (None, "") else None,
            total=total if isinstance(total, int) else None,
        )

    def _request(self, url: str) -> Any:
        headers = {"Accept": "application/json", **dict(self._config.headers)}
        request = urllib.request.Request(url, headers=headers, method="GET")
        last_error: Exception | None = None
        for attempt in range(self._config.max_retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self._config.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code < 500 and exc.code != 429:
                    raise ProviderError(f"provider HTTP {exc.code}: {exc.reason}") from exc
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
            if attempt < self._config.max_retries:
                time.sleep(0.5 * (2**attempt))
        raise ProviderError(f"provider request failed: {last_error}") from last_error
