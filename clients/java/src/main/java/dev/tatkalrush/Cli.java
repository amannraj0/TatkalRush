package dev.tatkalrush;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * Command-line client.
 *
 * <pre>
 *   tatkal search RNC NDLS 2026-12-12
 *   tatkal pnr 4821930576
 *   tatkal stations ranchi
 * </pre>
 * Set TATKAL_URL to choose the server (default http://localhost:8080).
 */
public final class Cli {
    public static void main(String[] args) {
        String url = System.getenv().getOrDefault("TATKAL_URL", "http://localhost:8080");
        if (args.length == 0) {
            usage();
            return;
        }
        TatkalClient c = new TatkalClient(url);
        try {
            switch (args[0]) {
                case "search" -> search(c, args);
                case "pnr" -> pnr(c, args);
                case "stations" -> {
                    for (Object o : c.stations(args.length > 1 ? args[1] : "")) {
                        Map<String, Object> s = TatkalClient.obj(o);
                        System.out.printf("%-6s %s, %s%n", s.get("code"), s.get("name"), s.get("state"));
                    }
                }
                default -> usage();
            }
        } catch (TatkalClient.ApiException e) {
            System.err.println("Error (" + e.code + "): " + e.getMessage());
            System.exit(1);
        }
    }

    private static void search(TatkalClient c, String[] a) {
        if (a.length < 4) { usage(); return; }
        Map<String, Object> res = c.search(a[1], a[2], LocalDate.parse(a[3]));
        List<Object> trains = TatkalClient.list(res.get("trains"));
        if (trains.isEmpty()) System.out.println("No trains on this route that day.");
        for (Object o : trains) {
            Map<String, Object> t = TatkalClient.obj(o);
            Map<String, Object> from = TatkalClient.obj(t.get("from"));
            Map<String, Object> to = TatkalClient.obj(t.get("to"));
            System.out.printf("%s %-32s %s -> %s  (%s km)%n", t.get("number"), t.get("name"),
                    hhmm(from.get("time")), hhmm(to.get("time")), t.get("distance_km"));
            for (Object ao : TatkalClient.list(t.get("availability"))) {
                Map<String, Object> av = TatkalClient.obj(ao);
                Map<String, Object> fare = TatkalClient.obj(av.get("fare"));
                System.out.printf("    %-3s %-2s  %-16s  Rs %,.0f%n", av.get("class"), av.get("quota"), av.get("status"),
                        ((Number) fare.get("total")).doubleValue() / 100);
            }
        }
    }

    private static void pnr(TatkalClient c, String[] a) {
        if (a.length < 2) { usage(); return; }
        Map<String, Object> b = c.pnr(a[1]);
        Map<String, Object> train = TatkalClient.obj(b.get("train"));
        System.out.printf("PNR %s  %s  %s %s  %s%n", b.get("pnr"), b.get("status"), train.get("number"), train.get("name"),
                b.get("journey_date"));
        for (Object po : TatkalClient.list(b.get("passengers"))) {
            Map<String, Object> p = TatkalClient.obj(po);
            String where = "CNF".equals(p.get("status")) ? p.get("coach") + "/" + p.get("berth_no") + " " + p.get("berth")
                    : "WL " + p.get("wl_number");
            System.out.printf("  %s  %-8s %s%n", p.get("position"), p.get("status"), where);
        }
    }

    private static String hhmm(Object iso) {
        String s = String.valueOf(iso);
        int t = s.indexOf('T');
        return t > 0 ? s.substring(t + 1, t + 6) : s;
    }

    private static void usage() {
        System.out.println("usage: tatkal search FROM TO YYYY-MM-DD | pnr PNR | stations [QUERY]");
    }
}
