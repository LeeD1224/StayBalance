"""环境配置。不引入 dotenv；部署时由 shell/容器注入。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Mapping


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw is not None else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw is not None else default


def _env_tuple(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = _env(name)
    if raw is None:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _env_mapping(name: str) -> Mapping[str, str]:
    raw = _env(name)
    if raw is None:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{name} must be a JSON object")
    return {str(key): str(value) for key, value in data.items()}


@dataclass(frozen=True)
class Settings:
    db_path: str = "staybalance.db"
    storage: str = "sqlite"
    provider: str = "http"
    provider_endpoint: str | None = None
    provider_token: str | None = None
    provider_local_path: str | None = None
    provider_field_map_path: str | None = None
    provider_static_params: Mapping[str, str] = field(default_factory=dict)
    page_size: int = 100
    max_pages: int = 50
    max_hotels: int = 10_000
    request_timeout: float = 15.0
    type_price_cutoffs: tuple[float, ...] = (150.0, 300.0)
    type_labels: tuple[str, ...] = ("tier_low", "tier_mid", "tier_high")
    unknown_type_label: str = "tier_unknown"
    min_variance_reduction: float = 0.1

    @classmethod
    def from_env(cls) -> "Settings":
        cutoffs = tuple(
            float(value)
            for value in _env_tuple("STAYBALANCE_TYPE_PRICE_CUTOFFS", ("150", "300"))
        )
        return cls(
            db_path=_env("STAYBALANCE_DB", "staybalance.db") or "staybalance.db",
            storage=(_env("STAYBALANCE_STORAGE", "sqlite") or "sqlite").lower(),
            provider=(_env("STAYBALANCE_PROVIDER", "http") or "http").lower(),
            provider_endpoint=_env("STAYBALANCE_PROVIDER_ENDPOINT"),
            provider_token=_env("STAYBALANCE_PROVIDER_TOKEN"),
            provider_local_path=_env("STAYBALANCE_PROVIDER_LOCAL_PATH"),
            provider_field_map_path=_env("STAYBALANCE_PROVIDER_FIELD_MAP"),
            provider_static_params=_env_mapping("STAYBALANCE_PROVIDER_STATIC_PARAMS"),
            page_size=_env_int("STAYBALANCE_PAGE_SIZE", 100),
            max_pages=_env_int("STAYBALANCE_MAX_PAGES", 50),
            max_hotels=_env_int("STAYBALANCE_MAX_HOTELS", 10_000),
            request_timeout=_env_float("STAYBALANCE_REQUEST_TIMEOUT", 15.0),
            type_price_cutoffs=cutoffs,
            type_labels=_env_tuple(
                "STAYBALANCE_TYPE_LABELS", ("tier_low", "tier_mid", "tier_high")
            ),
            unknown_type_label=_env("STAYBALANCE_UNKNOWN_TYPE_LABEL", "tier_unknown")
            or "tier_unknown",
            min_variance_reduction=_env_float("STAYBALANCE_MIN_VARIANCE_REDUCTION", 0.1),
        )
