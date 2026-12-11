# TatkalRush

**Train tickets that stay fair when everyone books at 10:00:00.**
A full train-booking platform built around one hard problem: thousands of people clicking "Book" on the same few berths in the same second, and the system still selling every berth exactly once and never charging anyone twice.

[![CI](https://github.com/amannraj0/TatkalRush/actions/workflows/ci.yml/badge.svg)](https://github.com/amannraj0/TatkalRush/actions/workflows/ci.yml)
[![CodeQL](https://github.com/amannraj0/TatkalRush/actions/workflows/codeql.yml/badge.svg)](https://github.com/amannraj0/TatkalRush/actions/workflows/codeql.yml)
![Python](https://img.shields.io/badge/Python-FastAPI-3776AB)
![Go](https://img.shields.io/badge/Go-gateway-00ADD8)
![Java](https://img.shields.io/badge/Java-client-ED8B00)
![License](https://img.shields.io/badge/license-MIT-green)

**Live demo:** https://tatkalrushh.netlify.app — no sign-up needed (you get a guest session). The free API server sleeps when idle, so the first request can take up to a minute; the site shows a banner while it wakes.

![5,000 bots, 100 berths, zero sold twice](docs/screenshots/rush-lab.gif)

> Demonstration project. The timetable is sample data with invented train numbers, payments go through a built-in simulated gateway, and no real tickets are sold. Not affiliated with Indian Railways or IRCTC.

---

## Why this project

Indian Railways' Tatkal quota opens at 10:00 (AC) and 11:00 (non-AC) the day before travel. Demand for a popular train can be a hundred times the supply, and it all arrives in the same few seconds. That moment is a textbook distributed-systems problem:

| What goes wrong in a naive system | What TatkalRush does |
|---|---|
| Two requests read the same free berth and both sell it | Row locks with `FOR UPDATE SKIP LOCKED` (plus two alternative strategies, compared live) |
| The server collapses under the spike | Go waiting room admits a steady rate, first come first served |
| A retry or double click books or charges twice | Idempotency keys on every booking and payment |
| A payment succeeds but the confirmation is lost | Signed, retried webhooks handled idempotently; a hold that expired gets refunded |
| Unpaid holds block berths forever | 5-minute holds released by a background reaper, waitlist promoted in order |
| Events are lost or sent for changes that rolled back | Transactional outbox → Redis Streams consumer group |

The **Rush Lab** proves it on demand: pick a strategy, release up to 5,000 bots at one sandbox train, and the database is audited afterwards. The deliberately broken "no locking" strategy is included so you can watch it sell 100 berths twice.

## Features

**For travellers**
- Search 26 trains across 32 real stations, 7 days ahead, Tatkal or General quota, with live availability per class (1A, 2A, 3A, CC, SL)
- Station board search with swap, date chips and a live countdown to the next Tatkal window
- Train schedules with every stop, and a coach-by-coach berth map
- Book up to 4 passengers (6 on General) with berth preferences; partial-route bookings share berths on non-overlapping legs
- Fare breakdown with Tatkal surcharge floor and cap and 5% GST on AC classes
- 5-minute seat hold with a live ring timer, then UPI, card or net-banking (simulated)
- Waitlist with gap-free numbers, automatically promoted when someone cancels or a hold expires
- E-ticket with QR code and print layout; cancellation with refund rules
- Public PNR status (names shown as initials), my trips (upcoming / past / cancelled), saved passengers
- Notifications drawer, live activity ticker, dark mode, fully responsive

**Under the hood**
- Three correct seat-allocation strategies (`skip_locked`, `optimistic`, `redis_lock`) and one broken one for comparison
- Go waiting-room gateway with HMAC-signed admission tokens verified by the Python API, per-IP rate limiting and a 428 "join the queue" mode
- Mock payment gateway ("PayGate") as a separate ASGI app with HMAC-SHA256 webhooks and retry with backoff
- Transactional outbox, Redis Streams consumer group, live counters, Prometheus metrics at `/metrics`
- scrypt passwords, HttpOnly sessions, anti-CSRF header, Redis token-bucket rate limits, strict CSP
- Operations dashboard (admin): bookings, holds, revenue, outbox lag, cache hit rate, pool usage, event feed
- Interactive API reference at `/api/docs`; Java SDK and command-line client
- `rushgen`: a Go load tester that fails the build unless exactly N of M users get a berth

## Screenshots

| Search | Results |
|---|---|
| ![Home](docs/screenshots/home.png) | ![Results](docs/screenshots/results.png) |
| **Book** | **Pay (5-minute hold)** |
| ![Book](docs/screenshots/book.png) | ![Pay](docs/screenshots/pay.png) |
| **E-ticket** | **Operations dashboard** |
| ![Ticket](docs/screenshots/ticket.png) | ![Admin](docs/screenshots/admin.png) |
| **Rush Lab: no locking sells 100 berths twice** | **Dark mode** |
| ![Naive](docs/screenshots/rush-lab-naive.png) | ![Dark](docs/screenshots/dark.png) |

<img src="docs/screenshots/mobile.png" width="260" alt="Mobile home page">

## Architecture

```
 Browser (React + TypeScript, Netlify)
        │  same-origin /api/* (Netlify proxy)
        ▼
 Go gateway ── waiting room, admission tokens, rate limit      (optional in the free deploy)
        │
        ▼
 Python API (FastAPI, asyncpg) ── PayGate (mock payments, signed webhooks)
        │                │
        ▼                ▼
   PostgreSQL         Redis ── sessions, rate limits, availability cache,
   (seats, bookings,         events stream, Rush Lab state
    payments, outbox)
        ▲
 Background loops ── hold reaper, outbox relay, stream consumer
```

Details, data model and the booking state machine: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

| Part | Language | Where |
|---|---|---|
| Booking API, allocation, payments, events, simulator | Python 3.12+ (FastAPI, asyncpg, redis) | [`backend/`](backend) |
| Waiting-room gateway and `rushgen` load tester | Go 1.22, standard library only | [`gateway/`](gateway) |
| SDK and CLI | Java 17, standard library only | [`clients/java/`](clients/java) |
| Web app | TypeScript, React 18, Vite | [`web/`](web) |

## Results

Measured on a 2-vCPU machine with everything (Postgres, Redis, API, gateway and the load generator) sharing those two cores. See [docs/PERFORMANCE.md](docs/PERFORMANCE.md) for method and caveats.

| Scenario | Outcome |
|---|---|
| 5,000 users, 100 berths, through the gateway over HTTP | 100 confirmed, 4,900 waitlisted, **0 sold twice**; 234 req/s, p95 ≈ 2.0 s |
| 2,000 users, 100 berths, Rush Lab, `skip_locked` | 100 confirmed, **0 sold twice**; 420–570 bookings/s |
| Same, `naive` (no locking) | ~800 "confirmed" for 100 berths, **100 sold twice** |

## Run it locally

With Docker:

```bash
docker compose up --build          # Postgres, Redis, 2 API replicas, worker, Go gateway on :8080
cd web && npm ci && npm run dev    # http://localhost:5173
```

Without Docker (Postgres 16 and Redis 7 running locally):

```bash
cd backend && pip install -e ".[dev]"
DATABASE_URL=postgresql://postgres@localhost/tatkal COOKIE_SECURE=false \
  uvicorn tatkalrush.app:create_app --factory --port 8080
cd web && npm ci && npm run dev
```

The database schema and a week of timetable are created on first start.

Load test: `cd gateway && go run ./cmd/rushgen -url http://localhost:8080 -users 5000 -seats 100` (raise `SIGNUP_PER_MINUTE` and `RATE_LIMIT_PER_MINUTE` on the API first).

Java CLI: `cd clients/java && ./build.sh && java -jar build/tatkal-cli.jar search RNC NDLS 2026-12-12`.

## Tests

`pytest` (35 tests including 300-user races for every strategy), Go tests with `-race`, Java tests, TypeScript build with a bundle check, and an end-to-end 2,000-user rush in CI. See [docs/TESTING.md](docs/TESTING.md).

## Deploy

Python API on Render (free), Postgres on Neon (free), site on Netlify with `/api/*` proxied to Render. Step by step: [docs/DEPLOY.md](docs/DEPLOY.md).

## Docs

[Architecture](docs/ARCHITECTURE.md) · [Testing](docs/TESTING.md) · [Performance](docs/PERFORMANCE.md) · [Deploy](docs/DEPLOY.md) · [Security](docs/SECURITY.md)

## Author

**Aman Raj** — B.Tech CSE, BIT Mesra · [github.com/amannraj0](https://github.com/amannraj0) · also see [KVRaft](https://github.com/amannraj0/Kvraft), a Raft key-value store.

MIT licensed.
