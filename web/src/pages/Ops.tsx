import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError, rupees } from "../api";
import { Board, Icon, usePoll, useAuth } from "../ui";
import { SignInPrompt } from "./Misc";

// ------------------------------------------------------------------ Admin dashboard

export function Admin() {
  const { user, ready } = useAuth();
  const { data: live } = usePoll(api.live, 1500);
  const { data: ov, error } = usePoll(() => (user?.is_admin ? api.admin() : Promise.reject(new ApiError(403, "forbidden", "Admins only."))), 4000, [user?.id]);
  if (ready && !user) return <SignInPrompt what="open the admin dashboard" />;
  if (error?.status === 403) return <div className="wrap" style={{ padding: 40 }}><div className="notice err">The admin dashboard is only for administrator accounts.</div></div>;
  const bars = live?.bookings_per_sec ?? [];
  const max = Math.max(1, ...bars);
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px" }}>
      <div className="section-head"><div><h2>Operations</h2><p>Live view of the booking system. Refreshes every few seconds.</p></div>
        <span className="tag held">strategy: {ov?.strategy ?? live?.strategy}</span></div>
      <div className="stat-row" style={{ marginBottom: 18 }}>
        <div className="stat"><div className="v">{ov?.bookings?.CONFIRMED ?? "—"}</div><div className="l">confirmed bookings</div></div>
        <div className="stat"><div className="v">{ov?.bookings?.HELD ?? 0}</div><div className="l">holds awaiting payment</div></div>
        <div className="stat"><div className="v">{ov ? rupees(ov.revenue_paise) : "—"}</div><div className="l">payments captured (simulated)</div></div>
        <div className="stat"><div className="v" style={{ color: ov?.outbox_lag ? "var(--amber)" : "var(--green)" }}>{ov?.outbox_lag ?? "—"}</div><div className="l">events waiting in the outbox</div></div>
      </div>
      <div className="grid-2">
        <div className="panel">
          <h3>Booking attempts per second (last 10 s)</h3>
          <div className="bars" style={{ marginTop: 14 }}>{bars.map((b, i) => <span key={i} style={{ height: `${(b / max) * 100}%` }} title={`${b}/s`} />)}</div>
          <table className="data" style={{ marginTop: 16 }}>
            <tbody>
              <tr><td>Registered users</td><td><b>{ov?.registered_users ?? "—"}</b></td></tr>
              <tr><td>Expired holds</td><td><b>{ov?.bookings?.EXPIRED ?? 0}</b></td></tr>
              <tr><td>Cancelled</td><td><b>{ov?.bookings?.CANCELLED ?? 0}</b></td></tr>
              <tr><td>Event stream length</td><td><b>{ov?.stream_length ?? "—"}</b></td></tr>
              <tr><td>Payment webhooks delivered</td><td><b>{ov?.webhooks_sent ?? "—"}</b></td></tr>
              <tr><td>Availability cache hit rate</td><td><b>{live?.cache_hit_rate != null ? `${Math.round(live.cache_hit_rate * 100)}%` : "—"}</b></td></tr>
              <tr><td>Database pool (size / idle)</td><td><b>{ov ? `${ov.db_pool.size} / ${ov.db_pool.idle}` : "—"}</b></td></tr>
            </tbody>
          </table>
          <h3 style={{ marginTop: 22 }}>Most-booked trains</h3>
          <table className="data"><tbody>
            {(ov?.top_trains ?? []).length === 0 && <tr><td className="muted">No confirmed tickets yet.</td></tr>}
            {(ov?.top_trains ?? []).map((t: { train_number: string; name: string; n: number }) =>
              <tr key={t.train_number}><td className="mono">{t.train_number}</td><td>{t.name}</td><td><b>{t.n}</b></td></tr>)}
          </tbody></table>
        </div>
        <div className="panel">
          <h3>Event feed</h3>
          <ul className="feed" style={{ marginTop: 8 }}>
            {(live?.feed ?? []).map((f, i) => (
              <li key={i}><span className={`tag ${f.topic.split(".")[1]}`}>{f.topic}</span><span className="mono small">{f.pnr}</span>
                <span className="small muted" style={{ marginLeft: "auto" }}>{new Date(f.at).toLocaleTimeString("en-IN")}</span></li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ Waiting room

export function WaitingRoom() {
  const [params] = useSearchParams();
  // Only same-site paths: "//evil.example" or "/\\evil.example" would leave the site.
  const raw = params.get("next") ?? "/";
  const next = /^\/(?![\/\\])[^\s]*$/.test(raw) ? raw : "/";
  const navigate = useNavigate();
  const [pos, setPos] = useState<{ position: number; ahead: number; eta_seconds: number } | null>(null);
  const first = useRef<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const j = await api.queueJoin();
        if (!alive) return;
        setPos(j); first.current = j.position;
        for (;;) {
          await new Promise((r) => setTimeout(r, 1500));
          if (!alive) return;
          const s = await api.queueStatus(j.ticket);
          if (s.admitted) { navigate(next, { replace: true }); return; }
          setPos(s);
        }
      } catch (e) {
        if (!alive) return;
        // No gateway in front of the API (the free deployment): nobody is queueing, so go straight through.
        if ((e as ApiError).status === 404) { setOpen(true); return; }
        setErr((e as ApiError).message);
      }
    })();
    return () => { alive = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const pct = pos && first.current ? Math.round((1 - pos.position / first.current) * 100) : 0;
  return (
    <div className="queue-hero">
      <Board code="WAIT" name="Virtual waiting room" />
      {open ? (
        <>
          <p className="muted" style={{ marginTop: 18 }}>There's no queue right now, so you can go straight in.</p>
          <Link className="btn btn-primary" style={{ marginTop: 18 }} to={next}>Continue</Link>
        </>
      ) : err ? <div className="notice err" style={{ marginTop: 20 }}>{err} <Link to={next}>Try again</Link></div> : (
        <>
          <p className="muted" style={{ marginTop: 18 }}>The Tatkal window just opened and lots of people are booking. You're in line; keep this page open.</p>
          <div className="queue-pos">{pos ? pos.position.toLocaleString("en-IN") : "…"}</div>
          <p><b>your place in line</b>{pos && pos.eta_seconds > 0 && <span className="muted"> · about {Math.ceil(pos.eta_seconds / 60)} min</span>}</p>
          <div className="progress" style={{ margin: "22px 0 10px" }}><span style={{ width: `${Math.max(pct, 3)}%` }} /></div>
          <p className="small muted">Everyone is admitted in the order they arrived. Refreshing does not lose your place. When it's your turn you'll go straight back to your booking.</p>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ How it works

export function HowItWorks() {
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 900 }}>
      <div className="section-head"><div><h2>How TatkalRush works</h2><p>The engineering behind a booking system that stays correct when everyone clicks at once.</p></div></div>
      <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
        {[
          ["Waiting room (Go gateway)", "At peak, a Go reverse proxy puts visitors in a first-in-first-out queue and admits a fixed number per second. Admitted users get a short-lived HMAC-signed token that the booking API verifies. Per-IP token buckets stop abuse."],
          ["No double-booking (PostgreSQL)", "Each berth row stores a 64-bit mask of the route segments it's booked for, so two passengers can share a berth on non-overlapping legs. Seats are taken with SELECT … FOR UPDATE SKIP LOCKED: competing requests skip each other's rows instead of waiting. Optimistic versioning and a Redis lock are implemented too and compared in the Rush Lab."],
          ["Five-minute holds", "Booking holds the berths immediately. A background reaper releases unpaid holds when the timer runs out and promotes waitlisted passengers in order."],
          ["Idempotent payments", "Every booking and payment request carries an Idempotency-Key. Retries return the original result, so a double click or a dropped connection never books or charges twice. The payment gateway confirms through an HMAC-signed webhook that is safe to receive more than once."],
          ["Transactional outbox", "Each state change writes an event in the same database transaction. A relay publishes events to a Redis stream, where consumers build live statistics and the activity feed. No event is lost and none is sent for a change that rolled back."],
          ["Caching", "Seat availability is cached in Redis under a per-train version number that every booking bumps, so searches during a rush hit the cache without ever showing stale counts for long."],
          ["Security", "Passwords hashed with scrypt, sessions in HttpOnly cookies, an anti-forgery header on every write, rate limits on sign-in and sign-up, strict input validation, and PNR lookups that show initials only."],
        ].map(([h, p]) => (
          <div className="panel" key={h}><h3>{h}</h3><p className="muted" style={{ marginTop: 6 }}>{p}</p></div>
        ))}
        <div className="panel" id="privacy">
          <h3>Privacy</h3>
          <p className="muted" style={{ marginTop: 6 }}>This is a demonstration service. Don't enter real personal details. Guest sessions and bookings may be deleted at any time; payments are simulated and no money moves.</p>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <Link className="btn btn-dark" to="/rush-lab"><Icon name="zap" size={18} /> Try the Rush Lab</Link>
          <a className="btn btn-ghost" href="https://github.com/amannraj0/TatkalRush" target="_blank" rel="noopener noreferrer">Read the source</a>
        </div>
      </div>
    </div>
  );
}
