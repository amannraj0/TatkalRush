// Package waitroom implements a virtual waiting room for flash-crowd traffic.
//
// At Tatkal opening time far more people arrive than the booking service can
// serve. Instead of letting them all hit the database (and fail randomly), the
// gateway puts them in a first-come-first-served queue and admits a fixed
// number per second. An admitted user gets a short-lived, HMAC-signed
// admission token that the booking API verifies with the same shared secret.
package waitroom

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"time"
)

// Ticket is one person's place in the queue.
type Ticket struct {
	ID       string
	Joined   time.Time
	LastSeen time.Time
	Admitted bool
	Token    string
	seq      uint64
}

// Status is what a waiting user sees.
type Status struct {
	Ticket   string `json:"ticket"`
	Position int    `json:"position"` // 0 once admitted
	Ahead    int    `json:"ahead"`
	ETA      int    `json:"eta_seconds"`
	Admitted bool   `json:"admitted"`
	Token    string `json:"token,omitempty"`
}

// Stats summarise the room for dashboards.
type Stats struct {
	Waiting       int     `json:"waiting"`
	AdmittedTotal uint64  `json:"admitted_total"`
	RatePerSecond float64 `json:"admit_per_second"`
	Abandoned     uint64  `json:"abandoned_total"`
}

// Room is safe for concurrent use.
type Room struct {
	mu        sync.Mutex
	secret    []byte
	rate      float64       // admissions per second
	tokenTTL  time.Duration // lifetime of an admission token
	idle      time.Duration // drop tickets not polled for this long
	now       func() time.Time
	queue     []*Ticket // FIFO of waiting tickets
	byID      map[string]*Ticket
	nextSeq   uint64
	headSeq   uint64 // seq of the first ticket still waiting (for O(1) positions)
	credit    float64
	lastTick  time.Time
	admitted  uint64
	abandoned uint64
	maxQueue  int
}

// ErrFull is returned when the queue has reached its capacity.
var ErrFull = errors.New("waiting room is full")

// New creates a room admitting `ratePerSecond` users per second.
func New(secret string, ratePerSecond float64, tokenTTL time.Duration, maxQueue int) (*Room, error) {
	if len(secret) < 32 {
		return nil, errors.New("admission secret must be at least 32 characters")
	}
	if ratePerSecond <= 0 {
		return nil, errors.New("admission rate must be positive")
	}
	r := &Room{secret: []byte(secret), rate: ratePerSecond, tokenTTL: tokenTTL, idle: 45 * time.Second,
		now: time.Now, byID: map[string]*Ticket{}, maxQueue: maxQueue}
	r.lastTick = r.now()
	return r, nil
}

// Join puts a new visitor at the back of the queue.
func (r *Room) Join() (Status, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.advanceLocked()
	if r.maxQueue > 0 && len(r.queue) >= r.maxQueue {
		return Status{}, ErrFull
	}
	id := randomID()
	t := &Ticket{ID: id, Joined: r.now(), LastSeen: r.now(), seq: r.nextSeq}
	r.nextSeq++
	r.queue = append(r.queue, t)
	r.byID[id] = t
	return r.statusLocked(t), nil
}

// Poll returns the ticket's current position, admitting it if its turn came.
func (r *Room) Poll(id string) (Status, bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.advanceLocked()
	t, ok := r.byID[id]
	if !ok {
		return Status{}, false
	}
	t.LastSeen = r.now()
	return r.statusLocked(t), true
}

// Tick admits people according to the elapsed time. Call it regularly (e.g. every 100 ms).
func (r *Room) Tick() {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.advanceLocked()
}

func (r *Room) advanceLocked() {
	now := r.now()
	elapsed := now.Sub(r.lastTick).Seconds()
	r.lastTick = now
	r.credit += elapsed * r.rate
	if burst := r.rate; r.credit > burst && len(r.queue) == 0 {
		r.credit = burst // don't bank unlimited admissions while the room is empty
	}
	for len(r.queue) > 0 {
		t := r.queue[0]
		if now.Sub(t.LastSeen) > r.idle { // walked away: free the slot without spending credit
			r.queue = r.queue[1:]
			delete(r.byID, t.ID)
			r.abandoned++
			r.headSeq = t.seq + 1
			continue
		}
		if r.credit < 1 {
			break
		}
		r.credit--
		r.queue = r.queue[1:]
		r.headSeq = t.seq + 1
		t.Admitted = true
		t.Token = Sign(r.secret, "q-"+t.ID, now.Add(r.tokenTTL))
		r.admitted++
	}
	// Forget admitted tickets once their token has expired.
	for id, t := range r.byID {
		if t.Admitted && now.Sub(t.LastSeen) > r.tokenTTL {
			delete(r.byID, id)
		}
	}
}

func (r *Room) statusLocked(t *Ticket) Status {
	if t.Admitted {
		return Status{Ticket: t.ID, Admitted: true, Token: t.Token}
	}
	ahead := int(t.seq - r.headSeq) // abandoned tickets ahead are counted until they time out
	if ahead < 0 {
		ahead = 0
	}
	return Status{Ticket: t.ID, Position: ahead + 1, Ahead: ahead, ETA: int(float64(ahead)/r.rate + 0.999)}
}

// Stats returns a snapshot.
func (r *Room) Stats() Stats {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.advanceLocked()
	return Stats{Waiting: len(r.queue), AdmittedTotal: r.admitted, RatePerSecond: r.rate, Abandoned: r.abandoned}
}

// Sign produces `<subject>.<unix-expiry>.<hex hmac-sha256>`; the Python API verifies the same format.
func Sign(secret []byte, subject string, exp time.Time) string {
	msg := fmt.Sprintf("%s.%d", subject, exp.Unix())
	m := hmac.New(sha256.New, secret)
	m.Write([]byte(msg))
	return msg + "." + hex.EncodeToString(m.Sum(nil))
}

// Verify checks a token's signature and expiry in constant time.
func Verify(secret []byte, token string, now time.Time) bool {
	i := strings.LastIndexByte(token, '.')
	if i <= 0 {
		return false
	}
	msg, sig := token[:i], token[i+1:]
	j := strings.LastIndexByte(msg, '.')
	if j <= 0 {
		return false
	}
	exp, err := strconv.ParseInt(msg[j+1:], 10, 64)
	if err != nil || now.Unix() > exp {
		return false
	}
	want, err := hex.DecodeString(sig)
	if err != nil {
		return false
	}
	m := hmac.New(sha256.New, secret)
	m.Write([]byte(msg))
	return hmac.Equal(m.Sum(nil), want)
}

func randomID() string {
	b := make([]byte, 12)
	if _, err := rand.Read(b); err != nil {
		panic(err) // the OS random source never fails on supported platforms
	}
	return hex.EncodeToString(b)
}
