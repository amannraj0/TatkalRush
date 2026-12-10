"""Settings, read once from environment variables."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = field(
        default_factory=lambda: os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/tatkal")
    )
    redis_url: str = field(default_factory=lambda: os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
    # Seat-allocation strategy: skip_locked (default), optimistic, redis_lock.
    # "naive" exists only so the race test can show double-booking; it is refused outside benchmark mode.
    alloc_strategy: str = field(default_factory=lambda: os.environ.get("ALLOC_STRATEGY", "skip_locked"))
    benchmark_mode: bool = field(default_factory=lambda: _bool("BENCHMARK_MODE"))
    hold_seconds: int = field(default_factory=lambda: int(os.environ.get("HOLD_SECONDS", "300")))
    # Demo: Tatkal windows normally open at 10:00 / 11:00 IST the day before travel.
    tatkal_always_open: bool = field(default_factory=lambda: _bool("TATKAL_ALWAYS_OPEN", True))
    # Shared secret with the Go waiting-room gateway (admission tokens) and the payment webhook.
    admission_secret: str = field(default_factory=lambda: os.environ.get("ADMISSION_SECRET", ""))
    require_admission: bool = field(default_factory=lambda: _bool("REQUIRE_ADMISSION"))
    payment_webhook_secret: str = field(
        default_factory=lambda: os.environ.get("PAYMENT_WEBHOOK_SECRET", secrets.token_hex(16))
    )
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", True))
    run_background: bool = field(default_factory=lambda: _bool("RUN_BACKGROUND", True))
    admin_email: str = field(default_factory=lambda: os.environ.get("ADMIN_EMAIL", ""))
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.environ.get("RATE_LIMIT_PER_MINUTE", "600")))
    signup_per_minute: int = field(default_factory=lambda: int(os.environ.get("SIGNUP_PER_MINUTE", "10")))
    seed_days: int = field(default_factory=lambda: int(os.environ.get("SEED_DAYS", "7")))
    # Upper bound for Rush Lab bots; lower it on small hosted instances.
    rush_max_users: int = field(default_factory=lambda: int(os.environ.get("RUSH_MAX_USERS", "5000")))

    def validate(self) -> None:
        if self.alloc_strategy not in {"skip_locked", "optimistic", "redis_lock", "naive"}:
            raise ValueError(f"unknown ALLOC_STRATEGY {self.alloc_strategy!r}")
        if self.alloc_strategy == "naive" and not self.benchmark_mode:
            raise ValueError("ALLOC_STRATEGY=naive double-books seats; it is only allowed with BENCHMARK_MODE=1")
        if self.require_admission and len(self.admission_secret) < 32:
            raise ValueError("REQUIRE_ADMISSION needs an ADMISSION_SECRET of at least 32 characters")


def load() -> Settings:
    s = Settings()
    s.validate()
    return s
