"""TatkalRush HTTP API (FastAPI).

All business rules live in services/; this module handles HTTP concerns:
authentication, CSRF, rate limits, admission tokens, validation and errors.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, EmailStr, Field, field_validator
from redis.asyncio import Redis

from tatkalrush import security
from tatkalrush.config import Settings, load
from tatkalrush.db import create_pool, migrate
from tatkalrush.paygate import PayGate, verify
from tatkalrush.seed import seed
from tatkalrush.services import events
from tatkalrush.services.booking import BookingError, BookingService, PassengerIn
from tatkalrush.services.inventory import InventoryService
from tatkalrush.services.payments import PaymentService
from tatkalrush.services.rush import RushSimulator

log = logging.getLogger("tatkalrush")

REQS = Histogram(
    "tatkal_http_request_seconds",
    "HTTP request latency",
    ["route", "method", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
BOOKINGS = Counter("tatkal_booking_requests_total", "Booking attempts by outcome", ["outcome"])

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


# ------------------------------------------------------------------ request models


class PassengerModel(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    age: int = Field(ge=1, le=120)
    gender: Literal["M", "F", "T"]
    berth_pref: Literal["LB", "MB", "UB", "SL", "SU", "WS", "AS", "MS"] | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not all(ch.isalpha() or ch in " .'-" for ch in v):
            raise ValueError("Names may contain letters, spaces, dots, apostrophes and hyphens only.")
        return v


class BookingIn(BaseModel):
    run_id: int
    from_code: str = Field(min_length=1, max_length=5)
    to_code: str = Field(min_length=1, max_length=5)
    travel_class: Literal["1A", "2A", "3A", "CC", "SL"] = Field(alias="class")
    quota: Literal["GN", "TQ"]
    passengers: list[PassengerModel] = Field(min_length=1, max_length=6)


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    phone: str | None = Field(default=None, pattern=r"^[6-9]\d{9}$")


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class PayIn(BaseModel):
    method: Literal["UPI", "CARD", "NETBANKING"]


class SimulateIn(BaseModel):
    outcome: Literal["approve", "decline"]


class PrepareIn(BaseModel):
    seats: int = Field(ge=1, le=500)


class RushIn(BaseModel):
    users: int = Field(ge=10, le=5000)
    seats: int = Field(ge=1, le=500)
    strategy: Literal["skip_locked", "optimistic", "redis_lock", "naive"] = "skip_locked"


# ------------------------------------------------------------------ app factory


def create_app(settings: Settings | None = None, gateway_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    s = settings or load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = s
        app.state.pool = await create_pool(s.database_url, max_size=30)
        app.state.redis = Redis.from_url(s.redis_url)
        await migrate(app.state.pool)
        await seed(app.state.pool, s.seed_days)
        bookings = BookingService(
            app.state.pool, app.state.redis, s.alloc_strategy, s.hold_seconds, s.tatkal_always_open
        )
        app.state.bookings = bookings
        app.state.inventory = InventoryService(app.state.pool, app.state.redis, s.tatkal_always_open)
        app.state.rush = RushSimulator(app.state.pool, app.state.redis, bookings, s.rush_max_users)

        # Payment gateway: in-process (single service on free hosting) unless PAYGATE_URL points elsewhere.
        api_transport = httpx.ASGITransport(app=app)

        async def send_webhook(url: str, body: bytes, headers: dict[str, str]) -> int:
            async with httpx.AsyncClient(transport=api_transport, base_url="http://api") as c:
                r = await c.post(url, content=body, headers=headers)
                return r.status_code

        gate = PayGate(s.payment_webhook_secret, send_webhook)
        app.state.paygate = gate
        gw = httpx.AsyncClient(
            transport=gateway_transport or httpx.ASGITransport(app=gate.app), base_url="http://paygate"
        )
        app.state.payments = PaymentService(app.state.pool, gw, "/api/payments/webhook", bookings)
        stop = asyncio.Event()
        bg = (
            asyncio.create_task(events.run_background(app.state.pool, app.state.redis, bookings, stop, s.seed_days))
            if s.run_background
            else None
        )
        yield
        stop.set()
        if bg:
            await asyncio.wait_for(bg, 5)
        await gw.aclose()
        await app.state.redis.aclose()
        await app.state.pool.close()

    app = FastAPI(
        title="TatkalRush API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
    )

    # -------------------------------------------------------------- middleware

    @app.middleware("http")
    async def guard(request: Request, call_next):
        t0 = time.perf_counter()
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        path = request.url.path
        if request.method not in SAFE_METHODS and path.startswith("/api/") and path != "/api/payments/webhook":
            # CSRF: browsers can't send this custom header cross-site without a CORS preflight we never allow.
            if request.headers.get(security.CSRF_HEADER) != security.CSRF_VALUE:
                return _err(403, "csrf", "Missing anti-forgery header.")
        if path.startswith("/api/") and path not in ("/api/health", "/api/payments/webhook"):
            ident = request.cookies.get(security.SESSION_COOKIE) or _client_ip(request)
            if not await security.allow(request.app.state.redis, ident[:64], s.rate_limit_per_minute):
                return _err(429, "rate_limited", "Too many requests. Please slow down.")
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001
            log.exception("unhandled error rid=%s", rid)
            response = _err(500, "internal", "Something went wrong on our side. Please try again.")
        route = request.scope.get("route")
        REQS.labels(getattr(route, "path", "unmatched"), request.method, response.status_code).observe(
            time.perf_counter() - t0
        )
        response.headers["x-request-id"] = rid
        response.headers["x-content-type-options"] = "nosniff"
        response.headers["referrer-policy"] = "strict-origin-when-cross-origin"
        response.headers["x-frame-options"] = "DENY"
        if not request.url.path.startswith("/api/docs"):  # Swagger UI needs its own scripts
            response.headers["content-security-policy"] = "default-src 'none'; frame-ancestors 'none'"
        response.headers.setdefault("cache-control", "no-store")
        return response

    @app.exception_handler(BookingError)
    async def booking_error(_: Request, e: BookingError):
        return _err(e.status, e.code, str(e))

    # -------------------------------------------------------------- dependencies

    async def current_user(request: Request) -> dict | None:
        r = request.app.state.redis
        uid = await security.session_user(r, request.cookies.get(security.SESSION_COOKIE))
        if not uid:
            return None
        cached = await r.get(f"user:{uid}")  # profile cached for a minute: no DB read on every request
        if cached:
            u = json.loads(cached)
            u["id"] = uuid.UUID(u["id"])
            return u
        async with request.app.state.pool.acquire() as con:
            row = await con.fetchrow(
                "SELECT id,email,name,phone,is_admin,is_guest FROM users WHERE id=$1", uuid.UUID(uid)
            )
        if row is None:
            return None
        u = dict(row)
        await r.set(f"user:{uid}", json.dumps({**u, "id": str(u["id"])}), ex=60)
        return u

    async def require_user(user: Annotated[dict | None, Depends(current_user)]) -> dict:
        if user is None:
            raise BookingError("Please sign in first.", 401, "unauthenticated")
        return user

    async def require_admin(user: Annotated[dict, Depends(require_user)]) -> dict:
        if not user["is_admin"]:
            raise BookingError("Admins only.", 403, "forbidden")
        return user

    def set_session(resp: Response, token: str) -> None:
        resp.set_cookie(
            security.SESSION_COOKIE,
            token,
            max_age=security.SESSION_TTL,
            httponly=True,
            secure=s.cookie_secure,
            samesite="lax",
            path="/",
        )

    def public_user(u: dict) -> dict:
        return {
            "id": str(u["id"]),
            "name": u["name"],
            "email": u["email"],
            "phone": u["phone"],
            "is_admin": u["is_admin"],
            "is_guest": u["is_guest"],
        }

    # -------------------------------------------------------------- health & metrics

    @app.get("/api/health")
    async def health(request: Request):
        await request.app.state.redis.ping()
        async with request.app.state.pool.acquire() as con:
            await con.fetchval("SELECT 1")
        return {"ok": True, "strategy": s.alloc_strategy, "time": datetime.now(UTC).isoformat()}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # -------------------------------------------------------------- auth

    @app.post("/api/auth/register", status_code=201)
    async def register(body: RegisterIn, request: Request, response: Response):
        problem = security.password_problem(body.password)
        if problem:
            raise BookingError(problem, 422, "weak_password")
        if not await security.allow(
            request.app.state.redis, "reg:" + _client_ip(request), s.signup_per_minute, max(s.signup_per_minute // 2, 5)
        ):
            raise BookingError("Too many sign-ups from this network. Try again later.", 429, "rate_limited")
        pw = await asyncio.to_thread(security.hash_password, body.password)
        is_admin = bool(s.admin_email) and body.email.lower() == s.admin_email.lower()
        async with request.app.state.pool.acquire() as con:
            try:
                row = await con.fetchrow(
                    "INSERT INTO users(email,name,phone,password_hash,is_admin) VALUES($1,$2,$3,$4,$5) "
                    "RETURNING id,email,name,phone,is_admin,is_guest",
                    body.email.lower(),
                    " ".join(body.name.split()),
                    body.phone,
                    pw,
                    is_admin,
                )
            except Exception as e:  # noqa: BLE001
                if "users_email_key" in str(e):
                    raise BookingError("An account with this email already exists.", 409, "exists") from e
                raise
        set_session(response, await security.create_session(request.app.state.redis, str(row["id"])))
        return public_user(dict(row))

    @app.post("/api/auth/login")
    async def login(body: LoginIn, request: Request, response: Response):
        r = request.app.state.redis
        key = "login:" + body.email.lower()
        if not await security.allow(r, key, 10, 5):  # 5 quick tries, then 10/minute: stops password guessing
            raise BookingError("Too many sign-in attempts. Wait a minute and try again.", 429, "rate_limited")
        async with request.app.state.pool.acquire() as con:
            row = await con.fetchrow(
                "SELECT id,email,name,phone,is_admin,is_guest,password_hash FROM users WHERE email=$1 AND NOT is_guest",
                body.email.lower(),
            )
        ok = await asyncio.to_thread(security.verify_password, body.password, row["password_hash"] if row else None)
        if not ok:
            raise BookingError("Wrong email or password.", 401, "bad_credentials")
        await security.destroy_session(r, request.cookies.get(security.SESSION_COOKIE))  # rotate on login
        set_session(response, await security.create_session(r, str(row["id"])))
        return public_user(dict(row))

    @app.post("/api/auth/guest", status_code=201)
    async def guest(request: Request, response: Response):
        if not await security.allow(
            request.app.state.redis,
            "guest:" + _client_ip(request),
            s.signup_per_minute * 3,
            max(s.signup_per_minute, 10),
        ):
            raise BookingError("Too many guest sessions from this network.", 429, "rate_limited")
        async with request.app.state.pool.acquire() as con:
            row = await con.fetchrow(
                "INSERT INTO users(name,is_guest) VALUES('Guest traveller',true) "
                "RETURNING id,email,name,phone,is_admin,is_guest"
            )
        set_session(response, await security.create_session(request.app.state.redis, str(row["id"])))
        return public_user(dict(row))

    @app.post("/api/auth/logout", status_code=204)
    async def logout(request: Request, response: Response):
        await security.destroy_session(request.app.state.redis, request.cookies.get(security.SESSION_COOKIE))
        response.delete_cookie(security.SESSION_COOKIE, path="/")

    @app.get("/api/me")
    async def me(user: Annotated[dict | None, Depends(current_user)]):
        return {"user": public_user(user) if user else None}

    # -------------------------------------------------------------- saved passengers

    @app.get("/api/me/passengers")
    async def list_saved(request: Request, user: Annotated[dict, Depends(require_user)]):
        async with request.app.state.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT id,name,age,gender,berth_pref FROM saved_passengers WHERE user_id=$1 ORDER BY created_at",
                user["id"],
            )
        return [{**dict(r), "id": str(r["id"])} for r in rows]

    @app.post("/api/me/passengers", status_code=201)
    async def add_saved(body: PassengerModel, request: Request, user: Annotated[dict, Depends(require_user)]):
        async with request.app.state.pool.acquire() as con:
            n = await con.fetchval("SELECT count(*) FROM saved_passengers WHERE user_id=$1", user["id"])
            if n >= 20:
                raise BookingError("You can save up to 20 passengers.", 409, "limit")
            row = await con.fetchrow(
                "INSERT INTO saved_passengers(user_id,name,age,gender,berth_pref) "
                "VALUES($1,$2,$3,$4,$5) RETURNING id,name,age,gender,berth_pref",
                user["id"],
                body.name,
                body.age,
                body.gender,
                body.berth_pref,
            )
        return {**dict(row), "id": str(row["id"])}

    @app.delete("/api/me/passengers/{pid}", status_code=204)
    async def del_saved(pid: uuid.UUID, request: Request, user: Annotated[dict, Depends(require_user)]):
        async with request.app.state.pool.acquire() as con:
            await con.execute("DELETE FROM saved_passengers WHERE id=$1 AND user_id=$2", pid, user["id"])

    # -------------------------------------------------------------- search & trains

    @app.get("/api/stations")
    async def stations(request: Request, q: str = Query("", max_length=40)):
        return await request.app.state.inventory.stations(q)

    @app.get("/api/search")
    async def search(
        request: Request,
        frm: Annotated[str, Query(alias="from", max_length=5)],
        to: Annotated[str, Query(max_length=5)],
        on: Annotated[date, Query(alias="date")],
    ):
        if frm.upper() == to.upper():
            raise BookingError("Choose two different stations.")
        results = await request.app.state.inventory.search(frm, to, on, datetime.now(UTC))
        return {"from": frm.upper(), "to": to.upper(), "date": on.isoformat(), "trains": results}

    @app.get("/api/trains/{number}")
    async def train(number: str, request: Request):
        t = await request.app.state.inventory.schedule(number)
        if not t:
            raise BookingError("Train not found.", 404, "not_found")
        return t

    @app.get("/api/runs/{run_id}/quote")
    async def quote(
        run_id: int,
        request: Request,
        frm: Annotated[str, Query(alias="from", max_length=5)],
        to: Annotated[str, Query(max_length=5)],
        cls: Annotated[str, Query(alias="class", max_length=2)],
        quota: Annotated[str, Query(pattern="^(GN|TQ)$")],
    ):
        q = await request.app.state.inventory.quote(run_id, frm, to, cls, quota, datetime.now(UTC))
        if not q:
            raise BookingError("This train, class or route was not found.", 404, "not_found")
        return q

    @app.get("/api/runs/{run_id}/seatmap")
    async def seatmap(
        run_id: int,
        request: Request,
        cls: Annotated[str, Query(alias="class")],
        a: Annotated[int, Query(alias="from_idx", ge=0, le=62)],
        b: Annotated[int, Query(alias="to_idx", ge=1, le=63)],
    ):
        if a >= b:
            raise BookingError("from_idx must be before to_idx.")
        return await request.app.state.inventory.seat_map(run_id, cls, a, b)

    # -------------------------------------------------------------- bookings

    @app.post("/api/bookings", status_code=201)
    async def create_booking(
        body: BookingIn,
        request: Request,
        user: Annotated[dict, Depends(require_user)],
        idempotency_key: Annotated[str, Header(min_length=8, max_length=80)],
    ):
        if s.require_admission and not security.check_admission(
            s.admission_secret, request.headers.get("x-admission-token") or request.cookies.get("tr_admit")
        ):
            raise BookingError("The Tatkal rush is on. Please join the waiting room.", 428, "admission_required")
        try:
            res = await request.app.state.bookings.create(
                user["id"],
                body.run_id,
                body.from_code.upper(),
                body.to_code.upper(),
                body.travel_class,
                body.quota,
                [PassengerIn(**p.model_dump()) for p in body.passengers],
                idempotency_key,
            )
        except BookingError as e:
            BOOKINGS.labels(e.code).inc()
            raise
        BOOKINGS.labels("held").inc()
        return res

    @app.get("/api/bookings")
    async def my_bookings(request: Request, user: Annotated[dict, Depends(require_user)]):
        return await request.app.state.bookings.list_for_user(user["id"])

    @app.get("/api/bookings/{bid}")
    async def get_booking(bid: uuid.UUID, request: Request, user: Annotated[dict, Depends(require_user)]):
        return await request.app.state.bookings.get(bid, user["id"])

    @app.post("/api/bookings/{bid}/cancel")
    async def cancel(bid: uuid.UUID, request: Request, user: Annotated[dict, Depends(require_user)]):
        return await request.app.state.bookings.cancel(bid, user["id"])

    @app.post("/api/bookings/{bid}/pay")
    async def pay(
        bid: uuid.UUID,
        body: PayIn,
        request: Request,
        user: Annotated[dict, Depends(require_user)],
        idempotency_key: Annotated[str, Header(min_length=8, max_length=80)],
    ):
        return await request.app.state.payments.start(bid, user["id"], body.method, idempotency_key)

    @app.post("/api/payments/{gateway_id}/simulate")
    async def simulate(
        gateway_id: str, body: SimulateIn, request: Request, user: Annotated[dict, Depends(require_user)]
    ):
        """Stands in for the customer approving the payment in their UPI or bank app."""
        if not gateway_id.startswith("pay_") or len(gateway_id) > 40:
            raise BookingError("Unknown payment.", 404, "not_found")
        async with request.app.state.pool.acquire() as con:
            owner = await con.fetchval(
                "SELECT b.user_id FROM payments p JOIN bookings b ON b.id=p.booking_id WHERE p.provider_ref=$1",
                gateway_id,
            )
        if owner != user["id"]:
            raise BookingError("Unknown payment.", 404, "not_found")
        gw = request.app.state.payments.gateway
        r = await gw.post(f"/v1/payments/{gateway_id}/{body.outcome}")
        return r.json()

    @app.post("/api/payments/webhook")
    async def webhook(request: Request):
        raw = await request.body()
        if not verify(
            s.payment_webhook_secret,
            raw,
            request.headers.get("x-paygate-timestamp", ""),
            request.headers.get("x-paygate-signature", ""),
        ):
            return _err(401, "bad_signature", "Invalid webhook signature.")
        result = await request.app.state.payments.handle_webhook(json.loads(raw))
        return {"received": True, "result": result}

    @app.get("/api/pnr/{pnr}")
    async def pnr_status(pnr: str, request: Request):
        if not (pnr.isdigit() and len(pnr) == 10):
            raise BookingError("A PNR has 10 digits.")
        return await request.app.state.bookings.by_pnr(pnr)

    # -------------------------------------------------------------- notifications

    @app.get("/api/notifications")
    async def notifications(request: Request, user: Annotated[dict, Depends(require_user)]):
        async with request.app.state.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT id,kind,title,body,pnr,read,created_at FROM notifications "
                "WHERE user_id=$1 ORDER BY id DESC LIMIT 30",
                user["id"],
            )
        return [{**dict(r), "created_at": r["created_at"].isoformat()} for r in rows]

    @app.post("/api/notifications/read", status_code=204)
    async def read_all(request: Request, user: Annotated[dict, Depends(require_user)]):
        async with request.app.state.pool.acquire() as con:
            await con.execute("UPDATE notifications SET read=true WHERE user_id=$1 AND NOT read", user["id"])

    # -------------------------------------------------------------- live stats & rush simulator

    async def snapshot(app_: FastAPI) -> dict:
        r = app_.state.redis
        now_s = int(time.time())
        pipe = r.pipeline(transaction=False)
        for sec in range(now_s - 10, now_s):
            pipe.hgetall(f"rate:{sec}")
        pipe.hgetall("totals")
        pipe.lrange(events.FEED, 0, 14)
        res = await pipe.execute()
        per_sec = []
        for h in res[:10]:
            d = {k.decode(): int(v) for k, v in h.items()}
            per_sec.append(d.get("booking.held", 0))
        totals = {k.decode(): int(v) for k, v in res[10].items()}
        inv = app_.state.inventory
        lookups = inv.cache_hits + inv.cache_misses
        return {
            "bookings_per_sec": per_sec,
            "totals": totals,
            "feed": [json.loads(x) for x in res[11]],
            "cache_hit_rate": round(inv.cache_hits / lookups, 3) if lookups else None,
            "rush": await app_.state.rush.state(),
            "strategy": s.alloc_strategy,
        }

    @app.get("/api/live")
    async def live(request: Request):
        return await snapshot(request.app)

    @app.get("/api/live/stream")
    async def live_stream(request: Request):
        async def gen():
            for _ in range(600):  # 10 minutes, then the browser reconnects
                if await request.is_disconnected():
                    break
                yield f"data: {json.dumps(await snapshot(request.app))}\n\n"
                await asyncio.sleep(1)

        return StreamingResponse(
            gen(), media_type="text/event-stream", headers={"cache-control": "no-store", "x-accel-buffering": "no"}
        )

    @app.post("/api/rush/start", status_code=202)
    async def rush_start(body: RushIn, request: Request, user: Annotated[dict, Depends(require_user)]):
        if not await security.allow(request.app.state.redis, f"rush:{user['id']}", 3, 2):
            raise BookingError("Please wait a little before starting another simulation.", 429, "rate_limited")
        return await request.app.state.rush.start(body.users, body.seats, body.strategy)

    @app.post("/api/rush/prepare", status_code=201)
    async def rush_prepare(body: PrepareIn, request: Request, user: Annotated[dict, Depends(require_user)]):
        """Create a fresh sandbox train with `seats` Tatkal berths for an external load test (rushgen)."""
        if not await security.allow(request.app.state.redis, f"rushprep:{user['id']}", 6, 3):
            raise BookingError("Please wait a little before preparing another sandbox.", 429, "rate_limited")
        return await request.app.state.rush.prepare(body.seats)

    @app.get("/api/rush/audit/{run_id}")
    async def rush_audit(run_id: int, request: Request):
        return await request.app.state.rush.audit(run_id)

    @app.get("/api/rush/state")
    async def rush_state(request: Request):
        return await request.app.state.rush.state()

    @app.get("/api/rush/history")
    async def rush_history(request: Request):
        return [json.loads(x) for x in await request.app.state.redis.lrange("rush:history", 0, 19)]

    # -------------------------------------------------------------- admin

    @app.get("/api/admin/overview")
    async def admin_overview(request: Request, _: Annotated[dict, Depends(require_admin)]):
        async with request.app.state.pool.acquire() as con:
            counts = {
                r["status"]: r["n"]
                for r in await con.fetch(
                    "SELECT b.status, count(*) AS n FROM bookings b JOIN train_runs r ON r.id=b.run_id "
                    "JOIN trains t ON t.number=r.train_number WHERE t.kind <> 'Simulation' GROUP BY b.status"
                )
            }
            outbox_lag = await con.fetchval("SELECT count(*) FROM outbox WHERE published_at IS NULL")
            users = await con.fetchval("SELECT count(*) FROM users WHERE NOT is_guest")
            revenue = await con.fetchval("SELECT coalesce(sum(amount),0) FROM payments WHERE status='SUCCEEDED'")
            top = await con.fetch(
                "SELECT r.train_number, t.name, count(*) AS n FROM bookings b JOIN train_runs r ON r.id=b.run_id "
                "JOIN trains t ON t.number=r.train_number WHERE b.status='CONFIRMED' AND t.kind <> 'Simulation' "
                "GROUP BY 1,2 ORDER BY n DESC LIMIT 5"
            )
        pool = request.app.state.pool
        return {
            "bookings": counts,
            "outbox_lag": outbox_lag,
            "registered_users": users,
            "revenue_paise": revenue,
            "top_trains": [dict(r) for r in top],
            "strategy": s.alloc_strategy,
            "db_pool": {"size": pool.get_size(), "idle": pool.get_idle_size()},
            "stream_length": await request.app.state.redis.xlen(events.STREAM),
            "webhooks_sent": request.app.state.paygate.webhooks_sent,
        }

    return app


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


TRUSTED_PROXY_HOPS = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))


def _client_ip(request: Request) -> str:
    """The caller's IP. X-Forwarded-For is only trusted for the number of proxies we actually run behind
    (TRUSTED_PROXY_HOPS), because anything to the left of those entries is written by the client."""
    if TRUSTED_PROXY_HOPS:
        hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        if len(hops) >= TRUSTED_PROXY_HOPS:
            return hops[-TRUSTED_PROXY_HOPS]
    return request.client.host if request.client else "unknown"
