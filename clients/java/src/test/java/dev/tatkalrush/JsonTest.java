package dev.tatkalrush;

import java.util.List;
import java.util.Map;

/** Dependency-free tests (run with plain `java`), so the build needs nothing but the JDK. */
public final class JsonTest {
    private static int failures = 0;

    public static void main(String[] args) {
        roundTrip();
        parsesNestedApiResponse();
        rejectsMalformedInput();
        escapesControlCharacters();
        if (failures > 0) {
            System.err.println(failures + " test(s) failed");
            System.exit(1);
        }
        System.out.println("All Java tests passed");
    }

    static void roundTrip() {
        Map<String, Object> m = Map.of("name", "Aman \"AR\" Raj", "age", 21L, "ok", true);
        Map<?, ?> back = (Map<?, ?>) Json.parse(Json.write(m));
        check(back.equals(m), "round trip " + back);
    }

    static void parsesNestedApiResponse() {
        String s = "{\"trains\":[{\"number\":\"90401\",\"availability\":[{\"class\":\"3A\",\"free\":12,"
                + "\"fare\":{\"total\":245000}}]}],\"date\":\"2026-12-12\"}";
        Map<String, Object> m = TatkalClient.obj(Json.parse(s));
        List<Object> trains = TatkalClient.list(m.get("trains"));
        Map<String, Object> av = TatkalClient.obj(TatkalClient.list(TatkalClient.obj(trains.get(0)).get("availability")).get(0));
        check("3A".equals(av.get("class")) && Long.valueOf(12).equals(av.get("free")), "nested values");
        check(Long.valueOf(245000).equals(TatkalClient.obj(av.get("fare")).get("total")), "fare");
    }

    static void rejectsMalformedInput() {
        for (String bad : new String[]{"{", "[1,]", "{\"a\" 1}", "\"unterminated", "tru", "{} x"}) {
            try {
                Json.parse(bad);
                check(false, "accepted malformed " + bad);
            } catch (IllegalArgumentException | StringIndexOutOfBoundsException expected) {
                // good
            }
        }
    }

    static void escapesControlCharacters() {
        String out = Json.write(Map.of("s", "line1\nline2\u0001"));
        check(out.equals("{\"s\":\"line1\\nline2\\u0001\"}"), "escape " + out);
    }

    private static void check(boolean ok, String what) {
        if (!ok) {
            failures++;
            System.err.println("FAIL: " + what);
        }
    }
}
