"""Property-based tests: the booking rules must hold for every input, not just the examples we thought of."""

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from tatkalrush import domain

STOPS = 12  # segment indices 0..11 for a 13-stop train
journey = st.tuples(st.integers(0, STOPS - 1), st.integers(1, STOPS)).filter(lambda t: t[0] < t[1])


@given(journey, journey)
def test_masks_overlap_exactly_when_journeys_share_a_segment(a, b):
    shares_track = a[0] < b[1] and b[0] < a[1]
    assert domain.overlaps(domain.segment_mask(*a), domain.segment_mask(*b)) == shares_track


@given(st.lists(journey, max_size=30))
def test_a_berth_never_holds_two_overlapping_passengers(requests):
    """Greedy first-fit with masks, as the allocator does: accepted journeys never overlap."""
    occupied, accepted = 0, []
    for a, b in requests:
        m = domain.segment_mask(a, b)
        if not domain.overlaps(occupied, m):
            occupied |= m
            accepted.append((a, b))
    for i, x in enumerate(accepted):
        for y in accepted[i + 1 :]:
            assert not (x[0] < y[1] and y[0] < x[1])


@given(st.sampled_from(sorted(domain.CLASSES)), st.integers(1, 4000))
def test_tatkal_costs_more_and_stays_within_its_cap(cls, km):
    general = domain.fare_per_passenger(cls, "GN", km)
    tatkal = domain.fare_per_passenger(cls, "TQ", km)
    pct, floor, cap = domain.TATKAL_RULES[cls]
    assert tatkal.total > general.total
    assert floor <= tatkal.tatkal <= cap
    assert (general.gst > 0) == domain.CLASSES[cls]["ac"]


@given(
    st.sampled_from(sorted(domain.CLASSES)),
    st.sampled_from(["GN", "TQ"]),
    st.integers(0, 2_000_000),
    st.booleans(),
    st.integers(0, 24 * 90),
    st.integers(1, 24 * 90),
)
def test_refunds_never_exceed_the_fare_and_shrink_closer_to_departure(cls, quota, fare, confirmed, h1, extra):
    departs = datetime(2027, 1, 1, tzinfo=UTC)
    later = domain.refund_amount(quota, cls, fare, confirmed, departs, departs - timedelta(hours=h1))
    earlier = domain.refund_amount(quota, cls, fare, confirmed, departs, departs - timedelta(hours=h1 + extra))
    assert 0 <= later <= fare and 0 <= earlier <= fare
    assert earlier >= later


@given(st.integers(0, 10_000))
def test_pnrs_are_ten_digits(_):
    pnr = domain.new_pnr()
    assert len(pnr) == 10 and pnr.isdigit()
