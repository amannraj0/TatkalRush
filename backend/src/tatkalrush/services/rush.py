"""The Tatkal rush simulator.

Recreates 10:00:00 on a sandbox train: thousands of bots try to book the same
few seats at the same instant using a chosen locking strategy. Afterwards it
audits the database: every seat must be held by at most one passenger. With
the deliberately broken "naive" strategy the audit finds double bookings,
which is the point of the comparison.

The sandbox train (kind = 'Simulation') never appears in normal search.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import statistics
import time
from datetime import datetime, timedelta
from datetime import time as dtime
from typing import Any

import asyncpg
from redis.asyncio import Redis

from tatkalrush.domain import IST
from tatkalrush.services.booking import BookingError, BookingService, PassengerIn

SIM_TRAIN = "90999"
STRATEGIES = ("skip_locked", "optimistic", "redis_lock", "naive")
STATE_KEY = "rush:state"
LOCK_KEY = "rush:lock"


async def ensure_sim_train(con: asyncpg.Connection) -> None:
    await con.execute(
        "INSERT INTO trains(number,name,kind,runs_on,classes) "
        "VALUES($1,'Rush Hour Special','Simulation',127,'{3A}') ON CONFLICT DO NOTHING",
        SIM_TRAIN,
    )
    await con.execute(
        "INSERT INTO train_stops(train_number,idx,station_code,arrive_min,depart_min,distance_km) VALUES "
        "($1,0,'RNC',NULL,0,0),($1,1,'NDLS',1380,NULL,1347) ON CONFLICT DO NOTHING",
        SIM_TRAIN,
    )
    bot = await con.fetchval("SELECT id FROM users WHERE email='rush-bots@tatkalrush.invalid'")
    if bot is None:
        await con.execute(
            "INSERT INTO users(email,name,is_guest) VALUES('rush-bots@tatkalrush.invalid','Rush bots',true)"
        )


async def reset_run(con: asyncpg.Connection, seats: int) -> int:
    """A fresh sandbox run with `seats` Tatkal berths in 3A."""
    async with con.transaction():
        old = await con.fetch("SELECT id FROM train_runs WHERE train_number=$1", SIM_TRAIN)
        for r in old:
            bids = [x["id"] for x in await con.fetch("SELECT id FROM bookings WHERE run_id=$1", r["id"])]
            if bids:
                await con.execute("DELETE FROM payments WHERE booking_id = ANY($1::uuid[])", bids)
                await con.execute("DELETE FROM bookings WHERE id = ANY($1::uuid[])", bids)
            await con.execute("DELETE FROM train_runs WHERE id=$1", r["id"])
        jd = datetime.now(IST).date() + timedelta(days=1)
        run_id = await con.fetchval(
            "INSERT INTO train_runs(train_number,journey_date,departs_at) VALUES($1,$2,$3) RETURNING id",
            SIM_TRAIN,
            jd,
            datetime.combine(jd, dtime(23, 0), tzinfo=IST),
        )
        rows = []
        per = 64
        for c in range((seats + per - 1) // per):
            coach = await con.fetchval(
                "INSERT INTO coaches(run_id,class,label,position) VALUES($1,'3A',$2,$3) RETURNING id",
                run_id,
                f"B{c + 1}",
                c + 1,
            )
            for n in range(1, min(per, seats - c * per) + 1):
                rows.append(
                    (run_id, coach, "3A", "TQ", n, ("LB", "MB", "UB", "LB", "MB", "UB", "SL", "SU")[(n - 1) % 8])
                )
        await con.copy_records_to_table(
            "seats", records=rows, columns=["run_id", "coach_id", "class", "quota", "number", "berth"]
        )
    return run_id


class RushSimulator:
    def __init__(self, pool: asyncpg.Pool, redis: Redis, bookings: BookingService, max_users: int = 5000) -> None:
        self.pool, self.redis, self.bookings = pool, redis, bookings
        self.max_users = max_users
        self.task: asyncio.Task | None = None

    async def state(self) -> dict:
        raw = await self.redis.get(STATE_KEY)
        st = json.loads(raw) if raw else {"status": "idle"}
        st["max_users"] = self.max_users
        return st

    async def start(self, users: int, seats: int, strategy: str, concurrency: int = 150) -> dict:
        if strategy not in STRATEGIES:
            raise BookingError("Unknown strategy.")
        if not (10 <= users <= self.max_users and 1 <= seats <= 500 and seats < users):
            raise BookingError(f"Use 10–{self.max_users:,} users and 1–500 seats (fewer seats than users).")
        if not await self.redis.set(LOCK_KEY, "1", nx=True, ex=120):
            raise BookingError("A simulation is already running. Watch it finish, then start another.", 409, "busy")
        async with self.pool.acquire() as con:
            await ensure_sim_train(con)
            run_id = await reset_run(con, seats)
            bot = await con.fetchval("SELECT id FROM users WHERE email='rush-bots@tatkalrush.invalid'")
        await self.redis.incr(f"runver:{run_id}")
        # Publish "running" before returning so a poll right after the 202 never sees the previous run.
        await self._publish(
            {
                "status": "running",
                "strategy": strategy,
                "users": users,
                "seats": seats,
                "done": 0,
                "confirmed": 0,
                "waitlisted": 0,
                "started": time.time(),
            }
        )
        self.task = asyncio.get_running_loop().create_task(self._run(run_id, bot, users, seats, strategy, concurrency))
        return {"status": "running", "run_id": run_id}

    async def prepare(self, seats: int) -> dict:
        if not await self.redis.set(LOCK_KEY, "1", nx=True, ex=120):
            raise BookingError("A simulation is running right now. Try again in a minute.", 409, "busy")
        try:
            async with self.pool.acquire() as con:
                await ensure_sim_train(con)
                run_id = await reset_run(con, seats)
        finally:
            await self.redis.delete(LOCK_KEY)
        await self.redis.incr(f"runver:{run_id}")
        return {"run_id": run_id, "seats": seats, "from": "RNC", "to": "NDLS", "class": "3A", "quota": "TQ"}

    async def audit(self, run_id: int) -> dict:
        """Ground truth from the database: who got which seat, and whether any seat was sold twice."""
        async with self.pool.acquire() as con:
            kind = await con.fetchval(
                "SELECT t.kind FROM train_runs r JOIN trains t ON t.number=r.train_number WHERE r.id=$1", run_id
            )
            if kind != "Simulation":
                raise BookingError("Audits are only available for sandbox trains.", 404, "not_found")
            row = await con.fetchrow(
                "SELECT count(*) FILTER (WHERE p.status='CNF') AS confirmed, "
                "count(*) FILTER (WHERE p.status='WL') AS waitlisted FROM booking_passengers p "
                "JOIN bookings b ON b.id=p.booking_id WHERE b.run_id=$1",
                run_id,
            )
            doubled = await con.fetchval(
                "SELECT count(*) FROM (SELECT p.seat_id FROM booking_passengers p JOIN bookings b ON b.id=p.booking_id "
                "WHERE b.run_id=$1 AND p.seat_id IS NOT NULL GROUP BY p.seat_id HAVING count(*) > 1) x",
                run_id,
            )
            seats = await con.fetchval("SELECT count(*) FROM seats WHERE run_id=$1", run_id)
        return {
            "run_id": run_id,
            "seats": seats,
            "confirmed": row["confirmed"],
            "waitlisted": row["waitlisted"],
            "double_booked_seats": doubled,
        }

    async def _publish(self, st: dict) -> None:
        await self.redis.set(STATE_KEY, json.dumps(st), ex=3600)
        if st.get("status") == "running":
            # Keep the single-simulation lock alive while a slow (e.g. free-tier) run is still making progress.
            await self.redis.expire(LOCK_KEY, 120)

    async def _run(self, run_id: int, bot, users: int, seats: int, strategy: str, concurrency: int) -> None:
        st: dict[str, Any] = {
            "status": "running",
            "strategy": strategy,
            "users": users,
            "seats": seats,
            "done": 0,
            "confirmed": 0,
            "waitlisted": 0,
            "conflicts": 0,
            "errors": 0,
            "started": time.time(),
            "throughput": 0,
            "p50_ms": 0,
            "p95_ms": 0,
            "p99_ms": 0,
            "double_booked": None,
            "seats_sold": None,
        }
        lat: list[float] = []
        sem = asyncio.Semaphore(concurrency)
        start_gun = asyncio.Event()
        run_tag = secrets.token_hex(4)

        async def bot_user(i: int) -> None:
            await start_gun.wait()  # everyone fires at 10:00:00
            async with sem:
                t0 = time.perf_counter()
                try:
                    res = await self.bookings.create(
                        bot,
                        run_id,
                        "RNC",
                        "NDLS",
                        "3A",
                        "TQ",
                        [PassengerIn(f"Bot {i}", 30, "M")],
                        f"rush-{run_tag}-{i}",
                        strategy=strategy,
                        check_window=False,
                    )
                    if res["passengers"][0]["status"] == "CNF":
                        st["confirmed"] += 1
                    else:
                        st["waitlisted"] += 1
                except BookingError as e:
                    if e.code == "conflict":
                        st["conflicts"] += 1
                    else:
                        st["errors"] += 1
                except Exception:  # noqa: BLE001
                    st["errors"] += 1
                finally:
                    lat.append((time.perf_counter() - t0) * 1000)
                    st["done"] += 1

        tasks = [asyncio.create_task(bot_user(i)) for i in range(users)]
        start_gun.set()
        try:
            while not all(t.done() for t in tasks):
                await asyncio.sleep(0.25)
                self._fill_stats(st, lat)
                await self._publish(st)
            await asyncio.gather(*tasks, return_exceptions=True)
            self._fill_stats(st, lat)
            async with self.pool.acquire() as con:
                audit = await con.fetchrow(
                    "SELECT count(*) FILTER (WHERE n > 1) AS doubled, coalesce(sum(n),0) AS holders FROM ("
                    " SELECT s.id, count(p.id) AS n FROM seats s JOIN booking_passengers p ON p.seat_id = s.id"
                    " WHERE s.run_id = $1 GROUP BY s.id) x",
                    run_id,
                )
                st["double_booked"] = audit["doubled"]
                st["seats_sold"] = await con.fetchval(
                    "SELECT count(*) FROM seats WHERE run_id=$1 AND occupied_mask <> 0", run_id
                )
            st["status"] = "finished"
            st["finished"] = time.time()
        except Exception as e:  # noqa: BLE001
            st["status"], st["error"] = "failed", str(e)
        finally:
            await self._publish(st)
            await self.redis.delete(LOCK_KEY)
            await self.redis.lpush(
                "rush:history",
                json.dumps(
                    {
                        k: st[k]
                        for k in (
                            "strategy",
                            "users",
                            "seats",
                            "confirmed",
                            "waitlisted",
                            "conflicts",
                            "errors",
                            "double_booked",
                            "throughput",
                            "p50_ms",
                            "p95_ms",
                            "p99_ms",
                        )
                    }
                ),
            )
            await self.redis.ltrim("rush:history", 0, 19)

    @staticmethod
    def _fill_stats(st: dict, lat: list[float]) -> None:
        elapsed = max(time.time() - st["started"], 1e-6)
        st["elapsed_s"] = round(elapsed, 2)
        st["throughput"] = round(st["done"] / elapsed, 1)
        if len(lat) >= 2:
            q = statistics.quantiles(lat, n=100)
            st["p50_ms"], st["p95_ms"], st["p99_ms"] = round(q[49], 1), round(q[94], 1), round(q[98], 1)
