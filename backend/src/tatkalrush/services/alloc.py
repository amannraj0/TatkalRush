"""Seat allocation under heavy concurrency.

Thousands of requests can race for the same few seats at 10:00:00. Every
strategy below must guarantee one thing: two passengers never get the same
seat for overlapping parts of the journey. They differ in how they wait.

skip_locked (default, pessimistic)
    Choose the best berths from an unlocked read, then lock exactly those with
    SELECT ... FOR UPDATE SKIP LOCKED; any that another booking grabbed first are
    replaced by other free berths, again with SKIP LOCKED. Competing transactions
    skip locked rows instead of queueing behind them, so a rush spreads across
    free seats with no waiting. Only berths that will really be taken are ever
    locked: locking spare candidates would make other users skip them and be
    waitlisted while a berth was still free.

optimistic
    Read candidates without locks, then UPDATE ... WHERE version = <read
    version> AND the seat is still free. A conflict updates 0 rows and that
    passenger retries with fresh candidates. No locks held; wasted work under
    heavy contention.

redis_lock
    One Redis lock (SET NX PX + compare-and-delete) per (run, class, quota)
    around the whole transaction. Simple, but serializes every booking for
    that train class and depends on Redis being up. The UPDATE still checks
    the mask as a safety net, because a lock can expire under a long GC pause.

naive (benchmark only)
    Read, then blindly write. Exists to show double-booking in the race test.
"""

from __future__ import annotations

import asyncio
import random
import secrets
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import asyncpg
from redis.asyncio import Redis

from tatkalrush.domain import CLASSES, berth_preference_order

CANDIDATE_FACTOR = 4
OPTIMISTIC_ROUNDS = 6


@dataclass(frozen=True)
class Want:
    run_id: int
    cls: str
    quota: str
    mask: int
    prefs: list[str | None]  # one per passenger


class AllocationConflict(Exception):
    pass


def choose(cands: list[asyncpg.Record], want: Want) -> list[int | None]:
    """Pick one seat per passenger: keep the group in one coach where possible, honour berth preferences,
    and prefer seats that are already partly used (packs short journeys together, leaving whole seats free)."""
    layout = CLASSES[want.cls]["layout"]
    by_coach: dict[int, list[asyncpg.Record]] = defaultdict(list)
    for c in cands:
        by_coach[c["coach_id"]].append(c)
    n = len(want.prefs)
    # Coaches that can seat everyone first, then the fullest coach.
    coaches = sorted(by_coach, key=lambda k: (len(by_coach[k]) < n, -len(by_coach[k]), k))
    pool = [s for k in coaches for s in by_coach[k]]
    taken: set[int] = set()
    out: list[int | None] = []
    for pref in want.prefs:
        order = berth_preference_order(pref, layout)
        best = None
        for berth in order:
            for s in pool:
                if s["id"] not in taken and s["berth"] == berth:
                    best = s
                    break
            if best:
                break
        if best is None:
            best = next((s for s in pool if s["id"] not in taken), None)
        if best is None:
            out.append(None)
        else:
            taken.add(best["id"])
            out.append(best["id"])
    return out


_CANDIDATES = """
SELECT id, coach_id, berth, version, occupied_mask
FROM seats
WHERE run_id = $1 AND class = $2 AND quota = $3 AND (occupied_mask & $4) = 0
ORDER BY (occupied_mask <> 0) DESC, coach_id, number
LIMIT $5
"""

# Any free berth not already ours, for passengers whose preferred berth was taken first.
_FALLBACK = """
SELECT id
FROM seats
WHERE run_id = $1 AND class = $2 AND quota = $3 AND (occupied_mask & $4) = 0 AND id <> ALL($6::bigint[])
ORDER BY (occupied_mask <> 0) DESC, coach_id, number
LIMIT $5
FOR UPDATE SKIP LOCKED
"""


async def _take(con: asyncpg.Connection, ids: list[int], mask: int) -> None:
    """Mark seats as occupied for the journey. The mask check is a safety net: if it ever matches fewer
    rows than expected (for example a Redis lock that expired early) the whole booking is aborted."""
    updated = await con.fetch(
        "UPDATE seats SET occupied_mask = occupied_mask | $2, version = version + 1 "
        "WHERE id = ANY($1::bigint[]) AND (occupied_mask & $2) = 0 RETURNING id",
        ids,
        mask,
    )
    if len(updated) != len(ids):
        raise AllocationConflict("seat taken concurrently")


