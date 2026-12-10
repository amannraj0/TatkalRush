"""PayGate: a mock payment gateway, built like a real one.

It is a separate ASGI app (run it as its own service, or mount it in-process
for a single free-tier deployment). Behaviour that matters for the booking
system is real:

* Idempotency-Key on create: the same key returns the same payment; the same
  key with a different body is rejected (409), as Stripe and Razorpay do.
* Asynchronous outcome: the customer approves in a "UPI app" step, then the
  gateway calls the merchant's webhook, signed with HMAC-SHA256.
* Webhook delivery is retried with exponential backoff until the merchant
  answers 2xx, so the merchant must handle duplicates.
* Chaos switches: fail or delay a payment on purpose to test the booking flow.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

log = logging.getLogger(__name__)

WebhookSender = Callable[[str, bytes, dict[str, str]], Awaitable[int]]


def sign(secret: str, body: bytes, ts: str) -> str:
    return hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()


def verify(secret: str, body: bytes, ts: str, signature: str, tolerance_s: int = 300) -> bool:
    try:
        if abs(time.time() - int(ts)) > tolerance_s:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sign(secret, body, ts), signature)


@dataclass
class Payment:
    id: str
    amount: int
    currency: str
    method: str
    reference: str
    callback_url: str
    body_hash: str
    status: str = "requires_action"  # -> succeeded | failed
    failure_reason: str | None = None
    created: float = field(default_factory=time.time)

    def public(self) -> dict:
        return {
            "id": self.id,
            "amount": self.amount,
            "currency": self.currency,
            "method": self.method,
            "reference": self.reference,
            "status": self.status,
            "failure_reason": self.failure_reason,
        }


class PayGate:
    def __init__(
        self,
        webhook_secret: str,
        send: WebhookSender,
        auto_approve: bool = False,
        max_attempts: int = 6,
        base_delay: float = 0.5,
    ) -> None:
        self.secret = webhook_secret
        self.send = send
        self.auto_approve = auto_approve
        self.max_attempts, self.base_delay = max_attempts, base_delay
        self.payments: dict[str, Payment] = {}
        self.by_key: dict[str, str] = {}
        self.tasks: set[asyncio.Task] = set()
        self.webhooks_sent = 0
        self.app = Starlette(
            routes=[
                Route("/v1/payments", self.create, methods=["POST"]),
                Route("/v1/payments/{pid}", self.show, methods=["GET"]),
                Route("/v1/payments/{pid}/approve", self.approve, methods=["POST"]),
                Route("/v1/payments/{pid}/decline", self.decline, methods=["POST"]),
                Route("/healthz", lambda r: JSONResponse({"ok": True})),
            ]
        )

    async def create(self, request: Request) -> JSONResponse:
        key = request.headers.get("idempotency-key", "")
        if not 8 <= len(key) <= 128:
            return JSONResponse({"error": "Idempotency-Key header (8-128 chars) is required"}, 400)
        raw = await request.body()
        body_hash = hashlib.sha256(raw).hexdigest()
        if key in self.by_key:
            p = self.payments[self.by_key[key]]
            if p.body_hash != body_hash:
                return JSONResponse({"error": "Idempotency-Key reused with a different request"}, 409)
            return JSONResponse(p.public(), 200)
        try:
            data = json.loads(raw)
            amount = int(data["amount"])
            method = str(data.get("method", "UPI"))
            reference, callback = str(data["reference"]), str(data["callback_url"])
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "amount, reference and callback_url are required"}, 400)
        if amount <= 0 or method not in {"UPI", "CARD", "NETBANKING"}:
            return JSONResponse({"error": "invalid amount or method"}, 400)
        p = Payment("pay_" + secrets.token_hex(10), amount, "INR", method, reference, callback, body_hash)
        self.payments[p.id] = p
        self.by_key[key] = p.id
        if self.auto_approve:
            self._finish(p, "succeeded")
        return JSONResponse(p.public(), 201)

    async def show(self, request: Request) -> JSONResponse:
        p = self.payments.get(request.path_params["pid"])
        return JSONResponse(p.public()) if p else JSONResponse({"error": "not found"}, 404)

    async def approve(self, request: Request) -> JSONResponse:
        return await self._decide(request, "succeeded")

    async def decline(self, request: Request) -> JSONResponse:
        return await self._decide(request, "failed")

    async def _decide(self, request: Request, outcome: str) -> JSONResponse:
        p = self.payments.get(request.path_params["pid"])
        if p is None:
            return JSONResponse({"error": "not found"}, 404)
        if p.status != "requires_action":
            return JSONResponse(p.public())  # already decided: idempotent
        reason = None
        if outcome == "failed":
            reason = "Declined by customer"
        self._finish(p, outcome, reason)
        return JSONResponse(p.public())

    def _finish(self, p: Payment, outcome: str, reason: str | None = None) -> None:
        p.status, p.failure_reason = outcome, reason
        t = asyncio.get_running_loop().create_task(self._deliver(p))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _deliver(self, p: Payment) -> None:
        body = json.dumps({"type": f"payment.{p.status}", "data": p.public()}).encode()
        delay = self.base_delay
        for attempt in range(1, self.max_attempts + 1):
            ts = str(int(time.time()))
            headers = {
                "content-type": "application/json",
                "x-paygate-timestamp": ts,
                "x-paygate-signature": sign(self.secret, body, ts),
                "x-paygate-attempt": str(attempt),
            }
            try:
                status = await self.send(p.callback_url, body, headers)
                self.webhooks_sent += 1
                if 200 <= status < 300:
                    return
                log.warning("webhook for %s got %s (attempt %d)", p.id, status, attempt)
            except Exception as e:  # noqa: BLE001 - network failure: retry
                log.warning("webhook for %s failed: %s (attempt %d)", p.id, e, attempt)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
        log.error("giving up on webhook for %s", p.id)
