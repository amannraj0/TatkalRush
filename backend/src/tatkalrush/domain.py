"""Pure domain rules: no I/O here, so all of it is unit-testable.

* segment masks for partial-journey seat sharing
* coach layouts and berth types
* fares (base fare per km, class multipliers, Tatkal premium with floor/cap, GST)
* the Tatkal booking window
* refund rules
* PNR generation
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

CLASSES: dict[str, dict] = {
    # code: display name, coach prefix, berths per coach, layout, AC?, base paise/km
    "1A": {"name": "First AC", "prefix": "H", "berths": 24, "layout": "1A", "ac": True, "per_km": 380},
    "2A": {"name": "AC 2 Tier", "prefix": "A", "berths": 48, "layout": "2A", "ac": True, "per_km": 230},
    "3A": {"name": "AC 3 Tier", "prefix": "B", "berths": 64, "layout": "3A", "ac": True, "per_km": 160},
    "CC": {"name": "AC Chair Car", "prefix": "C", "berths": 78, "layout": "CC", "ac": True, "per_km": 130},
    "SL": {"name": "Sleeper", "prefix": "S", "berths": 72, "layout": "SL", "ac": False, "per_km": 60},
}

BERTH_NAMES = {
    "LB": "Lower",
    "MB": "Middle",
    "UB": "Upper",
    "SL": "Side lower",
    "SU": "Side upper",
    "WS": "Window",
    "MS": "Middle seat",
    "AS": "Aisle",
}

# Tatkal premium (paise): a percentage of base fare, with a floor and a cap, per class.
TATKAL_RULES = {
    "SL": (30, 10000, 20000),
    "3A": (30, 30000, 40000),
    "CC": (30, 12500, 22500),
    "2A": (30, 40000, 50000),
    "1A": (30, 40000, 50000),
}
RESERVATION_CHARGE = {"SL": 2000, "3A": 4000, "CC": 4000, "2A": 5000, "1A": 6000}
GST_PERCENT_AC = 5
MAX_PASSENGERS = {"TQ": 4, "GN": 6}


# --------------------------------------------------------------------- segments


def segment_mask(from_idx: int, to_idx: int) -> int:
    """Bits for the segments covered by a journey from stop from_idx to stop to_idx.

    Segment k joins stop k and stop k+1. A route may have at most 63 segments,
    so the mask fits a signed 64-bit Postgres bigint.
    """
    if not 0 <= from_idx < to_idx <= 63:
        raise ValueError("need 0 <= from_idx < to_idx <= 63")
    return ((1 << (to_idx - from_idx)) - 1) << from_idx


def overlaps(mask_a: int, mask_b: int) -> bool:
    return (mask_a & mask_b) != 0


# --------------------------------------------------------------------- layouts


def berth_type(layout: str, number: int) -> str:
    """Berth type for a 1-based berth number, following the usual Indian Railways patterns."""
    if layout in {"SL", "3A"}:  # bays of 8: LB MB UB LB MB UB SL SU
        return ("LB", "MB", "UB", "LB", "MB", "UB", "SL", "SU")[(number - 1) % 8]
    if layout == "2A":  # bays of 6: LB UB LB UB SL SU
        return ("LB", "UB", "LB", "UB", "SL", "SU")[(number - 1) % 6]
    if layout == "1A":  # cabins: LB UB
        return ("LB", "UB")[(number - 1) % 2]
    if layout == "CC":  # rows of 5: W M A | A W
        return ("WS", "MS", "AS", "AS", "WS")[(number - 1) % 5]
    raise ValueError(layout)


def tatkal_seats(berths: int) -> set[int]:
    """Berth numbers set aside for the Tatkal quota in one coach (about 30%, spread through the coach)."""
    return {n for n in range(1, berths + 1) if n % 10 in (3, 6, 9)}


# --------------------------------------------------------------------- fares


@dataclass(frozen=True)
class Fare:
    base: int
    reservation: int
    tatkal: int
    gst: int

    @property
    def total(self) -> int:
        return self.base + self.reservation + self.tatkal + self.gst

    def as_dict(self) -> dict[str, int]:
        return {
            "base": self.base,
            "reservation": self.reservation,
            "tatkal": self.tatkal,
            "gst": self.gst,
            "total": self.total,
        }


def fare_per_passenger(cls: str, quota: str, distance_km: int) -> Fare:
    info = CLASSES[cls]
    base = max(info["per_km"] * distance_km, 10000)  # minimum chargeable fare
    base = int(round(base / 500.0) * 500)  # round to Rs 5
    tatkal = 0
    if quota == "TQ":
        pct, floor, cap = TATKAL_RULES[cls]
        tatkal = min(max(base * pct // 100, floor), cap)
    reservation = RESERVATION_CHARGE[cls]
    gst = (base + reservation + tatkal) * GST_PERCENT_AC // 100 if info["ac"] else 0
    return Fare(base, reservation, tatkal, gst)


# --------------------------------------------------------------------- Tatkal window


def tatkal_opens_at(cls: str, journey_date: date) -> datetime:
    """Tatkal opens the day before the journey: 10:00 IST for AC classes, 11:00 IST otherwise."""
    hour = 10 if CLASSES[cls]["ac"] else 11
    return datetime.combine(journey_date - timedelta(days=1), time(hour, 0), tzinfo=IST)


def booking_window_error(
    cls: str, quota: str, journey_date: date, departs_at: datetime, now: datetime, tatkal_always_open: bool
) -> str | None:
    if now >= departs_at - timedelta(minutes=30):
        return "Booking for this train has closed (charting is done 30 minutes before departure)."
    if quota == "TQ" and not tatkal_always_open:
        opens = tatkal_opens_at(cls, journey_date)
        if now < opens:
            return f"Tatkal booking for {cls} opens at {opens.astimezone(IST):%d %b %Y, %H:%M} IST."
    if journey_date > (now.astimezone(IST).date() + timedelta(days=60)):
        return "Bookings open 60 days before the journey."
    return None


# --------------------------------------------------------------------- refunds


def refund_amount(
    quota: str, cls: str, fare_total: int, any_confirmed: bool, departs_at: datetime, now: datetime
) -> int:
    """Simplified railway refund rules.

    * Waitlisted tickets: full refund minus a Rs 60 clerkage per ticket.
    * Confirmed Tatkal: no refund.
    * Confirmed general: flat class charge if > 48 h before departure, 25% between 48 h and 12 h,
      50% between 12 h and 4 h, nothing after that.
    """
    if not any_confirmed:
        return max(fare_total - 6000, 0)
    if quota == "TQ":
        return 0
    hours = (departs_at - now).total_seconds() / 3600
    flat = {"1A": 24000, "2A": 20000, "3A": 18000, "CC": 18000, "SL": 12000}[cls]
    if hours > 48:
        return max(fare_total - flat, 0)
    if hours > 12:
        return max(fare_total - max(fare_total // 4, flat), 0)
    if hours > 4:
        return max(fare_total - max(fare_total // 2, flat), 0)
    return 0


# --------------------------------------------------------------------- PNR


def new_pnr() -> str:
    """A 10-digit PNR. Uniqueness is enforced by the database; collisions are retried by the caller."""
    return str(secrets.randbelow(9 * 10**9) + 10**9)


def berth_preference_order(pref: str | None, layout: str) -> list[str]:
    """Order in which berth types are tried for a passenger's preference."""
    defaults = {
        "SL": ["LB", "MB", "UB", "SL", "SU"],
        "3A": ["LB", "MB", "UB", "SL", "SU"],
        "2A": ["LB", "UB", "SL", "SU"],
        "1A": ["LB", "UB"],
        "CC": ["WS", "AS", "MS"],
    }[layout]
    if pref and pref in defaults:
        return [pref] + [b for b in defaults if b != pref]
    return defaults
