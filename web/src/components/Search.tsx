import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { addDays, api, dayLabel, istToday, Station } from "../api";
import { Board, Icon, mmss, useNow } from "../ui";

const FALLBACK: Record<string, Station> = {
  RNC: { code: "RNC", name: "Ranchi Junction", city: "Ranchi", state: "Jharkhand" },
  NDLS: { code: "NDLS", name: "New Delhi", city: "New Delhi", state: "Delhi" },
};

export function StationPicker({ label, value, onChange }: { label: string; value: Station; onChange: (s: Station) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [items, setItems] = useState<Station[]>([]);
  const [hl, setHl] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const t = window.setTimeout(() => api.stations(q).then((r) => { setItems(r); setHl(0); }).catch(() => {}), 120);
    return () => window.clearTimeout(t);
  }, [q, open]);
  useEffect(() => {
    const close = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const pick = (s: Station) => { onChange(s); setOpen(false); setQ(""); };
  return (
    <div className="picker" ref={box}>
      <button type="button" className="picker-btn" onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open}>
        <span className="picker-label">{label}</span>
        <Board code={value.code} name={value.name} />
        <span className="small muted">{value.city}, {value.state}</span>
      </button>
      {open && (
        <div className="picker-pop">
          <input className="input" autoFocus placeholder="City, station name or code" value={q}
            onChange={(e) => setQ(e.target.value)} aria-label={`${label} station`}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setHl((h) => Math.min(h + 1, items.length - 1)); }
              if (e.key === "ArrowUp") { e.preventDefault(); setHl((h) => Math.max(h - 1, 0)); }
              if (e.key === "Enter" && items[hl]) { e.preventDefault(); pick(items[hl]); }
              if (e.key === "Escape") setOpen(false);
            }} />
          <ul role="listbox">
            {items.map((s, i) => (
              <li key={s.code}>
                <button type="button" className={i === hl ? "hl" : ""} onClick={() => pick(s)} role="option" aria-selected={i === hl}>
                  <Board code={s.code} size="sm" />
                  <span><b>{s.name}</b><br /><span className="small muted">{s.city}, {s.state}</span></span>
                </button>
              </li>
            ))}
            {items.length === 0 && <li className="small muted" style={{ padding: 8 }}>No stations match “{q}”.</li>}
          </ul>
        </div>
      )}
    </div>
  );
}

function nextTatkalOpening(now: number) {
  // Tatkal for tomorrow's trains opens today at 10:00 IST (AC). After that, the next opening is tomorrow at 10:00.
  const istNow = new Date(now + 330 * 60_000);
  const opening = Date.UTC(istNow.getUTCFullYear(), istNow.getUTCMonth(), istNow.getUTCDate(), 10, 0) - 330 * 60_000;
  return opening > now ? opening : opening + 86_400_000;
}

export function TatkalClock() {
  const now = useNow();
  const at = nextTatkalOpening(now);
  const sinceOpen = now - (at - 86_400_000);
  const justOpened = sinceOpen >= 0 && sinceOpen < 15 * 60_000;
  return (
    <div className="tatkal-clock" aria-live="off">
      <Icon name="clock" size={18} />
      {justOpened ? <span><b style={{ color: "var(--signal)" }}>Tatkal rush is on</b> · AC opened at 10:00</span>
        : <span>Next AC Tatkal window opens in <span className="t">{mmss(at - now)}</span></span>}
    </div>
  );
}

export function SearchConsole({ initial }: { initial?: { from?: Station; to?: Station; date?: string; quota?: string } }) {
  const navigate = useNavigate();
  const today = istToday();
  const [from, setFrom] = useState<Station>(initial?.from ?? FALLBACK.RNC);
  const [to, setTo] = useState<Station>(initial?.to ?? FALLBACK.NDLS);
  const [date, setDate] = useState(initial?.date ?? addDays(today, 1));
  const [quota, setQuota] = useState(initial?.quota ?? "TQ");
  const days = Array.from({ length: 6 }, (_, i) => addDays(today, i));
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    navigate(`/search?from=${from.code}&to=${to.code}&date=${date}&quota=${quota}`, { state: { from, to } });
  };
  return (
    <form className="console" onSubmit={submit} aria-label="Search trains">
      <div className="console-row">
        <StationPicker label="From" value={from} onChange={setFrom} />
        <button type="button" className="swap" aria-label="Swap stations" onClick={() => { setFrom(to); setTo(from); }}>
          <Icon name="swap" size={18} />
        </button>
        <StationPicker label="To" value={to} onChange={setTo} />
        <div className="dates">
          <span className="picker-label">Journey date</span>
          <div className="date-chips">
            {days.map((d, i) => (
              <button type="button" key={d} className="date-chip" aria-pressed={d === date} onClick={() => setDate(d)}>
                {i === 0 ? "Today" : i === 1 ? "Tomorrow" : dayLabel(d).split(",")[0]}
                <small>{dayLabel(d).replace(/^\w+,?\s/, "")}</small>
              </button>
            ))}
          </div>
        </div>
        <button className="btn btn-primary btn-lg go" type="submit" style={{ alignSelf: "stretch" }}>
          Search trains
        </button>
      </div>
      <div className="console-foot">
        <div className="seg" role="group" aria-label="Quota">
          <button type="button" aria-pressed={quota === "TQ"} onClick={() => setQuota("TQ")}>Tatkal</button>
          <button type="button" aria-pressed={quota === "GN"} onClick={() => setQuota("GN")}>General</button>
        </div>
        <span className="small muted">
          {quota === "TQ" ? "Tatkal: last-minute quota, up to 4 passengers, higher fare, no refund once confirmed."
            : "General: up to 6 passengers, refundable as per cancellation rules."}
        </span>
        <TatkalClock />
      </div>
    </form>
  );
}
