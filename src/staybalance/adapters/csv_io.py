"""预订 CSV 解析：CLI 与 Web 共用，行号用于前端定位错误。"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Mapping

from staybalance.domain.models import Booking
from staybalance.timeutil import parse_iso

REQUIRED_COLUMNS = {
    "booking_id",
    "user_id",
    "hotel_id",
    "destination_id",
    "price",
    "booked_at",
}


def _bool_value(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y"}


def _required(row: Mapping[str, str | None], name: str, line_number: int) -> str:
    value = (row.get(name) or "").strip()
    if not value:
        raise ValueError(f"bookings CSV line {line_number}: {name} is required")
    return value


def read_bookings_text(text: str) -> list[Booking]:
    text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or ())
    if missing:
        raise ValueError(f"bookings CSV is missing columns: {sorted(missing)}")

    bookings: list[Booking] = []
    for line_number, row in enumerate(reader, start=2):
        try:
            price = float(_required(row, "price", line_number))
            if price < 0:
                raise ValueError("price must be non-negative")
            nights = int((row.get("nights") or "1").strip() or "1")
            if nights < 1:
                raise ValueError("nights must be at least 1")
            bookings.append(
                Booking(
                    booking_id=_required(row, "booking_id", line_number),
                    user_id=_required(row, "user_id", line_number),
                    hotel_id=_required(row, "hotel_id", line_number),
                    destination_id=_required(row, "destination_id", line_number),
                    price=price,
                    booked_at=parse_iso(_required(row, "booked_at", line_number)),
                    cancelled=_bool_value(row.get("cancelled")),
                    nights=nights,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            message = str(exc)
            if message.startswith("bookings CSV line "):
                raise
            raise ValueError(f"bookings CSV line {line_number}: {message}") from exc
    return bookings


def read_bookings_file(path: str | Path) -> list[Booking]:
    return read_bookings_text(Path(path).read_text(encoding="utf-8"))
