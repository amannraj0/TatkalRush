# TatkalRush Java client and CLI

A small SDK and command-line tool for the TatkalRush API, using only the JDK (`java.net.http`, no Maven dependencies). Requires Java 17+.

```bash
./build.sh                                   # compile with -Werror, run tests, build build/tatkal-cli.jar
export TATKAL_URL=https://tatkalrushh.netlify.app
java -jar build/tatkal-cli.jar stations ranchi
java -jar build/tatkal-cli.jar search RNC NDLS 2026-12-12
java -jar build/tatkal-cli.jar pnr 2302450591
```

As a library:

```java
var api = new TatkalClient("https://tatkalrushh.netlify.app");
api.guestLogin();
var trains = api.search("RNC", "NDLS", LocalDate.now().plusDays(1));
```

The client keeps the session cookie, sends the anti-CSRF header and an `Idempotency-Key` on bookings, and retries transient failures (connection errors, 429, 502 and 503) with backoff, so a retried booking can never be created twice.
