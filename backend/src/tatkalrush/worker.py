"""Background worker: outbox relay, stream consumer and hold reaper.

On paid plans run this as its own process (`python -m tatkalrush.worker`) and
start the API with RUN_BACKGROUND=false, so a rush on the API does not slow
down event delivery or seat release. Free single-service deployments run the
same loops inside the API process instead. Several workers can run at once:
the relay and the reaper use SKIP LOCKED and the consumer uses a Redis group.
"""

import asyncio
import logging
import signal

from redis.asyncio import Redis

from tatkalrush.config import load
from tatkalrush.db import create_pool, migrate
from tatkalrush.services import events
from tatkalrush.services.booking import BookingService


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = load()
    pool = await create_pool(s.database_url, max_size=5)
    redis = Redis.from_url(s.redis_url)
    await migrate(pool)
    bookings = BookingService(pool, redis, s.alloc_strategy, s.hold_seconds, s.tatkal_always_open)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    logging.info("worker started")
    await events.run_background(pool, redis, bookings, stop, s.seed_days)
    await redis.aclose()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
