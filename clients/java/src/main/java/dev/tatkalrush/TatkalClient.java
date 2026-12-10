package dev.tatkalrush;

import java.io.IOException;
import java.net.CookieManager;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Java client for the TatkalRush API.
 *
 * <p>Keeps the session cookie, sends the anti-forgery header the API requires,
 * and gives every booking a fresh Idempotency-Key that is reused on retries, so
 * a timeout followed by a retry can never book twice.
 */
public final class TatkalClient {
    private final String base;
    private final HttpClient http;
    private final int maxAttempts;

    public TatkalClient(String baseUrl) { this(baseUrl, 4); }

    public TatkalClient(String baseUrl, int maxAttempts) {
        this.base = baseUrl.replaceAll("/+$", "");
        this.maxAttempts = maxAttempts;
        this.http = HttpClient.newBuilder().cookieHandler(new CookieManager())
                .connectTimeout(Duration.ofSeconds(10)).build();
    }

    /** Thrown for API errors, carrying the API's error code and message. */
    public static final class ApiException extends RuntimeException {
        private static final long serialVersionUID = 1L;
        public final int status;
        public final String code;

        ApiException(int status, String code, String message) {
            super(message);
            this.status = status;
            this.code = code;
        }
    }

    public Map<String, Object> guestLogin() { return obj(send("POST", "/api/auth/guest", null, null)); }

    public Map<String, Object> login(String email, String password) {
        return obj(send("POST", "/api/auth/login", Map.of("email", email, "password", password), null));
    }

    public List<Object> stations(String query) {
        return list(send("GET", "/api/stations?q=" + enc(query), null, null));
    }

    public Map<String, Object> search(String from, String to, LocalDate date) {
        return obj(send("GET", "/api/search?from=" + enc(from) + "&to=" + enc(to) + "&date=" + date, null, null));
    }

    public Map<String, Object> pnr(String pnr) { return obj(send("GET", "/api/pnr/" + enc(pnr), null, null)); }

    /** Holds seats. Retries are safe: the same idempotency key is sent each time. */
    public Map<String, Object> book(long runId, String from, String to, String cls, String quota,
                                   List<Map<String, Object>> passengers) {
        Map<String, Object> body = Map.of("run_id", runId, "from_code", from, "to_code", to, "class", cls,
                "quota", quota, "passengers", passengers);
        return obj(send("POST", "/api/bookings", body, UUID.randomUUID().toString()));
    }

    public List<Object> myBookings() { return list(send("GET", "/api/bookings", null, null)); }

    private Object send(String method, String path, Object body, String idempotencyKey) {
        long backoff = 200;
        for (int attempt = 1; ; attempt++) {
            HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(base + path)).timeout(Duration.ofSeconds(30))
                    .header("Accept", "application/json").header("X-Requested-With", "tatkalrush");
            if (idempotencyKey != null) b.header("Idempotency-Key", idempotencyKey);
            if (body != null) {
                b.header("Content-Type", "application/json")
                        .method(method, HttpRequest.BodyPublishers.ofString(Json.write(body)));
            } else {
                b.method(method, HttpRequest.BodyPublishers.noBody());
            }
            try {
                HttpResponse<String> r = http.send(b.build(), HttpResponse.BodyHandlers.ofString());
                boolean retryable = r.statusCode() == 429 || r.statusCode() == 502 || r.statusCode() == 503;
                if (retryable && attempt < maxAttempts) {
                    sleep(backoff);
                    backoff *= 2;
                    continue;
                }
                Object parsed = r.body().isEmpty() ? null : Json.parse(r.body());
                if (r.statusCode() >= 400) {
                    Map<String, Object> err = parsed instanceof Map<?, ?> ? obj(obj(parsed).get("error")) : Map.of();
                    throw new ApiException(r.statusCode(), String.valueOf(err.getOrDefault("code", "http_" + r.statusCode())),
                            String.valueOf(err.getOrDefault("message", "Request failed")));
                }
                return parsed;
            } catch (IOException e) {
                if (attempt >= maxAttempts) throw new ApiException(0, "network", e.getMessage());
                sleep(backoff);
                backoff *= 2;
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new ApiException(0, "interrupted", "interrupted");
            }
        }
    }

    private static void sleep(long ms) {
        try {
            Thread.sleep(ms + (long) (Math.random() * ms));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> obj(Object o) { return o == null ? Map.of() : (Map<String, Object>) o; }

    @SuppressWarnings("unchecked")
    static List<Object> list(Object o) { return o == null ? List.of() : (List<Object>) o; }

    private static String enc(String s) { return URLEncoder.encode(s, StandardCharsets.UTF_8); }
}
