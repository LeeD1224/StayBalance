"""环境配置。不引入 dotenv；部署时由 shell/容器注入。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from typing import Mapping

from staybalance.domain.features import FEATURE_NAMES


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


def _env_features(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name)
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
    estimator_features: tuple[str, ...] = FEATURE_NAMES
    estimator_max_alternatives: int | None = 10
    estimator_l2: float = 0.1
    estimator_max_iterations: int = 50
    estimator_tolerance: float = 1e-6
    estimator_min_user_choices: int = 1
    estimator_prior_var_floor: float = 0.01
    estimator_random_seed: int = 42
    residual_model_path: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        cutoffs = tuple(
            float(value)
            for value in _env_tuple("STAYBALANCE_TYPE_PRICE_CUTOFFS", ("150", "300"))
        )
        max_alternatives = _env_int("STAYBALANCE_ESTIMATOR_MAX_ALTERNATIVES", 10)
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
            estimator_features=_env_features(
                "STAYBALANCE_ESTIMATOR_FEATURES", FEATURE_NAMES
            ),
            estimator_max_alternatives=(
                None if max_alternatives == 0 else max_alternatives
            ),
            estimator_l2=_env_float("STAYBALANCE_ESTIMATOR_L2", 0.1),
            estimator_max_iterations=_env_int(
                "STAYBALANCE_ESTIMATOR_MAX_ITERATIONS", 50
            ),
            estimator_tolerance=_env_float("STAYBALANCE_ESTIMATOR_TOLERANCE", 1e-6),
            estimator_min_user_choices=_env_int(
                "STAYBALANCE_ESTIMATOR_MIN_USER_CHOICES", 1
            ),
            estimator_prior_var_floor=_env_float(
                "STAYBALANCE_ESTIMATOR_PRIOR_VAR_FLOOR", 0.01
            ),
            estimator_random_seed=_env_int("STAYBALANCE_ESTIMATOR_SEED", 42),
            residual_model_path=_env("STAYBALANCE_RESIDUAL_MODEL"),
        )


EDITABLE_FIELDS: tuple[str, ...] = (
    "provider",
    "provider_endpoint",
    "provider_local_path",
    "provider_field_map_path",
    "page_size",
    "max_pages",
    "max_hotels",
    "request_timeout",
    "type_price_cutoffs",
    "type_labels",
    "unknown_type_label",
    "min_variance_reduction",
    "estimator_features",
    "estimator_max_alternatives",
    "estimator_l2",
    "estimator_max_iterations",
    "estimator_tolerance",
    "estimator_min_user_choices",
    "estimator_prior_var_floor",
    "estimator_random_seed",
    "residual_model_path",
)
ENV_ONLY_FIELDS: tuple[str, ...] = (
    "storage",
    "db_path",
    "provider_token",
    "provider_static_params",
)
_NULLABLE_TEXT = {
    "provider_endpoint",
    "provider_local_path",
    "provider_field_map_path",
    "residual_model_path",
}
_INT_FIELDS = {
    "page_size",
    "max_pages",
    "max_hotels",
    "estimator_max_iterations",
    "estimator_min_user_choices",
    "estimator_random_seed",
}
_FLOAT_FIELDS = {
    "request_timeout",
    "min_variance_reduction",
    "estimator_l2",
    "estimator_tolerance",
    "estimator_prior_var_floor",
}
_TUPLE_TEXT_FIELDS = {"type_labels", "estimator_features"}


def _settings_path(value: str | None = None) -> str:
    if value:
        return value
    configured = _env("STAYBALANCE_SETTINGS_FILE")
    if configured:
        return configured
    base = os.getenv("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(base, "staybalance", "settings.json")


def settings_file_path(value: str | None = None) -> str:
    """Public path helper for adapters that must display or reload the overlay."""
    return _settings_path(value)


def _as_list(value: object, field_name: str) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, (list, tuple)):
        return [str(part).strip() for part in value if str(part).strip()]
    raise ValueError(f"{field_name} must be a list of strings")


def _coerce_override(field_name: str, value: object) -> object:
    if field_name not in EDITABLE_FIELDS:
        if field_name in ENV_ONLY_FIELDS:
            raise ValueError(f"{field_name} is environment-only")
        raise ValueError(f"unknown settings field: {field_name}")
    if field_name in _NULLABLE_TEXT:
        if value is None:
            return None
        text = str(value).strip()
        return text or None
    if field_name == "provider":
        provider = str(value).strip().lower()
        return provider
    if field_name == "type_price_cutoffs":
        return tuple(float(part) for part in _as_list(value, field_name))
    if field_name in _TUPLE_TEXT_FIELDS:
        return tuple(_as_list(value, field_name))
    if field_name == "estimator_max_alternatives":
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(f"{field_name} must be an integer or null")
        return int(value)
    if field_name in _INT_FIELDS:
        if isinstance(value, bool):
            raise ValueError(f"{field_name} must be an integer")
        return int(value)
    if field_name in _FLOAT_FIELDS:
        if isinstance(value, bool):
            raise ValueError(f"{field_name} must be a number")
        return float(value)
    return str(value).strip()


def read_settings_overlay(path: str | None = None) -> dict[str, object]:
    settings_path = _settings_path(path)
    try:
        with open(settings_path, encoding="utf-8") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"settings overlay must be a JSON object: {settings_path}")
    overlay: dict[str, object] = {}
    for key, value in data.items():
        if key == "version":
            continue
        overlay[key] = _coerce_override(key, value)
    return overlay


def apply_settings_overrides(
    settings: Settings, overrides: Mapping[str, object]
) -> Settings:
    converted = {
        key: _coerce_override(key, value) for key, value in overrides.items()
    }
    return replace(settings, **converted)


def validate_settings(settings: Settings, *, require_provider: bool = True) -> None:
    if settings.storage not in {"sqlite", "memory"}:
        raise ValueError("storage must be sqlite or memory")
    if settings.provider not in {"http", "local_json"}:
        raise ValueError("provider must be http or local_json")
    if settings.storage == "sqlite" and not settings.db_path.strip():
        raise ValueError("db_path must not be empty")
    if settings.provider_endpoint is not None and not settings.provider_endpoint.startswith(
        ("http://", "https://")
    ):
        raise ValueError("provider_endpoint must start with http:// or https://")
    if require_provider:
        if settings.provider == "http" and not settings.provider_endpoint:
            raise ValueError("provider_endpoint is required for provider=http")
        if settings.provider == "local_json" and not settings.provider_local_path:
            raise ValueError("provider_local_path is required for provider=local_json")
    if settings.provider_local_path and not os.path.isfile(settings.provider_local_path):
        raise ValueError(f"provider_local_path does not exist: {settings.provider_local_path}")
    if settings.provider_field_map_path and not os.path.isfile(
        settings.provider_field_map_path
    ):
        raise ValueError(
            "provider_field_map_path does not exist: "
            f"{settings.provider_field_map_path}"
        )
    if settings.residual_model_path and not os.path.isfile(settings.residual_model_path):
        raise ValueError(
            f"residual_model_path does not exist: {settings.residual_model_path}"
        )
    if settings.page_size < 1 or settings.max_pages < 1 or settings.max_hotels < 1:
        raise ValueError("page_size, max_pages and max_hotels must be positive")
    if settings.request_timeout <= 0:
        raise ValueError("request_timeout must be positive")
    cutoffs = settings.type_price_cutoffs
    if not cutoffs or any(
        right <= left for left, right in zip(cutoffs, cutoffs[1:])
    ):
        raise ValueError("type_price_cutoffs must be non-empty and strictly increasing")
    labels = settings.type_labels
    if len(labels) != len(cutoffs) + 1:
        raise ValueError("type_labels must have len(type_price_cutoffs) + 1 entries")
    if any(not label for label in labels) or len(set(labels)) != len(labels):
        raise ValueError("type_labels must be non-empty and unique")
    if settings.unknown_type_label in labels:
        raise ValueError("unknown_type_label must differ from type_labels")
    if not 0 <= settings.min_variance_reduction < 1:
        raise ValueError("min_variance_reduction must be in [0, 1)")
    features = settings.estimator_features
    if not features or len(set(features)) != len(features):
        raise ValueError("estimator_features must be non-empty and unique")
    unknown = set(features) - set(FEATURE_NAMES)
    if unknown:
        raise ValueError(f"unknown estimator_features: {sorted(unknown)}")
    if (
        settings.estimator_max_alternatives is not None
        and settings.estimator_max_alternatives < 2
    ):
        raise ValueError("estimator_max_alternatives must be at least 2 or null")
    if settings.estimator_l2 < 0:
        raise ValueError("estimator_l2 must be non-negative")
    if settings.estimator_max_iterations < 1:
        raise ValueError("estimator_max_iterations must be positive")
    if settings.estimator_tolerance <= 0:
        raise ValueError("estimator_tolerance must be positive")
    if settings.estimator_min_user_choices < 1:
        raise ValueError("estimator_min_user_choices must be positive")
    if settings.estimator_prior_var_floor <= 0:
        raise ValueError("estimator_prior_var_floor must be positive")
    if settings.estimator_random_seed < 0:
        raise ValueError("estimator_random_seed must be non-negative")


def load_settings(path: str | None = None) -> Settings:
    settings_path = _settings_path(path)
    settings = apply_settings_overrides(
        Settings.from_env(), read_settings_overlay(settings_path)
    )
    validate_settings(settings, require_provider=False)
    return settings


def write_settings_overlay(path: str | None, overrides: Mapping[str, object]) -> None:
    settings_path = _settings_path(path)
    normalized = {
        key: _coerce_override(key, value) for key, value in overrides.items()
    }
    parent = os.path.dirname(settings_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    temporary = f"{settings_path}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(normalized, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, settings_path)
