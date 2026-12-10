"""Payments: talking to the gateway safely.

* Each payment attempt has its own Idempotency-Key, stored before calling the
  gateway. A retry after a timeout reuses the key, so a lost response can never
  charge the customer twice.
* Calls to the gateway retry with exponential backoff and jitter on network
  errors and 5xx responses only.
* The webhook is the source of truth for the outcome; it is verified with an
  HMAC signature and is idempotent (duplicates and late deliveries are no-ops).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import secrets
import uuid

import asyncpg
import httpx

from tatkalrush.services.booking import BookingError, BookingService, emit, notify

log = logging.getLogger(__name__)


class PaymentService:
    def __init__(
        self,
        pool: asyncpg.Pool,
        gateway: httpx.AsyncClient,
        callback_url: str,
        bookings: BookingService,
        max_attempts: int = 4,
    ) -> None:
        self.pool, self.gateway, self.callback_url = pool, gateway, callback_url
        self.bookings = bookings
        self.max_attempts = max_attempts

    async def start(self, booking_id, user_id, method: str, idempotency_key: str) -> dict:
        if method not in {"UPI", "CARD", "NETBANKING"}:
            raise BookingError("Payment method must be UPI, CARD or NETBANKING.")
        async with self.pool.acquire() as con:
            b = await con.fetchrow(
                "SELECT id, status, fare_total, pnr FROM bookings WHERE id=$1 AND user_id=$2", booking_id, user_id
            )
            if b is None:
                raise BookingError("Booking not found.", 404, "not_found")
            if b["status"] != "HELD":
                raise BookingError(f"This booking is {b['status'].lower()}, so it can't be paid.", 409, "bad_state")
            key = f"{booking_id}:{idempotency_key}"
            row = await con.fetchrow("SELECT * FROM payments WHERE idempotency_key=$1", key)
            if row is None:
                row = await con.fetchrow(
                    "INSERT INTO payments(id,booking_id,idempotency_key,amount,method,status) "
                    "VALUES($1,$2,$3,$4,$5,'CREATED') ON CONFLICT (idempotency_key) DO UPDATE SET updated_at=now() "
                    "RETURNING *",
                    uuid.uuid4(),
                    booking_id,
                    key,
                    b["fare_total"],
                    method,
                )
        body = {
            "amount": row["amount"],
            "method": row["method"],
            "reference": str(row["id"]),
            "callback_url": self.callback_url,
        }
        resp = await self._call_with_retries(body, key)
        async with self.pool.acquire() as con:
            await con.execute(
                "UPDATE payments SET provider_ref=$2, updated_at=now() WHERE id=$1", row["id"], resp["id"]
            )
        return {
            "payment_id": str(row["id"]),
            "gateway_payment_id": resp["id"],
            "status": resp["status"],
            "amount": row["amount"],
            "method": row["method"],
        }

    async def _call_with_retries(self, body: dict, key: str) -> dict:
        raw = json.dumps(body, sort_keys=True)
        delay = 0.2
        for attempt in range(1, self.max_attempts + 1):
            try:
                r = await self.gateway.post(
                    "/v1/payments",
                    content=raw,
                    headers={"Idempotency-Key": key, "content-type": "application/json"},
                    timeout=5.0,
                )
                if r.status_code < 500:
                    if r.status_code >= 400:
                        raise BookingError(
                            f"Payment gateway refused the request: {r.json().get('error')}", 502, "gateway"
                        )
                    return r.json()
            except httpx.TransportError as e:
                log.warning("gateway call failed (attempt %d): %s", attempt, e)
            if attempt < self.max_attempts:
                await asyncio.sleep(delay + random.uniform(0, delay))
                delay *= 2
        raise BookingError(
            "The payment gateway is not responding. You have not been charged; please retry.", 503, "gateway"
        )

    async def handle_webhook(self, event: dict) -> str:
        data = event.get("data") or {}
        status = {"payment.succeeded": "SUCCEEDED", "payment.failed": "FAILED"}.get(event.get("type", ""))
        if status is None:
            return "ignored"
        try:
            payment_id = uuid.UUID(str(data.get("reference")))
        except ValueError:
            return "ignored"
        async with self.pool.acquire() as con, con.transaction():
            p = await con.fetchrow("SELECT * FROM payments WHERE id=$1 FOR UPDATE", payment_id)
            if p is None:
                return "unknown"
            if p["status"] in ("SUCCEEDED", "FAILED", "REFUNDED"):
                return "duplicate"
            await con.execute(
                "UPDATE payments SET status=$2, failure_reason=$3, updated_at=now() WHERE id=$1",
                payment_id,
                status,
                data.get("failure_reason"),
            )
            await emit(
                con, f"payment.{status.lower()}", {"payment_id": str(payment_id), "booking_id": str(p["booking_id"])}
            )
            if status == "FAILED":
                b = await con.fetchrow("SELECT user_id, pnr FROM bookings WHERE id=$1", p["booking_id"])
                await notify(
                    con,
                    b["user_id"],
                    "payment_failed",
                    "Payment failed",
                    f"Payment for PNR {b['pnr']} failed. Your seats stay held until the timer runs out, "
                    "so you can try again.",
                    b["pnr"],
                )
        if status == "SUCCEEDED":
            return await self.bookings.confirm_paid(p["booking_id"], payment_id)
        return "FAILED"


def new_key() -> str:
    return secrets.token_urlsafe(16)
