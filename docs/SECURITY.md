# Security

TatkalRush is a demonstration service, but it is built the way a real booking system has to be. This page lists the protections and how to report a problem.

## Reporting

Please open a private security advisory on GitHub (**Security → Report a vulnerability**) rather than a public issue.

## Accounts and sessions

* Passwords are hashed with **scrypt** (memory-hard) and a random salt. Sign-in for an unknown email performs the same hashing work, so response time does not reveal which emails exist.
* Password rules: 8 to 128 characters, and the most common passwords are refused.
* Sessions are random 256-bit tokens in an **HttpOnly, Secure, SameSite=Lax** cookie. Redis stores only a hash of the token, so a Redis dump cannot be replayed as a login. Sessions expire after 7 days; signing out deletes them server-side.
* Guest sessions let visitors try the site without personal data.

## Requests

* **CSRF:** every state-changing request must carry `X-Requested-With: tatkalrush`. Browsers cannot add custom headers to cross-site form posts, and cross-origin `fetch` with that header needs a CORS preflight the API never approves.
* **Rate limits:** Redis token buckets (atomic Lua) per client IP for all requests, and tighter buckets for sign-in (per email), sign-up, guest creation and Rush Lab runs. The client IP is taken from `X-Forwarded-For` only for the configured number of trusted proxy hops; entries further left are client-controlled and ignored.
* **Validation:** all input is parsed by pydantic models with lengths, ranges and enums, and classes and quotas must be known values. All SQL uses bound parameters.
* **Authorisation:** bookings, payments and tickets are checked against the session's user; another user's booking answers 404, not 403, so IDs cannot be probed. `/admin` is limited to `ADMIN_EMAIL`.
* **Privacy:** public PNR lookups show passenger initials only.

## Payments

* Every booking and payment call needs an `Idempotency-Key`; replays return the original result, and the same key with a different body is rejected.
* Webhooks are signed with **HMAC-SHA256** over `timestamp.body`, compared in constant time, and rejected if more than 5 minutes old. Processing is idempotent, so duplicates and retries are safe.
* A payment that lands after its hold expired is refunded automatically.

## Waiting room

Admission tokens are `subject.expiry.hmac` signed with a shared secret of at least 32 characters (the API refuses to start with a shorter one when admission is required). Tokens expire after 10 minutes.

## Browser

* Content-Security-Policy `default-src 'self'` with no third-party scripts, fonts or images (fonts are self-hosted), `frame-ancestors 'none'`, plus `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` and HSTS, on both the site and the API.
* The production bundle is checked in CI for secrets, keys, private IPs and source maps.

## Supply chain

* CodeQL for Python, Go, Java and TypeScript; `bandit`, `pip-audit`, `govulncheck` and `npm audit` in CI.
* Dependabot opens grouped monthly updates; the Go gateway and Java client use only their standard libraries.
* Containers run as non-root users (`distroless:nonroot` for Go).
* No secrets in the repository: Render generates them at deploy time.

## Known limitations

* The Rush Lab is public and shares the demo server's CPU, so a run slows the site for a few seconds. Only one simulation can run at a time and each visitor is rate limited.
* PayGate is a simulator; no real card or bank data is ever requested, and the UI says so.
