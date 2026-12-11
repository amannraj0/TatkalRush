# Performance

The goal of TatkalRush is correctness under contention first and throughput second. These numbers are what one small machine does; they are not a claim about production capacity.

## Setup

* 2 vCPUs, shared by **everything**: PostgreSQL 16, Redis 7, the Python API (one uvicorn process), the Go gateway, and the load generator itself.
* Default settings: `skip_locked`, a 30-connection database pool, availability cache on.
* Each virtual user signs in as a guest, then all users are released at the same instant and each tries to book one Tatkal berth on the same sandbox train.

## Over HTTP through the gateway (`rushgen`)

| Users | Berths | Confirmed | Waitlisted | Sold twice | Throughput | p50 | p95 | p99 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5,000 | 100 | 100 | 4,900 | **0** | 252 req/s | 1.16 s | 1.59 s | 1.89 s |
| 2,000 | 100 | 100 | 1,900 | **0** | 266 req/s | 1.04 s | 1.84 s | 2.21 s |

Latency here is queueing: 5,000 requests arrive at once and two cores work through them. Nobody is rejected, every request gets a definite answer (a berth or a waitlist number), and the order is preserved.

## In-process, by strategy (Rush Lab)

2,000 bots, 100 berths, calling the same booking service directly (no HTTP). Two runs each:

| Strategy | Confirmed | Sold twice | Bookings/s | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| `skip_locked` | 100 | **0** | 439–495 | 263–285 ms | 473–579 ms |
| `optimistic` | 100 | **0** | 530–565 | 233–247 ms | 427–454 ms |
| `redis_lock` | 100 | **0** | 420–443 | 263–277 ms | 585–627 ms |
| `naive` (broken) | 785–811 | **100** | 529–603 | 217–261 ms | 398–472 ms |

![Tickets issued per strategy](screenshots/strategies.png)

What this shows:

* Correct locking costs little: the naive version is at most about 20% faster, while selling about 8× more tickets than there are berths.
* `redis_lock` serialises a whole train class, which shows as the lowest throughput and the widest tail.
* `optimistic` is slightly faster at this scale because a one-passenger booking rarely loses its retry. `skip_locked` stays the default because it never retries: its cost does not grow with contention or with group size, while optimistic retries do.

## A fairness bug found by measuring

An earlier `skip_locked` locked up to 8 candidate berths per passenger (to honour berth preferences) and used one. Concurrent bookings skipped the 7 spare locked rows, so when those were the last free berths a user could be **waitlisted while a berth was still free**. It never double-booked, but it was unfair, and it appeared only under real contention (about 1 run in 5 of a 120-user simulation sold 29 of 30 berths).

The fix chooses berths from an unlocked read, locks only the berths actually being taken (`FOR UPDATE SKIP LOCKED`), and replaces any lost pick with another free berth. `test_nobody_is_waitlisted_while_a_berth_is_free` runs 12 tight races per strategy; it fails on the old code and passes on the new. Locking fewer rows also lowered p95 latency at 5,000 users from about 2.0 s to 1.6 s.

## Where the time goes, and what did not help

The machine is CPU-bound: during a 5,000-user run both cores are saturated, mostly by Postgres and the Python event loop. Three changes were tried:

1. Taking the waitlist counter at the end of the transaction instead of the start (shorter lock on the hot counter row)
2. Caching static timetable lookups in process
3. Moving background work to a separate worker process, and running two uvicorn workers

Together they moved throughput from about 230 to about 250 req/s, which is close to noise. With only two cores there is nothing left to parallelise onto. The same code on more cores, or with Postgres on its own machine, is where real gains would come from, and the API is stateless so it can scale out (`docker-compose.yml` runs two replicas).

## Reproduce

```bash
# API with load-test limits
RATE_LIMIT_PER_MINUTE=1000000 SIGNUP_PER_MINUTE=1000000 COOKIE_SECURE=false \
  uvicorn tatkalrush.app:create_app --factory --port 8000
# Gateway in front of it
cd gateway && UPSTREAM=http://127.0.0.1:8000 RATE_PER_MINUTE=0 go run ./cmd/gateway
# The rush
go run ./cmd/rushgen -url http://127.0.0.1:8080 -users 5000 -seats 100 -concurrency 300 -json result.json
```

`rushgen` exits non-zero unless the database audit shows exactly `seats` confirmed and nothing sold twice, which is how CI uses it.

On the free hosted demo (a 0.1-CPU instance) a run takes much longer; the correctness result is the same. `RUSH_MAX_USERS` lowers the bot cap on small instances.
