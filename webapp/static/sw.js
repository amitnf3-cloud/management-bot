/* שומר את דפי האפליקציה בטלפון, כדי שתיפתח גם בלי קליטה.
   בקשות נתונים (/api) לא נשמרות כאן: התור שלהן מנוהל באפליקציה עצמה. */
"use strict";

const CACHE = "signoff-v11";
const SHELL = [
  "/",
  "/app.css?v=11",
  "/desk.js?v=11",
  "/fonts/heebo-hebrew.woff2",
  "/fonts/heebo-latin.woff2",
  "/app.js?v=11",
  "/manifest.webmanifest",
  "/icon.svg",
  "/icon-192.png",
  "/icon-512.png",
  "/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) {
    return;
  }

  // דף האפליקציה: קודם רשת (כדי לקבל עדכונים), ובלי רשת מהשמור.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put("/", copy));
          return res;
        })
        .catch(() => caches.match("/"))
    );
    return;
  }

  // קבצים: מהשמור מיד, ומתעדכן ברקע.
  event.respondWith(
    caches.match(req).then((cached) => {
      const network = fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copy));
          }
          return res;
        })
        .catch(() => cached);
      return cached || network;
    })
  );
});
