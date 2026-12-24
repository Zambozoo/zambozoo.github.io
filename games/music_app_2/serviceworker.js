// Network-first for the app shell so updates appear when online; cache-first for
// the decoder model and onnxruntime files, which are large and versioned by URL.
// Same-origin responses get cross-origin isolation headers, which the static host
// cannot send, so onnxruntime can use SharedArrayBuffer threads.
const CACHE = "music-app-2";
const SHELL = ["./", "./index.html", "./app.js", "./cqr.js", "./snac.js"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

function isImmutable(url) {
  return url.origin !== self.location.origin || url.pathname.includes("/models/");
}

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok) (await caches.open(CACHE)).put(request, response.clone());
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

function isolate(response) {
  const headers = new Headers(response.headers);
  headers.set("Cross-Origin-Opener-Policy", "same-origin");
  headers.set("Cross-Origin-Embedder-Policy", "require-corp");
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  const sameOrigin = url.origin === self.location.origin;
  const response = isImmutable(url) ? cacheFirst(event.request) : networkFirst(event.request);
  event.respondWith(sameOrigin ? response.then(isolate) : response);
});
