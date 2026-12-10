"""PostgreSQL connection pool and migrations."""

from __future__ import annotations

import logging
from importlib import resources
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

log = logging.getLogger(__name__)


# libpq options that asyncpg does not understand. asyncpg would send them to the server as
# settings and the connection would fail, so drop them (hosted providers such as Neon add them).
_LIBPQ_ONLY = {"channel_binding", "target_session_attrs", "gssencmode", "options"}


def normalize_dsn(dsn: str) -> tuple[str, bool]:
    """Return (dsn usable by asyncpg, whether it points at a transaction-mode pooler)."""
    parts = urlsplit(dsn)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in _LIBPQ_ONLY]
    pooled = "-pooler." in (parts.hostname or "") or parts.port == 6543
    return urlunsplit(parts._replace(query=urlencode(query))), pooled


async def create_pool(dsn: str, min_size: int = 2, max_size: int = 20) -> asyncpg.Pool:
    dsn, pooled = normalize_dsn(dsn)
    if pooled:
        log.warning("DATABASE_URL points at a connection pooler; use the direct connection for best results")
    pool = await asyncpg.create_pool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        command_timeout=15,
        # Transaction-mode poolers cannot keep prepared statements between transactions.
        statement_cache_size=0 if pooled else 200,
    )
    if pool is None:
        raise RuntimeError("could not create the database pool")
    return pool


async def migrate(pool: asyncpg.Pool) -> None:
    """Apply every migrations/NNN_*.sql file that has not been applied yet, in order, once.

    An advisory lock makes this safe when several API instances start at the same time.
    """
    files = sorted(
        (f for f in resources.files("tatkalrush.migrations").iterdir() if f.name.endswith(".sql")), key=lambda f: f.name
    )
    async with pool.acquire() as con:
        await con.execute("SELECT pg_advisory_lock(727274)")
        try:
            await con.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r["version"] for r in await con.fetch("SELECT version FROM schema_migrations")}
            for f in files:
                if f.name in done:
                    continue
                log.info("applying migration %s", f.name)
                async with con.transaction():
                    await con.execute(f.read_text())
                    await con.execute("INSERT INTO schema_migrations(version) VALUES($1)", f.name)
        finally:
            await con.execute("SELECT pg_advisory_unlock(727274)")
