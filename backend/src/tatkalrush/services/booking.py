"""Booking lifecycle: hold -> pay -> confirm, expiry, cancellation with refunds, waitlist promotion.

Every state change happens in one PostgreSQL transaction together with its
outbox event, so the database and the event stream can never disagree.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg
from redis.asyncio import Redis

from tatkalrush import domain
from tatkalrush.services import alloc
from tatkalrush.services.alloc import Want

log = logging.getLogger(__name__)


class BookingError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status, self.code = status, code


@dataclass
class PassengerIn:
    name: str
    age: int
    gender: str
    berth_pref: str | None = None


def now() -> datetime:
    return datetime.now(UTC)


async def emit(con: asyncpg.Connection, topic: str, payload: dict) -> None:
    await con.execute(
        "INSERT INTO outbox(topic, payload) VALUES($1, $2::jsonb)", topic, json.dumps(payload, default=str)
    )


async def notify(con: asyncpg.Connection, user_id, kind: str, title: str, body: str, pnr: str | None) -> None:
    await con.execute(
        "INSERT INTO notifications(user_id,kind,title,body,pnr) VALUES($1,$2,$3,$4,$5)", user_id, kind, title, body, pnr
    )


async def run_info(con: asyncpg.Connection, run_id: int) -> asyncpg.Record:
    r = await con.fetchrow(
        "SELECT r.id, r.train_number, r.journey_date, r.departs_at, t.name, t.classes "
        "FROM train_runs r JOIN trains t ON t.number = r.train_number WHERE r.id = $1",
        run_id,
    )
    if r is None:
        raise BookingError("Train run not found.", 404, "not_found")
    return r


async def stop_index(con: asyncpg.Connection, train: str, code: str) -> asyncpg.Record:
    r = await con.fetchrow(
        "SELECT idx, distance_km, arrive_min, depart_min FROM train_stops WHERE train_number=$1 AND station_code=$2",
        train,
        code,
    )
    if r is None:
        raise BookingError(f"This train does not stop at {code}.", 400, "bad_station")
    return r


class BookingService:
    def __init__(
        self, pool: asyncpg.Pool, redis: Redis, strategy: str, hold_seconds: int, tatkal_always_open: bool
    ) -> None:
        self.pool, self.redis = pool, redis
        self.strategy, self.hold_seconds = strategy, hold_seconds
        self.tatkal_always_open = tatkal_always_open
        self._static: dict = {}  # timetable rows never change once created: cache them in-process

    async def _cached(self, key, load):
        hit = self._static.get(key)
        if hit is None:
            hit = await load()
            if len(self._static) > 50_000:
                self._static.clear()
            self._static[key] = hit
        return hit

    # ------------------------------------------------------------------ create (hold)

    async def create(
        self,
        user_id,
        run_id: int,
        from_code: str,
        to_code: str,
        cls: str,
        quota: str,
        passengers: list[PassengerIn],
        idempotency_key: str,
        strategy: str | None = None,
        check_window: bool = True,
    ) -> dict:
        strategy = strategy or self.strategy
        if quota not in ("GN", "TQ"):
            raise BookingError("Quota must be GN (general) or TQ (Tatkal).")
        if not 1 <= len(passengers) <= domain.MAX_PASSENGERS[quota]:
            raise BookingError(
                f"{'Tatkal' if quota == 'TQ' else 'General'} bookings allow 1 to "
                f"{domain.MAX_PASSENGERS[quota]} passengers."
            )
        async with self.pool.acquire() as con:
            existing = await con.fetchval(
                "SELECT id FROM bookings WHERE user_id=$1 AND idempotency_key=$2", user_id, idempotency_key
            )
            if existing:
                return await self.get(existing, user_id)  # a retry: return the original result
            run = await self._cached(("run", run_id), lambda: run_info(con, run_id))
            if cls not in run["classes"]:
                raise BookingError(f"Class {cls} is not available on this train.")
            a = await self._cached(
                ("stop", run["train_number"], from_code), lambda: stop_index(con, run["train_number"], from_code)
            )
            b = await self._cached(
                ("stop", run["train_number"], to_code), lambda: stop_index(con, run["train_number"], to_code)
            )
            if a["idx"] >= b["idx"]:
                raise BookingError("The destination must come after the boarding station.")
            err = check_window and domain.booking_window_error(
                cls, quota, run["journey_date"], run["departs_at"], now(), self.tatkal_always_open
            )
            if err:
                raise BookingError(err, 409, "window_closed")
            fare = domain.fare_per_passenger(cls, quota, b["distance_km"] - a["distance_km"])
            want = Want(run_id, cls, quota, domain.segment_mask(a["idx"], b["idx"]), [p.berth_pref for p in passengers])

            async def attempt() -> dict:
                async with con.transaction():
                    seats = await alloc.allocate(con, want, strategy)
                    wl_needed = sum(1 for s in seats if s is None)
                    booking_id = uuid.uuid4()
                    expires = now() + timedelta(seconds=self.hold_seconds)
                    for _ in range(5):
                        pnr = domain.new_pnr()
                        try:
                            async with con.transaction():
                                await con.execute(
                                    "INSERT INTO bookings(id,pnr,user_id,run_id,from_idx,to_idx,class,quota,status,"
                                    "fare_total,idempotency_key,hold_expires_at) "
                                    "VALUES($1,$2,$3,$4,$5,$6,$7,$8,'HELD',$9,$10,$11)",
                                    booking_id,
                                    pnr,
                                    user_id,
                                    run_id,
                                    a["idx"],
                                    b["idx"],
                                    cls,
                                    quota,
                                    fare.total * len(passengers),
                                    idempotency_key,
                                    expires,
                                )
                            break
                        except asyncpg.UniqueViolationError as e:
                            if "idempotency" in str(e.constraint_name or ""):
                                raise
                    else:
                        raise BookingError("Could not allocate a PNR, please retry.", 503, "retry")
                    rows = [
                        (
                            booking_id,
                            i + 1,
                            p.name.strip()[:60],
                            p.age,
                            p.gender,
                            p.berth_pref,
                            "CNF" if seat else "WL",
                            seat,
                        )
                        for i, (p, seat) in enumerate(zip(passengers, seats, strict=True))
                    ]
                    await con.executemany(
                        "INSERT INTO booking_passengers(booking_id,position,name,age,gender,berth_pref,status,"
                        "seat_id) VALUES($1,$2,$3,$4,$5,$6,$7,$8)",
                        rows,
                    )
                    await emit(
                        con,
                        "booking.held",
                        {
                            "booking_id": str(booking_id),
                            "pnr": pnr,
                            "run_id": run_id,
                            "class": cls,
                            "quota": quota,
                            "confirmed": len(passengers) - wl_needed,
                            "waitlisted": wl_needed,
                        },
                    )
                    if wl_needed:
                        # Waitlist numbers come from one counter row per train class. Taking it as the very
                        # last step keeps that row locked only until commit instead of for the whole
                        # transaction, so waitlisted bookings queue on it as briefly as possible.
                        last = await con.fetchval(
                            "INSERT INTO waitlist_counters(run_id,class,quota,last_number) VALUES($1,$2,$3,$4) "
                            "ON CONFLICT (run_id,class,quota) DO UPDATE "
                            "SET last_number = waitlist_counters.last_number + EXCLUDED.last_number "
                            "RETURNING last_number",
                            run_id,
                            cls,
                            quota,
                            wl_needed,
                        )
                        await con.execute(
                            "UPDATE booking_passengers p SET wl_number = $2 + x.rn FROM ("
                            " SELECT id, row_number() OVER (ORDER BY position) AS rn FROM booking_passengers"
                            " WHERE booking_id = $1 AND status = 'WL') x WHERE p.id = x.id",
                            booking_id,
                            last - wl_needed,
                        )
                    return {"id": booking_id}

            try:
                if strategy == "redis_lock":
                    async with alloc.redis_lock(self.redis, f"lock:alloc:{run_id}:{cls}:{quota}"):
                        res = await attempt()
                else:
                    res = await attempt()
            except asyncpg.UniqueViolationError:
                existing = await con.fetchval(
                    "SELECT id FROM bookings WHERE user_id=$1 AND idempotency_key=$2", user_id, idempotency_key
                )
                if existing:
                    return await self.get(existing, user_id)
                raise
            except alloc.AllocationConflict as e:
                raise BookingError("Seats changed while booking, please try again.", 409, "conflict") from e
        await self._bump_version(run_id)
        await self.redis.set(f"hold:{res['id']}", "1", ex=self.hold_seconds)
        return await self.get(res["id"], user_id)

    async def _bump_version(self, run_id: int) -> None:
        await self.redis.incr(f"runver:{run_id}")

    # ------------------------------------------------------------------ read

    async def get(self, booking_id, user_id=None) -> dict:
        async with self.pool.acquire() as con:
            b = await con.fetchrow(
                "SELECT b.*, r.train_number, r.journey_date, r.departs_at, t.name AS train_name "
                "FROM bookings b JOIN train_runs r ON r.id=b.run_id JOIN trains t ON t.number=r.train_number "
                "WHERE b.id=$1",
                booking_id,
            )
            if b is None or (user_id is not None and b["user_id"] != user_id):
                raise BookingError("Booking not found.", 404, "not_found")
            return await self._render(con, b)

    async def by_pnr(self, pnr: str) -> dict:
        async with self.pool.acquire() as con:
            b = await con.fetchrow(
                "SELECT b.*, r.train_number, r.journey_date, r.departs_at, t.name AS train_name "
                "FROM bookings b JOIN train_runs r ON r.id=b.run_id JOIN trains t ON t.number=r.train_number "
                "WHERE b.pnr=$1",
                pnr,
            )
            if b is None:
                raise BookingError("No booking with this PNR.", 404, "not_found")
            data = await self._render(con, b)
            # PNR status is public on railways, but names are personal: show initials only.
            for p in data["passengers"]:
                p["name"] = " ".join(w[0] + "." for w in p["name"].split() if w)
            data.pop("id", None)
            return data

    async def list_for_user(self, user_id, limit: int = 50) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT b.*, r.train_number, r.journey_date, r.departs_at, t.name AS train_name "
                "FROM bookings b JOIN train_runs r ON r.id=b.run_id JOIN trains t ON t.number=r.train_number "
                "WHERE b.user_id=$1 ORDER BY b.created_at DESC LIMIT $2",
                user_id,
                limit,
            )
            return [await self._render(con, b) for b in rows]

    async def _render(self, con: asyncpg.Connection, b: asyncpg.Record) -> dict:
        stops = await con.fetch(
            "SELECT s.idx, s.station_code, st.name, s.arrive_min, s.depart_min, s.distance_km "
            "FROM train_stops s JOIN stations st ON st.code=s.station_code "
            "WHERE s.train_number=$1 AND s.idx IN ($2,$3) ORDER BY s.idx",
            b["train_number"],
            b["from_idx"],
            b["to_idx"],
        )
        pax = await con.fetch(
            "SELECT p.position, p.name, p.age, p.gender, p.berth_pref, p.status, p.wl_number, "
            "c.label AS coach, s.number AS berth_no, s.berth "
            "FROM booking_passengers p LEFT JOIN seats s ON s.id=p.seat_id LEFT JOIN coaches c ON c.id=s.coach_id "
            "WHERE p.booking_id=$1 ORDER BY p.position",
            b["id"],
        )
        frm, to = stops[0], stops[-1]
        dep = (b["departs_at"] + timedelta(minutes=frm["depart_min"] or 0)).astimezone(domain.IST)
        arr = (b["departs_at"] + timedelta(minutes=to["arrive_min"] or 0)).astimezone(domain.IST)
        return {
            "id": str(b["id"]),
            "pnr": b["pnr"],
            "status": b["status"],
            "train": {"number": b["train_number"], "name": b["train_name"]},
            "journey_date": b["journey_date"].isoformat(),
            "from": {"code": frm["station_code"], "name": frm["name"], "time": dep.isoformat()},
            "to": {"code": to["station_code"], "name": to["name"], "time": arr.isoformat()},
            "distance_km": to["distance_km"] - frm["distance_km"],
            "class": b["class"],
            "class_name": domain.CLASSES[b["class"]]["name"],
            "quota": b["quota"],
            "fare_total": b["fare_total"],
            "refund_amount": b["refund_amount"],
            "hold_expires_at": b["hold_expires_at"].isoformat() if b["hold_expires_at"] else None,
            "created_at": b["created_at"].isoformat(),
            "confirmed_at": b["confirmed_at"].isoformat() if b["confirmed_at"] else None,
            "cancelled_at": b["cancelled_at"].isoformat() if b["cancelled_at"] else None,
            "passengers": [
                {
                    "position": p["position"],
                    "name": p["name"],
                    "age": p["age"],
                    "gender": p["gender"],
                    "status": p["status"],
                    "wl_number": p["wl_number"],
                    "coach": p["coach"],
                    "berth_no": p["berth_no"],
                    "berth": p["berth"],
                    "berth_name": domain.BERTH_NAMES.get(p["berth"] or "", None),
                }
                for p in pax
            ],
        }

    # ------------------------------------------------------------------ confirm (payment succeeded)

    async def confirm_paid(self, booking_id, payment_id) -> str:
        """Called once a payment succeeds. Returns the resulting booking status."""
        async with self.pool.acquire() as con, con.transaction():
            b = await con.fetchrow("SELECT * FROM bookings WHERE id=$1 FOR UPDATE", booking_id)
            if b is None:
                raise BookingError("Booking not found.", 404, "not_found")
            if b["status"] == "CONFIRMED":
                return "CONFIRMED"  # duplicate webhook: nothing to do
            if b["status"] != "HELD":
                # Paid too late (hold expired or user cancelled): refund in full.
                await con.execute("UPDATE payments SET status='REFUNDED', updated_at=now() WHERE id=$1", payment_id)
                await emit(
                    con,
                    "payment.refund_due",
                    {
                        "booking_id": str(booking_id),
                        "payment_id": str(payment_id),
                        "reason": f"booking was {b['status']}",
                    },
                )
                await notify(
                    con,
                    b["user_id"],
                    "refund",
                    "Payment refunded",
                    f"Your seats were released before payment completed, so PNR {b['pnr']} was not booked. "
                    f"The full amount will be refunded.",
                    b["pnr"],
                )
                return b["status"]
            await con.execute(
                "UPDATE bookings SET status='CONFIRMED', confirmed_at=now(), hold_expires_at=NULL WHERE id=$1",
                booking_id,
            )
            counts = await con.fetchrow(
                "SELECT count(*) FILTER (WHERE status='CNF') AS cnf, count(*) FILTER (WHERE status='WL') AS wl "
                "FROM booking_passengers WHERE booking_id=$1",
                booking_id,
            )
            await emit(
                con,
                "booking.confirmed",
                {
                    "booking_id": str(booking_id),
                    "pnr": b["pnr"],
                    "run_id": b["run_id"],
                    "class": b["class"],
                    "quota": b["quota"],
                    "confirmed": counts["cnf"],
                    "waitlisted": counts["wl"],
                },
            )
            if counts["wl"]:
                await self._promote_waitlist(con, b["run_id"], b["class"], b["quota"])
                counts = await con.fetchrow(
                    "SELECT count(*) FILTER (WHERE status='CNF') AS cnf, count(*) FILTER (WHERE status='WL') AS wl "
                    "FROM booking_passengers WHERE booking_id=$1",
                    booking_id,
                )
            if counts["wl"]:
                title, body = (
                    "Ticket booked on waitlist",
                    (
                        f"PNR {b['pnr']}: {counts['cnf']} confirmed, {counts['wl']} waitlisted. "
                        "We'll notify you if waitlisted passengers get confirmed."
                    ),
                )
            else:
                title, body = "Ticket confirmed", f"PNR {b['pnr']} is confirmed. Have a safe journey!"
            await notify(con, b["user_id"], "confirmed", title, body, b["pnr"])
        await self.redis.delete(f"hold:{booking_id}")
        return "CONFIRMED"

    # ------------------------------------------------------------------ expiry

    async def expire_holds(self, batch: int = 200) -> int:
        """Release seats from holds that passed their deadline. Safe to run on many workers at once."""
        released = 0
        affected: set[tuple[int, str, str]] = set()
        async with self.pool.acquire() as con, con.transaction():
            rows = await con.fetch(
                "SELECT id, user_id, pnr, run_id, class, quota, from_idx, to_idx FROM bookings "
                "WHERE status='HELD' AND hold_expires_at < now() ORDER BY hold_expires_at LIMIT $1 "
                "FOR UPDATE SKIP LOCKED",
                batch,
            )
            for b in rows:
                await self._release_booking(con, b, "EXPIRED")
                await emit(con, "booking.expired", {"booking_id": str(b["id"]), "pnr": b["pnr"], "run_id": b["run_id"]})
                await notify(
                    con,
                    b["user_id"],
                    "expired",
                    "Seats released",
                    f"PNR {b['pnr']} was not paid within the hold time, so its seats were released.",
                    b["pnr"],
                )
                affected.add((b["run_id"], b["class"], b["quota"]))
                released += 1
            for run_id, cls, quota in affected:
                await self._promote_waitlist(con, run_id, cls, quota)
        for run_id, _, _ in affected:
            await self._bump_version(run_id)
        return released

    async def _release_booking(
        self, con: asyncpg.Connection, b: asyncpg.Record, status: str, refund: int | None = None
    ) -> None:
        mask = domain.segment_mask(b["from_idx"], b["to_idx"])
        seat_ids = [
            r["seat_id"]
            for r in await con.fetch(
                "SELECT seat_id FROM booking_passengers WHERE booking_id=$1 AND seat_id IS NOT NULL", b["id"]
            )
        ]
        await alloc.release(con, seat_ids, mask)
        await con.execute("UPDATE booking_passengers SET status='CAN', seat_id=NULL WHERE booking_id=$1", b["id"])
        await con.execute(
            "UPDATE bookings SET status=$2, cancelled_at=now(), hold_expires_at=NULL, refund_amount=$3 WHERE id=$1",
            b["id"],
            status,
            refund,
        )

    # ------------------------------------------------------------------ cancel (refund saga)

    async def cancel(self, booking_id, user_id) -> dict:
        async with self.pool.acquire() as con, con.transaction():
            b = await con.fetchrow(
                "SELECT b.*, r.departs_at FROM bookings b JOIN train_runs r ON r.id=b.run_id "
                "WHERE b.id=$1 AND b.user_id=$2 FOR UPDATE OF b",
                booking_id,
                user_id,
            )
            if b is None:
                raise BookingError("Booking not found.", 404, "not_found")
            if b["status"] not in ("HELD", "CONFIRMED"):
                raise BookingError(f"This booking is already {b['status'].lower()}.", 409, "bad_state")
            refund = None
            if b["status"] == "CONFIRMED":
                any_cnf = await con.fetchval(
                    "SELECT bool_or(status='CNF') FROM booking_passengers WHERE booking_id=$1", booking_id
                )
                refund = domain.refund_amount(
                    b["quota"], b["class"], b["fare_total"], bool(any_cnf), b["departs_at"], now()
                )
            await self._release_booking(con, b, "CANCELLED", refund)
            if refund:
                pay = await con.fetchval(
                    "SELECT id FROM payments WHERE booking_id=$1 AND status='SUCCEEDED' "
                    "ORDER BY created_at DESC LIMIT 1",
                    booking_id,
                )
                await emit(
                    con, "payment.refund_due", {"booking_id": str(booking_id), "payment_id": str(pay), "amount": refund}
                )
            await emit(con, "booking.cancelled", {"booking_id": str(booking_id), "pnr": b["pnr"], "refund": refund})
            await notify(
                con,
                user_id,
                "cancelled",
                "Booking cancelled",
                f"PNR {b['pnr']} was cancelled."
                + (
                    f" Refund: Rs {refund / 100:,.2f}."
                    if refund
                    else " No refund applies to this ticket."
                    if b["status"] == "CONFIRMED"
                    else ""
                ),
                b["pnr"],
            )
            await self._promote_waitlist(con, b["run_id"], b["class"], b["quota"])
        await self._bump_version(b["run_id"])
        await self.redis.delete(f"hold:{booking_id}")
        return await self.get(booking_id, user_id)

    # ------------------------------------------------------------------ waitlist

    async def _promote_waitlist(self, con: asyncpg.Connection, run_id: int, cls: str, quota: str) -> int:
        """Give freed seats to waitlisted passengers of confirmed bookings, lowest WL number first."""
        waiting = await con.fetch(
            "SELECT p.id, p.booking_id, p.berth_pref, p.wl_number, b.from_idx, b.to_idx, b.user_id, b.pnr "
            "FROM booking_passengers p JOIN bookings b ON b.id=p.booking_id "
            "WHERE b.run_id=$1 AND b.class=$2 AND b.quota=$3 AND b.status='CONFIRMED' AND p.status='WL' "
            "ORDER BY p.wl_number FOR UPDATE OF p",
            run_id,
            cls,
            quota,
        )
        promoted = 0
        for w in waiting:
            want = Want(run_id, cls, quota, domain.segment_mask(w["from_idx"], w["to_idx"]), [w["berth_pref"]])
            seat = (await alloc.allocate(con, want, "skip_locked"))[0]
            if seat is None:
                continue  # a later, shorter journey might still fit
            await con.execute("UPDATE booking_passengers SET status='CNF', seat_id=$2 WHERE id=$1", w["id"], seat)
            await emit(
                con,
                "waitlist.promoted",
                {"booking_id": str(w["booking_id"]), "pnr": w["pnr"], "wl_number": w["wl_number"]},
            )
            await notify(
                con,
                w["user_id"],
                "promoted",
                "Waitlist confirmed",
                f"Good news: a waitlisted passenger on PNR {w['pnr']} (WL {w['wl_number']}) is now confirmed.",
                w["pnr"],
            )
            promoted += 1
        return promoted
