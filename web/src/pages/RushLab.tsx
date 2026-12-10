import { useEffect, useRef, useState } from "react";
import { api, ApiError, RushState } from "../api";
import { Icon, Spinner, useAuth, useToast } from "../ui";

const STRATEGIES = [
  ["skip_locked", "Row locks, skip locked (default)", "Each booking locks the seats it takes; others skip past locked rows instead of waiting. Fast and correct."],
  ["optimistic", "Optimistic version check", "No locks: update only if the seat's version hasn't changed, otherwise retry. Great at low contention, wasteful at 10:00."],
  ["redis_lock", "One Redis lock per class", "A distributed lock serialises all bookings for the train class. Simple and correct, but a bottleneck."],
  ["naive", "No locking (broken on purpose)", "Read the seat, then write it, with nothing in between. Shows exactly what goes wrong without concurrency control."],
] as const;

function Num({ v, l, tone }: { v: string | number; l: string; tone?: string }) {
  return <div className="stat"><div className="v" style={{ color: tone }}>{v}</div><div className="l">{l}</div></div>;
}

export default function RushLab() {
  const { ensure } = useAuth();
  const toast = useToast();
  const [users, setUsers] = useState(2000);
  const [seats, setSeats] = useState(100);
  const [strategy, setStrategy] = useState("skip_locked");
  const [st, setSt] = useState<RushState>({ status: "idle" });
  const [history, setHistory] = useState<RushState[]>([]);
  const [starting, setStarting] = useState(false);
  const polling = useRef(false);

  const poll = async () => {
    if (polling.current) return;
    polling.current = true;
    try {
      for (;;) {
        const s = await api.rushState();
        setSt(s);
        if (s.status !== "running") break;
        await new Promise((r) => setTimeout(r, 350));
      }
      setHistory(await api.rushHistory());
    } catch { /* keep the last state */ } finally { polling.current = false; }
  };
  useEffect(() => { poll(); api.rushHistory().then(setHistory).catch(() => {}); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (st.max_users && users > st.max_users) setUsers(st.max_users); }, [st.max_users]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = async () => {
    setStarting(true);
    try {
      await ensure();
      await api.rushStart(users, seats, strategy);
      setSt({ status: "running", users, seats, strategy, done: 0, confirmed: 0, waitlisted: 0 });
      poll();
    } catch (e) {
      toast((e as ApiError).message, true);
    } finally {
      setStarting(false);
    }
  };

  const running = st.status === "running";
  const finished = st.status === "finished";
  const n = st.seats ?? seats;
  const filled = finished ? (st.seats_sold ?? 0) : Math.min(st.confirmed ?? 0, n);
  const doubled = st.double_booked ?? 0;
  const progress = st.users ? Math.round(((st.done ?? 0) / st.users) * 100) : 0;

  return (
    <>
      <div className="page-head">
        <div className="wrap" style={{ flexDirection: "column", alignItems: "flex-start", gap: 6 }}>
          <h1 style={{ fontSize: 30, fontWeight: 900, fontStretch: "85%" }}>Rush Lab</h1>
          <p className="muted" style={{ maxWidth: 720 }}>
            Recreate 10:00:00 on a sandbox train. Thousands of bots try to book the same berths at the same instant through the real
            booking code and database. Afterwards the database is audited: every berth must belong to exactly one passenger.
          </p>
        </div>
      </div>
      <div className="wrap lab">
        <aside className="panel" style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <label className="field"><span>Travellers rushing: <b>{users.toLocaleString("en-IN")}</b></span>
            <input type="range" className="range" min={100} max={st.max_users ?? 5000} step={100} value={users} disabled={running}
              onChange={(e) => { const u = Number(e.target.value); setUsers(u); if (seats >= u) setSeats(Math.max(10, u - 10)); }} /></label>
          <label className="field"><span>Berths on the train: <b>{seats}</b></span>
            <input type="range" className="range" min={10} max={500} step={10} value={seats} disabled={running}
              onChange={(e) => setSeats(Math.min(Number(e.target.value), users - 10))} /></label>
          <fieldset style={{ border: 0, padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 8 }}>
            <legend className="small" style={{ fontWeight: 700, color: "var(--ink-2)", marginBottom: 6 }}>Locking strategy</legend>
            {STRATEGIES.map(([v, l, d]) => (
              <label key={v} className="method" style={{ cursor: running ? "default" : "pointer" }} aria-pressed={strategy === v}>
                <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <input type="radio" name="strategy" value={v} checked={strategy === v} disabled={running} onChange={() => setStrategy(v)} />
                  <b style={{ fontSize: 14, color: v === "naive" ? "var(--signal)" : undefined }}>{l}</b>
                </span>
                <span>{d}</span>
              </label>
            ))}
          </fieldset>
          <button className="btn btn-dark btn-lg" disabled={running || starting} onClick={start}>
            {running || starting ? <><Spinner /> Rush in progress…</> : <><Icon name="zap" size={18} /> Release the crowd</>}
          </button>
          <p className="small muted">Runs on a private sandbox train that never appears in search. One simulation at a time across all visitors.</p>
        </aside>

        <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <div className="panel">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <h3>Berths ({filled} / {n} sold)</h3>
              <span className="small muted">{st.strategy ? <span className="mono">{st.strategy}</span> : "Not started"}{st.elapsed_s ? ` · ${st.elapsed_s}s` : ""}</span>
            </div>
            <div className="seatgrid" aria-label={`${filled} of ${n} berths sold`}>
              {Array.from({ length: n }, (_, i) => <i key={i} className={i < filled ? (finished && doubled && i < doubled ? "bad" : "on") : ""} />)}
            </div>
            <div className="progress" style={{ marginTop: 16 }}><span style={{ width: `${progress}%` }} /></div>
            <p className="small muted" style={{ marginTop: 6 }}>{st.done ?? 0} of {st.users ?? users} booking attempts handled</p>
          </div>

          <div className="stat-row">
            <Num v={(st.confirmed ?? 0).toLocaleString("en-IN")} l="got a berth" tone="var(--green)" />
            <Num v={(st.waitlisted ?? 0).toLocaleString("en-IN")} l="waitlisted, in order" />
            <Num v={st.throughput ?? "—"} l="bookings / second" />
            <Num v={st.p95_ms ? `${st.p95_ms} ms` : "—"} l="95th percentile latency" />
          </div>

          {finished && (
            <div className={`bigcheck ${doubled === 0 && (st.confirmed ?? 0) <= n ? "ok" : "bad"}`}>
              <div className="v">{doubled}</div>
              <div>
                <b>{doubled === 0 ? "berths sold twice. The inventory is exactly right." : `berths were sold to more than one passenger.`}</b>
                <p className="small" style={{ marginTop: 4 }}>
                  {doubled === 0
                    ? `${st.confirmed} travellers confirmed for ${n} berths, ${st.waitlisted} waitlisted with gap-free numbers, ${st.conflicts ?? 0} clean retries.`
                    : "Without locking, two requests read the same free berth and both wrote it. This is the bug every other strategy prevents."}
                </p>
              </div>
            </div>
          )}
          {st.status === "failed" && <div className="notice err">Simulation failed: {st.error}</div>}

          <div className="panel">
            <h3>Recent runs</h3>
            <p className="small muted" style={{ marginBottom: 8 }}>Compare strategies on the same hardware (shared demo server, so numbers vary with load).</p>
            <div style={{ overflowX: "auto" }}>
              <table className="data">
                <thead><tr><th>Strategy</th><th>Users</th><th>Berths</th><th>Confirmed</th><th>Sold twice</th><th>Req/s</th><th>p50</th><th>p95</th></tr></thead>
                <tbody>
                  {history.map((h, i) => (
                    <tr key={i}>
                      <td className="mono">{h.strategy}</td><td>{h.users}</td><td>{h.seats}</td><td>{h.confirmed}</td>
                      <td style={{ color: h.double_booked ? "var(--signal)" : "var(--green)", fontWeight: 800 }}>{h.double_booked}</td>
                      <td>{h.throughput}</td><td>{h.p50_ms} ms</td><td>{h.p95_ms} ms</td>
                    </tr>
                  ))}
                  {history.length === 0 && <tr><td colSpan={8} className="muted">No runs yet.</td></tr>}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      </div>
    </>
  );
}
