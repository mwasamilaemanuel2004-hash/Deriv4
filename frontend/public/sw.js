/*
 * MWASA AI service worker.
 *
 * Rules that matter for correctness, not just for "offline works":
 *  - Navigation is network-first, so a deployment is picked up on the next load instead of being masked by a
 *    cached index.html that points at asset hashes which no longer exist.
 *  - Hashed /assets/* files are immutable, so they are cache-first.
 *  - /api/* is never cached and never served from cache: a stale balance or position must never look live.
 *  - The new worker does not take over by itself. The page decides, so a user mid-trade is not yanked into a
 *    reload. SW_VERSION is the single place a release bumps.
 */
const SW_VERSION = "4"; // bump with the caching rules; asset freshness rides on /assets hashes
const STATIC_CACHE = `mwasa-static-v${SW_VERSION}`;
const PAGE_CACHE = `mwasa-pages-v${SW_VERSION}`;
const PRECACHE = [
  "/manifest.webmanifest",
  "/icon-192.png",
  "/icon-512.png",
  "/icon-maskable-192.png",
  "/icon-maskable-512.png",
  "/apple-touch-icon.png",
];

async function precacheShell() {
  const pageCache = await caches.open(PAGE_CACHE);
  await pageCache.addAll(PRECACHE.map((url) => new Request(url, { cache: "reload" })));
  // Cache the shell document and the hashed bundle it references, so the very first offline launch works.
  // Navigation stays network-first, so a newer deployment still wins whenever the network answers.
  const response = await fetch("/index.html", { cache: "reload" });
  if (!response.ok) throw new Error("shell document unavailable");
  await pageCache.put("/index.html", response.clone());
  const html = await response.text();
  const assets = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((match) => match[1]);
  const assetCache = await caches.open(STATIC_CACHE);
  await assetCache.addAll(assets.map((url) => new Request(url, { cache: "reload" })));
}

self.addEventListener("install", (event) => {
  event.waitUntil(precacheShell());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([STATIC_CACHE, PAGE_CACHE]);
      const names = await caches.keys();
      await Promise.all(names.filter((name) => !keep.has(name)).map((name) => caches.delete(name)));
      await self.clients.claim();
    })()
  );
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "SKIP_WAITING") self.skipWaiting();
  if (data.type === "PURGE_CACHES") {
    event.waitUntil(caches.keys().then((names) => Promise.all(names.map((name) => caches.delete(name)))));
  }
  if (data.type === "VERSION" && event.source) {
    event.source.postMessage({ type: "VERSION", version: SW_VERSION });
  }
});

function isApiRequest(url) {
  return url.pathname.startsWith("/api/") || url.pathname === "/api";
}

async function networkFirstPage(request) {
  const cache = await caches.open(PAGE_CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) cache.put("/index.html", response.clone());
    return response;
  } catch (error) {
    const cached = (await cache.match("/index.html")) || (await caches.match("/index.html"));
    if (cached) return cached;
    throw error;
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isApiRequest(url)) return;
  if (url.pathname === "/sw.js") return;
  if (request.headers.has("range")) return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirstPage(request));
    return;
  }

  if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches.open(STATIC_CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        if (cached) return cached;
        const response = await fetch(request);
        if (response.ok) cache.put(request, response.clone());
        return response;
      })
    );
    return;
  }

  event.respondWith(
    caches.open(STATIC_CACHE).then(async (cache) => {
      const cached = await cache.match(request);
      const network = fetch(request)
        .then((response) => {
          if (response.ok && response.type === "basic") cache.put(request, response.clone());
          return response;
        })
        .catch(() => cached);
      return cached || network;
    })
  );
});
