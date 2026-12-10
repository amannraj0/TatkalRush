// Fails the build if anything that looks private ended up in the shipped bundle.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const dir = process.argv[2] ?? "dist";
const rules = [
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----/, "private key"],
  [/scrypt\$\d+\$\d+\$/, "password hash"],
  [/sourceMappingURL=/, "source map reference"],
  [/PAYMENT_WEBHOOK_SECRET|ADMISSION_SECRET|DATABASE_URL/, "server environment variable name"],
  [/AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}|sk-[A-Za-z0-9]{20,}/, "API token"],
  [/\b(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b/, "private IP address"],
];
let failed = false;
const walk = (d) => readdirSync(d).flatMap((f) => (statSync(join(d, f)).isDirectory() ? walk(join(d, f)) : [join(d, f)]));
for (const file of walk(dir)) {
  if (file.endsWith(".map")) { console.error(`source map shipped: ${file}`); failed = true; continue; }
  if (/\.(woff2?|png|ico|wasm|zip|whl)$/.test(file) || file.includes("/pyodide/")) continue;
  const text = readFileSync(file, "utf8");
  for (const [re, what] of rules) if (re.test(text)) { console.error(`${what} found in ${file}`); failed = true; }
}
if (failed) process.exit(1);
console.log("bundle check passed: no secrets, keys, hashes, private IPs or source maps");
