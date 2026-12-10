// Writes dist/_redirects so Netlify proxies the API through the site's own origin.
// Same origin means the session cookie is first-party and no CORS is needed.
//   node scripts/netlify-redirects.mjs https://tatkalrush-api.onrender.com
import { writeFileSync } from "node:fs";

const api = (process.argv[2] || process.env.API_ORIGIN || "").replace(/\/+$/, "");
if (!/^https:\/\/[a-z0-9.-]+$/i.test(api)) {
  console.error("usage: node scripts/netlify-redirects.mjs https://<your-api>.onrender.com");
  process.exit(1);
}
const rules = [
  `/api/*    ${api}/api/:splat    200!`,
  `/queue/*  ${api}/queue/:splat  200!`,
  `/*        /index.html          200`,
];
writeFileSync("dist/_redirects", rules.join("\n") + "\n");
console.log(`dist/_redirects -> ${api}`);
