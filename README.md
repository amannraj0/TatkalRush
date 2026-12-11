<div align="center">

# 🚆 TatkalRush

### Train tickets that stay fair when everyone books at 10:00:00

A full train-booking platform built around one hard problem: **thousands of people clicking "Book" on the same few berths in the same second.** Every berth is sold exactly once, nobody is charged twice, and the proof runs live in your browser.

**[▶ Try the live demo](https://tatkalrushh.netlify.app)** · [Design doc](docs/DESIGN.md) · [Architecture](docs/ARCHITECTURE.md) · [Benchmarks](docs/PERFORMANCE.md)

[![CI](https://github.com/amannraj0/TatkalRush/actions/workflows/ci.yml/badge.svg)](https://github.com/amannraj0/TatkalRush/actions/workflows/ci.yml)
[![CodeQL](https://github.com/amannraj0/TatkalRush/actions/workflows/codeql.yml/badge.svg)](https://github.com/amannraj0/TatkalRush/actions/workflows/codeql.yml)
![Coverage](https://img.shields.io/badge/coverage-87%25-brightgreen)
![Python](https://img.shields.io/badge/Python-FastAPI-3776AB?logo=python&logoColor=white)
![Go](https://img.shields.io/badge/Go-gateway-00ADD8?logo=go&logoColor=white)
![Java](https://img.shields.io/badge/Java-SDK-ED8B00?logo=openjdk&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

<img src="docs/screenshots/rush-lab.gif" alt="Rush Lab: 2,000 bots race for 100 berths; every berth is sold exactly once" width="860">

<sub>Rush Lab: 2,000 bots race for 100 berths. Afterwards the database is audited: 100 confirmed, 1,900 waitlisted in order, 0 sold twice.</sub>

</div>

---

## Contents

[At a glance](#at-a-glance) · [Try it in 60 seconds](#try-it-in-60-seconds) · [The problem](#the-problem) · [How it works](#how-it-works) · [Results](#results) · [Engineering highlights](#engineering-highlights) · [Features](#features) · [Screenshots](#screenshots) · [Run it locally](#run-it-locally) · [Tests and CI](#tests-and-ci) · [Docs](#docs)

## At a glance

| | |
|---|---|
| **What** | A train-booking website (search → berth → hold → pay → e-ticket) with a built-in load lab |
| **Core guarantee** | No berth sold twice and nobody waitlisted while a berth is free, under any number of simultaneous users |
| **Proof** | 5,000 users vs 100 berths over HTTP: 100 confirmed, **0 sold twice**; race tests and property tests in CI |
| **Stack** | Python (FastAPI, asyncpg) · Go (waiting room, load tester) · Java (SDK, CLI) · React + TypeScript · PostgreSQL · Redis |
| **Live** | Netlify (web) → Render (API, Key Value) → Neon (PostgreSQL) |

> Demonstration project. The timetable is sample data with invented train numbers, payments go through a built-in simulator, and no real tickets are sold. Not affiliated with Indian Railways or IRCTC.

## Try it in 60 seconds

1. Open **[tatkalrushh.netlify.app](https://tatkalrushh.netlify.app)**. No sign-up is needed; you get a guest session. *(The free server sleeps when idle; the first load can take up to a minute while a banner shows it waking.)*
2. **Book a ticket:** Ranchi → New Delhi, tomorrow, Tatkal. Pick a train, add a passenger, pay with "UPI" (simulated) and approve. You get an e-ticket with a PNR and QR code.
3. **Break it on purpose:** open **Rush Lab**, choose **naive (no locking)**, release 2,000 bots, and watch about 800 "confirmed" tickets get issued for 100 berths. Switch to **skip_locked** and run again: exactly 100.
4. **Check a PNR** from the header, or open **How it works** for the guided tour.

## The problem

Indian Railways' Tatkal quota opens at 10:00 (AC) and 11:00 (non-AC) the day before travel. Demand for a popular train can be a hundred times the supply, and it arrives in the same few seconds.

| What goes wrong in a naive system | What TatkalRush does |
|---|---|
| Two requests read the same free berth and both sell it | Row locks with `FOR UPDATE SKIP LOCKED`, plus two alternative strategies compared live |
| Spare locks make others skip free berths and get waitlisted | Lock **only** the berths actually taken; a regression test races 12 times per strategy |
| The server collapses under the spike | Go waiting room admits a steady rate, first come first served |
| A retry or double click books or charges twice | Idempotency keys on every booking and payment, backed by unique constraints |
| A payment succeeds but the confirmation is lost | Signed, retried webhooks processed idempotently; late payments are refunded automatically |
| Unpaid holds block berths forever | 5-minute holds released by a reaper; waitlist promoted in order |
| Events lost, or sent for changes that rolled back | Transactional outbox → Redis Streams consumer group |

## How it works

```mermaid
flowchart LR
    U([Visitor]) --> N[Netlify<br/>React + TypeScript]
    N -- "/api/* (same origin)" --> G[Go gateway<br/>waiting room · admission tokens<br/>rate limit]
    G --> A[Python API<br/>FastAPI · asyncpg]
    A <--> P[(PostgreSQL<br/>seats · bookings<br/>payments · outbox)]
    A <--> R[(Redis<br/>sessions · rate limits<br/>cache · event stream)]
    A <--> PG[PayGate<br/>mock payments<br/>signed webhooks]
    W[Background loops<br/>hold reaper · outbox relay<br/>stream consumer] --> P
    W --> R
```

<sub>The Go gateway is optional in the free deployment, where Netlify proxies straight to the API.</sub>

**Booking a berth at 10:00:00.** Each request runs in one short transaction and never waits for another:

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as API
    participant DB as PostgreSQL
    C->>A: POST /api/bookings (Idempotency-Key)
    A->>DB: read free berths for this journey (no lock)
    A->>A: choose: keep the group together, honour berth preferences
    A->>DB: lock exactly the chosen berths (FOR UPDATE SKIP LOCKED)
    alt a chosen berth was grabbed first
        A->>DB: lock another free berth (SKIP LOCKED)
    end
    alt berth available
        A->>DB: set segment mask, insert booking HELD (5 min) + outbox event
    else none left
        A->>DB: insert booking with the next gap-free waitlist number
    end
    A-->>C: 201 Created (PNR, berth or WL number)
    C->>A: POST /pay, then PayGate sends a signed webhook
    A->>DB: HELD → CONFIRMED (idempotent; refund if the hold already expired)
```

Partial journeys share berths: each berth stores a **64-bit mask of occupied route segments**, so Ranchi→Gaya and Gaya→Delhi can use the same berth, and availability is one integer test inside the locked row. Details: [ARCHITECTURE.md](docs/ARCHITECTURE.md) · Trade-offs and alternatives: [DESIGN.md](docs/DESIGN.md).

## Results

Measured on a 2-vCPU machine with everything (Postgres, Redis, API, gateway and the load generator) sharing those two cores. Method and caveats: [PERFORMANCE.md](docs/PERFORMANCE.md).

| Scenario | Confirmed | Sold twice | Throughput | p95 |
|---|---:|---:|---:|---:|
| 5,000 users vs 100 berths, over HTTP through the gateway | 100 | **0** | 252 req/s | 1.59 s |
| 2,000 users vs 100 berths, Rush Lab, `skip_locked` | 100 | **0** | 439–495 bookings/s | 473–579 ms |
| Same race, `naive` (no locking) | ~800 | **100** | 529–603 bookings/s | 398–472 ms |

<img src="docs/screenshots/strategies.png" alt="Tickets issued for 100 berths by each strategy" width="760">

## Engineering highlights

- **Found and fixed a fairness bug by measuring.** Locking spare candidate berths caused about 1 run in 5 to waitlist someone while a berth was free. The fix locks only the berths actually taken; a regression test fails on the old code and passes on the new. [Write-up →](docs/PERFORMANCE.md#a-fairness-bug-found-by-measuring)
- **Tests that prove the guarantees.** 300 concurrent users vs 40 berths for every strategy, gap-free waitlist checks, and a control test that requires the naive strategy to double-book, so the race test is known to detect the bug. [`test_concurrency.py`](backend/tests/test_concurrency.py)
- **Property-based tests** with Hypothesis on the core rules (segment overlap, fares, refunds). [`test_properties.py`](backend/tests/test_properties.py)
- **Exactly-once money paths.** Idempotency keys on bookings and payments, HMAC-SHA256 webhooks with timestamps, automatic refunds for late payments. [`payments.py`](backend/src/tatkalrush/services/payments.py) · [`paygate.py`](backend/src/tatkalrush/paygate.py)
- **Three allocation strategies, side by side** with their trade-offs documented. [`alloc.py`](backend/src/tatkalrush/services/alloc.py)
- **Cross-language contract.** Admission tokens are signed in Go and verified in Python; a shared test vector keeps them byte-compatible. [`waitroom`](gateway/internal/waitroom)
- **Load testing in CI.** Every push runs a 2,000-user rush through the gateway and fails unless exactly 100 berths are confirmed. [`rushgen`](gateway/cmd/rushgen)
- **Production habits.** Transactional outbox, Prometheus metrics, request IDs, strict CSP, scrypt passwords, rate limits, non-root containers, CodeQL in four languages, Dependabot, an 85% coverage gate.

## Features

**For travellers**
- Search 26 trains across 32 real stations, 7 days ahead, Tatkal or General quota, with live availability per class (1A, 2A, 3A, CC, SL)
- Station-board search with swap, date chips and a live countdown to the next Tatkal window
- Train schedules with every stop, and a coach-by-coach berth map
- Book up to 4 passengers on Tatkal (6 on General) with berth preferences
- Fare breakdown with the Tatkal surcharge floor and cap, and 5% GST on AC classes
- 5-minute hold with a live ring timer, then UPI, card or net banking (simulated)
- Waitlist with gap-free numbers, promoted automatically when someone cancels or a hold expires
- E-ticket with QR code and print layout; cancellation with refund rules
- Public PNR status (names shown as initials), my trips, saved passengers
- Notifications, live activity ticker, dark mode, fully responsive

**For engineers**
- Rush Lab: race up to 5,000 bots with any strategy and audit the database afterwards
- Operations dashboard: bookings, holds, revenue, outbox lag, cache hit rate, pool usage, event feed
- Interactive API reference at `/api/docs`; Prometheus metrics at `/metrics`
- Java SDK and command-line client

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

<p align="center"><img src="docs/screenshots/mobile.png" width="260" alt="Mobile home page"></p>

## Repository layout

| Folder | Language | What it is |
|---|---|---|
| [`backend/`](backend) | Python 3.12+ | Booking API: allocation, holds, waitlist, payments, events, Rush Lab |
| [`gateway/`](gateway) | Go 1.22, standard library only | Waiting-room gateway and the `rushgen` load tester |
| [`clients/java/`](clients/java) | Java 17, standard library only | SDK and command-line client |
| [`web/`](web) | TypeScript, React 18, Vite | The website |
| [`docs/`](docs) | | Design, architecture, performance, testing, deployment, security |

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

The schema and a week of timetable are created on first start.

- Load test: `cd gateway && go run ./cmd/rushgen -url http://localhost:8080 -users 5000 -seats 100` (raise `SIGNUP_PER_MINUTE` and `RATE_LIMIT_PER_MINUTE` on the API first)
- Java CLI: `cd clients/java && ./build.sh && java -jar build/tatkal-cli.jar search RNC NDLS 2026-12-20`

## Tests and CI

| Check | What it covers |
|---|---|
| `pytest` (44 tests, 87% coverage, gate at 85%) | Booking rules, races for every strategy, fairness, properties, full HTTP flows, payments, security |
| `go test -race` | Waiting room, admission tokens, rate limiter, gateway handlers |
| Java `build.sh` | JSON parser tests, `-Werror` compile, CLI jar |
| Web build | Strict TypeScript, production build, bundle scan for secrets and source maps |
| End-to-end rush | 2,000 users through the gateway; fails unless exactly 100 confirmed and 0 sold twice |
| CodeQL, Dependabot, `pip-audit`, `govulncheck`, `npm audit` | Static analysis and dependency security |

Details: [TESTING.md](docs/TESTING.md).

## Docs

| Document | Read it for |
|---|---|
| [DESIGN.md](docs/DESIGN.md) | Goals, estimates, decisions and rejected alternatives, failure modes, scaling to 100× |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data model, booking state machine, events, caching |
| [PERFORMANCE.md](docs/PERFORMANCE.md) | Benchmarks, method, the fairness bug, what did not help |
| [TESTING.md](docs/TESTING.md) | Every test suite and what it proves |
| [DEPLOY.md](docs/DEPLOY.md) | Free deployment on Netlify + Render + Neon, environment variables |
| [SECURITY.md](docs/SECURITY.md) | Sessions, CSRF, rate limits, webhooks, supply chain |

## Author

**Aman Raj** · B.Tech CSE, BIT Mesra · [github.com/amannraj0](https://github.com/amannraj0)

Also by me: [KVRaft](https://github.com/amannraj0/Kvraft), a Raft-replicated key-value store.

Released under the [MIT License](LICENSE).
