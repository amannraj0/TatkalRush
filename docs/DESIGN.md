# TatkalRush design document

| | |
|---|---|
| Author | Aman Raj |
| Status | Implemented (v1.0) |
| Related | [Architecture](ARCHITECTURE.md) · [Performance](PERFORMANCE.md) · [Testing](TESTING.md) · [Security](SECURITY.md) |

## 1. Problem

Tatkal tickets for Indian trains go on sale at 10:00 (AC) and 11:00 (non-AC) the day before travel. For a popular train, demand in the first minute can be a hundred times the supply, and most of it arrives in the first few seconds. A booking system at that moment has to:

* sell every berth **exactly once**, even when thousands of requests race for it,
* treat people **fairly**: nobody should lose a free berth to a technicality, and the waitlist must follow arrival order,
* never **lose or duplicate money**: a retried click or a late payment notification must not charge twice or keep money for a ticket that was not issued,
* stay **up**: degrade into a queue rather than fall over.

TatkalRush is a complete, deployable booking platform built around that one moment.

## 2. Goals and non-goals

**Goals**
1. No berth sold twice under any interleaving of requests (safety).
2. No user waitlisted while a berth they could have had is free (fairness).
3. Exactly-once effects for bookings and payments under client retries and duplicate webhooks (idempotency).
4. Bounded load on the database during a spike (admission control).
5. Every guarantee demonstrated by an automated test, not asserted in prose.

**Non-goals**
* Real payments, real timetables, or integration with Indian Railways systems.
* Multi-region active-active writes. One primary database is the source of truth.
* Seat selection by the user: berths are allocated, as in the real Tatkal flow.

## 3. Requirements and estimates

Real-world scale, for orientation: a busy Tatkal minute is commonly reported in the hundreds of thousands of booking attempts across all trains. One popular train might see tens of thousands of attempts for a few hundred Tatkal berths.

Back-of-envelope for one large deployment:

| Quantity | Estimate | Consequence |
|---|---|---|
| Attempts in the first 60 s (all trains) | 300,000 | ~5,000/s average, far higher in the first seconds |
| Tatkal berths per train-class | 20–200 | Contention is extreme per row, low across trains |
| Distinct train-runs on sale that morning | ~3,000 | Natural partition key: `run_id` |
| Write per successful booking | 1 booking + N passengers + N seat updates + 1 outbox row | Small transactions; lock time matters more than I/O |

The key observation: **contention is concentrated on a few hundred rows per train, but trains are independent.** That shapes every decision below.

## 4. Design overview

```
Browser ─▶ CDN (static app) ─▶ Gateway (waiting room, admission tokens, rate limit) ─▶ API (stateless)
                                                                                        │
                                                    PostgreSQL (seats, bookings, payments, outbox) ◀─┤
                                                    Redis (sessions, rate limits, cache, event stream) ◀┘
```

Details of every component, the data model and the booking state machine are in [ARCHITECTURE.md](ARCHITECTURE.md).

## 5. Key decisions

### 5.1 PostgreSQL row locks are the source of truth, not Redis

| Option | Verdict |
|---|---|
| Decrement a Redis counter, write to the DB later | Fast, but the counter and the DB can disagree after a crash; still need a DB check to pick a berth. Rejected. |
| Distributed lock in Redis around the booking | Implemented as `redis_lock` for comparison. Correct, but serialises a whole train-class and adds a dependency on Redis for correctness. |
| Optimistic concurrency (version column) | Implemented as `optimistic`. No locks held, but retries grow with contention and with group size. |
| **`FOR UPDATE SKIP LOCKED` on the seat rows** | **Chosen.** One transaction, no waiting, no retries; the database that stores the berth also enforces its exclusivity. |

The mask check in the final `UPDATE … WHERE (occupied_mask & $mask) = 0` is kept even where it is logically redundant. It turns any future bug in the locking layer into a clean conflict instead of a double booking.

### 5.2 Lock only the berths you will take

