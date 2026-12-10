package waitroom

import (
	"sync"
	"testing"
	"time"
)

type clock struct{ t time.Time }

func (c *clock) now() time.Time      { return c.t }
func (c *clock) add(d time.Duration) { c.t = c.t.Add(d) }
func newRoom(t *testing.T, rate float64) (*Room, *clock) {
	t.Helper()
	r, err := New("s3cret-s3cret-s3cret-s3cret-s3cret", rate, time.Minute, 0)
	if err != nil {
		t.Fatal(err)
	}
	c := &clock{t: time.Unix(1_800_000_000, 0)}
	r.now, r.lastTick = c.now, c.t
	return r, c
}

func TestFirstComeFirstServed(t *testing.T) {
	r, c := newRoom(t, 2)
	var ids []string
	for i := 0; i < 5; i++ {
		st, _ := r.Join()
		if st.Position != i+1 {
			t.Fatalf("joiner %d got position %d", i, st.Position)
		}
		ids = append(ids, st.Ticket)
	}
	c.add(time.Second) // 2 admissions
	for i, id := range ids {
		st, _ := r.Poll(id)
		if (i < 2) != st.Admitted {
			t.Fatalf("ticket %d admitted=%v", i, st.Admitted)
		}
		if !st.Admitted && st.Position != i-1 {
			t.Fatalf("ticket %d position %d want %d", i, st.Position, i-1)
		}
	}
}

func TestAdmissionRateIsRespected(t *testing.T) {
	r, c := newRoom(t, 10)
	for i := 0; i < 1000; i++ {
		_, _ = r.Join()
	}
	for i := 0; i < 30; i++ {
		c.add(100 * time.Millisecond)
		r.Tick()
	}
	// 3 seconds at 10/s, plus at most one second of banked credit.
	if got := r.Stats().AdmittedTotal; got < 30 || got > 40 {
		t.Fatalf("admitted %d in 3s at 10/s", got)
	}
}

func TestAbandonedTicketsDoNotUseCapacity(t *testing.T) {
	r, c := newRoom(t, 0.01) // one admission per 100 s
	gone, _ := r.Join()
	stay, _ := r.Join()
	for i := 0; i < 15; i++ { // only `stay` keeps polling; `gone` walked away
		c.add(10 * time.Second)
		if st, _ := r.Poll(stay.Ticket); st.Admitted {
			if _, ok := r.Poll(gone.Ticket); ok {
				t.Fatal("abandoned ticket should be forgotten")
			}
			if r.Stats().Abandoned != 1 {
				t.Fatal("abandonment not counted")
			}
			return
		}
	}
	t.Fatal("active ticket was never admitted")
}

func TestTokenRoundTripAndTamper(t *testing.T) {
	secret := []byte("s3cret-s3cret-s3cret-s3cret-s3cret")
	now := time.Unix(1_800_000_000, 0)
	tok := Sign(secret, "q-abc", now.Add(time.Minute))
	if !Verify(secret, tok, now) {
		t.Fatal("fresh token rejected")
	}
	if Verify(secret, tok, now.Add(2*time.Minute)) {
		t.Fatal("expired token accepted")
	}
	if Verify(secret, tok[:len(tok)-1]+"0", now) && tok[len(tok)-1] != '0' {
		t.Fatal("tampered token accepted")
	}
	if Verify([]byte("another-secret-another-secret-xx"), tok, now) {
		t.Fatal("token from another key accepted")
	}
}

// The Python API verifies tokens signed here; tests/test_api.py checks the same vector.
func TestCrossLanguageVector(t *testing.T) {
	secret := []byte("cross-language-secret-0123456789abcdef")
	if got := Sign(secret, "q-vector", time.Unix(4102444800, 0)); got != "q-vector.4102444800.f33dcde557d21768401bee7f65f28d8820d35348a770d434331392281a2bf99f" {
		t.Fatalf("token changed: %s", got)
	}
}

func TestConcurrentJoinsGetUniquePositions(t *testing.T) {
	r, _ := newRoom(t, 1)
	var wg sync.WaitGroup
	seen := sync.Map{}
	for i := 0; i < 500; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			st, _ := r.Join()
			if _, dup := seen.LoadOrStore(st.Position, true); dup {
				t.Errorf("duplicate position %d", st.Position)
			}
		}()
	}
	wg.Wait()
}

func TestRejectsWeakSecret(t *testing.T) {
	if _, err := New("short", 1, time.Minute, 0); err == nil {
		t.Fatal("weak secret accepted")
	}
}
