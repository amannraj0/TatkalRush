import QRCode from "qrcode";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, Booking, dayLabel, duration, hhmm, rupees } from "../api";
import { Board, Icon, Modal, Spinner, StatusPill, useToast } from "../ui";

export function TicketView({ b, publicView = false }: { b: Booking; publicView?: boolean }) {
  const [qr, setQr] = useState("");
  useEffect(() => {
    // The QR holds only the PNR, which anyone can look up publicly with initials-only names.
    QRCode.toString(`TATKALRUSH PNR ${b.pnr}`, { type: "svg", margin: 0, errorCorrectionLevel: "M", color: { dark: "#111418", light: "#ffffff" } })
      .then(setQr).catch(() => setQr(""));
  }, [b.pnr]);
  const minutes = Math.round((new Date(b.to.time).getTime() - new Date(b.from.time).getTime()) / 60000);
  return (
    <div className="ticket">
      <div className="ticket-head">
        <div>
          <div className="small" style={{ color: "#9aa4b5" }}>Electronic reservation slip</div>
          <div style={{ fontWeight: 800, fontSize: 18 }}>{b.train.number} · {b.train.name}</div>
        </div>
        <StatusPill status={b.status} />
      </div>
      <div className="ticket-body">
        <div className="ticket-main">
          <div style={{ display: "grid", gridTemplateColumns: "1fr auto 1fr", gap: 14, alignItems: "center" }}>
            <div>
              <Board code={b.from.code} name={b.from.name} />
              <div style={{ fontSize: 26, fontWeight: 850, marginTop: 8 }}>{hhmm(b.from.time)}</div>
              <div className="small muted">{dayLabel(b.from.time)}</div>
            </div>
            <div className="small muted" style={{ textAlign: "center" }}>{duration(minutes)}<br />{b.distance_km} km</div>
            <div style={{ textAlign: "right" }}>
              <Board code={b.to.code} name={b.to.name} />
              <div style={{ fontSize: 26, fontWeight: 850, marginTop: 8 }}>{hhmm(b.to.time)}</div>
              <div className="small muted">{dayLabel(b.to.time)}</div>
            </div>
          </div>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap", marginTop: 18, fontSize: 14 }}>
            <span><span className="muted">Class</span><br /><b>{b.class_name} ({b.class})</b></span>
            <span><span className="muted">Quota</span><br /><b>{b.quota === "TQ" ? "Tatkal" : "General"}</b></span>
            {!publicView && <span><span className="muted">Fare paid</span><br /><b>{rupees(b.fare_total)}</b></span>}
            {b.refund_amount != null && <span><span className="muted">Refund</span><br /><b>{rupees(b.refund_amount)}</b></span>}
          </div>
          <table className="pax-table">
            <thead><tr><th>#</th><th>Passenger</th><th>Age</th><th>Status</th><th>Coach / Berth</th></tr></thead>
            <tbody>
              {b.passengers.map((p) => (
                <tr key={p.position}>
                  <td>{p.position}</td><td><b>{p.name}</b></td><td>{p.age} {p.gender}</td>
                  <td>{p.status === "CNF" ? <span className="st ok">CNF</span> : p.status === "WL" ? <span className="st wl">WL {p.wl_number}</span> : <span className="muted">CAN</span>}</td>
                  <td className="mono">{p.coach ? `${p.coach} / ${p.berth_no} ${p.berth}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="ticket-stub">
          <span className="small muted">PNR</span>
          <span className="pnr">{b.pnr}</span>
          {qr ? <div style={{ width: 140, height: 140 }} aria-label={`QR code for PNR ${b.pnr}`} role="img" dangerouslySetInnerHTML={{ __html: qr }} />
            : <div style={{ width: 140, height: 140 }} className="skeleton" />}
          <span className="small muted" style={{ textAlign: "center" }}>Show with a photo ID. Demo ticket, not valid for travel.</span>
        </div>
      </div>
    </div>
  );
}

export default function Ticket() {
  const { id } = useParams();
  const toast = useToast();
  const [b, setB] = useState<Booking | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.booking(id!).then(setB).catch((e: ApiError) => setErr(e.message)); }, [id]);
  const cancel = async () => {
    if (!b) return;
    setBusy(true);
    try {
      const nb = await api.cancel(b.id);
      setB(nb);
      toast(nb.refund_amount ? `Cancelled. Refund of ${rupees(nb.refund_amount)} initiated.` : "Cancelled.");
    } catch (e) {
      toast((e as ApiError).message, true);
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  };
  if (err) return <div className="wrap" style={{ padding: 40 }}><div className="notice err">{err}</div></div>;
  if (!b) return <div className="wrap" style={{ padding: 40 }}><div className="skeleton" style={{ height: 320 }} /></div>;
  const wl = b.passengers.some((p) => p.status === "WL");
  return (
    <div className="wrap" style={{ padding: "28px 20px 60px", maxWidth: 940 }}>
      {b.status === "CONFIRMED" && (
        <div className="notice ok no-print" style={{ marginBottom: 16 }}>
          <Icon name="check" /><span><b>{wl ? "Booked." : "Confirmed. Have a safe journey!"}</b> {wl ? "Some passengers are waitlisted; we'll notify you if they get berths." : "Your e-ticket is below. You can print it or show the PNR."}</span>
        </div>
      )}
      <TicketView b={b} />
      <div className="no-print" style={{ display: "flex", gap: 10, marginTop: 16, flexWrap: "wrap" }}>
        <button className="btn btn-dark" onClick={() => window.print()}><Icon name="print" size={18} /> Print or save as PDF</button>
        <Link className="btn btn-ghost" to={`/pnr?n=${b.pnr}`}>Check PNR status</Link>
        <Link className="btn btn-ghost" to="/trips">My trips</Link>
        {(b.status === "CONFIRMED" || b.status === "HELD") && (
          <button className="btn btn-danger" style={{ marginLeft: "auto" }} onClick={() => setConfirm(true)}>Cancel ticket</button>
        )}
      </div>
      {confirm && (
        <Modal label="Cancel ticket" onClose={() => setConfirm(false)}>
          <h2>Cancel PNR {b.pnr}?</h2>
          <p className="muted" style={{ margin: "8px 0 16px" }}>
            {b.status === "HELD" ? "Your held berths will be released. Nothing has been charged."
              : b.quota === "TQ" && !wl ? "Confirmed Tatkal tickets are not refundable. The berths will be released to waitlisted travellers."
                : "A cancellation charge applies depending on how close to departure you cancel. The refund goes back to your original payment method."}
          </p>
          <div style={{ display: "flex", gap: 10, justifyContent: "flex-end" }}>
            <button className="btn btn-ghost" onClick={() => setConfirm(false)}>Keep ticket</button>
            <button className="btn btn-danger" disabled={busy} onClick={cancel}>{busy ? <Spinner /> : "Yes, cancel"}</button>
          </div>
        </Modal>
      )}
    </div>
  );
}
