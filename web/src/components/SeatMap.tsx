import { useEffect, useState } from "react";
import { api, SeatMap as Map } from "../api";

// Live coach layout for the chosen segment. Seats are assigned automatically (as on Indian Railways),
// so this is a read-only view of how full each coach is.
export function SeatMap({ run, cls, a, b }: { run: number; cls: string; a: number; b: number }) {
  const [map, setMap] = useState<Map | null>(null);
  const [coach, setCoach] = useState(0);
  useEffect(() => {
    let alive = true;
    const load = () => api.seatMap(run, cls, a, b).then((m) => alive && setMap(m)).catch(() => {});
    load();
    const t = window.setInterval(load, 5000);
    return () => { alive = false; window.clearInterval(t); };
  }, [run, cls, a, b]);
  if (!map) return <div className="skeleton" style={{ height: 120 }} />;
  const c = map.coaches[coach];
  if (!c) return null;
  const free = c.seats.filter((s) => !s.taken).length;
  const isBay = ["SL", "3A", "2A"].includes(map.layout);
  const bay = map.layout === "2A" ? 6 : 8;
  const groups: (typeof c.seats)[] = [];
  const size = isBay ? bay : map.layout === "1A" ? 4 : 5;
  for (let i = 0; i < c.seats.length; i += size) groups.push(c.seats.slice(i, i + size));
  const cell = (s: (typeof c.seats)[number]) => (
    <span key={s.n} className={`berth${s.taken ? " taken" : ""}${s.quota === "TQ" ? " tq" : ""}`}
      title={`${s.n} ${s.berth}${s.quota === "TQ" ? " (Tatkal quota)" : ""}${s.taken ? " – booked" : " – free"}`}>{s.n}</span>
  );
  return (
    <div>
      <div className="coach-tabs" role="group" aria-label="Coach">
        {map.coaches.map((co, i) => (
          <button key={co.label} className="coach-tab" aria-pressed={i === coach} onClick={() => setCoach(i)}>
            {co.label} <span className="muted" style={{ fontWeight: 500 }}>{co.seats.filter((s) => !s.taken).length}</span>
          </button>
        ))}
      </div>
      <div className="coach" aria-label={`Coach ${c.label} layout`}>
        {groups.map((g, i) => (
          <div className="bay" key={i}>
            {isBay ? (
              <>
                <div className="bay-main">{g.filter((s) => !["SL", "SU"].includes(s.berth)).map(cell)}</div>
                <div />
                <div />
                <div className="bay-side">{g.filter((s) => ["SL", "SU"].includes(s.berth)).map(cell)}</div>
              </>
            ) : (
              <div className="bay-main" style={{ gridTemplateColumns: `repeat(${Math.min(g.length, 3)}, 26px)` }}>{g.map(cell)}</div>
            )}
          </div>
        ))}
      </div>
      <div className="legend">
        <span><i />Free ({free})</span>
        <span><i style={{ background: "var(--ink-3)", borderColor: "var(--ink-3)" }} />Booked or held</span>
        <span><i style={{ boxShadow: "inset 0 -3px 0 var(--signal)" }} />Tatkal quota</span>
        <span className="muted">Updates every 5 s. Berths are assigned automatically using your preference.</span>
      </div>
    </div>
  );
}
