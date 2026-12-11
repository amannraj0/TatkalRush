import asyncio
import json
import time
from datetime import datetime, timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager

from conftest import DB, REDIS, make_run
from tatkalrush import security
from tatkalrush.app import create_app
from tatkalrush.config import Settings
from tatkalrush.domain import IST
from tatkalrush.paygate import sign

H = {"x-requested-with": "tatkalrush"}
SECRET = "w" * 32


@pytest.fixture(scope="module")
async def client(pool):
    s = Settings(
        database_url=DB,
        redis_url=REDIS,
        cookie_secure=False,
        payment_webhook_secret=SECRET,
        hold_seconds=300,
        seed_days=2,
        rate_limit_per_minute=100000,
        signup_per_minute=100000,
        admin_email="admin@example.com",
    )
    app = create_app(s)
    async with LifespanManager(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            c.app = app
            yield c


async def signup(c, email=None):
    email = email or f"u{time.time_ns()}@example.com"
    r = await c.post(
        "/api/auth/register", json={"name": "Aman Raj", "email": email, "password": "rush-hour-2026"}, headers=H
    )
    assert r.status_code == 201, r.text
    return r.json(), email


async def test_health_and_security_headers(client):
    r = await client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"]
    assert r.headers["x-frame-options"] == "DENY" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"].startswith("default-src 'none'")


async def test_csrf_header_required_for_writes(client):
    r = await client.post("/api/auth/guest")
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"


async def test_register_login_logout_and_password_rules(client):
    r = await client.post(
        "/api/auth/register", json={"name": "X Y", "email": "weak@example.com", "password": "password"}, headers=H
    )
    assert r.status_code == 422
    user, email = await signup(client)
    assert (await client.get("/api/me")).json()["user"]["email"] == email
    await client.post("/api/auth/logout", headers=H)
    assert (await client.get("/api/me")).json()["user"] is None
    bad = await client.post("/api/auth/login", json={"email": email, "password": "nope-nope"}, headers=H)
    assert bad.status_code == 401
    ok = await client.post("/api/auth/login", json={"email": email, "password": "rush-hour-2026"}, headers=H)
    assert ok.status_code == 200
    dup = await client.post(
        "/api/auth/register", json={"name": "A B", "email": email, "password": "another-pass-1"}, headers=H
    )
    assert dup.status_code == 409


async def test_search_finds_trains_with_fares(client):
    jd = datetime.now(IST).date() + timedelta(days=1)
    r = await client.get("/api/search", params={"from": "RNC", "to": "NDLS", "date": jd.isoformat()})
    assert r.status_code == 200
    trains = r.json()["trains"]
    assert any(t["number"] == "90401" for t in trains)
    a = trains[0]["availability"][0]
    assert a["fare"]["total"] > 0 and a["free"] > 0
    st = await client.get("/api/stations", params={"q": "ran"})
    assert st.json()[0]["code"] == "RNC"


async def test_full_booking_payment_flow_and_duplicate_webhook(client, pool):
    await signup(client)
    run = await make_run(pool, 5)
    body = {
        "run_id": run,
        "from_code": "RNC",
        "to_code": "NDLS",
        "class": "3A",
        "quota": "TQ",
        "passengers": [{"name": "Aman Raj", "age": 21, "gender": "M", "berth_pref": "LB"}],
    }
    r = await client.post("/api/bookings", json=body, headers={**H, "Idempotency-Key": "flow-book-0001"})
    assert r.status_code == 201, r.text
    bid = r.json()["id"]
    # Paying twice with the same key creates one payment only.
    p1 = await client.post(
        f"/api/bookings/{bid}/pay", json={"method": "UPI"}, headers={**H, "Idempotency-Key": "flow-pay-0001"}
    )
    p2 = await client.post(
        f"/api/bookings/{bid}/pay", json={"method": "UPI"}, headers={**H, "Idempotency-Key": "flow-pay-0001"}
    )
    assert p1.status_code == 200 and p1.json()["gateway_payment_id"] == p2.json()["gateway_payment_id"]
    ok = await client.post(
        f"/api/payments/{p1.json()['gateway_payment_id']}/simulate", json={"outcome": "approve"}, headers=H
    )
    assert ok.json()["status"] == "succeeded"
    for _ in range(50):
        b = (await client.get(f"/api/bookings/{bid}")).json()
        if b["status"] == "CONFIRMED":
            break
        await asyncio.sleep(0.05)
    assert b["status"] == "CONFIRMED"
    # Replaying the webhook (gateways retry) changes nothing.
    event = json.dumps({"type": "payment.succeeded", "data": {"reference": p1.json()["payment_id"]}}).encode()
    ts = str(int(time.time()))
    replay = await client.post(
        "/api/payments/webhook",
        content=event,
        headers={"x-paygate-timestamp": ts, "x-paygate-signature": sign(SECRET, event, ts)},
    )
    assert replay.json()["result"] == "duplicate"
    notes = (await client.get("/api/notifications")).json()
    assert any(n["kind"] == "confirmed" for n in notes)
    pnr = (await client.get(f"/api/pnr/{b['pnr']}")).json()
    assert pnr["status"] == "CONFIRMED" and pnr["passengers"][0]["name"] == "A. R."


async def test_webhook_rejects_bad_signature(client):
    r = await client.post(
        "/api/payments/webhook",
        content=b"{}",
        headers={"x-paygate-timestamp": str(int(time.time())), "x-paygate-signature": "0" * 64},
    )
    assert r.status_code == 401


async def test_declined_payment_keeps_hold(client, pool):
    await signup(client)
    run = await make_run(pool, 2)
    body = {
        "run_id": run,
        "from_code": "RNC",
        "to_code": "GAYA",
        "class": "3A",
        "quota": "TQ",
        "passengers": [{"name": "Riya Singh", "age": 25, "gender": "F"}],
    }
    bid = (await client.post("/api/bookings", json=body, headers={**H, "Idempotency-Key": "decl-book-01"})).json()["id"]
    p = (
        await client.post(
            f"/api/bookings/{bid}/pay", json={"method": "CARD"}, headers={**H, "Idempotency-Key": "decl-pay-001"}
        )
    ).json()
    await client.post(f"/api/payments/{p['gateway_payment_id']}/simulate", json={"outcome": "decline"}, headers=H)
    await asyncio.sleep(0.2)
    assert (await client.get(f"/api/bookings/{bid}")).json()["status"] == "HELD"


async def test_other_users_cannot_see_or_pay_my_booking(client, pool):
    await signup(client)
    run = await make_run(pool, 2)
    body = {
        "run_id": run,
        "from_code": "RNC",
        "to_code": "NDLS",
        "class": "3A",
        "quota": "TQ",
        "passengers": [{"name": "Owner One", "age": 40, "gender": "M"}],
    }
    bid = (await client.post("/api/bookings", json=body, headers={**H, "Idempotency-Key": "own-book-001"})).json()["id"]
    await signup(client)  # now someone else
    assert (await client.get(f"/api/bookings/{bid}")).status_code == 404
    r = await client.post(
        f"/api/bookings/{bid}/pay", json={"method": "UPI"}, headers={**H, "Idempotency-Key": "steal-pay-1"}
    )
    assert r.status_code == 404


async def test_input_validation(client):
    await signup(client)
    body = {
        "run_id": 1,
        "from_code": "RNC",
        "to_code": "NDLS",
        "class": "3A",
        "quota": "TQ",
        "passengers": [{"name": "<script>", "age": 21, "gender": "M"}],
    }
    r = await client.post("/api/bookings", json=body, headers={**H, "Idempotency-Key": "xss-book-001"})
    assert r.status_code == 422
    r = await client.post("/api/bookings", json={**body, "passengers": []}, headers={**H, "Idempotency-Key": "x" * 8})
    assert r.status_code == 422


async def test_saved_passengers(client):
    await signup(client)
    r = await client.post(
        "/api/me/passengers", json={"name": "Maa", "age": 52, "gender": "F", "berth_pref": "LB"}, headers=H
    )
    assert r.status_code == 201
    assert [p["name"] for p in (await client.get("/api/me/passengers")).json()] == ["Maa"]


async def test_admin_only_overview(client):
    await signup(client)
    assert (await client.get("/api/admin/overview")).status_code == 403
    await signup(client, "admin@example.com")
    r = await client.get("/api/admin/overview")
    assert r.status_code == 200 and "bookings" in r.json()


async def test_events_flow_to_live_feed(client):
    for _ in range(40):
        live = (await client.get("/api/live")).json()
        if live["feed"]:
            break
        await asyncio.sleep(0.1)
    assert live["feed"] and live["totals"].get("booking.held", 0) > 0


async def test_rush_simulator_end_to_end(client):
    await signup(client)
    r = await client.post("/api/rush/start", json={"users": 120, "seats": 30, "strategy": "skip_locked"}, headers=H)
    assert r.status_code == 202, r.text
    for _ in range(200):
        st = (await client.get("/api/rush/state")).json()
        if st["status"] == "finished":
            break
        await asyncio.sleep(0.1)
    assert st["status"] == "finished"
    assert st["confirmed"] == 30 and st["double_booked"] == 0 and st["seats_sold"] == 30, json.dumps(st)
    hist = (await client.get("/api/rush/history")).json()
    assert hist[0]["strategy"] == "skip_locked"


def test_admission_tokens():
    tok = security.make_admission(SECRET, "user-1", ttl_s=60)
    assert security.check_admission(SECRET, tok)
    assert not security.check_admission(SECRET, tok[:-1] + ("0" if tok[-1] != "0" else "1"))
    assert not security.check_admission(SECRET, security.make_admission(SECRET, "u", ttl_s=-1))
    assert not security.check_admission("x" * 32, tok)


def test_password_hashing():
    h = security.hash_password("correct horse battery")
    assert security.verify_password("correct horse battery", h)
    assert not security.verify_password("wrong", h)
    assert not security.verify_password("x", None)


def test_admission_token_from_go_gateway_is_accepted():
    """Same vector as gateway/internal/waitroom TestCrossLanguageVector."""
    token = "q-vector.4102444800.f33dcde557d21768401bee7f65f28d8820d35348a770d434331392281a2bf99f"
    assert security.check_admission("cross-language-secret-0123456789abcdef", token, now=4102444000)


async def test_schedule_quote_and_seat_map(client):
    jd = datetime.now(IST).date() + timedelta(days=2)
    found = (await client.get("/api/search", params={"from": "RNC", "to": "NDLS", "date": jd.isoformat()})).json()
    train = next(t for t in found["trains"] if t["number"] == "90401")
    run, a, b = train["run_id"], train["from"]["idx"], train["to"]["idx"]

    sched = await client.get("/api/trains/90401")
    assert sched.status_code == 200
    stops = sched.json()["stops"]
    assert stops[0]["station_code"] == "RNC" and [s["idx"] for s in stops] == sorted(s["idx"] for s in stops)
    assert (await client.get("/api/trains/00000")).status_code == 404

    q = await client.get(f"/api/runs/{run}/quote", params={"from": "RNC", "to": "NDLS", "class": "3A", "quota": "TQ"})
    assert q.status_code == 200
    quote = q.json()
    assert quote["max_passengers"] == 4 and quote["availability"]["bookable"] is True
    fare = quote["availability"]["fare"]
    assert fare["tatkal"] > 0 and fare["gst"] > 0
    assert fare["total"] == fare["base"] + fare["reservation"] + fare["tatkal"] + fare["gst"]

    m = await client.get(f"/api/runs/{run}/seatmap", params={"class": "3A", "from_idx": a, "to_idx": b})
    assert m.status_code == 200
    seat_map = m.json()
    assert seat_map["coaches"] and all(c["seats"] for c in seat_map["coaches"])
    assert {s["quota"] for c in seat_map["coaches"] for s in c["seats"]} >= {"TQ", "GN"}
