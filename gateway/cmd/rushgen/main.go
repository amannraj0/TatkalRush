// Command rushgen recreates the 10:00 Tatkal stampede against a running
// TatkalRush deployment and checks the result against the database.
//
//	rushgen -url http://localhost:8080 -users 5000 -seats 100
//
// It prepares a sandbox train with exactly -seats berths, signs in -users guest
// travellers, releases them all at the same instant, then asks the API for an
// audit. It exits non-zero unless exactly -seats passengers were confirmed and
// no seat was sold twice.
package main

import (
	"bytes"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/http/cookiejar"
	"os"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

type client struct {
	base string
	http *http.Client
}

func newClient(base string, transport http.RoundTripper) *client {
	jar, _ := cookiejar.New(nil)
	return &client{base: base, http: &http.Client{Jar: jar, Transport: transport, Timeout: 60 * time.Second}}
}

func (c *client) do(method, path string, body any, headers map[string]string, out any) (int, error) {
	var rd io.Reader
	if body != nil {
		b, _ := json.Marshal(body)
		rd = bytes.NewReader(b)
	}
	req, err := http.NewRequest(method, c.base+path, rd)
	if err != nil {
		return 0, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Requested-With", "tatkalrush")
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	resp, err := c.http.Do(req)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(resp.Body)
	if out != nil && len(data) > 0 {
		_ = json.Unmarshal(data, out)
	}
	return resp.StatusCode, nil
}

type booking struct {
	ID         string `json:"id"`
	Passengers []struct {
		Status string `json:"status"`
	} `json:"passengers"`
}

type result struct {
	status  int
	outcome string // CNF, WL, error code
	latency time.Duration
}

func key() string {
	b := make([]byte, 12)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

func main() {
	base := flag.String("url", "http://localhost:8080", "TatkalRush base URL (gateway or API)")
	users := flag.Int("users", 5000, "virtual users racing at the same instant")
	seats := flag.Int("seats", 100, "berths on the sandbox train")
	conc := flag.Int("concurrency", 500, "maximum requests in flight")
	pay := flag.Bool("pay", false, "also pay for each held booking (slower, exercises the payment path)")
	jsonOut := flag.String("json", "", "write the summary as JSON to this file")
	flag.Parse()

	transport := &http.Transport{MaxIdleConns: *conc, MaxIdleConnsPerHost: *conc, MaxConnsPerHost: *conc,
		IdleConnTimeout: 90 * time.Second}

	admin := newClient(*base, transport)
	if st, err := admin.do("POST", "/api/auth/guest", nil, nil, nil); err != nil || st != 201 {
		fail("cannot sign in (is the API up?): status %d err %v", st, err)
	}
	var sandbox struct {
		RunID int `json:"run_id"`
	}
	if st, err := admin.do("POST", "/api/rush/prepare", map[string]int{"seats": *seats}, nil, &sandbox); err != nil || st != 201 {
		fail("cannot prepare sandbox train: status %d err %v", st, err)
	}
	fmt.Printf("Sandbox train ready: run %d with %d berths\n", sandbox.RunID, *seats)

	// Sign everyone in first so the race measures booking, not login.
	fmt.Printf("Signing in %d travellers...\n", *users)
	clients := make([]*client, *users)
	sem := make(chan struct{}, *conc)
	var wg sync.WaitGroup
	var loginErrs atomic.Int64
	for i := range clients {
		clients[i] = newClient(*base, transport)
		wg.Add(1)
		sem <- struct{}{}
		go func(c *client) {
			defer wg.Done()
			defer func() { <-sem }()
			if st, err := c.do("POST", "/api/auth/guest", nil, nil, nil); err != nil || st != 201 {
				loginErrs.Add(1)
			}
		}(clients[i])
	}
	wg.Wait()
	if n := loginErrs.Load(); n > 0 {
		fail("%d sign-ins failed; raise SIGNUP_PER_MINUTE / RATE_LIMIT_PER_MINUTE for load tests", n)
	}

	body := map[string]any{"run_id": sandbox.RunID, "from_code": "RNC", "to_code": "NDLS", "class": "3A", "quota": "TQ",
		"passengers": []map[string]any{{"name": "Rush Traveller", "age": 30, "gender": "M"}}}
	results := make([]result, *users)
	gun := make(chan struct{})
	fmt.Printf("10:00:00 - releasing %d users at once (max %d in flight)\n", *users, *conc)
	start := time.Now()
	for i, c := range clients {
		wg.Add(1)
		go func(i int, c *client) {
			defer wg.Done()
			<-gun
			sem <- struct{}{}
			defer func() { <-sem }()
			t0 := time.Now()
			var b booking
			st, err := c.do("POST", "/api/bookings", body, map[string]string{"Idempotency-Key": key()}, &b)
			r := result{status: st, latency: time.Since(t0)}
			switch {
			case err != nil:
				r.outcome = "network"
			case st == 201 && len(b.Passengers) == 1:
				r.outcome = b.Passengers[0].Status
				if *pay && r.outcome == "CNF" {
					var p struct {
						GatewayID string `json:"gateway_payment_id"`
					}
					c.do("POST", "/api/bookings/"+b.ID+"/pay", map[string]string{"method": "UPI"},
						map[string]string{"Idempotency-Key": key()}, &p)
					c.do("POST", "/api/payments/"+p.GatewayID+"/simulate", map[string]string{"outcome": "approve"}, nil, nil)
				}
			default:
				r.outcome = fmt.Sprintf("http_%d", st)
			}
			results[i] = r
		}(i, c)
	}
	close(gun)
	wg.Wait()
	elapsed := time.Since(start)

	counts := map[string]int{}
	lat := make([]float64, 0, len(results))
	for _, r := range results {
		counts[r.outcome]++
		lat = append(lat, float64(r.latency.Microseconds())/1000)
	}
	sort.Float64s(lat)
	pct := func(p float64) float64 { return lat[int(p*float64(len(lat)-1))] }

	var audit struct {
		Seats      int `json:"seats"`
		Confirmed  int `json:"confirmed"`
		Waitlisted int `json:"waitlisted"`
		Doubled    int `json:"double_booked_seats"`
	}
	admin.do("GET", fmt.Sprintf("/api/rush/audit/%d", sandbox.RunID), nil, nil, &audit)

	fmt.Println()
	fmt.Println("RESULT")
	fmt.Printf("  requests        %d in %.2fs  (%.0f req/s)\n", len(results), elapsed.Seconds(), float64(len(results))/elapsed.Seconds())
	fmt.Printf("  latency (ms)    p50 %.0f   p95 %.0f   p99 %.0f   max %.0f\n", pct(.50), pct(.95), pct(.99), lat[len(lat)-1])
	fmt.Printf("  outcomes        %v\n", counts)
	fmt.Printf("  database audit  %d seats, %d confirmed, %d waitlisted, %d sold twice\n",
		audit.Seats, audit.Confirmed, audit.Waitlisted, audit.Doubled)

	ok := audit.Confirmed == *seats && audit.Doubled == 0
	if ok {
		fmt.Printf("  PASS: exactly %d of %d users got a berth, none twice\n", *seats, *users)
	} else {
		fmt.Println("  FAIL: inventory invariant broken")
	}
	if *jsonOut != "" {
		summary := map[string]any{"users": *users, "seats": *seats, "seconds": elapsed.Seconds(),
			"req_per_sec": float64(len(results)) / elapsed.Seconds(), "p50_ms": pct(.5), "p95_ms": pct(.95),
			"p99_ms": pct(.99), "outcomes": counts, "audit": audit, "pass": ok}
		b, _ := json.MarshalIndent(summary, "", "  ")
		_ = os.WriteFile(*jsonOut, b, 0o644)
	}
	if !ok {
		os.Exit(1)
	}
}

func fail(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "rushgen: "+format+"\n", args...)
	os.Exit(1)
}
