"""时间归一：适配器边界统一为 UTC naive，避免混用 aware/naive 导致比较异常。"""

from __future__ import annotations

from datetime import datetime, timezone


def as_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return as_naive_utc(datetime.fromisoformat(text))


def iso_z(value: datetime) -> str:
    """UTC naive -> ISO-8601 with explicit Z."""
    return as_naive_utc(value).isoformat(timespec="seconds") + "Z"
