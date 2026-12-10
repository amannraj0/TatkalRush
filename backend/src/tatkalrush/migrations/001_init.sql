-- TatkalRush schema.
--
-- Seat inventory model: a train run (one train on one date) passes through
-- N stops. A booking from stop i to stop j occupies the segments i..j-1.
-- Each seat keeps a 64-bit mask of occupied segments, so "is this seat free
-- for my journey?" is a single bitwise test: (occupied_mask & want) = 0.
-- Two passengers can therefore share one seat on non-overlapping legs, as on
-- real Indian Railways.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS stations (
    code        text PRIMARY KEY,
    name        text NOT NULL,
    city        text NOT NULL,
    state       text NOT NULL
);

CREATE TABLE IF NOT EXISTS trains (
    number      text PRIMARY KEY,
    name        text NOT NULL,
    kind        text NOT NULL,              -- Rajdhani, Shatabdi, Superfast, Express
    runs_on     smallint NOT NULL,          -- bitmask Mon=1 .. Sun=64
    classes     text[] NOT NULL             -- e.g. {1A,2A,3A,SL}
);

CREATE TABLE IF NOT EXISTS train_stops (
    train_number text NOT NULL REFERENCES trains(number) ON DELETE CASCADE,
    idx          smallint NOT NULL,          -- 0-based position on the route
    station_code text NOT NULL REFERENCES stations(code),
    arrive_min   integer,                    -- minutes after departure from origin (NULL at origin)
    depart_min   integer,                    -- NULL at destination
    distance_km  integer NOT NULL,
    PRIMARY KEY (train_number, idx)
);
CREATE INDEX IF NOT EXISTS train_stops_station ON train_stops (station_code, train_number);

CREATE TABLE IF NOT EXISTS train_runs (
    id              bigserial PRIMARY KEY,
    train_number    text NOT NULL REFERENCES trains(number) ON DELETE CASCADE,
    journey_date    date NOT NULL,           -- departure date from origin
    departs_at      timestamptz NOT NULL,
    UNIQUE (train_number, journey_date)
);

CREATE TABLE IF NOT EXISTS coaches (
    id          bigserial PRIMARY KEY,
    run_id      bigint NOT NULL REFERENCES train_runs(id) ON DELETE CASCADE,
    class       text NOT NULL,
    label       text NOT NULL,               -- B1, S4, A1, H1, C2
    position    smallint NOT NULL,
    UNIQUE (run_id, label)
);

-- One row per physical berth/seat per run. The hot table.
CREATE TABLE IF NOT EXISTS seats (
    id              bigserial PRIMARY KEY,
    run_id          bigint NOT NULL REFERENCES train_runs(id) ON DELETE CASCADE,
    coach_id        bigint NOT NULL REFERENCES coaches(id) ON DELETE CASCADE,
    class           text NOT NULL,
    quota           text NOT NULL,           -- GN (general) or TQ (Tatkal)
    number          smallint NOT NULL,       -- berth number inside the coach
    berth           text NOT NULL,           -- LB, MB, UB, SL, SU, WS (window), AS (aisle)
    occupied_mask   bigint NOT NULL DEFAULT 0,
    version         integer NOT NULL DEFAULT 0,
    UNIQUE (coach_id, number)
);
CREATE INDEX IF NOT EXISTS seats_pick ON seats (run_id, class, quota, id);

CREATE TABLE IF NOT EXISTS users (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email           text UNIQUE,
    name            text NOT NULL,
    phone           text,
    password_hash   text,
    is_admin        boolean NOT NULL DEFAULT false,
    is_guest        boolean NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS saved_passengers (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL,
    age         smallint NOT NULL,
    gender      text NOT NULL,
    berth_pref  text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Booking state machine:
--   HELD -> CONFIRMED (paid) | EXPIRED (hold timed out) | CANCELLED (user gave up)
--   CONFIRMED -> CANCELLED (refund saga)
CREATE TABLE IF NOT EXISTS bookings (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    pnr             text UNIQUE NOT NULL,
    user_id         uuid NOT NULL REFERENCES users(id),
    run_id          bigint NOT NULL REFERENCES train_runs(id),
    from_idx        smallint NOT NULL,
    to_idx          smallint NOT NULL,
    class           text NOT NULL,
    quota           text NOT NULL,
    status          text NOT NULL,
    fare_total      integer NOT NULL,        -- in paise
    idempotency_key text NOT NULL,
    hold_expires_at timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    confirmed_at    timestamptz,
    cancelled_at    timestamptz,
    refund_amount   integer,
    UNIQUE (user_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS bookings_user ON bookings (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS bookings_hold ON bookings (hold_expires_at) WHERE status = 'HELD';

CREATE TABLE IF NOT EXISTS booking_passengers (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    booking_id  uuid NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    position    smallint NOT NULL,
    name        text NOT NULL,
    age         smallint NOT NULL,
    gender      text NOT NULL,
    berth_pref  text,
    status      text NOT NULL,              -- CNF, WL, CAN
    seat_id     bigint REFERENCES seats(id),
    wl_number   integer,
    UNIQUE (booking_id, position)
);
CREATE INDEX IF NOT EXISTS bp_seat ON booking_passengers (seat_id) WHERE seat_id IS NOT NULL;

-- Waitlist counters per (run, class, quota).
CREATE TABLE IF NOT EXISTS waitlist_counters (
    run_id      bigint NOT NULL REFERENCES train_runs(id) ON DELETE CASCADE,
    class       text NOT NULL,
    quota       text NOT NULL,
    last_number integer NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, class, quota)
);

CREATE TABLE IF NOT EXISTS payments (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    booking_id      uuid NOT NULL REFERENCES bookings(id),
    idempotency_key text NOT NULL UNIQUE,
    amount          integer NOT NULL,
    method          text NOT NULL,          -- UPI, CARD, NETBANKING
    status          text NOT NULL,          -- CREATED, SUCCEEDED, FAILED, REFUNDED
    provider_ref    text,
    failure_reason  text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payments_booking ON payments (booking_id);

-- Transactional outbox: written in the same transaction as the state change,
-- published to Redis Streams by the relay. Guarantees no event is lost and
-- none is published for a rolled-back change.
CREATE TABLE IF NOT EXISTS outbox (
    id           bigserial PRIMARY KEY,
    topic        text NOT NULL,
    payload      jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX IF NOT EXISTS outbox_pending ON outbox (id) WHERE published_at IS NULL;

CREATE TABLE IF NOT EXISTS notifications (
    id          bigserial PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        text NOT NULL,
    title       text NOT NULL,
    body        text NOT NULL,
    pnr         text,
    read        boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notifications_user ON notifications (user_id, id DESC);

CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
