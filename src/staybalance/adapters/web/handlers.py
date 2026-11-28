"""JSON API 路由。所有异常在这里转成稳定的错误形状。"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import datetime
from typing import Any, Mapping
from urllib.parse import parse_qs

from staybalance.adapters.csv_io import read_bookings_text
from staybalance.adapters.payloads import (
    alpha_drift_payload,
    catalog_payload,
    comparison_payload,
    estimation_payload,
    evaluation_payload,
    ingest_payload,
    recommend_payload,
    residual_payload,
)
from staybalance.adapters.web.payloads import settings_payload, status_payload
from staybalance.adapters.web.state import AppState
from staybalance.application.acceptance import alpha_drift_report
from staybalance.application.residual import ResidualTrainer, ResidualTrainingConfig
from staybalance.bootstrap import build_app
from staybalance.config import EDITABLE_FIELDS, ENV_ONLY_FIELDS
from staybalance.timeutil import parse_iso

JSON_LIMIT = 1 << 20
CSV_LIMIT = 10 << 20


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
        line: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.line = line

    def payload(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field:
            error["field"] = self.field
        if self.line:
            error["line"] = self.line
        return {"error": error}


def _field_from_message(message: str) -> str | None:
    for name in sorted(EDITABLE_FIELDS, key=len, reverse=True):
        if name in message:
            return name
    return None


def _json_body(body: bytes) -> dict[str, Any]:
    if len(body) > JSON_LIMIT:
        raise ApiError(413, "payload_too_large", "JSON body exceeds 1 MiB")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ApiError(400, "bad_request", f"body is not UTF-8: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ApiError(400, "bad_request", f"invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ApiError(400, "bad_request", "JSON body must be an object")
    return payload


def _required_text(payload: Mapping[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ApiError(
            400,
            "validation_error",
            f"{name} is required",
            field=name,
        )
    return value.strip()


def _optional_float(payload: Mapping[str, Any], name: str) -> float | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ApiError(
            400, "validation_error", f"{name} must be a number", field=name
        ) from exc
    if not math.isfinite(result):
        raise ApiError(400, "validation_error", f"{name} must be finite", field=name)
    return result


def _optional_int(
    payload: Mapping[str, Any], name: str, *, minimum: int
) -> int | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ApiError(
            400, "validation_error", f"{name} must be an integer", field=name
        ) from exc
    if result < minimum:
        raise ApiError(
            400,
            "validation_error",
            f"{name} must be at least {minimum}",
            field=name,
        )
    return result


def _bool(payload: Mapping[str, Any], name: str, default: bool) -> bool:
    value = payload.get(name, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "y"}:
            return True
        if lowered in {"0", "false", "no", "n"}:
            return False
    raise ApiError(400, "validation_error", f"{name} must be a boolean", field=name)


def _cutoff(payload: Mapping[str, Any]) -> datetime:
    raw = _required_text(payload, "cutoff")
    try:
        return parse_iso(raw)
    except ValueError as exc:
        raise ApiError(
            400,
            "validation_error",
            "cutoff must be ISO-8601, e.g. 2025-06-01T00:00:00Z",
            field="cutoff",
        ) from exc


def _k(payload: Mapping[str, Any], default: int = 10) -> int:
    raw = payload.get("k", default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError(
            400, "validation_error", "k must be an integer", field="k"
        ) from exc
    if not 1 <= value <= 100:
        raise ApiError(
            400, "validation_error", "k must be between 1 and 100", field="k"
        )
    return value


def _q(query: Mapping[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    if not values:
        return None
    text = values[0].strip()
    return text or None


def _estimate_if_needed(state: AppState, cutoff: datetime, estimate: bool) -> tuple[str, ...]:
    if not estimate:
        return ("using existing parameters; caller must ensure pre-cutoff history",)
    state.app.estimator.run(cutoff, replace=True)
    return ("parameters re-estimated from pre-cutoff history",)


def settings_patch(state: AppState, body: bytes) -> dict[str, Any]:
    payload = _json_body(body)
    unknown = set(payload) - {"set", "unset"}
    if unknown:
        raise ApiError(
            400,
            "bad_request",
            f"unknown request fields: {sorted(unknown)}",
        )
    set_values = payload.get("set") or {}
    unset_values = payload.get("unset") or []
    if not isinstance(set_values, dict):
        raise ApiError(400, "bad_request", "set must be an object")
    if not isinstance(unset_values, list) or any(
        not isinstance(item, str) for item in unset_values
    ):
        raise ApiError(400, "bad_request", "unset must be a list of field names")

    overlay = dict(state.overlay)
    for key, value in set_values.items():
        if key in ENV_ONLY_FIELDS:
            raise ApiError(
                400,
                "environment_only",
                f"{key} is environment-only",
                field=key,
            )
        if key not in EDITABLE_FIELDS:
            raise ApiError(
                400,
                "validation_error",
                f"unknown settings field: {key}",
                field=key,
            )
        overlay[key] = value
    for key in unset_values:
        if key in ENV_ONLY_FIELDS:
            raise ApiError(
                400,
                "environment_only",
                f"{key} is environment-only",
                field=key,
            )
        if key not in EDITABLE_FIELDS:
            raise ApiError(
                400,
                "validation_error",
                f"unknown settings field: {key}",
                field=key,
            )
        overlay.pop(key, None)

    try:
        state.update_settings(overlay)
    except (ValueError, OSError) as exc:
        message = str(exc)
        raise ApiError(
            400,
            "validation_error",
            message,
            field=_field_from_message(message),
        ) from exc
    return settings_payload(state)


def dispatch_api(
    method: str,
    path: str,
    query_string: str,
    body: bytes,
    content_type: str,
    state: AppState,
) -> dict[str, Any]:
    path = "/" + path.strip("/")
    query = parse_qs(query_string, keep_blank_values=True)
    allowed: dict[str, str] = {}
    if path == "/status":
        allowed["GET"] = "status"
    elif path == "/catalog":
        allowed["GET"] = "catalog"
    elif path == "/settings":
        allowed["GET"] = "settings"
        allowed["PATCH"] = "settings_patch"
    elif path == "/recommend":
        allowed["GET"] = "recommend"
    elif path == "/estimate":
        allowed["POST"] = "estimate"
    elif path == "/evaluate":
        allowed["POST"] = "evaluate"
    elif path == "/acceptance":
        allowed["POST"] = "acceptance"
    elif path == "/ingest":
        allowed["POST"] = "ingest"
    elif path == "/residual/train":
        allowed["POST"] = "residual_train"
    elif path == "/bookings/import":
        allowed["POST"] = "bookings_import"
    else:
        raise ApiError(404, "not_found", f"unknown API route: {path}")

    action = allowed.get(method)
    if action is None:
        raise ApiError(
            405,
            "method_not_allowed",
            f"{method} is not allowed for {path}",
        )

    if action == "status":
        return status_payload(state)
    if action == "catalog":
        return {"items": catalog_payload(state.app)}
    if action == "settings":
        return settings_payload(state)
    if action == "settings_patch":
        return settings_patch(state, body)
    if action == "recommend":
        user_id = _q(query, "user_id")
        destination_id = _q(query, "destination_id")
        if not user_id:
            raise ApiError(
                400, "validation_error", "user_id is required", field="user_id"
            )
        if not destination_id:
            raise ApiError(
                400,
                "validation_error",
                "destination_id is required",
                field="destination_id",
            )
        try:
            k = int(_q(query, "k") or 10)
        except ValueError as exc:
            raise ApiError(
                400, "validation_error", "k must be an integer", field="k"
            ) from exc
        if not 1 <= k <= 100:
            raise ApiError(
                400, "validation_error", "k must be between 1 and 100", field="k"
            )
        result = state.app.recommender.recommend(
            user_id, destination_id, state.app.catalog, k=k
        )
        return recommend_payload(state.app, result)

    if action == "estimate":
        payload = _json_body(body)
        report = state.app.estimator.run(
            _cutoff(payload), replace=_bool(payload, "replace", True)
        )
        return estimation_payload(report)

    if action in {"evaluate", "acceptance"}:
        payload = _json_body(body)
        cutoff = _cutoff(payload)
        k = _k(payload)
        notes = _estimate_if_needed(state, cutoff, _bool(payload, "estimate", True))
        if action == "evaluate":
            return evaluation_payload(
                state.app.evaluator.run(cutoff, k=k, extra_notes=notes)
            )
        comparison = state.app.evaluator.compare(cutoff, k=k, extra_notes=notes)
        drift = alpha_drift_report(state.app.store, state.settings.type_labels)
        return {
            "comparison": comparison_payload(comparison),
            "alpha_drift": alpha_drift_payload(drift),
        }

    if action == "ingest":
        payload = _json_body(body)
        destination_id = _required_text(payload, "destination_id")
        price_min = _optional_float(payload, "price_min")
        price_max = _optional_float(payload, "price_max")
        if price_min is not None and price_max is not None and price_min > price_max:
            raise ApiError(
                400,
                "validation_error",
                "price_min must not exceed price_max",
                field="price_min",
            )
        stars_raw = payload.get("stars") or []
        if isinstance(stars_raw, str):
            try:
                stars = tuple(
                    int(part) for part in stars_raw.split(",") if part.strip()
                )
            except ValueError as exc:
                raise ApiError(
                    400,
                    "validation_error",
                    "stars must be comma-separated integers",
                    field="stars",
                ) from exc
        elif isinstance(stars_raw, list):
            try:
                stars = tuple(int(part) for part in stars_raw)
            except (TypeError, ValueError) as exc:
                raise ApiError(
                    400,
                    "validation_error",
                    "stars must be a list of integers",
                    field="stars",
                ) from exc
        else:
            raise ApiError(
                400, "validation_error", "stars must be a list or CSV string", field="stars"
            )
        if any(star < 1 or star > 5 for star in stars):
            raise ApiError(
                400, "validation_error", "stars must be between 1 and 5", field="stars"
            )
        updated_since = (
            parse_iso(_required_text(payload, "updated_since"))
            if payload.get("updated_since")
            else None
        )
        provider_file = payload.get("provider_file")
        if provider_file is not None and not isinstance(provider_file, str):
            raise ApiError(
                400, "validation_error", "provider_file must be a path", field="provider_file"
            )
        provider_file = provider_file.strip() if provider_file else None
        ingest_settings = state.settings
        if provider_file:
            ingest_settings = replace(
                ingest_settings,
                provider="local_json",
                provider_local_path=provider_file,
            )
        try:
            ingest_app = build_app(
                ingest_settings, with_provider=True, store=state.store
            )
        except (ValueError, OSError) as exc:
            raise ApiError(400, "provider_error", str(exc)) from exc
        assert ingest_app.ingestion is not None
        try:
            report = ingest_app.ingestion.ingest(
                destination_id,
                price_min=price_min,
                price_max=price_max,
                stars=stars,
                updated_since=updated_since,
                resume=_bool(payload, "resume", True),
                max_pages=_optional_int(payload, "max_pages", minimum=1),
                max_hotels=_optional_int(payload, "max_hotels", minimum=1),
            )
        except (ValueError, OSError, RuntimeError) as exc:
            raise ApiError(502, "provider_error", str(exc)) from exc
        state.rebuild()
        return ingest_payload(report)

    if action == "residual_train":
        payload = _json_body(body)
        cutoff = _cutoff(payload)
        output = _required_text(payload, "output")
        if _bool(payload, "estimate", True):
            state.app.estimator.run(cutoff, replace=True)
        settings = state.settings
        config = ResidualTrainingConfig(
            feature_names=settings.estimator_features,
            type_labels=settings.type_labels,
            hidden=_optional_int(payload, "hidden", minimum=1) or 8,
            epochs=_optional_int(payload, "epochs", minimum=1) or 100,
            learning_rate=_optional_float(payload, "learning_rate") or 0.05,
            negatives_per_booking=(
                _optional_int(payload, "negatives", minimum=1) or 4
            ),
            seed=_optional_int(payload, "seed", minimum=0)
            if payload.get("seed") is not None
            else 42,
        )
        trainer = ResidualTrainer(
            state.store,
            state.store,
            state.store,
            state.app.catalog,
            config=config,
        )
        try:
            ranker, report = trainer.train(cutoff)
            ranker.save(output)
        except (ValueError, OSError) as exc:
            raise ApiError(400, "validation_error", str(exc)) from exc
        return residual_payload(output, report, config)

    if action == "bookings_import":
        if len(body) > CSV_LIMIT:
            raise ApiError(413, "payload_too_large", "CSV body exceeds 10 MiB")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type not in {"text/csv", "text/plain", "application/csv"}:
            raise ApiError(
                415,
                "unsupported_media_type",
                "bookings import expects text/csv",
            )
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ApiError(400, "bad_request", f"CSV body is not UTF-8: {exc}") from exc
        try:
            bookings = read_bookings_text(text)
        except ValueError as exc:
            message = str(exc)
            line = None
            marker = "line "
            if marker in message:
                try:
                    line = int(message.split(marker, 1)[1].split(":", 1)[0])
                except ValueError:
                    line = None
            raise ApiError(400, "validation_error", message, line=line) from exc
        imported = state.store.upsert_bookings(bookings)
        state.rebuild()
        return {"imported": imported, "total": state.store.booking_count()}

    raise ApiError(404, "not_found", f"unknown API route: {path}")
