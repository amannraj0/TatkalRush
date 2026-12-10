from datetime import date, datetime, timedelta

import pytest

from tatkalrush import domain
from tatkalrush.domain import IST


def test_segment_masks_and_overlap():
    assert domain.segment_mask(0, 1) == 0b1
    assert domain.segment_mask(1, 3) == 0b110
    a, b, c = domain.segment_mask(0, 2), domain.segment_mask(2, 4), domain.segment_mask(1, 3)
    assert not domain.overlaps(a, b)  # RNC->GAYA and GAYA->NDLS can share a berth
    assert domain.overlaps(a, c) and domain.overlaps(b, c)
    assert domain.segment_mask(0, 63) < 2**63  # fits a signed bigint
    with pytest.raises(ValueError):
        domain.segment_mask(3, 3)


def test_berth_layouts():
    assert [domain.berth_type("SL", n) for n in range(1, 9)] == ["LB", "MB", "UB", "LB", "MB", "UB", "SL", "SU"]
    assert domain.berth_type("2A", 5) == "SL" and domain.berth_type("1A", 2) == "UB"
    assert domain.berth_type("CC", 1) == "WS" and domain.berth_type("CC", 5) == "WS"
    assert len(domain.tatkal_seats(72)) == 21


def test_tatkal_fare_has_floor_cap_and_gst():
    short = domain.fare_per_passenger("3A", "TQ", 50)
    assert short.tatkal == 30000  # floor
    long = domain.fare_per_passenger("3A", "TQ", 2000)
    assert long.tatkal == 40000  # cap
    sl = domain.fare_per_passenger("SL", "GN", 500)
    assert sl.gst == 0 and sl.tatkal == 0  # no GST on non-AC
    assert domain.fare_per_passenger("3A", "GN", 500).gst > 0


def test_tatkal_window():
    jd = date(2026, 12, 20)
    dep = datetime(2026, 12, 20, 18, 0, tzinfo=IST)
    before = datetime(2026, 12, 19, 9, 59, tzinfo=IST)
    at_ten = datetime(2026, 12, 19, 10, 0, tzinfo=IST)
    assert domain.booking_window_error("3A", "TQ", jd, dep, before, False) is not None
    assert domain.booking_window_error("3A", "TQ", jd, dep, at_ten, False) is None
    assert domain.booking_window_error("SL", "TQ", jd, dep, at_ten, False) is not None  # non-AC opens at 11
    assert "closed" in domain.booking_window_error("3A", "GN", jd, dep, dep - timedelta(minutes=10), True)


def test_refund_rules():
    dep = datetime(2026, 12, 20, 18, 0, tzinfo=IST)
    assert domain.refund_amount("TQ", "3A", 200000, True, dep, dep - timedelta(days=3)) == 0  # Tatkal CNF
    assert domain.refund_amount("GN", "3A", 200000, False, dep, dep - timedelta(hours=1)) == 194000  # WL
    assert domain.refund_amount("GN", "3A", 200000, True, dep, dep - timedelta(days=3)) == 182000
    assert domain.refund_amount("GN", "3A", 200000, True, dep, dep - timedelta(hours=2)) == 0


def test_pnr_format():
    p = domain.new_pnr()
    assert len(p) == 10 and p.isdigit() and p[0] != "0"


def test_hosted_database_urls_are_normalised():
    from tatkalrush.db import normalize_dsn

    dsn, pooled = normalize_dsn(
        "postgresql://u:p@ep-cool-1.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert dsn == "postgresql://u:p@ep-cool-1.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    assert not pooled
    assert normalize_dsn("postgresql://u:p@ep-cool-1-pooler.neon.tech/db")[1]
    assert normalize_dsn("postgresql://postgres@localhost:5432/tatkal") == (
        "postgresql://postgres@localhost:5432/tatkal",
        False,
    )
