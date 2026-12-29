// Network-first for the app shell and song manifest so updates appear when online;
// cache-first for the barcode reader and the song bundle, whose URLs change with
// their contents. Caching a new bundle evicts the old ones.
const CACHE = "music-app-3";
const SHELL = ["./", "./index.html", "./app.js", "./card.js", "./snippets.json"];
const BUNDLE = /\/snippets\.[0-9a-f]+\.bin$/;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

function isImmutable(url) {
  return url.origin !== self.location.origin || BUNDLE.test(url.pathname);
}

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) {
    const cache = await caches.open(CACHE);
    const url = new URL(request.url);
    if (BUNDLE.test(url.pathname)) {
      for (const key of await cache.keys()) {
        if (BUNDLE.test(new URL(key.url).pathname) && key.url !== request.url) await cache.delete(key);
      }
    }
    await cache.put(request, response.clone());
  }
  return response;
}

async function networkFirst(request) {
  try {
    // A navigation request cannot be re-issued with options, so fetch its URL.
    const response = await fetch(request.url, { cache: "no-cache" });
    if (response.ok) (await caches.open(CACHE)).put(request, response.clone());
    return response;
  } catch (e) {
    const cached = await caches.match(request, { ignoreSearch: true });
    if (cached) return cached;
    throw e;
  }
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  event.respondWith(isImmutable(url) ? cacheFirst(event.request) : networkFirst(event.request));
});
