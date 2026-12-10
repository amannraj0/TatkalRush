package main

import (
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"tatkalrush/gateway/internal/ratelimit"
	"tatkalrush/gateway/internal/waitroom"
)

const secret = "test-secret-test-secret-test-secret"

func newTestServer(t *testing.T, rush string) (*Server, *httptest.Server, *string) {
	t.Helper()
	var seenXFF string
	api := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seenXFF = r.Header.Get("X-Forwarded-For")
		_, _ = io.WriteString(w, `{"ok":true,"path":"`+r.URL.Path+`"}`)
	}))
	t.Cleanup(api.Close)
	u, _ := url.Parse(api.URL)
	s, err := newServer(config{upstream: u, secret: secret, admitPerSec: 1000, rushMode: rush, ratePerMin: 6000},
		slog.New(slog.NewTextHandler(io.Discard, nil)))
	if err != nil {
		t.Fatal(err)
	}
	gw := httptest.NewServer(s.routes())
	t.Cleanup(gw.Close)
	return s, gw, &seenXFF
}

func TestProxyPassesThroughAndOverwritesForwardedFor(t *testing.T) {
	_, gw, xff := newTestServer(t, "off")
	req, _ := http.NewRequest("GET", gw.URL+"/api/health", nil)
	req.Header.Set("X-Forwarded-For", "6.6.6.6")
	resp, err := http.DefaultClient.Do(req)
	if err != nil || resp.StatusCode != 200 {
		t.Fatalf("proxy failed: %v %v", err, resp)
	}
	if *xff == "6.6.6.6" || *xff == "" {
		t.Fatalf("client-supplied X-Forwarded-For leaked upstream: %q", *xff)
	}
}

func TestRushModeRequiresAdmission(t *testing.T) {
	s, gw, _ := newTestServer(t, "on")
	resp, _ := http.Post(gw.URL+"/api/bookings", "application/json", strings.NewReader("{}"))
	if resp.StatusCode != http.StatusPreconditionRequired {
		t.Fatalf("got %d, want 428", resp.StatusCode)
	}
	// Join, wait for admission, and retry with the cookie.
	resp, _ = http.Post(gw.URL+"/queue/join", "application/json", nil)
	body, _ := io.ReadAll(resp.Body)
	ticket := strings.Split(strings.Split(string(body), `"ticket":"`)[1], `"`)[0]
	time.Sleep(20 * time.Millisecond)
	s.room.Tick()
	resp, _ = http.Get(gw.URL + "/queue/status?ticket=" + ticket)
	var cookie *http.Cookie
	for _, c := range resp.Cookies() {
		if c.Name == "tr_admit" {
			cookie = c
		}
	}
	if cookie == nil || !cookie.HttpOnly || !waitroom.Verify([]byte(secret), cookie.Value, time.Now()) {
		t.Fatalf("no valid admission cookie: %+v", cookie)
	}
	req, _ := http.NewRequest("POST", gw.URL+"/api/bookings", strings.NewReader("{}"))
	req.AddCookie(cookie)
	resp, _ = http.DefaultClient.Do(req)
	if resp.StatusCode != 200 {
		t.Fatalf("admitted booking blocked: %d", resp.StatusCode)
	}
}

func TestRateLimit(t *testing.T) {
	s, gw, _ := newTestServer(t, "off")
	s.limiter = newTight() // 1 request/second with a burst of 3
	var limited bool
	for i := 0; i < 20; i++ {
		resp, _ := http.Get(gw.URL + "/api/health")
		if resp.StatusCode == http.StatusTooManyRequests {
			limited = true
			break
		}
	}
	if !limited {
		t.Fatal("rate limit never triggered")
	}
}

func newTight() *ratelimit.Limiter { return ratelimit.New(60, 3, 100) }
