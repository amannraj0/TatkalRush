// Typed client for the TatkalRush API. Every write sends the anti-forgery header;
// bookings and payments carry an Idempotency-Key that is reused when the same
// action is retried, so a double click or a flaky network never books twice.

export type Quota = "GN" | "TQ";
export type Cls = "1A" | "2A" | "3A" | "CC" | "SL";

export interface Station { code: string; name: string; city: string; state: string }
export interface Fare { base: number; reservation: number; tatkal: number; gst: number; total: number }
export interface Availability {
  class: Cls; class_name: string; quota: Quota; free: number; total: number; waitlist: number; status: string;
  fare: Fare; bookable: boolean; reason: string | null; tatkal_opens_at: string | null;
}
export type Quote = Omit<TrainResult, "availability"> & { availability: Availability; max_passengers: number };
export interface TrainResult {
  run_id: number; number: string; name: string; kind: string; journey_date: string;
  from: { code: string; idx: number; time: string }; to: { code: string; idx: number; time: string };
  duration_min: number; distance_km: number; availability: Availability[];
}
export interface SearchResult { from: string; to: string; date: string; trains: TrainResult[] }
export interface PassengerIn { name: string; age: number; gender: "M" | "F" | "T"; berth_pref?: string | null }
export interface SavedPassenger extends PassengerIn { id: string }
export interface Passenger {
  position: number; name: string; age: number; gender: string; status: "CNF" | "WL" | "CAN";
  wl_number: number | null; coach: string | null; berth_no: number | null; berth: string | null; berth_name: string | null;
}
export interface Booking {
  id: string; pnr: string; status: "HELD" | "CONFIRMED" | "EXPIRED" | "CANCELLED";
  train: { number: string; name: string }; journey_date: string;
  from: { code: string; name: string; time: string }; to: { code: string; name: string; time: string };
  distance_km: number; class: Cls; class_name: string; quota: Quota; fare_total: number; refund_amount: number | null;
  hold_expires_at: string | null; created_at: string; confirmed_at: string | null; cancelled_at: string | null;
  passengers: Passenger[];
}
export interface User { id: string; name: string; email: string | null; phone: string | null; is_admin: boolean; is_guest: boolean }
export interface Notification { id: number; kind: string; title: string; body: string; pnr: string | null; read: boolean; created_at: string }
export interface Schedule {
  number: string; name: string; kind: string; classes: Cls[];
  stops: { idx: number; station_code: string; name: string; city: string; arrive_min: number | null; depart_min: number | null; distance_km: number }[];
}
export interface SeatMap { class: Cls; layout: string; coaches: { label: string; seats: { n: number; berth: string; quota: Quota; taken: boolean }[] }[] }
export interface RushState {
  max_users?: number;
  status: "idle" | "running" | "finished" | "failed"; strategy?: string; users?: number; seats?: number; done?: number;
  confirmed?: number; waitlisted?: number; conflicts?: number; errors?: number; throughput?: number;
  p50_ms?: number; p95_ms?: number; p99_ms?: number; double_booked?: number | null; seats_sold?: number | null;
  elapsed_s?: number; error?: string;
}
export interface Live {
  bookings_per_sec: number[]; totals: Record<string, number>; strategy: string; cache_hit_rate: number | null;
  feed: { topic: string; at: string; pnr?: string; class?: string; quota?: string; confirmed?: number; waitlisted?: number; refund?: number }[];
  rush: RushState;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

const WAKE_EVENT = "tatkal:waking";

async function request<T>(method: string, path: string, body?: unknown, idemKey?: string): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") headers["X-Requested-With"] = "tatkalrush";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (idemKey) headers["Idempotency-Key"] = idemKey;
  let wakeTimer: number | undefined;
  // Free hosting sleeps when idle; if the first byte takes long, tell the UI it's waking up.
  wakeTimer = window.setTimeout(() => window.dispatchEvent(new CustomEvent(WAKE_EVENT, { detail: true })), 2500);
  let res: Response;
  try {
    res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "network", "Can't reach TatkalRush. Check your connection and try again.");
  } finally {
    window.clearTimeout(wakeTimer);
    window.dispatchEvent(new CustomEvent(WAKE_EVENT, { detail: false }));
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* non-JSON error page */ }
  if (!res.ok) {
    const err = data?.error;
    if (err?.message) throw new ApiError(res.status, err.code, err.message);
    if (Array.isArray(data?.detail)) {
      const d = data.detail[0];
      const field = d?.loc?.slice(-1)[0];
      throw new ApiError(res.status, "invalid", `${field ? `${String(field).replace(/_/g, " ")}: ` : ""}${d?.msg ?? "Invalid input"}`);
    }
    if (res.status >= 502) throw new ApiError(res.status, "unavailable", "The booking servers are starting up. Please retry in a few seconds.");
    throw new ApiError(res.status, "http", `Request failed (${res.status}).`);
  }
  return data as T;
}

