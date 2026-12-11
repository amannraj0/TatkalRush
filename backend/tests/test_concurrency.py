"""The core promise: under a stampede, seats are sold exactly once.

N concurrent users race for S seats (S < N). For every safe strategy:
* exactly S passengers are confirmed and N - S are waitlisted,
* no seat is held by two passengers,
* every waitlist number from 1 to N - S is used exactly once.
"""

import asyncio

import pytest

from conftest import make_run
from tatkalrush.services.booking import BookingError, BookingService, PassengerIn

USERS, SEATS = 300, 40


async def race(pool, redis, user, strategy: str, users: int = USERS, seats: int = SEATS):
    svc = BookingService(pool, redis, strategy, hold_seconds=300, tatkal_always_open=True)
    run = await make_run(pool, seats)
    gun = asyncio.Event()
    results: list = []

    async def one(i: int):
        await gun.wait()
        try:
            results.append(
                await svc.create(
                    user, run, "RNC", "NDLS", "3A", "TQ", [PassengerIn("Racer", 30, "M")], f"{strategy}-{run}-{i}"
                )
            )
        except BookingError as e:
            results.append(e)

    tasks = [asyncio.create_task(one(i)) for i in range(users)]
    gun.set()
    await asyncio.gather(*tasks)
    async with pool.acquire() as con:
        doubled = await con.fetchval(
            "SELECT count(*) FROM (SELECT seat_id FROM booking_passengers p JOIN bookings b ON b.id=p.booking_id "
            "WHERE b.run_id=$1 AND seat_id IS NOT NULL GROUP BY seat_id HAVING count(*) > 1) x",
            run,
        )
        wl = [
            r["wl_number"]
            for r in await con.fetch(
                "SELECT wl_number FROM booking_passengers p JOIN bookings b ON b.id=p.booking_id "
                "WHERE b.run_id=$1 AND p.status='WL' ORDER BY wl_number",
                run,
            )
        ]
    return results, doubled, wl


@pytest.mark.parametrize("strategy", ["skip_locked", "optimistic", "redis_lock"])
async def test_no_double_booking_under_stampede(pool, redis, user, strategy):
    results, doubled, wl = await race(pool, redis, user, strategy)
    ok = [r for r in results if isinstance(r, dict)]
    cnf = sum(1 for r in ok if r["passengers"][0]["status"] == "CNF")
    assert doubled == 0
    assert cnf == SEATS
    assert wl == list(range(1, len(ok) - SEATS + 1))  # gap-free, duplicate-free waitlist
    errors = [r for r in results if not isinstance(r, dict)]
    assert all(e.code == "conflict" for e in errors)  # only clean, retryable conflicts
    assert len(ok) + len(errors) == USERS


async def test_naive_strategy_really_double_books(pool, redis, user):
    """Proves the race test can detect the bug it guards against."""
    for _ in range(3):
        _, doubled, _ = await race(pool, redis, user, "naive", users=200, seats=20)
        if doubled:
            return
    pytest.fail("naive allocation never double-booked; the race test would not catch a real bug")


@pytest.mark.parametrize("strategy", ["skip_locked", "optimistic", "redis_lock"])
async def test_nobody_is_waitlisted_while_a_berth_is_free(pool, redis, user, strategy):
    """Fairness, not just safety: many tight races where the last few berths are fought over.

    Regression test: skip_locked once locked spare candidate berths it did not use, so a
    concurrent user skipped them and was waitlisted although a berth stayed free.
    """
    for _ in range(12):
        results, doubled, _ = await race(pool, redis, user, strategy, users=40, seats=6)
        ok = [r for r in results if isinstance(r, dict)]
        assert doubled == 0
        assert sum(1 for r in ok if r["passengers"][0]["status"] == "CNF") == 6
