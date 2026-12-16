/* Mickey service worker: keeps the page shell for offline use.
   Park data (/api/...) is never cached here, so waits never look live when old. */

const VERSION = "mickey-v28";
const SHELL = [
  "/",
  "/static/app.css?v=28",
  "/static/app.js?v=28",
  "/static/theme.js?v=28",
  "/static/zoom.js?v=28",
  "/static/fireworks.svg?v=28",
  "/static/fonts/waltograph.ttf",
  "/static/icons/icon-32.png",
  "/static/icons/icon-180.png",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-maskable-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(VERSION);
      await Promise.all(
        SHELL.map((url) => cache.add(new Request(url, { cache: "reload" })).catch(() => null))
      );
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((key) => key !== VERSION).map((key) => caches.delete(key)));
      await self.clients.claim();
    })()
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Live data always goes to the network.
  if (url.pathname.startsWith("/api/")) return;

  // Pages: network first, so a new deploy shows at once; fall back to the shell offline.
  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const fresh = await fetch(request);
          // Only a real app page replaces the shell. A lock page must never be
          // saved as the app, or it would open offline without the pass.
          if (fresh && fresh.ok && new URL(fresh.url).pathname === "/") {
            const cache = await caches.open(VERSION);
            cache.put("/", fresh.clone());
          }
          return fresh;
        } catch {
          // Only the app page may open from cache offline. /lock must stay locked.
          if (url.pathname === "/") {
            const cached = await caches.match("/");
            if (cached) return cached;
          }
          return Response.error();
        }
      })()
    );
    return;
  }

  // Static files: cache first, refresh in the background.
  event.respondWith(
    (async () => {
      const cached = await caches.match(request);
      if (cached) {
        fetch(request)
          .then((fresh) => {
            if (fresh && fresh.ok) caches.open(VERSION).then((cache) => cache.put(request, fresh));
          })
          .catch(() => null);
        return cached;
      }
      try {
        const fresh = await fetch(request);
        if (fresh && fresh.ok) {
          const cache = await caches.open(VERSION);
          cache.put(request, fresh.clone());
        }
        return fresh;
      } catch {
        // A missing static file must not come back as the app page.
        return Response.error();
      }
    })()
  );
});
