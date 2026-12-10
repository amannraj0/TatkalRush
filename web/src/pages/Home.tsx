import { Link, useNavigate } from "react-router-dom";
import { addDays, api, istToday } from "../api";
import { SearchConsole } from "../components/Search";
import { Board, Icon, usePoll } from "../ui";

const ROUTES = [
  ["RNC", "NDLS", "Ranchi", "New Delhi", "Rajdhani · 20h"],
  ["HWH", "CSMT", "Howrah", "Mumbai", "Duronto · 33h"],
  ["NDLS", "LKO", "New Delhi", "Lucknow", "Shatabdi · 6h"],
  ["MMCT", "ADI", "Mumbai", "Ahmedabad", "Shatabdi · 6h"],
  ["MAS", "SBC", "Chennai", "Bengaluru", "Shatabdi · 5h"],
  ["PNBE", "RNC", "Patna", "Ranchi", "Jan Express · 9h"],
  ["BSB", "NDLS", "Varanasi", "New Delhi", "Superfast · 13h"],
  ["HWH", "RNC", "Howrah", "Ranchi", "Intercity · 7h"],
];

export default function Home() {
  const navigate = useNavigate();
  const { data: live } = usePoll(api.live, 5000);
  const { data: history } = usePoll(api.rushHistory, 15000);
  const last = history?.[0];
  const tomorrow = addDays(istToday(), 1);
  const totals = live?.totals ?? {};
  return (
    <>
      <section className="hero">
        <div className="wrap">
          <h1>Book Tatkal tickets the moment the window opens. Fairly.</h1>
          <p className="lede">
            When thousands of people hit “book” at 10:00:00, TatkalRush queues them fairly, holds your berth for five
            minutes while you pay, and never sells the same seat twice.
          </p>
          <SearchConsole />
        </div>
      </section>

      <section className="section" style={{ paddingTop: 36 }}>
        <div className="wrap">
          <div className="stat-row" aria-label="Live numbers">
            <div className="stat"><div className="v">{(totals["booking.held"] ?? 0).toLocaleString("en-IN")}</div><div className="l">seat holds placed</div></div>
            <div className="stat"><div className="v">{(totals["booking.confirmed"] ?? 0).toLocaleString("en-IN")}</div><div className="l">tickets confirmed</div></div>
            <div className="stat"><div className="v">{last ? last.users?.toLocaleString("en-IN") : "—"}</div><div className="l">bots in the last rush simulation</div></div>
            <div className="stat"><div className="v" style={{ color: last && last.double_booked === 0 ? "var(--green)" : undefined }}>
              {last?.double_booked ?? "—"}</div><div className="l">seats sold twice in that rush</div></div>
          </div>
          <p className="small muted" style={{ marginTop: 8 }}>Counts come from this demo deployment and include simulated traffic from the Rush Lab.</p>
        </div>
      </section>

      <section className="section" style={{ paddingTop: 10 }}>
        <div className="wrap">
          <div className="section-head">
            <div>
              <h2>How 10:00 stays fair</h2>
              <p>Three rules keep a stampede orderly, so the person who clicked first gets the berth first.</p>
            </div>
            <Link to="/how-it-works" className="btn btn-ghost">Read the engineering</Link>
          </div>
          <div className="steps">
            <div className="step">
              <span className="n">01 · Waiting room</span>
              <h3>First come, first served</h3>
              <p>At peak, you join a virtual queue and are let in at a steady rate. No refresh-roulette, no crashed servers.</p>
            </div>
            <div className="step">
              <span className="n">02 · Seat hold</span>
              <h3>Your berth is locked for 5 minutes</h3>
              <p>The moment you book, the seat is reserved for you in the database. Pay within the timer and it's yours.</p>
            </div>
            <div className="step">
              <span className="n">03 · Safe payment</span>
              <h3>Charged once, even if you retry</h3>
              <p>Every payment carries an idempotency key, so a double tap or a dropped connection never charges twice.</p>
            </div>
          </div>
        </div>
      </section>

      <section className="section" style={{ paddingTop: 10 }}>
        <div className="wrap">
          <div className="section-head"><div><h2>Popular routes</h2><p>Tomorrow's trains, one click away.</p></div></div>
          <div className="routes">
            {ROUTES.map(([a, b, ca, cb, meta]) => (
              <button key={a + b} className="route" onClick={() => navigate(`/search?from=${a}&to=${b}&date=${tomorrow}&quota=TQ`)}>
                <Board code={a} size="sm" /><span className="arrow"><Icon name="arrow" size={16} /></span><Board code={b} size="sm" />
                <span className="meta"><b>{ca} → {cb}</b> · {meta}</span>
              </button>
            ))}
          </div>
        </div>
      </section>

      <section className="section" style={{ paddingTop: 10 }}>
        <div className="wrap grid-2">
          <div className="panel" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <span className="tag held" style={{ alignSelf: "start" }}>Rush Lab</span>
            <h3 style={{ fontSize: 22 }}>Watch 5,000 bots fight over 100 berths</h3>
            <p className="muted">
              Pick a locking strategy and release the crowd. TatkalRush audits the database afterwards: every seat must
              belong to exactly one passenger. Try the deliberately broken strategy to see what goes wrong without locking.
            </p>
            {last && (
              <p className="small">Last run: <b>{last.users?.toLocaleString("en-IN")}</b> users, <b>{last.seats}</b> seats,
                strategy <span className="mono">{last.strategy}</span>, <b>{last.confirmed}</b> confirmed,
                p95 <b>{last.p95_ms} ms</b>.</p>
            )}
            <Link to="/rush-lab" className="btn btn-dark" style={{ alignSelf: "start" }}>Open the Rush Lab</Link>
          </div>
          <div className="panel">
            <h3>Recent activity</h3>
            <p className="small muted" style={{ marginBottom: 8 }}>Events streamed from the booking system's outbox.</p>
            <ul className="feed">
              {(live?.feed ?? []).slice(0, 7).map((f, i) => (
                <li key={i}>
                  <span className={`tag ${f.topic.split(".")[1]}`}>{f.topic.split(".")[1]}</span>
                  <span className="mono small">PNR {f.pnr ?? "—"}</span>
                  <span className="small muted" style={{ marginLeft: "auto" }}>{f.class} {f.quota === "TQ" ? "Tatkal" : f.quota ? "General" : ""}</span>
                </li>
              ))}
              {!live?.feed?.length && <li className="muted small">No bookings yet. Be the first.</li>}
            </ul>
          </div>
        </div>
      </section>
    </>
  );
}
