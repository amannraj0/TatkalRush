# Architecture

TatkalRush is a train-booking system designed around a single peak: the second the Tatkal window opens. Everything else (search, tickets, refunds) is ordinary; this document explains the parts that make the peak safe.

## Components

```
                 ┌──────────────────────────────────────────────┐
  Browser ──────▶│ Netlify: static React app + /api/* proxy     │
                 └───────────────────────┬──────────────────────┘
                                         │ same origin, so the session cookie is first-party
                 ┌───────────────────────▼──────────────────────┐
                 │ Go gateway (optional)                        │
                 │  · FIFO waiting room, admits N per second    │
                 │  · signs admission tokens (HMAC-SHA256)      │
                 │  · per-IP token bucket, reverse proxy        │
                 └───────────────────────┬──────────────────────┘
                 ┌───────────────────────▼──────────────────────┐
                 │ Python API (FastAPI, uvicorn, asyncpg)       │
                 │  routes → services:                          │
                 │   inventory  search, availability, seat map  │
                 │   booking    hold, confirm, cancel, waitlist │
                 │   alloc      skip_locked / optimistic /      │
                 │              redis_lock / naive              │
                 │   payments ⇄ PayGate (in-process ASGI app)   │
                 │   events     outbox relay, stream consumer   │
                 │   rush       Rush Lab simulator + audit      │
                 └──────────┬───────────────────────┬───────────┘
                            │                       │
                 ┌──────────▼─────────┐  ┌──────────▼──────────────┐
                 │ PostgreSQL 16      │  │ Redis 7                 │
                 │ source of truth    │  │ sessions, rate limits,  │
                 │                    │  │ availability cache,     │
                 │                    │  │ events stream, counters │
                 └────────────────────┘  └─────────────────────────┘
```

On the free deployment the API runs the background loops itself (`RUN_BACKGROUND=true`). In `docker-compose.yml` they run in a separate `worker` container and the API is stateless, so it scales to several replicas: every correctness guarantee lives in Postgres, not in process memory.

## Data model

| Table | Holds |
|---|---|
| `stations`, `trains`, `train_stops` | Timetable: 32 stations, 26 trains, stop order and times |
| `train_runs` | One train on one date |
| `coaches`, `seats` | Every berth of every run. `seats.occupied_mask` is a 64-bit mask of booked route segments; `seats.version` supports optimistic locking |
| `users`, `saved_passengers` | Accounts (and guest accounts), stored traveller details |
| `bookings` | One PNR. `status`: `HELD`, `CONFIRMED`, `EXPIRED`, `CANCELLED`. `UNIQUE(user_id, idempotency_key)` |
| `booking_passengers` | Per passenger: `CNF` with coach/berth, `WL` with a number, or `CAN` |
| `waitlist_counters` | Gap-free waitlist numbering per run and class |
| `payments` | `CREATED`, `SUCCEEDED`, `FAILED`, `REFUNDED`. `UNIQUE(idempotency_key)` |
| `outbox` | Events written in the same transaction as the change they describe |
| `notifications` | Per-user messages shown in the bell drawer |

### Segment masks

A train with stops `A → B → C → D` has segments `A-B`, `B-C`, `C-D`, which are bits 0, 1 and 2. A booking from `B` to `D` needs bits 1 and 2 (`0b110`). A berth is free for that journey when `occupied_mask & 0b110 = 0`, and booking it sets `occupied_mask |= 0b110`. Another passenger travelling `A → B` (`0b001`) can use the same berth. This matches how real railways resell berths on partial routes, and the check is a single integer operation inside the locked row.

## The booking lifecycle

