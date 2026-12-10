package ratelimit

import (
	"testing"
	"time"
)

func TestBurstThenRefill(t *testing.T) {
	l := New(60, 3, 10) // 1/s, burst 3
	now := time.Unix(0, 0)
	l.now = func() time.Time { return now }
	for i := 0; i < 3; i++ {
		if !l.Allow("ip") {
			t.Fatalf("burst request %d refused", i)
		}
	}
	if l.Allow("ip") {
		t.Fatal("4th request allowed without refill")
	}
	now = now.Add(time.Second)
	if !l.Allow("ip") {
		t.Fatal("refill did not happen")
	}
	if !l.Allow("other") {
		t.Fatal("keys must be independent")
	}
}

func TestMemoryIsBounded(t *testing.T) {
	l := New(60, 1, 100)
	for i := 0; i < 10_000; i++ {
		l.Allow(string(rune(i)))
	}
	if len(l.buckets) > 100 {
		t.Fatalf("%d buckets kept", len(l.buckets))
	}
}
