/* Offline shell only. No API response is cached: stale account data on a trading terminal
   is worse than an error message, so network failures are shown, not disguised. */
const SHELL = "mwasa-shell-v2";
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(["/", "/index.html", "/manifest.webmanifest", "/icons/mwasa-ai.svg"])));
  self.skipWaiting();
});
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((key) => key !== SHELL).map((key) => caches.delete(key)))));
  self.clients.claim();
});
self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || new URL(request.url).pathname.startsWith("/api")) return;
  event.respondWith(fetch(request).catch(() => caches.match("/index.html")));
});