The first version locked up to 8 candidate berths per passenger in order to honour berth preferences, then used one. Concurrent `SKIP LOCKED` readers skipped the 7 spare rows; when those were the last free berths, a user could be waitlisted while a berth was free. The current algorithm chooses from an unlocked read, locks only the chosen rows, and replaces any lost pick with another free berth. A dedicated test runs repeated tight races to keep this fixed. ([write-up](PERFORMANCE.md#a-fairness-bug-found-by-measuring))

### 5.3 Segment bitmasks for partial journeys

A berth booked for Ranchi→Gaya can be resold for Gaya→Delhi. Storing a 64-bit mask of occupied route segments per berth makes availability a single integer test inside the locked row, instead of a range query over a reservations table. Trains have well under 64 stops, so the representation never overflows; the property tests check that mask overlap equals interval overlap for every pair of journeys.

### 5.4 Holds with a reaper, not reservations that wait for payment

A booking takes the berth immediately in `HELD` state for 5 minutes. A background reaper expires unpaid holds and promotes the waitlist. This keeps the seat transaction short (no external calls inside it) and makes "paid but the hold expired" an explicit, tested path: the payment is accepted and refunded.

### 5.5 Idempotency keys end to end

Every `POST /api/bookings` and `POST …/pay` carries an `Idempotency-Key`, backed by unique constraints, so a retry returns the first result instead of creating a second booking. The payment provider applies the same rule and rejects a reused key with a different body. Webhooks are HMAC-signed, time-bounded and processed idempotently, so duplicates and out-of-order deliveries are harmless.

### 5.6 Transactional outbox for events

State changes write an `outbox` row in the same transaction. A relay publishes to a Redis Stream; a consumer group builds live counters and the activity feed. Events are never lost and never emitted for rolled-back changes, without a distributed transaction.

### 5.7 Admission control in a separate Go service

The waiting room is a different job from booking: it must be cheap per connection, hold many waiting clients, and be stateless towards the API. A small Go service does FIFO admission at a configured rate and signs short-lived HMAC tokens that the Python API verifies. A shared test vector keeps the two implementations byte-compatible.

## 6. Failure modes

| Failure | Behaviour |
|---|---|
| Client retries a booking after a timeout | Same `Idempotency-Key` → same booking returned |
| Two requests race for the last berth | One gets it; the other gets the next free berth or a waitlist number |
| API process crashes mid-booking | Transaction rolls back; berth stays free; client retry is idempotent |
| Payment succeeds but the webhook is lost | PayGate retries with backoff; handler is idempotent |
| Webhook arrives after the hold expired | Payment recorded, booking not issued, refund issued automatically |
| Redis down | Requests that need a session or a rate-limit check fail with an error (fail closed); seat safety is unaffected because it lives in Postgres |
| Outbox relay down | Events queue in the table and publish on recovery; bookings unaffected |
| Traffic spike beyond capacity | Gateway queues visitors and admits at a fixed rate; the API sees a bounded load |
| Reaper down | Expired holds linger until it restarts; berths are released then and the waitlist promoted |

## 7. Scaling plan (what changes at 100×)

1. **Partition by train-run.** Contention is per run, so seats and bookings shard cleanly by `run_id` (Citus, or application-level shards). No cross-shard transaction is ever needed for a booking.
2. **Separate reads from the hot path.** Search and availability already go through a versioned cache; at scale they move to read replicas, and the cache key's version bump keeps them correct.
3. **Gateway per region, admission per train.** Admit per hot train rather than globally, so a rush on one train does not queue people booking a quiet one.
4. **Pre-split hot inventory.** For the very hottest trains, pre-partition Tatkal berths into buckets and route each request to a bucket by hash, so `SKIP LOCKED` scans stay tiny.
5. **Move background work out.** Already supported: `docker-compose.yml` runs the reaper, relay and consumer in a separate worker while API replicas stay stateless.

## 8. Measured results

On a 2-vCPU machine running everything, 5,000 simultaneous users for 100 berths: 100 confirmed, 4,900 waitlisted in order, 0 sold twice, 252 req/s, p95 1.6 s. The naive strategy under the same race sells about 800 tickets for 100 berths. Method and caveats: [PERFORMANCE.md](PERFORMANCE.md).

## 9. What I would do next

* OpenTelemetry tracing across gateway → API → database to see lock wait time per booking.
* A chaos test that kills the API mid-transaction during a rush and asserts the audit still passes.
* Per-train admission in the gateway (section 7.3).
* Replace the simulated payment provider with a real sandbox (Razorpay or Stripe test mode).
