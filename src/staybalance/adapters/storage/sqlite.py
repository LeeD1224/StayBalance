"""SQLite 存储：零额外依赖，适合单机初始化与离线验收。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

from staybalance.domain.features import FEATURE_NAMES
from staybalance.domain.models import Booking, Hotel
from staybalance.domain.params import ContextParams, GroupPrior, NormalPosterior
from staybalance.timeutil import as_naive_utc, parse_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS hotels (
    hotel_id TEXT PRIMARY KEY,
    destination_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    price_min REAL,
    price_med REAL,
    price_max REAL,
    star REAL,
    rating REAL,
    brand TEXT,
    free_cancellation INTEGER,
    breakfast INTEGER,
    distance_km REAL,
    raw_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_hotels_destination ON hotels(destination_id);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    hotel_id TEXT NOT NULL,
    destination_id TEXT NOT NULL,
    price REAL NOT NULL,
    booked_at TEXT NOT NULL,
    cancelled INTEGER NOT NULL DEFAULT 0,
    nights INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings(user_id, booked_at);

CREATE TABLE IF NOT EXISTS user_params (
    user_id TEXT NOT NULL,
    destination_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, destination_type)
);

CREATE TABLE IF NOT EXISTS group_priors (
    destination_type TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _posterior_payload(posterior: NormalPosterior) -> dict[str, float]:
    return {"mean": posterior.mean, "var": posterior.var}


def _posterior_from_payload(payload: Any) -> NormalPosterior:
    return NormalPosterior(mean=float(payload["mean"]), var=float(payload["var"]))


def _params_payload(params: ContextParams) -> str:
    return json.dumps(
        {
            "user_id": params.user_id,
            "destination_type": params.destination_type,
            "wtp": {name: _posterior_payload(p) for name, p in params.wtp.items()},
            "alpha": _posterior_payload(params.alpha),
            "cluster_freq": dict(params.cluster_freq),
        },
        ensure_ascii=False,
    )


def _params_from_payload(payload: str) -> ContextParams:
    data = json.loads(payload)
    return ContextParams(
        user_id=data["user_id"],
        destination_type=data["destination_type"],
        wtp={name: _posterior_from_payload(p) for name, p in data["wtp"].items()},
        alpha=_posterior_from_payload(data["alpha"]),
        cluster_freq={sig: int(count) for sig, count in data["cluster_freq"].items()},
    )


def _prior_payload(prior: GroupPrior) -> str:
    return json.dumps(
        {
            "destination_type": prior.destination_type,
            "wtp": {name: _posterior_payload(p) for name, p in prior.wtp.items()},
            "alpha": _posterior_payload(prior.alpha),
            "cluster_weights": dict(prior.cluster_weights),
            "observations": prior.observations,
            "feature_names": list(prior.feature_names),
        },
        ensure_ascii=False,
    )


def _prior_from_payload(payload: str) -> GroupPrior:
    data = json.loads(payload)
    feature_names = data.get("feature_names")
    return GroupPrior(
        destination_type=data["destination_type"],
        wtp={name: _posterior_from_payload(p) for name, p in data["wtp"].items()},
        alpha=_posterior_from_payload(data["alpha"]),
        cluster_weights={
            sig: float(weight) for sig, weight in data["cluster_weights"].items()
        },
        observations=int(data.get("observations", 0)),
        feature_names=(
            tuple(feature_names) if feature_names is not None else FEATURE_NAMES
        ),
    )


def _bool_to_db(value: bool | None) -> int | None:
    return None if value is None else int(value)


def _bool_from_db(value: Any) -> bool | None:
    return None if value is None else bool(value)


def _dt_to_db(value: datetime | None) -> str | None:
    return as_naive_utc(value).isoformat() if value is not None else None


def _dt_from_db(value: str | None) -> datetime | None:
    return parse_iso(value) if value else None


def _migrate_hotels(connection: sqlite3.Connection) -> None:
    """把旧版单价格列迁移到三属性；新库无操作。"""
    columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(hotels)")
    }
    if "price_med" not in columns and "price" in columns:
        connection.execute("ALTER TABLE hotels RENAME COLUMN price TO price_med")
        columns.remove("price")
        columns.add("price_med")
    for name in ("price_min", "price_med", "price_max"):
        if name not in columns:
            connection.execute(f"ALTER TABLE hotels ADD COLUMN {name} REAL")
    connection.execute(
        """
        UPDATE hotels
        SET price_min = price_med, price_max = price_med
        WHERE price_med IS NOT NULL
          AND (price_min IS NULL OR price_max IS NULL)
        """
    )


class SqliteStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def init_schema(self) -> None:
        parent = Path(self.path).expanduser().resolve().parent
        parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA)
            _migrate_hotels(connection)

    # HotelRepository
    def upsert_hotels(self, hotels: Sequence[Hotel]) -> int:
        rows = [
            (
                h.hotel_id,
                h.destination_id,
                h.name,
                h.price_min,
                h.price_med,
                h.price_max,
                h.star,
                h.rating,
                h.brand,
                _bool_to_db(h.free_cancellation),
                _bool_to_db(h.breakfast),
                h.distance_km,
                json.dumps(dict(h.raw), ensure_ascii=False, default=str),
                _dt_to_db(h.updated_at),
            )
            for h in hotels
        ]
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO hotels (
                    hotel_id, destination_id, name, price_min, price_med, price_max,
                    star, rating, brand, free_cancellation, breakfast, distance_km,
                    raw_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(hotel_id) DO UPDATE SET
                    destination_id=excluded.destination_id,
                    name=excluded.name,
                    price_min=excluded.price_min,
                    price_med=excluded.price_med,
                    price_max=excluded.price_max,
                    star=excluded.star,
                    rating=excluded.rating,
                    brand=excluded.brand,
                    free_cancellation=excluded.free_cancellation,
                    breakfast=excluded.breakfast,
                    distance_km=excluded.distance_km,
                    raw_json=excluded.raw_json,
                    updated_at=excluded.updated_at
                """,
                rows,
            )
        return len(rows)

    def _row_to_hotel(self, row: sqlite3.Row) -> Hotel:
        return Hotel(
            hotel_id=row["hotel_id"],
            destination_id=row["destination_id"],
            name=row["name"],
            price_min=row["price_min"],
            price_med=row["price_med"],
            price_max=row["price_max"],
            star=row["star"],
            rating=row["rating"],
            brand=row["brand"],
            free_cancellation=_bool_from_db(row["free_cancellation"]),
            breakfast=_bool_from_db(row["breakfast"]),
            distance_km=row["distance_km"],
            raw=json.loads(row["raw_json"] or "{}"),
            updated_at=_dt_from_db(row["updated_at"]),
        )

    def get_hotel(self, hotel_id: str) -> Hotel | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM hotels WHERE hotel_id = ?", (hotel_id,)
            ).fetchone()
        return self._row_to_hotel(row) if row is not None else None

    def hotels_for_destination(self, destination_id: str) -> list[Hotel]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM hotels WHERE destination_id = ? ORDER BY hotel_id",
                (destination_id,),
            ).fetchall()
        return [self._row_to_hotel(row) for row in rows]

    def all_hotels(self) -> list[Hotel]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM hotels ORDER BY hotel_id").fetchall()
        return [self._row_to_hotel(row) for row in rows]

    def hotel_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()
        return int(row["n"])

    # BookingRepository
    def upsert_bookings(self, bookings: Sequence[Booking]) -> int:
        rows = [
            (
                b.booking_id,
                b.user_id,
                b.hotel_id,
                b.destination_id,
                b.price,
                _dt_to_db(b.booked_at),
                int(b.cancelled),
                b.nights,
            )
            for b in bookings
        ]
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO bookings (
                    booking_id, user_id, hotel_id, destination_id, price,
                    booked_at, cancelled, nights
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(booking_id) DO UPDATE SET
                    user_id=excluded.user_id,
                    hotel_id=excluded.hotel_id,
                    destination_id=excluded.destination_id,
                    price=excluded.price,
                    booked_at=excluded.booked_at,
                    cancelled=excluded.cancelled,
                    nights=excluded.nights
                """,
                rows,
            )
        return len(rows)

    def _row_to_booking(self, row: sqlite3.Row) -> Booking:
        return Booking(
            booking_id=row["booking_id"],
            user_id=row["user_id"],
            hotel_id=row["hotel_id"],
            destination_id=row["destination_id"],
            price=row["price"],
            booked_at=datetime.fromisoformat(row["booked_at"]),
            cancelled=bool(row["cancelled"]),
            nights=row["nights"],
        )

    def bookings_for_user(self, user_id: str) -> list[Booking]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM bookings WHERE user_id = ? ORDER BY booked_at, booking_id",
                (user_id,),
            ).fetchall()
        return [self._row_to_booking(row) for row in rows]

    def all_bookings(self) -> list[Booking]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM bookings ORDER BY booked_at, booking_id"
            ).fetchall()
        return [self._row_to_booking(row) for row in rows]

    def recent_bookings(self, limit: int) -> list[Booking]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM bookings ORDER BY booked_at DESC, booking_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_booking(row) for row in rows]

    def booking_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS n FROM bookings").fetchone()
        return int(row["n"])

    def booking_user_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(DISTINCT user_id) AS n FROM bookings"
            ).fetchone()
        return int(row["n"])

    # ParamsRepository
    def get_params(self, user_id: str, destination_type: str) -> ContextParams | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM user_params WHERE user_id = ? AND destination_type = ?",
                (user_id, destination_type),
            ).fetchone()
        return _params_from_payload(row["payload"]) if row is not None else None

    def put_params(self, params: ContextParams) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO user_params (user_id, destination_type, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, destination_type) DO UPDATE SET
                    payload=excluded.payload,
                    updated_at=excluded.updated_at
                """,
                (params.user_id, params.destination_type, _params_payload(params), _now()),
            )

    def params_for_user(self, user_id: str) -> list[ContextParams]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM user_params WHERE user_id = ? ORDER BY destination_type",
                (user_id,),
            ).fetchall()
        return [_params_from_payload(row["payload"]) for row in rows]

    def param_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS n FROM user_params").fetchone()
        return int(row["n"])

    def clear_params(self) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM user_params")

    # PriorRepository
    def get_prior(self, destination_type: str) -> GroupPrior | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM group_priors WHERE destination_type = ?",
                (destination_type,),
            ).fetchone()
        return _prior_from_payload(row["payload"]) if row is not None else None

    def put_prior(self, prior: GroupPrior) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO group_priors (destination_type, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(destination_type) DO UPDATE SET
                    payload=excluded.payload,
                    updated_at=excluded.updated_at
                """,
                (prior.destination_type, _prior_payload(prior), _now()),
            )

    def prior_count(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM group_priors"
            ).fetchone()
        return int(row["n"])

    def clear_priors(self) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM group_priors")

    # CheckpointStore
    def get_checkpoint(self, key: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM checkpoints WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row is not None else None

    def put_checkpoint(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO checkpoints (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value,
                    updated_at=excluded.updated_at
                """,
                (key, value, _now()),
            )
