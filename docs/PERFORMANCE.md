# Performance

The goal of TatkalRush is correctness under contention first and throughput second. These numbers are what one small machine does; they are not a claim about production capacity.

## Setup

* 2 vCPUs, shared by **everything**: PostgreSQL 16, Redis 7, the Python API (one uvicorn process), the Go gateway, and the load generator itself.
* Default settings: `skip_locked`, a 30-connection database pool, availability cache on.
* Each virtual user signs in as a guest, then all users are released at the same instant and each tries to book one Tatkal berth on the same sandbox train.

## Over HTTP through the gateway (`rushgen`)

| Users | Berths | Confirmed | Waitlisted | Sold twice | Throughput | p50 | p95 | p99 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5,000 | 100 | 100 | 4,900 | **0** | 234 req/s | 1.22 s | 1.98 s | 2.47 s |
| 2,000 | 100 | 100 | 1,900 | **0** | 211 req/s | 0.88 s | 1.51 s | 1.90 s |

Latency here is queueing: 5,000 requests arrive at once and two cores work through them. Nobody is rejected, every request gets a definite answer (a berth or a waitlist number), and the order is preserved.

## In-process, by strategy (Rush Lab)

2,000 bots, 100 berths, calling the same booking service directly (no HTTP). Two runs each:

| Strategy | Confirmed | Sold twice | Bookings/s | p50 | p95 |
|---|---:|---:|---:|---:|---:|
| `skip_locked` | 100 | **0** | 417–569 | 242–329 ms | 430–616 ms |
| `optimistic` | 100 | **0** | 417–530 | 242–328 ms | 450–602 ms |
| `redis_lock` | 100 | **0** | 333 | 367–380 ms | 746–807 ms |
| `naive` (broken) | ~800 | **100** | 416–496 | 278–323 ms | 514–622 ms |

What this shows:

* The naive version is not meaningfully faster. Correct locking costs almost nothing here, while skipping it sells about 8× more tickets than there are berths.
* `redis_lock` serialises a whole train class, which is visible as the lowest throughput and the widest tail.
* `skip_locked` and `optimistic` are close at this scale. `skip_locked` is the default because its behaviour does not degrade with retries when contention grows.

## Where the time goes, and what did not help

The machine is CPU-bound: during a 5,000-user run both cores are saturated, mostly by Postgres and the Python event loop. Three changes were tried:

1. Taking the waitlist counter at the end of the transaction instead of the start (shorter lock on the hot counter row)
2. Caching static timetable lookups in process
3. Moving background work to a separate worker process, and running two uvicorn workers

Together they moved throughput from about 230 to about 250 req/s, which is within noise. With only two cores there is nothing left to parallelise onto. The same code on more cores, or with Postgres on its own machine, is where real gains would come from, and the API is stateless so it can scale out (`docker-compose.yml` runs two replicas).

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
