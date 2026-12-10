import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { addDays, api, ApiError, Availability, dayLabel, duration, hhmm, rupees, SearchResult, Station, TrainResult } from "../api";
import { Board, Icon } from "../ui";

function statusClass(a: Availability) {
  if (!a.total) return "no";
  return a.free > 0 ? "ok" : "wl";
}

function ClassTile({ a, onPick }: { a: Availability; onPick: () => void }) {
  const opens = a.tatkal_opens_at ? new Date(a.tatkal_opens_at) : null;
  return (
    <button className="cls" onClick={onPick} disabled={!a.bookable || !a.total}
      title={a.reason ?? undefined} aria-label={`${a.class_name} ${a.quota === "TQ" ? "Tatkal" : "General"}: ${a.status}, ${rupees(a.fare.total)}`}>
      <span className="c">{a.class}<span className={`q${a.quota === "TQ" ? " tq" : ""}`}>{a.quota === "TQ" ? "TATKAL" : "GENERAL"}</span></span>
      <span className={`st ${statusClass(a)}`}>{a.bookable ? a.status : "Not open yet"}</span>
      {!a.bookable && opens && <span className="small muted">Opens {opens.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>}
      <span className="fare">{rupees(a.fare.total)}</span>
    </button>
  );
}

function TrainCard({ t, quotaFilter, classFilter }: { t: TrainResult; quotaFilter: string; classFilter: Set<string> }) {
  const navigate = useNavigate();
  const tiles = t.availability.filter((a) => (quotaFilter === "ALL" || a.quota === quotaFilter) && (classFilter.size === 0 || classFilter.has(a.class)));
  return (
    <article className="train">
      <div className="train-top">
        <div>
          <div className="train-name"><span className="num">{t.number}</span>{t.name}</div>
          <span className="kind">{t.kind}</span>
        </div>
        <div className="timeline">
          <div><div className="t">{hhmm(t.from.time)}</div><div className="s">{t.from.code} · {dayLabel(t.from.time)}</div></div>
          <div className="track"><span>{duration(t.duration_min)} · {t.distance_km} km</span></div>
          <div style={{ textAlign: "right" }}><div className="t">{hhmm(t.to.time)}</div><div className="s">{t.to.code} · {dayLabel(t.to.time)}</div></div>
        </div>
      </div>
      <div className="classes">
        {tiles.map((a) => (
          <ClassTile key={a.class + a.quota} a={a} onPick={() =>
            navigate(`/book/${t.run_id}?class=${a.class}&quota=${a.quota}&from=${t.from.code}&to=${t.to.code}`, { state: { train: t, avail: a } })} />
        ))}
        {tiles.length === 0 && <span className="small muted">No classes match your filters.</span>}
      </div>
      <div className="train-foot">
        <Link to={`/train/${t.number}`}>Route & schedule</Link>
        <span className="muted">Runs daily</span>
      </div>
    </article>
  );
}

export default function Results() {
  const [params, setParams] = useSearchParams();
  const loc = useLocation();
  const from = params.get("from") ?? "RNC";
  const to = params.get("to") ?? "NDLS";
  const date = params.get("date") ?? "";
  const [quota, setQuota] = useState(params.get("quota") ?? "ALL");
  const [classes, setClasses] = useState<Set<string>>(new Set());
  const [slot, setSlot] = useState<string>("any");
  const [sort, setSort] = useState("dep");
  const [res, setRes] = useState<SearchResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [names, setNames] = useState<Record<string, Station>>({});

  useEffect(() => {
    setRes(null); setErr(null);
    api.search(from, to, date).then(setRes).catch((e: ApiError) => setErr(e.message));
    const st = loc.state as { from?: Station; to?: Station } | null;
    if (st?.from && st?.to) setNames({ [st.from.code]: st.from, [st.to.code]: st.to });
    else Promise.all([api.stations(from), api.stations(to)]).then(([a, b]) =>
      setNames({ ...(a[0] ? { [from]: a[0] } : {}), ...(b[0] ? { [to]: b[0] } : {}) })).catch(() => {});
  }, [from, to, date]); // eslint-disable-line react-hooks/exhaustive-deps

  const trains = useMemo(() => {
    let t = res?.trains ?? [];
    t = t.filter((x) => {
      const h = Number(hhmm(x.from.time).slice(0, 2));
      return slot === "any" || (slot === "night" && (h < 6)) || (slot === "morning" && h >= 6 && h < 12) ||
        (slot === "afternoon" && h >= 12 && h < 18) || (slot === "evening" && h >= 18);
    });
    const fastest = (x: TrainResult) => x.duration_min;
    const cheapest = (x: TrainResult) => Math.min(...x.availability.map((a) => a.fare.total));
    return [...t].sort((a, b) => sort === "dur" ? fastest(a) - fastest(b) : sort === "fare" ? cheapest(a) - cheapest(b) : a.from.time.localeCompare(b.from.time));
  }, [res, slot, sort]);

  const allClasses = Array.from(new Set((res?.trains ?? []).flatMap((t) => t.availability.map((a) => a.class))));
  const toggleClass = (c: string) => setClasses((s) => { const n = new Set(s); n.has(c) ? n.delete(c) : n.add(c); return n; });
  const shift = (n: number) => { const p = new URLSearchParams(params); p.set("date", addDays(date, n)); setParams(p); };

  return (
    <>
      <div className="page-head">
        <div className="wrap">
          <div className="route-line">
            <Board code={from} name={names[from]?.name} />
            <Icon name="arrow" />
            <Board code={to} name={names[to]?.name} />
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <button className="btn btn-ghost btn-sm" onClick={() => shift(-1)} aria-label="Previous day">‹</button>
            <b>{date && dayLabel(date)}</b>
            <button className="btn btn-ghost btn-sm" onClick={() => shift(1)} aria-label="Next day">›</button>
          </div>
          <Link to="/" className="btn btn-ghost btn-sm" style={{ marginLeft: "auto" }}>Modify search</Link>
        </div>
      </div>
      <div className="wrap results-layout">
        <aside className="filters" aria-label="Filters">
          <div>
            <h4>Quota</h4>
            <div className="seg">
              {[["ALL", "All"], ["TQ", "Tatkal"], ["GN", "General"]].map(([v, l]) =>
                <button key={v} aria-pressed={quota === v} onClick={() => setQuota(v)}>{l}</button>)}
            </div>
          </div>
          <div>
            <h4>Class</h4>
            {allClasses.map((c) => (
              <label key={c} className="check"><input type="checkbox" checked={classes.has(c)} onChange={() => toggleClass(c)} />{c}</label>
            ))}
          </div>
          <div>
            <h4>Departure</h4>
            {[["any", "Any time"], ["night", "Before 6 AM"], ["morning", "6 AM – 12 PM"], ["afternoon", "12 PM – 6 PM"], ["evening", "After 6 PM"]].map(([v, l]) => (
              <label key={v} className="check"><input type="radio" name="slot" checked={slot === v} onChange={() => setSlot(v)} />{l}</label>
            ))}
          </div>
          <div>
            <h4>Sort by</h4>
            <select className="input" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
              <option value="dep">Departure time</option>
              <option value="dur">Fastest</option>
              <option value="fare">Cheapest</option>
            </select>
          </div>
        </aside>
        <section aria-live="polite">
          {err && <div className="notice err">{err}</div>}
          {!res && !err && [0, 1, 2].map((i) => <div key={i} className="skeleton" />)}
          {res && <p className="muted small" style={{ marginBottom: 12 }}>{trains.length} train{trains.length === 1 ? "" : "s"} found · fares per passenger, including reservation charge and GST</p>}
          {res && trains.map((t) => <TrainCard key={t.run_id} t={t} quotaFilter={quota} classFilter={classes} />)}
          {res && trains.length === 0 && (
            <div className="empty">
              <h3>No trains on this route that day</h3>
              <p>Try another date or a nearby station. The sample timetable covers major routes such as Ranchi–New Delhi, Howrah–Mumbai and New Delhi–Bengaluru.</p>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
