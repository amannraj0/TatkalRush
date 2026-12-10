import { FormEvent, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, Booking, BERTHS, dayLabel, hhmm, PassengerIn, rupees, SavedPassenger, Schedule } from "../api";
import { Board, Icon, Spinner, StatusPill, useAuth, useToast } from "../ui";
import { TicketView } from "./Ticket";

// ------------------------------------------------------------------ My trips

export function Trips() {
  const { user, ready } = useAuth();
  const [items, setItems] = useState<Booking[] | null>(null);
  const [tab, setTab] = useState<"upcoming" | "past" | "cancelled">("upcoming");
  useEffect(() => { if (user) api.bookings().then(setItems).catch(() => setItems([])); }, [user]);
  if (ready && !user) return <SignInPrompt what="see your trips" />;
  const now = Date.now();
  const shown = (items ?? []).filter((b) => {
    if (tab === "cancelled") return b.status === "CANCELLED" || b.status === "EXPIRED";
    if (b.status === "CANCELLED" || b.status === "EXPIRED") return false;
    const past = new Date(b.to.time).getTime() < now;
    return tab === "past" ? past : !past;
  });
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 900 }}>
      <div className="section-head"><div><h2>My trips</h2><p>Tickets booked from this account{user?.is_guest ? " (guest session)" : ""}.</p></div></div>
      <div className="seg" style={{ marginBottom: 16 }} role="tablist">
        {(["upcoming", "past", "cancelled"] as const).map((t) =>
          <button key={t} role="tab" aria-pressed={tab === t} onClick={() => setTab(t)}>{t[0].toUpperCase() + t.slice(1)}</button>)}
      </div>
      {items === null && <div className="skeleton" />}
      {items && shown.length === 0 && (
        <div className="empty panel"><h3>No {tab} trips</h3><p style={{ marginBottom: 14 }}>When you book a ticket it shows up here.</p><Link className="btn btn-primary" to="/">Search trains</Link></div>
      )}
      {shown.map((b) => (
        <Link key={b.id} to={b.status === "HELD" ? `/pay/${b.id}` : `/ticket/${b.id}`} className="trip" style={{ color: "inherit", textDecoration: "none" }}>
          <div>
            <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
              <Board code={b.from.code} size="sm" /><Icon name="arrow" size={14} /><Board code={b.to.code} size="sm" />
              <b>{b.train.number} {b.train.name}</b>
            </div>
            <div className="small muted" style={{ marginTop: 6 }}>
              {dayLabel(b.from.time)} · {hhmm(b.from.time)} · {b.class} {b.quota === "TQ" ? "Tatkal" : "General"} · {b.passengers.length} passenger{b.passengers.length > 1 ? "s" : ""} · PNR <span className="mono">{b.pnr}</span>
            </div>
          </div>
          <div style={{ textAlign: "right" }}>
            <StatusPill status={b.status} />
            <div style={{ fontWeight: 800, marginTop: 6 }}>{rupees(b.fare_total)}</div>
          </div>
        </Link>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------ PNR status

export function Pnr() {
  const [params, setParams] = useSearchParams();
  const [pnr, setPnr] = useState(params.get("n") ?? "");
  const [b, setB] = useState<Booking | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const look = async (n: string) => {
    setErr(null); setB(null);
    if (!/^\d{10}$/.test(n)) { setErr("A PNR has 10 digits."); return; }
    setBusy(true);
    try { setB(await api.pnr(n)); setParams({ n }); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
  };
  useEffect(() => { if (params.get("n")) look(params.get("n")!); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 940 }}>
      <div className="section-head"><div><h2>PNR status</h2><p>Check any ticket's status. For privacy, passenger names are shown as initials.</p></div></div>
      <form className="panel" style={{ display: "flex", gap: 10, flexWrap: "wrap" }} onSubmit={(e) => { e.preventDefault(); look(pnr); }}>
        <input className="input mono" style={{ flex: 1, minWidth: 200, fontSize: 20, letterSpacing: ".1em" }} inputMode="numeric" maxLength={10}
          placeholder="10-digit PNR" value={pnr} onChange={(e) => setPnr(e.target.value.replace(/\D/g, ""))} aria-label="PNR number" />
        <button className="btn btn-primary btn-lg" disabled={busy}>{busy ? <Spinner /> : "Get status"}</button>
      </form>
      {err && <div className="notice err" style={{ marginTop: 14 }}>{err}</div>}
      {b && <div style={{ marginTop: 18 }}><TicketView b={b} publicView /></div>}
    </div>
  );
}

// ------------------------------------------------------------------ Train schedule

export function TrainSchedule() {
  const { number } = useParams();
  const [s, setS] = useState<Schedule | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.schedule(number!).then(setS).catch((e: ApiError) => setErr(e.message)); }, [number]);
  const t = (m: number | null) => {
    if (m == null) return "—";
    const base = s ? 0 : 0;
    return `+${Math.floor((m + base) / 60)}h ${String(m % 60).padStart(2, "0")}m`;
  };
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 900 }}>
      {err && <div className="notice err">{err}</div>}
      {!s && !err && <div className="skeleton" />}
      {s && (
        <>
          <div className="section-head"><div><h2>{s.number} · {s.name}</h2><p>{s.kind} · classes {s.classes.join(", ")} · runs daily (sample timetable)</p></div></div>
          <div className="panel">
            <table className="data">
              <thead><tr><th>#</th><th>Station</th><th>Arrives</th><th>Departs</th><th>Halt</th><th>Distance</th></tr></thead>
              <tbody>
                {s.stops.map((st) => (
                  <tr key={st.idx}>
                    <td>{st.idx + 1}</td>
                    <td><Board code={st.station_code} size="sm" /> <span style={{ marginLeft: 8 }}>{st.name}</span></td>
                    <td className="mono">{t(st.arrive_min)}</td><td className="mono">{t(st.depart_min)}</td>
                    <td>{st.arrive_min != null && st.depart_min != null ? `${st.depart_min - st.arrive_min} min` : "—"}</td>
                    <td>{st.distance_km} km</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="small muted" style={{ marginTop: 10 }}>Times are shown relative to departure from the origin station.</p>
          </div>
        </>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ Auth pages

export function SignInPrompt({ what }: { what: string }) {
  return (
    <div className="wrap" style={{ maxWidth: 520, padding: "60px 20px" }}>
      <div className="panel" style={{ textAlign: "center" }}>
        <h2>Sign in to {what}</h2>
        <p className="muted" style={{ margin: "8px 0 18px" }}>Or book as a guest from the home page; your trips stay with this browser session.</p>
        <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
          <Link className="btn btn-primary" to="/login">Sign in</Link><Link className="btn btn-ghost" to="/signup">Create account</Link>
        </div>
      </div>
    </div>
  );
}

export function Login({ mode }: { mode: "login" | "signup" }) {
  const { set } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const [f, setF] = useState({ name: "", email: "", password: "", phone: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      const u = mode === "login" ? await api.login(f.email, f.password) : await api.register(f.name, f.email, f.password, f.phone);
      set(u);
      toast(mode === "login" ? `Welcome back, ${u.name.split(" ")[0]}` : "Account created");
      navigate("/");
    } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
  };
  const guest = async () => {
    try { set(await api.guest()); navigate("/"); } catch (e) { setErr((e as ApiError).message); }
  };
  return (
    <div className="auth wrap">
      <div className="panel">
        <h2 style={{ fontSize: 26 }}>{mode === "login" ? "Sign in" : "Create your account"}</h2>
        <p className="muted small" style={{ margin: "6px 0 18px" }}>
          {mode === "login" ? "Book faster with saved passengers and trip history." : "Save co-passengers once and book in seconds at 10:00."}
        </p>
        <form onSubmit={submit} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          {mode === "signup" && <label className="field"><span>Full name</span><input className="input" required autoComplete="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>}
          <label className="field"><span>Email</span><input className="input" type="email" required autoComplete="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></label>
          {mode === "signup" && <label className="field"><span>Mobile (optional)</span><input className="input" inputMode="tel" pattern="[6-9][0-9]{9}" title="10-digit Indian mobile number" value={f.phone} onChange={(e) => setF({ ...f, phone: e.target.value.replace(/\D/g, "").slice(0, 10) })} /></label>}
          <label className="field"><span>Password</span><input className="input" type="password" required minLength={mode === "signup" ? 8 : 1} autoComplete={mode === "login" ? "current-password" : "new-password"} value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
            {mode === "signup" && <span className="small muted">At least 8 characters.</span>}</label>
          {err && <div className="notice err small">{err}</div>}
          <button className="btn btn-primary btn-lg" disabled={busy}>{busy ? <Spinner /> : mode === "login" ? "Sign in" : "Create account"}</button>
        </form>
        <div className="divider">or</div>
        <button className="btn btn-ghost btn-block" onClick={guest}>Continue as guest</button>
        <p className="small muted" style={{ marginTop: 16, textAlign: "center" }}>
          {mode === "login" ? <>New here? <Link to="/signup">Create an account</Link></> : <>Already have an account? <Link to="/login">Sign in</Link></>}
        </p>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ Account: saved passengers

export function Account() {
  const { user, ready } = useAuth();
  const toast = useToast();
  const [items, setItems] = useState<SavedPassenger[]>([]);
  const [p, setP] = useState<PassengerIn>({ name: "", age: 30, gender: "M", berth_pref: "" });
  useEffect(() => { if (user && !user.is_guest) api.saved().then(setItems).catch(() => {}); }, [user]);
  if (ready && (!user || user.is_guest)) return <SignInPrompt what="save passengers" />;
  const add = async (e: FormEvent) => {
    e.preventDefault();
    try { const s = await api.addSaved({ ...p, berth_pref: p.berth_pref || null }); setItems([...items, s]); setP({ name: "", age: 30, gender: "M", berth_pref: "" }); toast("Passenger saved"); }
    catch (er) { toast((er as ApiError).message, true); }
  };
  const del = async (id: string) => { await api.delSaved(id).catch(() => {}); setItems(items.filter((x) => x.id !== id)); };
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 820 }}>
      <div className="section-head"><div><h2>Saved passengers</h2><p>Add family and friends once; pick them in one tap when Tatkal opens.</p></div></div>
      <div className="panel">
        {items.length === 0 && <p className="muted">No saved passengers yet.</p>}
        <table className="data">
          <tbody>
            {items.map((s) => (
              <tr key={s.id}><td><b>{s.name}</b></td><td>{s.age} {s.gender}</td><td className="muted">{s.berth_pref ? BERTHS[s.berth_pref] : "No preference"}</td>
                <td style={{ textAlign: "right" }}><button className="btn btn-ghost btn-sm" onClick={() => del(s.id)}>Remove</button></td></tr>
            ))}
          </tbody>
        </table>
        <form onSubmit={add} className="pax" style={{ gridTemplateColumns: "1.6fr 80px 120px 150px auto", borderBottom: 0, marginTop: 8 }}>
          <label className="field"><span>Name</span><input className="input" required pattern="[A-Za-z][A-Za-z .'\-]{1,59}" value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })} /></label>
          <label className="field"><span>Age</span><input className="input" inputMode="numeric" value={p.age || ""} onChange={(e) => setP({ ...p, age: Number(e.target.value.replace(/\D/g, "").slice(0, 3)) })} /></label>
          <label className="field"><span>Gender</span><select className="input" value={p.gender} onChange={(e) => setP({ ...p, gender: e.target.value as PassengerIn["gender"] })}><option value="M">Male</option><option value="F">Female</option><option value="T">Transgender</option></select></label>
          <label className="field"><span>Berth</span><select className="input" value={p.berth_pref ?? ""} onChange={(e) => setP({ ...p, berth_pref: e.target.value })}>
            <option value="">No preference</option>{["LB", "MB", "UB", "SL", "SU", "WS", "AS"].map((k) => <option key={k} value={k}>{BERTHS[k]}</option>)}</select></label>
          <button className="btn btn-primary">Save</button>
        </form>
      </div>
    </div>
  );
}

export function NotFound() {
  return (
    <div className="wrap" style={{ padding: "80px 20px", textAlign: "center" }}>
      <Board code="404" name="Platform not found" />
      <h2 style={{ marginTop: 20 }}>This train doesn't stop here</h2>
      <p className="muted" style={{ margin: "8px 0 20px" }}>The page you're looking for doesn't exist.</p>
      <Link className="btn btn-primary" to="/">Back to search</Link>
    </div>
  );
}
