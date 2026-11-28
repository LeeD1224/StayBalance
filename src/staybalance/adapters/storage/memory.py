"""内存存储：单元测试与无依赖演练。"""

from __future__ import annotations

from typing import Sequence

from staybalance.domain.models import Booking, Hotel
from staybalance.domain.params import ContextParams, GroupPrior


class MemoryStore:
    def __init__(self) -> None:
        self._hotels: dict[str, Hotel] = {}
        self._bookings: dict[str, Booking] = {}
        self._params: dict[tuple[str, str], ContextParams] = {}
        self._priors: dict[str, GroupPrior] = {}
        self._checkpoints: dict[str, str] = {}

    # HotelRepository
    def upsert_hotels(self, hotels: Sequence[Hotel]) -> int:
        for hotel in hotels:
            self._hotels[hotel.hotel_id] = hotel
        return len(hotels)

    def get_hotel(self, hotel_id: str) -> Hotel | None:
        return self._hotels.get(hotel_id)

    def hotels_for_destination(self, destination_id: str) -> list[Hotel]:
        return sorted(
            (h for h in self._hotels.values() if h.destination_id == destination_id),
            key=lambda h: h.hotel_id,
        )

    def all_hotels(self) -> list[Hotel]:
        return sorted(self._hotels.values(), key=lambda h: h.hotel_id)

    def hotel_count(self) -> int:
        return len(self._hotels)

    # BookingRepository
    def upsert_bookings(self, bookings: Sequence[Booking]) -> int:
        for booking in bookings:
            self._bookings[booking.booking_id] = booking
        return len(bookings)

    def bookings_for_user(self, user_id: str) -> list[Booking]:
        return sorted(
            (b for b in self._bookings.values() if b.user_id == user_id),
            key=lambda b: (b.booked_at, b.booking_id),
        )

    def all_bookings(self) -> list[Booking]:
        return sorted(self._bookings.values(), key=lambda b: (b.booked_at, b.booking_id))

    def recent_bookings(self, limit: int) -> list[Booking]:
        return sorted(
            self._bookings.values(),
            key=lambda b: (b.booked_at, b.booking_id),
            reverse=True,
        )[:limit]

    def booking_count(self) -> int:
        return len(self._bookings)

    def booking_user_count(self) -> int:
        return len({booking.user_id for booking in self._bookings.values()})

    # ParamsRepository
    def get_params(self, user_id: str, destination_type: str) -> ContextParams | None:
        return self._params.get((user_id, destination_type))

    def put_params(self, params: ContextParams) -> None:
        self._params[(params.user_id, params.destination_type)] = params

    def params_for_user(self, user_id: str) -> list[ContextParams]:
        return [p for (uid, _), p in sorted(self._params.items()) if uid == user_id]

    def param_count(self) -> int:
        return len(self._params)

    def clear_params(self) -> None:
        self._params.clear()

    # PriorRepository
    def get_prior(self, destination_type: str) -> GroupPrior | None:
        return self._priors.get(destination_type)

    def put_prior(self, prior: GroupPrior) -> None:
        self._priors[prior.destination_type] = prior

    def prior_count(self) -> int:
        return len(self._priors)

    def clear_priors(self) -> None:
        self._priors.clear()

    # CheckpointStore
    def get_checkpoint(self, key: str) -> str | None:
        return self._checkpoints.get(key)

    def put_checkpoint(self, key: str, value: str) -> None:
        self._checkpoints[key] = value
