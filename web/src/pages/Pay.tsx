import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, Booking, dayLabel, hhmm, newKey, rupees } from "../api";
import { Board, Icon, mmss, Modal, Spinner, useNow, useToast } from "../ui";

const METHODS = [
  ["UPI", "UPI", "Any UPI app · instant"],
  ["CARD", "Card", "Debit or credit card"],
  ["NETBANKING", "Net banking", "All major banks"],
] as const;

function Ring({ left, total }: { left: number; total: number }) {
  const r = 84, c = 2 * Math.PI * r;
  const frac = Math.max(0, Math.min(1, left / total));
  const urgent = left < 60_000;
  return (
    <div className="ring" role="timer" aria-label={`${mmss(left)} left to pay`}>
      <svg width="190" height="190">
        <circle cx="95" cy="95" r={r} fill="none" stroke="var(--surface-2)" strokeWidth="12" />
        <circle cx="95" cy="95" r={r} fill="none" stroke={urgent ? "var(--signal)" : "var(--green)"} strokeWidth="12"
          strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - frac)} style={{ transition: "stroke-dashoffset 1s linear" }} />
      </svg>
      <div className="lbl"><div><b style={{ color: urgent ? "var(--signal)" : undefined }}>{mmss(left)}</b><span className="small muted">berths held for you</span></div></div>
    </div>
  );
}

export default function Pay() {
  const { id } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const now = useNow();
  const [b, setB] = useState<Booking | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [method, setMethod] = useState("UPI");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<{ gid: string; amount: number } | null>(null);
  const [waiting, setWaiting] = useState(false);
  const payKey = useRef(newKey());

  const load = () => api.booking(id!).then(setB).catch((e: ApiError) => setErr(e.message));
  useEffect(() => { load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (b?.status === "CONFIRMED") navigate(`/ticket/${b.id}`, { replace: true }); }, [b, navigate]);

  const pay = async () => {
    if (!b) return;
    setBusy(true);
    try {
      const p = await api.pay(b.id, method, payKey.current);
      setPending({ gid: p.gateway_payment_id, amount: p.amount });
    } catch (e) {
      toast((e as ApiError).message, true);
    } finally {
      setBusy(false);
    }
  };

  const decide = async (outcome: "approve" | "decline") => {
    if (!pending || !b) return;
    setWaiting(true);
    try {
      await api.simulatePayment(pending.gid, outcome);
      if (outcome === "decline") {
        toast("Payment declined. Your berths are still held; you can try again.", true);
        setPending(null);
        payKey.current = newKey(); // a new attempt
        return;
      }
      // The gateway confirms through a signed webhook; poll until the booking flips to CONFIRMED.
      for (let i = 0; i < 40; i++) {
        const nb = await api.booking(b.id);
        if (nb.status !== "HELD") { setB(nb); break; }
        await new Promise((r) => setTimeout(r, 400));
      }
    } catch (e) {
      toast((e as ApiError).message, true);
    } finally {
      setWaiting(false);
    }
  };

  if (err) return <div className="wrap" style={{ padding: 40 }}><div className="notice err">{err}</div></div>;
  if (!b) return <div className="wrap" style={{ padding: 40 }}><div className="skeleton" /></div>;
  const left = b.hold_expires_at ? new Date(b.hold_expires_at).getTime() - now : 0;
  const expired = b.status === "EXPIRED" || (b.status === "HELD" && left <= 0);

  if (expired || b.status === "CANCELLED") {
    return (
      <div className="wrap" style={{ maxWidth: 560, padding: "60px 20px" }}>
        <div className="panel" style={{ textAlign: "center" }}>
          <h2>{b.status === "CANCELLED" ? "Booking cancelled" : "Your hold expired"}</h2>
          <p className="muted" style={{ margin: "10px 0 18px" }}>The berths were released for other travellers. Nothing was charged.</p>
          <Link className="btn btn-primary" to="/">Search again</Link>
        </div>
      </div>
    );
  }

  const cnf = b.passengers.filter((p) => p.status === "CNF");
  return (
    <div className="wrap hold">
      <aside className="panel" style={{ textAlign: "center" }}>
        <Ring left={left} total={5 * 60_000} />
        <p className="small muted">If the timer runs out, your berths go back to the pool and you are not charged.</p>
      </aside>
      <section style={{ display: "flex", flexDirection: "column", gap: 18 }}>
        <div className="panel">
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
            <div>
              <span className="small muted">PNR</span>
              <div className="pnr">{b.pnr}</div>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <Board code={b.from.code} size="sm" /> <Icon name="arrow" size={16} /> <Board code={b.to.code} size="sm" />
            </div>
            <div className="small" style={{ textAlign: "right" }}>
              <b>{b.train.number} {b.train.name}</b><br />{dayLabel(b.from.time)} · {hhmm(b.from.time)} · {b.class} · {b.quota === "TQ" ? "Tatkal" : "General"}
            </div>
          </div>
          <table className="pax-table">
            <thead><tr><th>#</th><th>Passenger</th><th>Status</th><th>Berth held</th></tr></thead>
            <tbody>
              {b.passengers.map((p) => (
                <tr key={p.position}>
                  <td>{p.position}</td><td>{p.name} <span className="muted small">{p.gender}/{p.age}</span></td>
                  <td>{p.status === "CNF" ? <span className="st ok">Confirmed on payment</span> : <span className="st wl">Waitlist {p.wl_number}</span>}</td>
                  <td>{p.coach ? <b className="mono">{p.coach} / {p.berth_no} <span className="muted">{p.berth_name}</span></b> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {cnf.length < b.passengers.length && <p className="small muted" style={{ marginTop: 10 }}>Waitlisted passengers are confirmed automatically, in order, if someone cancels.</p>}
        </div>
        <div className="panel">
          <h3>Pay {rupees(b.fare_total)}</h3>
          <div className="methods" style={{ marginTop: 12 }} role="radiogroup" aria-label="Payment method">
            {METHODS.map(([v, l, s]) => (
              <button key={v} className="method" aria-pressed={method === v} role="radio" aria-checked={method === v} onClick={() => setMethod(v)}>
                <b>{l}</b><span>{s}</span>
              </button>
            ))}
          </div>
          <button className="btn btn-primary btn-lg btn-block" style={{ marginTop: 16 }} onClick={pay} disabled={busy}>
            {busy ? <><Spinner /> Contacting payment gateway…</> : `Pay ${rupees(b.fare_total)} securely`}
          </button>
          <p className="small muted" style={{ marginTop: 10 }}>
            <Icon name="shield" size={14} /> Payments run through PayGate, a simulated gateway. No real money moves. Retrying is safe: you are never charged twice.
          </p>
        </div>
      </section>

      {pending && (
        <Modal label="Approve payment" onClose={() => !waiting && setPending(null)}>
          <h2>{method === "UPI" ? "Approve in your UPI app" : method === "CARD" ? "Verify your card" : "Log in to your bank"}</h2>
          <p className="muted small">In a real gateway this happens in your bank's app. Here you play the bank.</p>
          <div className="phone">
            <div className="small muted">Pay to TatkalRush</div>
            <div className="amt">{rupees(pending.amount)}</div>
            <div className="small muted mono">{pending.gid}</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 16 }}>
              <button className="btn btn-primary" disabled={waiting} onClick={() => decide("approve")}>{waiting ? <><Spinner /> Confirming…</> : "Approve"}</button>
              <button className="btn btn-ghost" disabled={waiting} onClick={() => decide("decline")}>Decline</button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
