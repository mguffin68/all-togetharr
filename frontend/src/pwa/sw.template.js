/* Build-generated shell service worker. Placeholders are injected by swPlugin.ts. */
const CACHE_NAME = __CACHE_NAME__;
const PRECACHE_URLS = __PRECACHE_URLS__;
const CACHE_PREFIX = "all-togetharr-shell-";
const PRECACHE_SET = new Set(PRECACHE_URLS);

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_NAME);
      for (const url of PRECACHE_URLS) {
        const res = await fetch(url, { cache: "reload" });
        if (!res.ok) {
          throw new Error(`Failed to precache ${url}: ${res.status}`);
        }
        await cache.put(url, res);
      }
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      );
      await self.clients.claim();
    })(),
  );
});

function isApiPath(pathname) {
  return pathname === "/api" || pathname.startsWith("/api/");
}

function isStaticAsset(pathname) {
  return (
    PRECACHE_SET.has(pathname) ||
    pathname.startsWith("/assets/") ||
    pathname.startsWith("/icons/") ||
    pathname === "/manifest.webmanifest"
  );
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isApiPath(url.pathname)) return;

  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE_NAME);
        try {
          const res = await fetch(request, { cache: "no-cache" });
          const contentType = res.headers.get("content-type") || "";
          if (res.ok && contentType.toLowerCase().includes("text/html")) {
            await cache.put("/index.html", res.clone());
            return res;
          }
          if (res.status >= 500) {
            const fallback = await cache.match("/index.html");
            if (fallback) return fallback;
          }
          return res;
        } catch (err) {
          const fallback = await cache.match("/index.html");
          if (fallback) return fallback;
          throw err;
        }
      })(),
    );
    return;
  }

  if (isStaticAsset(url.pathname)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE_NAME);
        const cached = await cache.match(request);
        if (cached) return cached;
        const res = await fetch(request);
        if (res.ok && res.type === "basic") {
          await cache.put(request, res.clone());
        }
        return res;
      })(),
    );
  }
});
