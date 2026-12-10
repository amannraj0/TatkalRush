"""Passwords, sessions, CSRF, rate limiting and waiting-room admission tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

from redis.asyncio import Redis

SESSION_COOKIE = "tr_session"
SESSION_TTL = 7 * 24 * 3600
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "tatkalrush"

# ------------------------------------------------------------------ passwords (scrypt, memory-hard)

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        hashlib.scrypt(b"x", salt=b"0" * 16, n=_N, r=_R, p=_P, dklen=32)  # same cost: no user-exists timing leak
        return False
    try:
        _, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(base64.b64decode(dk)),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, base64.b64decode(dk))


def password_problem(password: str) -> str | None:
    if len(password) < 8:
        return "Use at least 8 characters."
    if len(password) > 128:
        return "Use at most 128 characters."
    if password.lower() in {"password", "12345678", "123456789", "qwerty123", "password1", "iloveyou"}:
        return "That password is too common."
    return None


# ------------------------------------------------------------------ sessions (opaque token in Redis)


def _key(token: str) -> str:
    return "sess:" + hashlib.sha256(token.encode()).hexdigest()  # a Redis dump never contains usable tokens


async def create_session(redis: Redis, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    await redis.set(_key(token), user_id, ex=SESSION_TTL)
    return token


async def session_user(redis: Redis, token: str | None) -> str | None:
    if not token or len(token) > 100:
        return None
    v = await redis.get(_key(token))
    return v.decode() if isinstance(v, bytes) else v


async def destroy_session(redis: Redis, token: str | None) -> None:
    if token:
        await redis.delete(_key(token))


# ------------------------------------------------------------------ rate limiting (token bucket in Redis)

_BUCKET = """
local tokens_key, ts_key = KEYS[1], KEYS[2]
local rate, burst, now, cost = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4])
local tokens = tonumber(redis.call('get', tokens_key) or burst)
local last = tonumber(redis.call('get', ts_key) or now)
tokens = math.min(burst, tokens + (now - last) * rate)
local allowed = tokens >= cost
if allowed then tokens = tokens - cost end
local ttl = math.ceil(burst / rate) + 1
redis.call('set', tokens_key, tokens, 'EX', ttl)
redis.call('set', ts_key, now, 'EX', ttl)
return allowed and 1 or 0
"""


async def allow(redis: Redis, ident: str, per_minute: int, burst: int | None = None, cost: float = 1) -> bool:
    """Atomic token bucket: `per_minute` steady rate with bursts up to `burst`. Runs as one Lua script."""
    rate = per_minute / 60.0
    burst = burst or max(per_minute // 4, 10)
    k = f"rl:{ident}"
    res = await redis.eval(_BUCKET, 2, k + ":t", k + ":ts", rate, burst, time.time(), cost)
    return bool(res)


# ------------------------------------------------------------------ admission tokens from the waiting room


def make_admission(secret: str, subject: str, ttl_s: int = 600, now: float | None = None) -> str:
    exp = int((now or time.time()) + ttl_s)
    msg = f"{subject}.{exp}"
    sig = hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return f"{msg}.{sig}"


def check_admission(secret: str, token: str | None, now: float | None = None) -> bool:
    """Token format `<subject>.<expiry-unix>.<hex hmac-sha256>`, issued by the Go gateway."""
    if not token or not secret:
        return False
    try:
        subject, exp, sig = token.rsplit(".", 2)
        if int(exp) < (now or time.time()):
            return False
    except ValueError:
        return False
    good = hmac.new(secret.encode(), f"{subject}.{exp}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(good, sig)
