"""Tests run against real PostgreSQL and Redis (CI starts them as services).

TEST_DATABASE_URL / TEST_REDIS_URL point at throwaway instances: the schema
and Redis database are wiped at the start of the session.
"""

import os
from datetime import datetime, timedelta

import asyncpg
import pytest
from redis.asyncio import Redis

from tatkalrush.db import create_pool, migrate
from tatkalrush.domain import IST
from tatkalrush.seed import seed
from tatkalrush.services.booking import BookingService

DB = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5432/tatkal_test")
REDIS = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


@pytest.fixture(scope="session")
async def pool():
    con = await asyncpg.connect(DB)
    await con.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    await con.close()
    p = await create_pool(DB, max_size=40)
    await migrate(p)
    await seed(p, days=3, coach_scale=0.5)
    yield p
    await p.close()


@pytest.fixture(scope="session")
async def redis():
    r = Redis.from_url(REDIS)
    await r.flushdb()
    yield r
    await r.aclose()


@pytest.fixture
async def user(pool):
    async with pool.acquire() as con:
        return await con.fetchval("INSERT INTO users(name, is_guest) VALUES('Test user', true) RETURNING id")


@pytest.fixture
def svc(pool, redis):
    return BookingService(pool, redis, "skip_locked", hold_seconds=300, tatkal_always_open=True)


async def make_run(pool, seats: int, quota: str = "TQ", stops=("RNC", "GAYA", "NDLS"), cls: str = "3A") -> int:
    """A tiny private train run with exactly `seats` berths, for precise concurrency tests."""
    async with pool.acquire() as con, con.transaction():
        num = str(await con.fetchval("SELECT 70000 + count(*) FROM trains"))
        await con.execute(
            "INSERT INTO trains(number,name,kind,runs_on,classes) VALUES($1,'Test Express','Test',127,$2)", num, [cls]
        )
        for i, code in enumerate(stops):
            await con.execute(
                "INSERT INTO train_stops(train_number,idx,station_code,arrive_min,depart_min,distance_km) "
                "VALUES($1,$2,$3,$4,$5,$6)",
                num,
                i,
                code,
                None if i == 0 else i * 300,
                None if i == len(stops) - 1 else i * 300 + 5,
                i * 450,
            )
        jd = (datetime.now(IST) + timedelta(days=2)).date()
        run = await con.fetchval(
            "INSERT INTO train_runs(train_number,journey_date,departs_at) VALUES($1,$2,$3) RETURNING id",
            num,
            jd,
            datetime.now(IST) + timedelta(days=2),
        )
        coach = await con.fetchval(
            "INSERT INTO coaches(run_id,class,label,position) VALUES($1,$2,'B1',1) RETURNING id", run, cls
        )
        berths = ("LB", "MB", "UB", "LB", "MB", "UB", "SL", "SU")
        await con.executemany(
            "INSERT INTO seats(run_id,coach_id,class,quota,number,berth) VALUES($1,$2,$3,$4,$5,$6)",
            [(run, coach, cls, quota, n, berths[(n - 1) % 8]) for n in range(1, seats + 1)],
        )
        return run
