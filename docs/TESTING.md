# Testing

Every push runs the whole suite in GitHub Actions ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) against real PostgreSQL 16 and Redis 7 service containers. Nothing is mocked except the payment provider, which is the project's own PayGate app.

| Job | What it checks |
|---|---|
| Python API | `ruff` lint and format, `mypy` types, `bandit` security lint, `pip-audit` known-vulnerable dependencies, `pytest` with a coverage gate (fails below 85%; currently 87%) |
| Go gateway | `go vet`, `go test -race`, build, `govulncheck` |
| Java client | `javac -Werror`, unit tests, CLI jar |
| Web app | `tsc` strict type check, production build, bundle check (no secrets, keys, private IPs or source maps), `npm audit` |
| End-to-end rush | Starts the API and gateway, then `rushgen` sends 2,000 users at 100 berths. Fails unless exactly 100 are confirmed and the database audit finds no berth sold twice |
| Containers | Builds both Docker images and validates `docker-compose.yml` |
| CodeQL | Static analysis for Python, Go, Java and TypeScript, weekly and on every push |

## Python tests (`backend/tests`, 44 tests, 87% line coverage)

**Domain** (`test_domain.py`): segment masks, berth layouts, Tatkal fare floor and cap, GST, Tatkal opening times in IST, refund rules at each time boundary, PNR format, and normalising hosted database URLs.

**Booking** (`test_booking.py`): holds honouring berth preferences, an idempotent retry returning the same booking, partial journeys sharing a berth, validation errors, hold expiry releasing berths and promoting the waitlist, cancellation refunds, a late payment for an expired hold being refunded, and PNR lookups masking names.

**Concurrency** (`test_concurrency.py`): 300 concurrent users against 40 berths for `skip_locked`, `optimistic` and `redis_lock`. Each must confirm exactly 40, waitlist 260 with numbers 1–260, and leave every berth with exactly one owner. A fairness test then runs 12 tight races (40 users, 6 berths) per strategy and requires every berth to be sold every time, so nobody is waitlisted while a berth is free (it caught a real bug, see [PERFORMANCE.md](PERFORMANCE.md#a-fairness-bug-found-by-measuring)). The same race with `naive` must produce a double booking; if it ever stops doing so, the test is no longer proving anything and fails.

**Properties** (`test_properties.py`, [Hypothesis](https://hypothesis.readthedocs.io)): for thousands of generated inputs, segment masks overlap exactly when two journeys share track, first-fit never puts overlapping passengers on one berth, Tatkal always costs more than General and stays within its floor and cap, GST applies only to AC classes, refunds never exceed the fare and never grow as departure approaches, and PNRs are always ten digits.

**API** (`test_api.py`): security headers, train schedules, fare quotes and seat maps, the anti-CSRF header on writes, register/login/logout and password rules, search with fares, the full HTTP flow (search → hold → pay → signed webhook → confirmed ticket) including a duplicate webhook, a bad signature rejected, a declined payment keeping the hold, other users unable to see or pay a booking, input validation, saved passengers, admin-only access, events reaching the live feed, the Rush Lab simulator end to end, admission tokens (including one produced by the Go gateway), and password hashing.

A shared admission-token vector appears in both `test_api.py` and the Go `waitroom` tests, so the Python verifier and the Go signer cannot drift apart.

```bash
cd backend
pip install -e ".[dev]"
TEST_DATABASE_URL=postgresql://postgres@localhost/tatkal_test pytest -q
```

Tests use Redis database 15 and their own Postgres database, and clean up after themselves.

## Go tests (`gateway`)

* `waitroom`: first come first served, the admission rate being respected, abandoned tickets not consuming capacity, unique positions under concurrent joins, token round trip and tamper detection, weak secrets refused, the cross-language vector.
* `ratelimit`: burst then refill, and bounded memory with many clients.
* `cmd/gateway` (with `httptest`): proxying that overwrites a client-supplied `X-Forwarded-For`, rush mode answering 428 without admission, and per-IP rate limiting.

```bash
cd gateway && go test -race ./...
```

## Java tests (`clients/java`)

The hand-written JSON parser is tested on round trips, a nested API response, malformed input being rejected, and escaping of control characters. `./build.sh` compiles with `-Werror`, runs the tests and builds the CLI jar.

## Manual and visual checks

Before each release the web app was driven with Playwright through search → book → pay → ticket → trips → PNR → notifications, plus the Rush Lab, operations dashboard, waiting room, sign-in, dark mode and a 390 px mobile viewport, with the browser console checked for errors.
