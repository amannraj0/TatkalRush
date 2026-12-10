"""Outbox relay and stream consumers.

relay:   PostgreSQL outbox -> Redis Stream `events` (at-least-once; rows are
         marked published only after XADD succeeds; SKIP LOCKED lets several
         relays run side by side).
stats:   consumer group that turns events into per-second counters and a
         live activity feed for the dashboard. Consumers must be idempotent
         because delivery is at-least-once: the feed dedupes on outbox id.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import asyncpg
from redis.asyncio import Redis
from redis.exceptions import ResponseError

from tatkalrush.seed import seed

log = logging.getLogger(__name__)

STREAM = "events"
GROUP = "stats"
FEED = "feed:recent"


async def relay_once(pool: asyncpg.Pool, redis: Redis, batch: int = 200) -> int:
    async with pool.acquire() as con, con.transaction():
        rows = await con.fetch(
            "SELECT id, topic, payload, created_at FROM outbox WHERE published_at IS NULL "
            "ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED",
            batch,
        )
        if not rows:
            return 0
        pipe = redis.pipeline(transaction=False)
        for r in rows:
            pipe.xadd(
                STREAM,
                {"id": r["id"], "topic": r["topic"], "payload": r["payload"], "at": r["created_at"].isoformat()},
                maxlen=50_000,
                approximate=True,
            )
        await pipe.execute()
        await con.execute("UPDATE outbox SET published_at=now() WHERE id = ANY($1::bigint[])", [r["id"] for r in rows])
        return len(rows)


async def ensure_group(redis: Redis) -> None:
    try:
        await redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise


async def consume_once(redis: Redis, consumer: str = "c1", block_ms: int = 500) -> int:
    resp: Any = await redis.xreadgroup(GROUP, consumer, {STREAM: ">"}, count=500, block=block_ms)
    n = 0
    for _, messages in resp or []:
        pipe = redis.pipeline(transaction=False)
        for msg_id, fields in messages:
            f = {
                k.decode() if isinstance(k, bytes) else k: v.decode() if isinstance(v, bytes) else v
                for k, v in fields.items()
            }
            sec = int(time.time())
            topic = f["topic"]
            pipe.hincrby(f"rate:{sec}", topic, 1)
            pipe.expire(f"rate:{sec}", 180)
            pipe.hincrby("totals", topic, 1)
            if await redis.set(f"seen:{f['id']}", 1, nx=True, ex=3600):  # dedupe redeliveries for the feed
                payload = json.loads(f["payload"])
                pipe.lpush(
                    FEED,
                    json.dumps(
                        {
                            "topic": topic,
                            "at": f["at"],
                            **{
                                k: payload.get(k)
                                for k in ("pnr", "class", "quota", "confirmed", "waitlisted", "refund")
                            },
                        }
                    ),
                )
                pipe.ltrim(FEED, 0, 49)
            pipe.xack(STREAM, GROUP, msg_id)
            n += 1
        await pipe.execute()
    return n


async def run_background(pool: asyncpg.Pool, redis: Redis, bookings, stop: asyncio.Event, seed_days: int = 7) -> None:
    """Relay, consumer, hold reaper and timetable top-up loops."""

    async def top_up() -> bool:
        # Long-running servers keep a rolling window of future trains; idempotent and lock-protected.
        await seed(pool, seed_days)
        return False

    await ensure_group(redis)

    async def loop(name: str, fn, idle: float) -> None:
        while not stop.is_set():
            try:
                did = await fn()
                if not did:
                    await asyncio.wait_for(stop.wait(), idle)
            except TimeoutError:
                pass
            except Exception:  # noqa: BLE001 - keep the loop alive, log and back off
                log.exception("%s loop failed", name)
                await asyncio.sleep(2)

    await asyncio.gather(
        loop("relay", lambda: relay_once(pool, redis), 0.2),
        loop("consumer", lambda: consume_once(redis, block_ms=300), 0.05),
        loop("reaper", bookings.expire_holds, 1.0),
        loop("timetable", top_up, 6 * 3600),
    )
