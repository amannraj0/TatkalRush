"""Search, availability and seat maps.

Availability is read far more often than seats are booked (everyone refreshes
during a rush), so counts are cached in Redis. The cache key includes a
per-run version number that every booking, expiry and cancellation bumps, so a
cached answer is never older than the last change plus a 5-second safety TTL.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import asyncpg
from redis.asyncio import Redis

from tatkalrush import domain

CACHE_TTL = 5


class InventoryService:
    def __init__(self, pool: asyncpg.Pool, redis: Redis, tatkal_always_open: bool) -> None:
        self.pool, self.redis = pool, redis
        self.tatkal_always_open = tatkal_always_open
        self.cache_hits = 0
        self.cache_misses = 0

    async def stations(self, q: str = "", limit: int = 12) -> list[dict]:
        q = q.strip()
        async with self.pool.acquire() as con:
            if q:
                rows = await con.fetch(
                    "SELECT code,name,city,state FROM stations WHERE code ILIKE $1 OR name ILIKE $2 OR city ILIKE $2 "
                    "ORDER BY (code ILIKE $1) DESC, (city ILIKE $3) DESC, name LIMIT $4",
                    q,
                    f"%{q}%",
                    f"{q}%",
                    limit,
                )
            else:
                rows = await con.fetch("SELECT code,name,city,state FROM stations ORDER BY city LIMIT $1", limit)
        return [dict(r) for r in rows]

    async def search(self, from_code: str, to_code: str, journey: date, now: datetime) -> list[dict]:
        """Trains that stop at `from_code` and later at `to_code`, departing `from_code` on `journey`."""
        async with self.pool.acquire() as con:
            rows = await con.fetch(
                """
                SELECT r.id AS run_id, r.train_number, r.journey_date, r.departs_at, t.name, t.kind, t.classes,
                       a.idx AS a_idx, a.depart_min, a.distance_km AS a_km,
                       b.idx AS b_idx, b.arrive_min, b.distance_km AS b_km
                FROM train_stops a
                JOIN train_stops b ON b.train_number = a.train_number AND b.idx > a.idx
                JOIN trains t ON t.number = a.train_number
                JOIN train_runs r ON r.train_number = a.train_number
                WHERE a.station_code = $1 AND b.station_code = $2 AND t.kind <> 'Simulation'
                  AND (r.departs_at + make_interval(mins => a.depart_min)) AT TIME ZONE 'Asia/Kolkata' >= $3::date
                  AND (r.departs_at + make_interval(mins => a.depart_min)) AT TIME ZONE 'Asia/Kolkata' < $3::date + 1
                ORDER BY r.departs_at + make_interval(mins => a.depart_min)
                """,
                from_code.upper(),
                to_code.upper(),
                journey,
            )
            out = []
            for r in rows:
                dep = (r["departs_at"] + timedelta(minutes=r["depart_min"])).astimezone(domain.IST)
                arr = (r["departs_at"] + timedelta(minutes=r["arrive_min"])).astimezone(domain.IST)
                km = r["b_km"] - r["a_km"]
                avail = []
                for cls in r["classes"]:
                    for quota in ("GN", "TQ"):
                        a = await self.availability(con, r["run_id"], cls, quota, r["a_idx"], r["b_idx"])
                        fare = domain.fare_per_passenger(cls, quota, km)
                        window = domain.booking_window_error(
                            cls, quota, r["journey_date"], r["departs_at"], now, self.tatkal_always_open
                        )
                        avail.append(
                            {
                                "class": cls,
                                "class_name": domain.CLASSES[cls]["name"],
                                "quota": quota,
                                **a,
                                "fare": fare.as_dict(),
                                "bookable": window is None,
                                "reason": window,
                                "tatkal_opens_at": domain.tatkal_opens_at(cls, r["journey_date"]).isoformat()
                                if quota == "TQ"
                                else None,
                            }
                        )
                out.append(
                    {
                        "run_id": r["run_id"],
                        "number": r["train_number"],
                        "name": r["name"],
                        "kind": r["kind"],
                        "journey_date": r["journey_date"].isoformat(),
                        "from": {"code": from_code.upper(), "idx": r["a_idx"], "time": dep.isoformat()},
                        "to": {"code": to_code.upper(), "idx": r["b_idx"], "time": arr.isoformat()},
                        "duration_min": r["arrive_min"] - r["depart_min"],
                        "distance_km": km,
                        "availability": avail,
                    }
                )
            return out

    async def availability(
        self, con: asyncpg.Connection, run_id: int, cls: str, quota: str, a_idx: int, b_idx: int
    ) -> dict:
        ver = await self.redis.get(f"runver:{run_id}") or b"0"
        key = f"avail:{run_id}:{ver.decode() if isinstance(ver, bytes) else ver}:{cls}:{quota}:{a_idx}:{b_idx}"
        cached = await self.redis.get(key)
        if cached:
            self.cache_hits += 1
            return json.loads(cached)
        self.cache_misses += 1
        mask = domain.segment_mask(a_idx, b_idx)
        row = await con.fetchrow(
            "SELECT count(*) FILTER (WHERE (occupied_mask & $4) = 0) AS free, count(*) AS total "
            "FROM seats WHERE run_id=$1 AND class=$2 AND quota=$3",
            run_id,
            cls,
            quota,
            mask,
        )
        wl = await con.fetchval(
            "SELECT count(*) FROM booking_passengers p JOIN bookings b ON b.id=p.booking_id "
            "WHERE b.run_id=$1 AND b.class=$2 AND b.quota=$3 AND p.status='WL' AND b.status IN ('HELD','CONFIRMED')",
            run_id,
            cls,
            quota,
        )
        res = {
            "free": row["free"],
            "total": row["total"],
            "waitlist": wl,
            "status": f"AVAILABLE {row['free']}"
            if row["free"]
            else (f"WL {wl + 1}" if row["total"] else "NOT AVAILABLE"),
        }
        await self.redis.set(key, json.dumps(res), ex=CACHE_TTL)
        return res

    async def quote(self, run_id: int, from_code: str, to_code: str, cls: str, quota: str, now: datetime) -> dict:
        """Everything the booking page needs for one train, class and quota."""
        async with self.pool.acquire() as con:
            r = await con.fetchrow(
                """
                SELECT r.id AS run_id, r.train_number, r.journey_date, r.departs_at, t.name, t.kind, t.classes,
                       a.idx AS a_idx, a.depart_min, a.distance_km AS a_km, b.idx AS b_idx, b.arrive_min,
                       b.distance_km AS b_km
                FROM train_runs r JOIN trains t ON t.number = r.train_number
                JOIN train_stops a ON a.train_number = r.train_number AND a.station_code = $2
                JOIN train_stops b ON b.train_number = r.train_number AND b.station_code = $3
                WHERE r.id = $1 AND b.idx > a.idx
                """,
                run_id,
                from_code.upper(),
                to_code.upper(),
            )
            if r is None or cls not in r["classes"]:
                return {}
            avail = await self.availability(con, run_id, cls, quota, r["a_idx"], r["b_idx"])
        km = r["b_km"] - r["a_km"]
        dep = (r["departs_at"] + timedelta(minutes=r["depart_min"])).astimezone(domain.IST)
        arr = (r["departs_at"] + timedelta(minutes=r["arrive_min"])).astimezone(domain.IST)
        window = domain.booking_window_error(
            cls, quota, r["journey_date"], r["departs_at"], now, self.tatkal_always_open
        )
        return {
            "run_id": run_id,
            "number": r["train_number"],
            "name": r["name"],
            "kind": r["kind"],
            "journey_date": r["journey_date"].isoformat(),
            "from": {"code": from_code.upper(), "idx": r["a_idx"], "time": dep.isoformat()},
            "to": {"code": to_code.upper(), "idx": r["b_idx"], "time": arr.isoformat()},
            "duration_min": r["arrive_min"] - r["depart_min"],
            "distance_km": km,
            "availability": {
                "class": cls,
                "class_name": domain.CLASSES[cls]["name"],
                "quota": quota,
                **avail,
                "fare": domain.fare_per_passenger(cls, quota, km).as_dict(),
                "bookable": window is None,
                "reason": window,
                "tatkal_opens_at": None,
            },
            "max_passengers": domain.MAX_PASSENGERS[quota],
        }

    async def schedule(self, train_number: str) -> dict:
        async with self.pool.acquire() as con:
            t = await con.fetchrow("SELECT * FROM trains WHERE number=$1", train_number)
            if t is None:
                return {}
            stops = await con.fetch(
                "SELECT s.idx, s.station_code, st.name, st.city, s.arrive_min, s.depart_min, s.distance_km "
                "FROM train_stops s JOIN stations st ON st.code=s.station_code WHERE s.train_number=$1 ORDER BY idx",
                train_number,
            )
        return {
            "number": t["number"],
            "name": t["name"],
            "kind": t["kind"],
            "classes": t["classes"],
            "stops": [dict(s) for s in stops],
        }

    async def seat_map(self, run_id: int, cls: str, a_idx: int, b_idx: int) -> dict:
        mask = domain.segment_mask(a_idx, b_idx)
        async with self.pool.acquire() as con:
            coaches = await con.fetch(
                "SELECT id,label,position FROM coaches WHERE run_id=$1 AND class=$2 ORDER BY position", run_id, cls
            )
            seats = await con.fetch(
                "SELECT s.coach_id, s.number, s.berth, s.quota, (s.occupied_mask & $3) <> 0 AS taken "
                "FROM seats s WHERE s.run_id=$1 AND s.class=$2 ORDER BY s.coach_id, s.number",
                run_id,
                cls,
                mask,
            )
        by_coach: dict[int, list] = {c["id"]: [] for c in coaches}
        for s in seats:
            by_coach[s["coach_id"]].append(
                {"n": s["number"], "berth": s["berth"], "quota": s["quota"], "taken": s["taken"]}
            )
        return {
            "class": cls,
            "layout": domain.CLASSES[cls]["layout"],
            "coaches": [{"label": c["label"], "seats": by_coach[c["id"]]} for c in coaches],
        }
