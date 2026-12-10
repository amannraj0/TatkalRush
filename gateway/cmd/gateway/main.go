// Command gateway is TatkalRush's edge: a reverse proxy in front of the Python
// API that adds a virtual waiting room and per-IP rate limiting.
//
//	/queue/join    POST  join the waiting room
//	/queue/status  GET   poll position; when admitted, sets the tr_admit cookie
//	/queue/stats   GET   queue length and admission rate
//	everything else      proxied to UPSTREAM
//
// Only the Go standard library is used.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"strconv"
	"syscall"
	"time"

	"tatkalrush/gateway/internal/ratelimit"
	"tatkalrush/gateway/internal/waitroom"
)

type config struct {
	listen       string
	upstream     *url.URL
	secret       string
	admitPerSec  float64
	rushMode     string // "off", "on"
	ratePerMin   int
	cookieSecure bool
	trustedHops  int
}

func loadConfig() (config, error) {
	c := config{listen: env("LISTEN", ":8080"), secret: os.Getenv("ADMISSION_SECRET"), rushMode: env("RUSH_MODE", "off"),
		cookieSecure: env("COOKIE_SECURE", "true") == "true"}
	u, err := url.Parse(env("UPSTREAM", "http://127.0.0.1:8000"))
	if err != nil {
		return c, err
	}
	c.upstream = u
	if c.admitPerSec, err = strconv.ParseFloat(env("ADMIT_PER_SECOND", "50"), 64); err != nil {
		return c, err
	}
	if c.ratePerMin, err = strconv.Atoi(env("RATE_PER_MINUTE", "1200")); err != nil {
		return c, err
	}
	if c.trustedHops, err = strconv.Atoi(env("TRUSTED_PROXY_HOPS", "0")); err != nil {
		return c, err
	}
	return c, nil
}

func env(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}

// Server wires the room, the limiter and the proxy together.
type Server struct {
	cfg     config
	room    *waitroom.Room
	limiter *ratelimit.Limiter
	proxy   *httputil.ReverseProxy
	log     *slog.Logger
}

func newServer(cfg config, log *slog.Logger) (*Server, error) {
	room, err := waitroom.New(cfg.secret, cfg.admitPerSec, 10*time.Minute, 200_000)
	if err != nil {
		return nil, err
	}
	proxy := httputil.NewSingleHostReverseProxy(cfg.upstream)
	orig := proxy.Director
	proxy.Director = func(r *http.Request) {
		orig(r)
		r.Host = cfg.upstream.Host
	}
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		log.Warn("upstream error", "err", err, "path", r.URL.Path)
		writeJSON(w, http.StatusBadGateway, apiError("upstream_unavailable", "The booking service is waking up. Please retry in a few seconds."))
	}
	return &Server{cfg: cfg, room: room, limiter: ratelimit.New(cfg.ratePerMin, cfg.ratePerMin/4+10, 100_000),
		proxy: proxy, log: log}, nil
}

func (s *Server) routes() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("POST /queue/join", s.join)
	mux.HandleFunc("GET /queue/status", s.status)
	mux.HandleFunc("GET /queue/stats", s.stats)
	mux.HandleFunc("GET /gateway/health", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, 200, map[string]any{"ok": true, "rush_mode": s.cfg.rushMode})
	})
	mux.HandleFunc("/", s.forward)
	return s.middleware(mux)
}

func (s *Server) middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		ip := s.clientIP(r)
		if s.cfg.ratePerMin > 0 && !s.limiter.Allow(ip) {
			w.Header().Set("Retry-After", "5")
			writeJSON(w, http.StatusTooManyRequests, apiError("rate_limited", "Too many requests from your network. Please slow down."))
			return
		}
		rec := &statusRecorder{ResponseWriter: w, status: 200}
		next.ServeHTTP(rec, r)
		s.log.Debug("request", "method", r.Method, "path", r.URL.Path, "status", rec.status, "ms", time.Since(start).Milliseconds())
	})
}

