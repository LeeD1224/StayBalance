"""Web 响应整形：只暴露可展示字段，不泄露 token / static params。"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from staybalance.adapters.web.state import AppState
from staybalance.config import EDITABLE_FIELDS
from staybalance.domain.features import FEATURE_NAMES
from staybalance.timeutil import iso_z

_PUBLIC_FIELDS = ("storage", "db_path", *EDITABLE_FIELDS)


def _public_value(value: object) -> Any:
    if isinstance(value, tuple):
        return list(value)
    return value


def provider_available(state: AppState) -> bool:
    settings = state.settings
    if settings.provider == "http":
        return bool(settings.provider_endpoint)
    return bool(
        settings.provider_local_path and os.path.isfile(settings.provider_local_path)
    )


def residual_active(state: AppState) -> bool:
    path = state.settings.residual_model_path
    return bool(path and os.path.isfile(path))


def status_payload(state: AppState) -> dict[str, Any]:
    app = state.app
    return {
        "server_time": iso_z(datetime.utcnow()),
        "storage": state.settings.storage,
        "db_path": state.settings.db_path,
        "provider": {
            "kind": state.settings.provider,
            "available": provider_available(state),
        },
        "residual_model": {
            "path": state.settings.residual_model_path,
            "active": residual_active(state),
        },
        "counts": {
            "hotels": app.store.hotel_count(),
            "bookings": app.store.booking_count(),
            "destinations": len(app.catalog.stats),
            "params": app.store.param_count(),
            "priors": app.store.prior_count(),
        },
    }


def settings_payload(state: AppState) -> dict[str, Any]:
    settings = state.settings
    return {
        "config_path": state.settings_file,
        "values": {
            field: _public_value(getattr(settings, field)) for field in _PUBLIC_FIELDS
        },
        "overrides": {
            key: _public_value(value)
            for key, value in state.overlay.items()
            if key in EDITABLE_FIELDS
        },
        "editable": list(EDITABLE_FIELDS),
        "provider_token_set": bool(settings.provider_token),
        "options": {
            "storage": ["sqlite", "memory"],
            "provider": ["local_json", "http"],
            "features": list(FEATURE_NAMES),
        },
    }
