import { ReactNode, useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { api, Notification, onWaking } from "./api";
import { Icon, Logo, useAuth, usePoll, useTheme, useToast } from "./ui";

function Ticker() {
  const { data } = usePoll(api.live, 4000);
  const perSec = data ? data.bookings_per_sec.reduce((a, b) => a + b, 0) : null;
  const held = data?.totals["booking.held"] ?? 0;
  const confirmed = data?.totals["booking.confirmed"] ?? 0;
  return (
    <div className="ticker" aria-label="Live activity">
      <div className="wrap">
        <span><span className="live-dot" />Live</span>
        <span><b>{perSec ?? "—"}</b> booking attempts in the last 10 s</span>
        <span className="sep">|</span>
        <span className="hide-sm"><b>{held.toLocaleString("en-IN")}</b> holds placed</span>
        <span className="sep hide-sm">|</span>
        <span className="hide-sm"><b>{confirmed.toLocaleString("en-IN")}</b> {confirmed === 1 ? "ticket" : "tickets"} confirmed</span>
        <span className="sep hide-sm">|</span>
        <span className="hide-sm">Tatkal opens 10:00 (AC) and 11:00 (non-AC), one day before travel</span>
      </div>
    </div>
  );
}

function Notifications({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<Notification[] | null>(null);
  useEffect(() => {
    api.notifications().then(setItems).catch(() => setItems([]));
    api.readAll().catch(() => {});
  }, []);
  return (
    <>
      <div className="drawer-back" onClick={onClose} />
      <aside className="drawer" aria-label="Notifications">
        <header>
          <h3>Notifications</h3>
          <button className="icon-btn" style={{ color: "var(--ink)" }} onClick={onClose} aria-label="Close"><Icon name="x" /></button>
        </header>
        <div style={{ overflow: "auto" }}>
          {items === null && <p className="note muted">Loading…</p>}
          {items?.length === 0 && <p className="note muted">Nothing yet. Updates about your bookings, waitlist and refunds appear here.</p>}
          {items?.map((n) => (
            <div key={n.id} className={`note${n.read ? "" : " unread"}`}>
              <b>{n.title}</b>
              <p>{n.body}</p>
              <p className="small muted">{new Date(n.created_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}</p>
            </div>
          ))}
        </div>
      </aside>
    </>
  );
}

function Header() {
  const { user, set } = useAuth();
  const [theme, toggle] = useTheme();
  const [menu, setMenu] = useState(false);
  const [nav, setNav] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const toast = useToast();
  const navigate = useNavigate();
  const loc = useLocation();
  const { data: notes } = usePoll(() => (user ? api.notifications() : Promise.resolve([] as Notification[])), 15000, [user?.id]);
  const unread = notes?.some((n) => !n.read);
  useEffect(() => { setMenu(false); setNav(false); }, [loc.pathname]);

  const logout = async () => {
    await api.logout().catch(() => {});
    set(null);
    toast("Signed out");
    navigate("/");
  };

  return (
    <header className="topbar">
      <div className="wrap" style={{ position: "relative" }}>
        <button className="icon-btn hamburger" aria-label="Menu" onClick={() => setNav(!nav)}><Icon name="menu" /></button>
        <Link to="/" className="brand" aria-label="TatkalRush home"><Logo /> TatkalRush</Link>
        <nav className={`nav${nav ? " open" : ""}`} aria-label="Main">
          <NavLink to="/" end>Book</NavLink>
          <NavLink to="/trips">My trips</NavLink>
          <NavLink to="/pnr">PNR status</NavLink>
          <NavLink to="/rush-lab">Rush Lab</NavLink>
          <NavLink to="/how-it-works">How it works</NavLink>
          {user?.is_admin && <NavLink to="/admin">Admin</NavLink>}
        </nav>
        <div className="topbar-right">
          <button className="icon-btn" onClick={toggle} aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"}>
            <Icon name={theme === "dark" ? "sun" : "moon"} />
          </button>
          {user && (
            <button className="icon-btn" onClick={() => setDrawer(true)} aria-label="Notifications">
              <Icon name="bell" />{unread && <span className="dot" />}
            </button>
          )}
          {user ? (
            <div style={{ position: "relative" }}>
              <button className="user-chip" onClick={() => setMenu(!menu)} aria-expanded={menu}>
                <span className="avatar">{user.name.slice(0, 1).toUpperCase()}</span>
                <span className="hide-sm">{user.is_guest ? "Guest" : user.name.split(" ")[0]}</span>
              </button>
              {menu && (
                <div className="menu" role="menu">
                  <div className="small muted" style={{ padding: "6px 12px" }}>{user.email ?? "Guest session"}</div>
                  <Link to="/trips">My trips</Link>
                  <Link to="/account">Saved passengers</Link>
                  {user.is_guest && <Link to="/signup">Create an account</Link>}
                  <hr />
                  <button onClick={logout}>Sign out</button>
                </div>
              )}
            </div>
          ) : (
            <Link className="btn btn-sm" style={{ background: "#ffd43b", color: "#111" }} to="/login">Sign in</Link>
          )}
        </div>
      </div>
      {drawer && <Notifications onClose={() => setDrawer(false)} />}
    </header>
  );
}

function Footer() {
  return (
    <footer className="footer">
      <div className="wrap">
        <div className="footer-grid">
          <div>
            <Link to="/" className="brand" style={{ marginBottom: 12 }}><Logo /> TatkalRush</Link>
            <p style={{ maxWidth: 320 }}>
              Train tickets that stay fair when everyone books at 10:00. A portfolio project by Aman Raj, built to show
              how high-concurrency booking systems avoid double-booking and lost payments.
            </p>
          </div>
          <div>
            <h4>Travel</h4>
            <Link to="/">Search trains</Link>
            <Link to="/pnr">PNR status</Link>
            <Link to="/trips">My trips</Link>
            <Link to="/account">Saved passengers</Link>
          </div>
          <div>
            <h4>Engineering</h4>
            <Link to="/how-it-works">How it works</Link>
            <Link to="/rush-lab">Rush Lab simulator</Link>
            <a href="/api/docs" rel="noopener">API reference</a>
            <a href="https://github.com/amannraj0/TatkalRush" rel="noopener noreferrer" target="_blank">Source code</a>
          </div>
          <div>
            <h4>About</h4>
            <a href="https://github.com/amannraj0" rel="noopener noreferrer" target="_blank">Aman Raj on GitHub</a>
            <a href="https://kvraft.netlify.app" rel="noopener noreferrer" target="_blank">KVRaft (another project)</a>
            <Link to="/how-it-works#privacy">Privacy</Link>
          </div>
        </div>
        <div className="footer-base">
          <span>© {new Date().getFullYear()} Aman Raj · MIT licence</span>
          <span>Demonstration service: sample timetable, simulated payments. No real tickets are sold.</span>
        </div>
      </div>
    </footer>
  );
}

function WakeBanner() {
  const [waking, setWaking] = useState(false);
  useEffect(() => onWaking(setWaking), []);
  if (!waking) return null;
  return <div className="wake" role="status">Waking up the booking servers. Free hosting sleeps when idle, so the first request can take up to a minute…</div>;
}

export function Shell({ children }: { children: ReactNode }) {
  return (
    <>
      <a href="#main" className="sr-only">Skip to content</a>
      <WakeBanner />
      <Header />
      <Ticker />
      <main id="main">{children}</main>
      <Footer />
    </>
  );
}