// forward proxies to the API, turning away un-admitted booking attempts during a rush
// before they cost the database anything.
func (s *Server) forward(w http.ResponseWriter, r *http.Request) {
	if s.cfg.rushMode == "on" && r.Method == http.MethodPost && r.URL.Path == "/api/bookings" {
		tok := r.Header.Get("X-Admission-Token")
		if c, err := r.Cookie("tr_admit"); err == nil && tok == "" {
			tok = c.Value
		}
		if !waitroom.Verify([]byte(s.cfg.secret), tok, time.Now()) {
			writeJSON(w, http.StatusPreconditionRequired, apiError("admission_required", "The Tatkal rush is on. Please join the waiting room."))
			return
		}
	}
	r.Header.Set("X-Forwarded-For", s.clientIP(r)) // replace whatever the client claimed
	s.proxy.ServeHTTP(w, r)
}

func (s *Server) join(w http.ResponseWriter, r *http.Request) {
	st, err := s.room.Join()
	if errors.Is(err, waitroom.ErrFull) {
		writeJSON(w, http.StatusServiceUnavailable, apiError("room_full", "The waiting room is full. Please try again shortly."))
		return
	}
	writeJSON(w, http.StatusCreated, st)
}

func (s *Server) status(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Query().Get("ticket")
	if len(id) != 24 {
		writeJSON(w, http.StatusBadRequest, apiError("bad_ticket", "Unknown ticket."))
		return
	}
	st, ok := s.room.Poll(id)
	if !ok {
		writeJSON(w, http.StatusNotFound, apiError("expired_ticket", "Your place expired. Please join again."))
		return
	}
	if st.Admitted {
		http.SetCookie(w, &http.Cookie{Name: "tr_admit", Value: st.Token, Path: "/", MaxAge: 600,
			HttpOnly: true, Secure: s.cfg.cookieSecure, SameSite: http.SameSiteLaxMode})
	}
	writeJSON(w, http.StatusOK, st)
}

func (s *Server) stats(w http.ResponseWriter, _ *http.Request) {
	st := s.room.Stats()
	writeJSON(w, http.StatusOK, map[string]any{"waiting": st.Waiting, "admitted_total": st.AdmittedTotal,
		"admit_per_second": st.RatePerSecond, "abandoned_total": st.Abandoned, "rush_mode": s.cfg.rushMode})
}

// clientIP trusts X-Forwarded-For only for the configured number of proxy hops in front of us.
func (s *Server) clientIP(r *http.Request) string {
	if s.cfg.trustedHops > 0 {
		var hops []string
		for _, h := range splitComma(r.Header.Get("X-Forwarded-For")) {
			if h != "" {
				hops = append(hops, h)
			}
		}
		if len(hops) >= s.cfg.trustedHops {
			return hops[len(hops)-s.cfg.trustedHops]
		}
	}
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

func splitComma(s string) []string {
	var out []string
	start := 0
	for i := 0; i <= len(s); i++ {
		if i == len(s) || s[i] == ',' {
			part := s[start:i]
			for len(part) > 0 && part[0] == ' ' {
				part = part[1:]
			}
			for len(part) > 0 && part[len(part)-1] == ' ' {
				part = part[:len(part)-1]
			}
			out = append(out, part)
			start = i + 1
		}
	}
	return out
}

type statusRecorder struct {
	http.ResponseWriter
	status int
}

func (s *statusRecorder) WriteHeader(code int) { s.status = code; s.ResponseWriter.WriteHeader(code) }

// Flush keeps Server-Sent Events streaming through the proxy.
func (s *statusRecorder) Flush() {
	if f, ok := s.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
}

func apiError(code, msg string) map[string]any {
	return map[string]any{"error": map[string]string{"code": code, "message": msg}}
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func main() {
	log := slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: slog.LevelInfo}))
	cfg, err := loadConfig()
	if err != nil {
		log.Error("bad config", "err", err)
		os.Exit(2)
	}
	srv, err := newServer(cfg, log)
	if err != nil {
		log.Error("cannot start", "err", err)
		os.Exit(2)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	go func() {
		t := time.NewTicker(100 * time.Millisecond)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				srv.room.Tick()
			}
		}
	}()
	httpSrv := &http.Server{Addr: cfg.listen, Handler: srv.routes(), ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout: 30 * time.Second, IdleTimeout: 120 * time.Second}
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = httpSrv.Shutdown(shutdown)
	}()
	log.Info("gateway listening", "addr", cfg.listen, "upstream", cfg.upstream.String(), "rush_mode", cfg.rushMode,
		"admit_per_second", cfg.admitPerSec)
	if err := httpSrv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Error("server failed", "err", err)
		os.Exit(1)
	}
}