async def allocate(con: asyncpg.Connection, want: Want, strategy: str) -> list[int | None]:
    """Allocate seats inside the caller's transaction. Returns a seat id or None (waitlist) per passenger."""
    n = len(want.prefs)
    limit = max(n * CANDIDATE_FACTOR, 8)
    if strategy == "skip_locked":
        # 1. Pick the best berths (group together, honour preferences) from an unlocked read.
        cands = await con.fetch(_CANDIDATES, want.run_id, want.cls, want.quota, want.mask, limit)
        picked = choose(cands, want)
        wanted = [s for s in picked if s is not None]
        got: set[int] = set()
        if wanted:
            # 2. Lock exactly those berths; ones another booking holds right now are skipped, not waited for.
            rows = await con.fetch(
                "SELECT id FROM seats WHERE id = ANY($1::bigint[]) AND (occupied_mask & $2) = 0 FOR UPDATE SKIP LOCKED",
                wanted,
                want.mask,
            )
            got = {r["id"] for r in rows}
        result: list[int | None] = [s if s in got else None for s in picked]
        missing = [i for i, s in enumerate(result) if s is None]
        if missing:
            # 3. Replace lost picks with any other free berth, still without waiting on anyone.
            rows = await con.fetch(_FALLBACK, want.run_id, want.cls, want.quota, want.mask, len(missing), list(got))
            for i, r in zip(missing, rows, strict=False):
                result[i] = r["id"]
        ids = [s for s in result if s is not None]
        if ids:
            await _take(con, ids, want.mask)
        return result

    if strategy == "redis_lock":
        # The Redis lock already serialises this train class, so a plain read is enough.
        cands = await con.fetch(_CANDIDATES, want.run_id, want.cls, want.quota, want.mask, limit)
        picked = choose(cands, want)
        ids = [s for s in picked if s is not None]
        if ids:
            await _take(con, ids, want.mask)
        return picked

    if strategy == "optimistic":
        result = [None] * n
        pending = list(range(n))
        for attempt in range(OPTIMISTIC_ROUNDS):
            cands = await con.fetch(
                _CANDIDATES,
                want.run_id,
                want.cls,
                want.quota,
                want.mask,
                max(len(pending) * CANDIDATE_FACTOR, 8) + attempt * 8,
            )
            if not cands:
                break
            cands_list = list(cands)
            if attempt:  # after a conflict, spread out so racers stop colliding on the same rows
                random.shuffle(cands_list)
            sub = Want(want.run_id, want.cls, want.quota, want.mask, [want.prefs[i] for i in pending])
            picked = choose(cands_list, sub)
            versions = {c["id"]: c["version"] for c in cands}
            still = []
            for i, seat in zip(pending, picked, strict=True):
                if seat is None:
                    still.append(i)
                    continue
                ok = await con.fetchval(
                    "UPDATE seats SET occupied_mask = occupied_mask | $3, version = version + 1 "
                    "WHERE id = $1 AND version = $2 AND (occupied_mask & $3) = 0 RETURNING id",
                    seat,
                    versions[seat],
                    want.mask,
                )
                if ok:
                    result[i] = seat
                else:
                    still.append(i)
            pending = still
            if not pending:
                break
            await asyncio.sleep(random.uniform(0, 0.004 * (attempt + 1)))
        return result

    if strategy == "naive":
        cands = await con.fetch(_CANDIDATES, want.run_id, want.cls, want.quota, want.mask, limit)
        picked = choose(cands, want)
        masks = {c["id"]: c["occupied_mask"] for c in cands}
        await asyncio.sleep(0.002)  # widen the race window, as real request handling would
        for seat in picked:
            if seat is not None:
                await con.execute("UPDATE seats SET occupied_mask = $2 WHERE id = $1", seat, masks[seat] | want.mask)
        return picked

    raise ValueError(strategy)


async def release(con: asyncpg.Connection, seat_ids: list[int], mask: int) -> None:
    if seat_ids:
        await con.execute(
            "UPDATE seats SET occupied_mask = occupied_mask & ~$2::bigint, version = version + 1 "
            "WHERE id = ANY($1::bigint[])",
            seat_ids,
            mask,
        )


# ------------------------------------------------------------------ Redis lock

_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"


@asynccontextmanager
async def redis_lock(redis: Redis, key: str, ttl_ms: int = 5000, wait_s: float = 8.0) -> AsyncIterator[None]:
    """A single-instance Redis lock: SET NX PX with a random token, released only by its owner."""
    token = secrets.token_hex(8)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_s
    delay = 0.002
    while not await redis.set(key, token, nx=True, px=ttl_ms):
        if loop.time() > deadline:
            raise AllocationConflict("timed out waiting for the booking lock")
        await asyncio.sleep(delay + random.uniform(0, delay))
        delay = min(delay * 2, 0.05)
    try:
        yield
    finally:
        await redis.eval(_RELEASE, 1, key, token)
