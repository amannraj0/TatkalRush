import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, Cls, dayLabel, duration, hhmm, newKey, PassengerIn, Quota, Quote, rupees, SavedPassenger } from "../api";
import { SeatMap } from "../components/SeatMap";
import { Board, Icon, Spinner, useAuth, useToast } from "../ui";

const PREFS: Record<string, [string, string][]> = {
  SL: [["", "No preference"], ["LB", "Lower"], ["MB", "Middle"], ["UB", "Upper"], ["SL", "Side lower"], ["SU", "Side upper"]],
  "3A": [["", "No preference"], ["LB", "Lower"], ["MB", "Middle"], ["UB", "Upper"], ["SL", "Side lower"], ["SU", "Side upper"]],
  "2A": [["", "No preference"], ["LB", "Lower"], ["UB", "Upper"], ["SL", "Side lower"], ["SU", "Side upper"]],
  "1A": [["", "No preference"], ["LB", "Lower"], ["UB", "Upper"]],
  CC: [["", "No preference"], ["WS", "Window"], ["AS", "Aisle"], ["MS", "Middle"]],
};
const blank = (): PassengerIn => ({ name: "", age: 0, gender: "M", berth_pref: "" });
const NAME_RE = /^[A-Za-z][A-Za-z .'-]{1,59}$/;

export default function Book() {
  const { run } = useParams();
  const [params] = useSearchParams();
  const cls = (params.get("class") ?? "3A") as Cls;
  const quota = (params.get("quota") ?? "TQ") as Quota;
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const navigate = useNavigate();
  const toast = useToast();
  const { user, ensure } = useAuth();
  const [q, setQ] = useState<Quote | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [pax, setPax] = useState<PassengerIn[]>([blank()]);
  const [saved, setSaved] = useState<SavedPassenger[]>([]);
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [showMap, setShowMap] = useState(false);
  const [agree, setAgree] = useState(true);
  const key = useRef(newKey()); // the same key for every retry of this booking

  useEffect(() => {
    api.quote(Number(run), from, to, cls, quota).then(setQ).catch((e: ApiError) => setErr(e.message));
  }, [run, from, to, cls, quota]);
  useEffect(() => { if (user && !user.is_guest) api.saved().then(setSaved).catch(() => {}); }, [user]);

  const problems = useMemo(() => pax.map((p) => ({
    name: NAME_RE.test(p.name.trim()) ? null : "Enter the name as on ID (letters only)",
    age: p.age >= 1 && p.age <= 120 ? null : "Age 1–120",
  })), [pax]);
  const valid = problems.every((p) => !p.name && !p.age);
  const max = q?.max_passengers ?? (quota === "TQ" ? 4 : 6);
  const update = (i: number, patch: Partial<PassengerIn>) => setPax((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const addSaved = (s: SavedPassenger) => {
    if (pax.length >= max && pax[pax.length - 1].name) return toast(`At most ${max} passengers on a ${quota === "TQ" ? "Tatkal" : "general"} ticket`, true);
    setPax((ps) => {
      const filled = ps.filter((p) => p.name);
      return [...filled, { name: s.name, age: s.age, gender: s.gender, berth_pref: s.berth_pref ?? "" }].slice(0, max);
    });
  };

  const submit = async () => {
    setTouched(true);
    if (!valid || !q) return;
    setBusy(true);
    try {
      await ensure();
      const b = await api.book({
        run_id: q.run_id, from_code: q.from.code, to_code: q.to.code, class: cls, quota,
        passengers: pax.map((p) => ({ ...p, name: p.name.trim(), berth_pref: p.berth_pref || null })),
      }, key.current);
      navigate(`/pay/${b.id}`);
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "admission_required") {
        navigate(`/waiting-room?next=${encodeURIComponent(location.pathname + location.search)}`);
        return;
      }
      toast(ae.message, true);
      if (ae.code === "conflict") key.current = newKey(); // a fresh attempt, not a retry of the failed one
    } finally {
      setBusy(false);
    }
  };

  if (err) return <div className="wrap" style={{ padding: "40px 20px" }}><div className="notice err">{err}</div><p style={{ marginTop: 12 }}><Link to="/">Back to search</Link></p></div>;
  if (!q) return <div className="wrap" style={{ padding: "40px 20px" }}><div className="skeleton" /></div>;
  const a = q.availability;
  const perPax = a.fare;
  const free = a.free;
  const willWait = Math.max(pax.length - free, 0);

  return (
    <div className="wrap book-layout">
      <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
        <div className="panel">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <div>
              <h2 style={{ fontSize: 22 }}>Passenger details</h2>
              <p className="small muted">Names as on a government photo ID. Up to {max} passengers for {quota === "TQ" ? "Tatkal" : "general"} quota.</p>
            </div>
            <span className={`status-pill ${free ? "CONFIRMED" : "HELD"}`}>{a.status}</span>
          </div>
          {saved.length > 0 && (
            <div style={{ marginTop: 14 }}>
              <span className="small muted">Add from saved passengers</span>
              <div className="chips" style={{ marginTop: 6 }}>
                {saved.map((s) => <button key={s.id} className="chip" onClick={() => addSaved(s)}>+ {s.name}, {s.age}</button>)}
              </div>
            </div>
          )}
          <div style={{ marginTop: 8 }}>
            {pax.map((p, i) => (
              <div className="pax" key={i}>
                <label className="field"><span>Passenger {i + 1} name</span>
                  <input className={`input${touched && problems[i].name ? " invalid" : ""}`} value={p.name} autoComplete="name"
                    onChange={(e) => update(i, { name: e.target.value })} placeholder="e.g. Aman Raj" maxLength={60} />
                  {touched && problems[i].name && <span className="err-text">{problems[i].name}</span>}
                </label>
                <label className="field"><span>Age</span>
                  <input className={`input${touched && problems[i].age ? " invalid" : ""}`} inputMode="numeric" value={p.age || ""}
                    onChange={(e) => update(i, { age: Number(e.target.value.replace(/\D/g, "").slice(0, 3)) })} />
                </label>
                <label className="field"><span>Gender</span>
                  <select className="input" value={p.gender} onChange={(e) => update(i, { gender: e.target.value as PassengerIn["gender"] })}>
                    <option value="M">Male</option><option value="F">Female</option><option value="T">Transgender</option>
                  </select>
                </label>
                <label className="field"><span>Berth preference</span>
                  <select className="input" value={p.berth_pref ?? ""} onChange={(e) => update(i, { berth_pref: e.target.value })}>
                    {PREFS[cls].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </label>
                <button className="icon-btn" style={{ color: "var(--ink-3)" }} aria-label={`Remove passenger ${i + 1}`}
                  disabled={pax.length === 1} onClick={() => setPax((ps) => ps.filter((_, j) => j !== i))}><Icon name="trash" size={18} /></button>
              </div>
            ))}
          </div>
          <button className="btn btn-ghost btn-sm" style={{ marginTop: 12 }} disabled={pax.length >= max}
            onClick={() => setPax((ps) => [...ps, blank()])}><Icon name="plus" size={16} /> Add passenger</button>
        </div>

        <div className="panel">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
            <div><h3>Coach view</h3><p className="small muted">Live occupancy for {q.from.code} → {q.to.code}.</p></div>
            <button className="btn btn-ghost btn-sm" onClick={() => setShowMap(!showMap)}>{showMap ? "Hide" : "Show"} seat map</button>
          </div>
          {showMap && <div style={{ marginTop: 14 }}><SeatMap run={q.run_id} cls={cls} a={q.from.idx} b={q.to.idx} /></div>}
        </div>

        {quota === "TQ" && (
          <div className="notice warn"><Icon name="clock" /><span><b>Tatkal rules:</b> confirmed Tatkal tickets are not refundable. Waitlisted Tatkal tickets are refunded automatically if they stay waitlisted.</span></div>
        )}
      </div>

      <aside className="summary" style={{ display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="journey-card">
          <div className="small muted">{q.number} · {q.kind}</div>
          <div style={{ fontWeight: 800, fontSize: 18, margin: "2px 0 14px" }}>{q.name}</div>
          <div className="row">
            <div><Board code={q.from.code} size="sm" /><div style={{ fontSize: 22, fontWeight: 850, marginTop: 6 }}>{hhmm(q.from.time)}</div><div className="small muted">{dayLabel(q.from.time)}</div></div>
            <div className="small muted" style={{ textAlign: "center" }}>{duration(q.duration_min)}<br />{q.distance_km} km</div>
            <div style={{ textAlign: "right" }}><Board code={q.to.code} size="sm" /><div style={{ fontSize: 22, fontWeight: 850, marginTop: 6 }}>{hhmm(q.to.time)}</div><div className="small muted">{dayLabel(q.to.time)}</div></div>
          </div>
          <div className="small" style={{ marginTop: 14, color: "#c9d1de" }}>{a.class_name} ({cls}) · {quota === "TQ" ? "Tatkal quota" : "General quota"}</div>
        </div>
        <div className="panel">
          <h3>Fare</h3>
          <table className="fare-table" style={{ marginTop: 8 }}>
            <tbody>
              <tr><td>Base fare × {pax.length}</td><td>{rupees(perPax.base * pax.length)}</td></tr>
              <tr><td>Reservation charge</td><td>{rupees(perPax.reservation * pax.length)}</td></tr>
              {perPax.tatkal > 0 && <tr><td>Tatkal charge</td><td>{rupees(perPax.tatkal * pax.length)}</td></tr>}
              {perPax.gst > 0 && <tr><td>GST (5%)</td><td>{rupees(perPax.gst * pax.length)}</td></tr>}
              <tr className="total"><td>Total</td><td>{rupees(perPax.total * pax.length)}</td></tr>
            </tbody>
          </table>
          {willWait > 0 && <div className="notice warn small" style={{ marginTop: 12 }}>
            {free === 0 ? "No berths left: all passengers will be waitlisted." : `Only ${free} berth${free === 1 ? "" : "s"} left: ${willWait} passenger${willWait === 1 ? "" : "s"} will be waitlisted.`}</div>}
          <label className="check" style={{ marginTop: 12 }}>
            <input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
            <span className="small">I understand this is a demo and no real ticket is issued.</span>
          </label>
          <button className="btn btn-primary btn-lg btn-block" style={{ marginTop: 12 }} disabled={busy || !agree || !a.bookable} onClick={submit}>
            {busy ? <><Spinner /> Holding your berths…</> : "Hold berths & continue"}
          </button>
          {!a.bookable && <p className="err-text" style={{ marginTop: 8 }}>{a.reason}</p>}
          <p className="small muted" style={{ marginTop: 10 }}>Berths are held for 5 minutes while you pay.{!user && " You'll continue as a guest; you can create an account later."}</p>
        </div>
      </aside>
    </div>
  );
}
