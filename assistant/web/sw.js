/* NEMESIS PWA Service Worker
 *
 * Strategy:
 * - Cache-first: App shell (HTML/CSS/JS) for offline UI
 * - Network-first: API calls (brain, commands) with offline fallback
 * - Runtime: Chat history stored locally
 *
 * Features work offline:
 * - Launch the app and view chat history
 * - Send text messages (uses last known brain state or offline fallback)
 * - View quick chips and settings
 * - Basic UI interaction
 *
 * Features require network:
 * - AI brain responses (streaming or non-streaming)
 * - Voice input (STT)
 * - Text-to-speech (TTS)
 * - Real-time wake word detection
 */

const CACHE_NAME = "nemesis-pwa-v2";
const PRECACHE_FILES = [
  "/",
  "/index.html",
  "/style.css",
  "/app.js",
  "manifest.json",
];

self.addEventListener("install", (event) => {
  // Skip waiting so the service worker becomes active immediately
  self.skipWaiting();

  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      // Add all essential files to the cache
      return cache.addAll(PRECACHE_FILES);
    })
  );
});

self.addEventListener("activate", (event) => {
  // Claim all clients immediately so the SW controls the page right away
  self.clients.claim();

  // Clean up old caches that aren't the current version
  event.waitUntil(
    caches.keys().then((keyList) => {
      return Promise.all(
        keyList.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    })
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);

  // Only cache same-origin requests for the app shell
  const isSameOrigin = url.origin === self.location.origin;
  const isAppShell = url.pathname === "/" || url.pathname === "/index.html";

  if (isAppShell && isSameOrigin) {
    // Cache-first for the app shell
    event.respondWith(
      caches.match(event.request).then((cachedResponse) => {
        if (cachedResponse) {
          return cachedResponse;
        }
        // Fallback to network and cache the result
        return fetch(event.request).then((networkResponse) => {
          // Don't cache non-200 responses or non-GET requests
          if (networkResponse.ok && event.request.method === "GET") {
            const responseToClone = networkResponse.clone();
            caches.open(CACHE_NAME).then((cache) => {
              cache.put(event.request, responseToClone);
            });
          }
          return networkResponse;
        });
      })
    );
  } else if (url.pathname.startsWith("/api/") && isSameOrigin) {
    // Network-first for API calls with offline fallback
    event.respondWith(
      fetch(event.request).then((networkResponse) => {
        // Successful network response - clone and cache for future
        const responseToClone = networkResponse.clone();
        const responseCopy = networkResponse.clone();

        // Cache API responses for potential offline use
        event.waitUntil(
          caches.open(CACHE_NAME).then((cache) => {
            // Don't cache error responses
            if (networkResponse.ok) {
              cache.put(event.request, responseToClone);
            }
          })
        );

        return networkResponse;
      }).catch(() => {
        // Network failed - return offline fallback
        if (url.pathname === "/api/events") {
          // For SSE stream, return keepalive with offline status
          return new Response(
            "event: message\ndata: {\"type\": \"status\", \"status\": \"🤖 brain: offline — local commands only\"}\n\n",
            { headers: { "Content-Type": "text/event-stream" } }
          );
        }

        if (url.pathname === "/api/chat") {
          // POST /api chat - return method not allowed offline
          return new Response("Offline mode: brain unavailable. Local commands still work.", {
            status: 503,
            statusText: "Brain offline",
          });
        }

        if (url.pathname === "/api/state") {
          return new Response(
            JSON.stringify({ state: "idle", brain: "offline", mic: false }),
            { headers: { "Content-Type": "application/json" } }
          );
        }

        // Generic offline response
        return new Response(
          "NEMESIS is offline — brain is unavailable. Local commands still work.",
          { status: 503, statusText: "Offline" }
        );
      })
    );
  }
  // For all other requests (css, js, images), use cache-first
  else if (isSameOrigin) {
    event.respondWith(
      caches.match(event.request).then((cachedResponse) => {
        if (cachedResponse) {
          return cachedResponse;
        }
        return fetch(event.request);
      })
    );
  }
  // For cross-origin requests, just fetch
});