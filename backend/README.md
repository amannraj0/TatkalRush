# TatkalRush API (Python)

FastAPI service with asyncpg and Redis. Owns the timetable, seat allocation, bookings, payments, events and the Rush Lab.

```
src/tatkalrush/
  app.py           routes, middleware (CSRF, rate limits, headers, metrics), app factory
  config.py        settings from environment variables
  db.py            connection pool and migrations
  domain.py        pure rules: segment masks, berths, fares, Tatkal windows, refunds, PNRs
  security.py      scrypt passwords, sessions, Redis token buckets, admission tokens
  paygate.py       simulated payment provider with signed webhooks
  seed.py          stations, trains and a rolling window of train runs
  worker.py        background worker entry point
  services/
    inventory.py   search, availability (cached), schedules, seat maps
    alloc.py       the four seat-allocation strategies
    booking.py     hold, confirm, cancel, expire, waitlist promotion
    payments.py    payment start and webhook handling
    events.py      outbox relay, Redis Streams consumer, background loops
    rush.py        Rush Lab simulator and database audit
  migrations/      SQL schema
tests/             pytest suite (real Postgres and Redis)
```

```bash
pip install -e ".[dev]"
uvicorn tatkalrush.app:create_app --factory --reload --port 8000
pytest -q
```

API reference: `/api/docs` on a running server. Settings: [../docs/DEPLOY.md](../docs/DEPLOY.md#environment-variables-api).