```
             POST /api/bookings (Idempotency-Key)
                         │
            ┌────────────▼────────────┐
            │ berths free?            │── no ──▶ waitlisted (WL n), still HELD for payment
            └────────────┬────────────┘
                         │ yes: lock rows, set mask bits
                    ┌────▼────┐   5 min, no payment    ┌─────────┐
                    │  HELD   │───────────────────────▶│ EXPIRED │  berths released,
                    └────┬────┘   (reaper)             └─────────┘  waitlist promoted
                         │ signed webhook: payment SUCCEEDED
                    ┌────▼──────┐   user cancels     ┌───────────┐
                    │ CONFIRMED │───────────────────▶│ CANCELLED │  refund by rules,
                    └───────────┘                    └───────────┘  waitlist promoted
```

* A payment webhook that arrives after the hold expired is still accepted, and the money is refunded automatically. The system never keeps money for a ticket it did not issue.
* Waitlist promotion runs whenever berths come back (cancel, expiry) and when a booking is confirmed. Waitlisted passengers are tried oldest first, and each gets a berth only if one is free for their exact journey.
* Waitlist numbers are taken at the end of the booking transaction, so a rolled-back booking never burns a number.

## Seat allocation strategies

All strategies run inside one database transaction per booking and are selectable per request in the Rush Lab.

| Strategy | How | Trade-off |
|---|---|---|
| `skip_locked` (default) | Choose the best berths from an unlocked read, lock exactly those with `FOR UPDATE SKIP LOCKED`, replace any lost pick with another free berth (also `SKIP LOCKED`) | Never waits and never retries; only berths really being taken are locked, so nobody is waitlisted while a berth is free |
| `optimistic` | Read free berths without locks; `UPDATE … WHERE id=$1 AND version=$2`; retry on conflict | No locks held; retries rise sharply at 10:00 |
| `redis_lock` | `SET key NX PX` per train-class, release by a Lua compare-and-delete | Simple and correct but serialises a class; slowest at peak |
| `naive` | Read, then write, nothing in between | Broken on purpose. Refused unless `BENCHMARK_MODE` is on or the target is the Rush Lab sandbox train |

## Payments

PayGate is a small Starlette app that behaves like a real gateway: `POST /payments` with an `Idempotency-Key` (a different body under the same key is rejected with 409), a hosted "approve in your UPI app" step, and a webhook signed with HMAC-SHA256 over the timestamp and body. Webhooks are retried with exponential backoff. The API verifies the signature and timestamp, and confirming a booking is idempotent, so duplicate or late deliveries are safe. The app is mounted in-process through `httpx.ASGITransport`, so the demo needs no second server, but the API talks to it over HTTP semantics exactly as it would to a real provider.

## Events

Every state change inserts a row in `outbox` in the same transaction. The relay moves unpublished rows to the Redis Stream `events` (`FOR UPDATE SKIP LOCKED`, so several relays can run). A consumer group `stats` maintains per-second counters and the activity feed used by the ticker, the home page and the operations dashboard. Because the event is committed with the change, an event is never lost, and none is ever published for a change that rolled back.

## Waiting room and admission

The Go gateway holds a FIFO queue in memory. `POST /queue/join` returns a ticket, `GET /queue/status` reports position and ETA, and when a ticket is admitted the gateway sets a `tr_admit` cookie containing `subject.expiry.hmac`. With `REQUIRE_ADMISSION=true` the Python API verifies that token on `POST /api/bookings`, using the same secret and the same byte format. A shared test vector in both test suites keeps the two implementations in step. Abandoned tickets (no poll for a while) are dropped, so they do not consume admission capacity.

## Caching

Availability for a run is cached in Redis under `avail:{run}:{version}:{class}:{quota}:{from}:{to}`, where `runver:{run}` is incremented by every booking, cancel and expiry for that run. Readers never see a count older than the last change plus a 5-second TTL, and a rush on one train does not invalidate any other. Timetable lookups that never change are memoised in process.

## Times

Everything is stored in UTC (`timestamptz`) and shown in IST. Tatkal opening times are computed in IST (10:00 for AC classes, 11:00 for others, the day before departure). The demo sets `TATKAL_ALWAYS_OPEN=true` so visitors can book at any hour.
