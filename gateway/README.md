# TatkalRush gateway and rushgen (Go)

Standard library only, so `go build` needs no downloads.

**`cmd/gateway`** is a reverse proxy in front of the Python API:

* a first-in-first-out waiting room (`/queue/join`, `/queue/status`, `/queue/stats`) that admits `ADMIT_PER_SECOND` visitors
* admission tokens (`subject.expiry.hmac-sha256`) in a `tr_admit` cookie, verified by the API when `REQUIRE_ADMISSION=true`
* `RUSH_MODE=on`: booking requests without a token get `428` and the web app sends the visitor to the waiting room
* per-IP token-bucket rate limiting; `X-Forwarded-For` is rewritten so clients cannot spoof it

| Variable | Default | |
|---|---|---|
| `LISTEN` | `:8080` | |
| `UPSTREAM` | `http://127.0.0.1:8000` | Python API |
| `ADMISSION_SECRET` | | Same value as the API, 32+ characters |
| `ADMIT_PER_SECOND` | `50` | |
| `RUSH_MODE` | `off` | |
| `RATE_PER_MINUTE` | `1200` | `0` disables |
| `TRUSTED_PROXY_HOPS` | `0` | Proxies in front of the gateway |
| `COOKIE_SECURE` | `true` | |

**`cmd/rushgen`** is the load tester: it prepares a sandbox train with `-seats` berths, signs in `-users` guests, releases them at once, and exits non-zero unless the database audit shows exactly `-seats` confirmed and none sold twice.

```bash
go test -race ./...
go run ./cmd/gateway
go run ./cmd/rushgen -url http://localhost:8080 -users 5000 -seats 100
```
