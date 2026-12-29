/*
 * Verifies the deployed header and MIME contract against a URL.
 *
 *   node e2e/check-headers.mjs https://host
 *
 * Exits non-zero on the first violation so CI fails loudly. Covers the regression where a location-level
 * add_header silently dropped the server-level security headers from /sw.js and the manifest.
 */
const base = (process.argv[2] ?? "").replace(/\/$/, "");
if (!base) {
  console.error("usage: node e2e/check-headers.mjs <base-url>");
  process.exit(2);
}

const REQUIRED_HEADERS = [
  "content-security-policy",
  "x-content-type-options",
  "referrer-policy",
  "x-frame-options",
  "permissions-policy",
];

const EXPECTED = [
  { path: "/", type: "text/html", cacheIncludes: null, required: REQUIRED_HEADERS },
  { path: "/sw.js", type: "application/javascript", cacheIncludes: "no-cache", required: REQUIRED_HEADERS },
  {
    path: "/manifest.webmanifest",
    type: "application/manifest+json",
    cacheIncludes: "max-age",
    required: REQUIRED_HEADERS,
  },
  { path: "/icon-192.png", type: "image/png", cacheIncludes: null, required: REQUIRED_HEADERS },
  { path: "/icon-512.png", type: "image/png", cacheIncludes: null, required: REQUIRED_HEADERS },
  { path: "/icon-maskable-192.png", type: "image/png", cacheIncludes: null, required: REQUIRED_HEADERS },
  { path: "/icon-maskable-512.png", type: "image/png", cacheIncludes: null, required: REQUIRED_HEADERS },
  { path: "/apple-touch-icon.png", type: "image/png", cacheIncludes: null, required: REQUIRED_HEADERS },
];

const problems = [];
for (const expectation of EXPECTED) {
  const response = await fetch(base + expectation.path, { redirect: "follow" });
  const headers = response.headers;
  if (!response.ok) problems.push(`${expectation.path}: HTTP ${response.status}`);
  const type = (headers.get("content-type") ?? "").split(";")[0].trim();
  if (type !== expectation.type) problems.push(`${expectation.path}: content-type ${type} != ${expectation.type}`);
  for (const header of expectation.required) {
    if (!headers.get(header)) problems.push(`${expectation.path}: missing ${header}`);
  }
  const cache = headers.get("cache-control") ?? "";
  if (expectation.cacheIncludes && !cache.includes(expectation.cacheIncludes)) {
    problems.push(`${expectation.path}: cache-control "${cache}" lacks "${expectation.cacheIncludes}"`);
  }
}

// A service worker must be fetchable with root scope and must never be cached as immutable.
const sw = await fetch(`${base}/sw.js`);
if (!sw.headers.get("service-worker-allowed")) problems.push("/sw.js: missing Service-Worker-Allowed");

// The API must not be publicly cacheable; an unauthenticated call answering 200 would be a worse problem.
const api = await fetch(`${base}/api/trades`);
if (api.status === 200) problems.push("/api/trades: answered 200 without a session");
const apiCache = api.headers.get("cache-control") ?? "";
if (/max-age=[1-9]/.test(apiCache)) problems.push(`/api/trades: cacheable response (${apiCache})`);

if (problems.length) {
  console.error(`header/MIME check failed against ${base}`);
  for (const problem of problems) console.error(` - ${problem}`);
  process.exit(1);
}
console.log(`headers ok for ${EXPECTED.length} paths + sw/api contract against ${base}`);