export const onWaking = (fn: (waking: boolean) => void) => {
  const h = (e: Event) => fn((e as CustomEvent).detail);
  window.addEventListener(WAKE_EVENT, h);
  return () => window.removeEventListener(WAKE_EVENT, h);
};

export const newKey = () => crypto.randomUUID();

export const api = {
  me: () => request<{ user: User | null }>("GET", "/api/me"),
  guest: () => request<User>("POST", "/api/auth/guest"),
  login: (email: string, password: string) => request<User>("POST", "/api/auth/login", { email, password }),
  register: (name: string, email: string, password: string, phone?: string) =>
    request<User>("POST", "/api/auth/register", { name, email, password, phone: phone || null }),
  logout: () => request<void>("POST", "/api/auth/logout"),
  stations: (q: string) => request<Station[]>("GET", `/api/stations?q=${encodeURIComponent(q)}`),
  search: (from: string, to: string, date: string) =>
    request<SearchResult>("GET", `/api/search?from=${from}&to=${to}&date=${date}`),
  schedule: (n: string) => request<Schedule>("GET", `/api/trains/${encodeURIComponent(n)}`),
  quote: (run: number, from: string, to: string, cls: string, quota: string) =>
    request<Quote>(
      "GET", `/api/runs/${run}/quote?from=${from}&to=${to}&class=${cls}&quota=${quota}`),
  seatMap: (run: number, cls: string, a: number, b: number) =>
    request<SeatMap>("GET", `/api/runs/${run}/seatmap?class=${cls}&from_idx=${a}&to_idx=${b}`),
  book: (body: { run_id: number; from_code: string; to_code: string; class: Cls; quota: Quota; passengers: PassengerIn[] }, key: string) =>
    request<Booking>("POST", "/api/bookings", body, key),
  bookings: () => request<Booking[]>("GET", "/api/bookings"),
  booking: (id: string) => request<Booking>("GET", `/api/bookings/${id}`),
  cancel: (id: string) => request<Booking>("POST", `/api/bookings/${id}/cancel`),
  pay: (id: string, method: string, key: string) =>
    request<{ payment_id: string; gateway_payment_id: string; status: string; amount: number }>("POST", `/api/bookings/${id}/pay`, { method }, key),
  simulatePayment: (gid: string, outcome: "approve" | "decline") =>
    request<{ status: string }>("POST", `/api/payments/${gid}/simulate`, { outcome }),
  pnr: (pnr: string) => request<Booking>("GET", `/api/pnr/${pnr}`),
  notifications: () => request<Notification[]>("GET", "/api/notifications"),
  readAll: () => request<void>("POST", "/api/notifications/read"),
  saved: () => request<SavedPassenger[]>("GET", "/api/me/passengers"),
  addSaved: (p: PassengerIn) => request<SavedPassenger>("POST", "/api/me/passengers", p),
  delSaved: (id: string) => request<void>("DELETE", `/api/me/passengers/${id}`),
  live: () => request<Live>("GET", "/api/live"),
  rushStart: (users: number, seats: number, strategy: string) =>
    request<{ status: string }>("POST", "/api/rush/start", { users, seats, strategy }),
  rushState: () => request<RushState>("GET", "/api/rush/state"),
  rushHistory: () => request<RushState[]>("GET", "/api/rush/history"),
  admin: () => request<any>("GET", "/api/admin/overview"),
  queueJoin: () => request<{ ticket: string; position: number; ahead: number; eta_seconds: number }>("POST", "/queue/join"),
  queueStatus: (t: string) =>
    request<{ ticket: string; position: number; ahead: number; eta_seconds: number; admitted: boolean }>("GET", `/queue/status?ticket=${t}`),
  queueStats: () => request<{ waiting: number; admitted_total: number; admit_per_second: number; rush_mode: string }>("GET", "/queue/stats"),
};

// ------------------------------------------------------------------ formatting helpers

export const rupees = (paise: number) =>
  "₹" + (paise / 100).toLocaleString("en-IN", { minimumFractionDigits: paise % 100 ? 2 : 0, maximumFractionDigits: 2 });
export const hhmm = (iso: string) => iso.slice(11, 16);
export const dayLabel = (iso: string) =>
  new Date(iso.slice(0, 10) + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
export const duration = (min: number) => `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m`;
export const istToday = () => {
  const d = new Date(Date.now() + 330 * 60_000);
  return d.toISOString().slice(0, 10);
};
export const addDays = (iso: string, n: number) => {
  const d = new Date(iso + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};
export const CLASS_NAMES: Record<Cls, string> = { "1A": "First AC", "2A": "AC 2 Tier", "3A": "AC 3 Tier", CC: "AC Chair Car", SL: "Sleeper" };
export const BERTHS: Record<string, string> = {
  LB: "Lower", MB: "Middle", UB: "Upper", SL: "Side lower", SU: "Side upper", WS: "Window", MS: "Middle", AS: "Aisle",
};
