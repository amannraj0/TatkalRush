import asyncio
import uuid

import pytest

from conftest import make_run
from tatkalrush.services.booking import BookingError, BookingService, PassengerIn

P = [PassengerIn("Aman Raj", 21, "M", "LB")]


async def test_hold_allocates_with_berth_preference(svc, user, pool):
    run = await make_run(pool, 16)
    b = await svc.create(
        user,
        run,
        "RNC",
        "NDLS",
        "3A",
        "TQ",
        [PassengerIn("A", 30, "M", "SU"), PassengerIn("B", 28, "F", "LB")],
        "k-pref-1",
    )
    assert b["status"] == "HELD" and b["hold_expires_at"]
    assert [p["berth"] for p in b["passengers"]] == ["SU", "LB"]
    assert {p["coach"] for p in b["passengers"]} == {"B1"}


async def test_idempotent_create_returns_same_booking(svc, user, pool):
    run = await make_run(pool, 4)
    a, b = await asyncio.gather(
        *(svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P, "same-key-123") for _ in range(2))
    )
    assert a["id"] == b["id"] and a["pnr"] == b["pnr"]
    async with pool.acquire() as con:
        assert await con.fetchval("SELECT count(*) FROM bookings WHERE run_id=$1", run) == 1


async def test_partial_journeys_share_a_berth(svc, user, pool):
    run = await make_run(pool, 1)
    first = await svc.create(user, run, "RNC", "GAYA", "3A", "TQ", P, "leg-1-aaaa")
    second = await svc.create(user, run, "GAYA", "NDLS", "3A", "TQ", P, "leg-2-aaaa")
    third = await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P, "leg-3-aaaa")
    assert first["passengers"][0]["status"] == second["passengers"][0]["status"] == "CNF"
    assert first["passengers"][0]["berth_no"] == second["passengers"][0]["berth_no"]
    assert third["passengers"][0]["status"] == "WL" and third["passengers"][0]["wl_number"] == 1


async def test_validation_errors(svc, user, pool):
    run = await make_run(pool, 2)
    with pytest.raises(BookingError, match="after the boarding"):
        await svc.create(user, run, "NDLS", "RNC", "3A", "TQ", P, "bad-dir-1")
    with pytest.raises(BookingError, match="does not stop"):
        await svc.create(user, run, "RNC", "MAS", "3A", "TQ", P, "bad-stn-1")
    with pytest.raises(BookingError, match="1 to 4"):
        await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P * 5, "too-many-1")


async def test_expired_hold_releases_seat_and_promotes_waitlist(pool, redis, user):
    svc = BookingService(pool, redis, "skip_locked", hold_seconds=1, tatkal_always_open=True)
    run = await make_run(pool, 1)
    held = await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P, "exp-held-1")
    wl = await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P, "exp-wl-111")
    assert wl["passengers"][0]["status"] == "WL"
    await svc.confirm_paid(uuid.UUID(wl["id"]), uuid.uuid4())  # waitlisted ticket bought, still WL
    await asyncio.sleep(1.2)
    assert await svc.expire_holds() >= 1
    assert (await svc.get(held["id"]))["status"] == "EXPIRED"
    promoted = await svc.get(wl["id"])
    assert promoted["passengers"][0]["status"] == "CNF"


async def test_cancel_confirmed_general_ticket_refunds_and_frees_seat(svc, user, pool):
    run = await make_run(pool, 1, quota="GN")
    b = await svc.create(user, run, "RNC", "NDLS", "3A", "GN", P, "cancel-gn-1")
    await svc.confirm_paid(uuid.UUID(b["id"]), uuid.uuid4())
    done = await svc.cancel(uuid.UUID(b["id"]), user)
    assert done["status"] == "CANCELLED" and done["refund_amount"] > 0
    again = await svc.create(user, run, "RNC", "NDLS", "3A", "GN", P, "cancel-gn-2")
    assert again["passengers"][0]["status"] == "CNF"
    with pytest.raises(BookingError):
        await svc.cancel(uuid.UUID(b["id"]), user)


async def test_late_payment_after_expiry_is_refunded(pool, redis, user):
    svc = BookingService(pool, redis, "skip_locked", hold_seconds=1, tatkal_always_open=True)
    run = await make_run(pool, 1)
    b = await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", P, "late-pay-1")
    await asyncio.sleep(1.2)
    await svc.expire_holds()
    assert await svc.confirm_paid(uuid.UUID(b["id"]), uuid.uuid4()) == "EXPIRED"
    async with pool.acquire() as con:
        assert (
            await con.fetchval(
                "SELECT count(*) FROM outbox WHERE topic='payment.refund_due' AND payload->>'booking_id'=$1", b["id"]
            )
            == 1
        )


async def test_pnr_lookup_masks_names(svc, user, pool):
    run = await make_run(pool, 2)
    b = await svc.create(user, run, "RNC", "NDLS", "3A", "TQ", [PassengerIn("Aman Raj", 21, "M")], "pnr-mask-1")
    pub = await svc.by_pnr(b["pnr"])
    assert pub["passengers"][0]["name"] == "A. R." and "id" not in pub
