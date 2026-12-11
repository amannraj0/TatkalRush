# Changelog

## 1.0.0 — 2026-12-12

First public release, live at https://tatkalrushh.netlify.app.

**Booking**
- Search, schedules, berth maps, Tatkal and General quotas, fares with Tatkal surcharge and GST
- 5-minute holds, simulated UPI / card / net-banking payments, e-tickets with QR codes, cancellation with refund rules
- Gap-free waitlist with automatic promotion on cancellation and expiry
- Public PNR status, trips, saved passengers, notifications, dark mode, mobile layout

**Concurrency and reliability**
- Three no-double-booking allocation strategies (`skip_locked`, `optimistic`, `redis_lock`) plus a deliberately broken `naive` one for comparison
- Fairness fix: `skip_locked` now locks only the berths it takes, so nobody is waitlisted while a berth is free
- Idempotency keys for bookings and payments; signed, retried, idempotent webhooks
- Transactional outbox to Redis Streams; Rush Lab simulator with database audit
- Go waiting-room gateway with HMAC admission tokens; `rushgen` load tester

**Engineering**
- 44 Python tests including race and property-based tests, 87% coverage enforced at 85% in CI
- Go tests with `-race`, Java tests, CodeQL for four languages, Dependabot, Docker images
- Deployed on Netlify (web), Render (API, Key Value) and Neon (PostgreSQL)
