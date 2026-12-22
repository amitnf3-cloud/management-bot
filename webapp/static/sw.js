/* שומר את דפי האפליקציה בטלפון, כדי שתיפתח גם בלי קליטה.
   בקשות נתונים (/api) לא נשמרות כאן: התור שלהן מנוהל באפליקציה עצמה. */
"use strict";

const CACHE = "signoff-v16";
const SHELL = [
  "/",
  "/app.css?v=16",
  "/desk.js?v=16",
  "/fonts/heebo-hebrew.woff2",
  "/fonts/heebo-latin.woff2",
  "/app.js?v=16",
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
  // רק דף תקין נשמר. שגיאה מהשרת (למשל 502 בשניות שהוא עולה מחדש אחרי עדכון גרסה)
  // לא מחליפה את הדף השמור, ובמקומה נפתח הדף השמור.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put("/", copy));
            return res;
          }
          return caches.match("/").then((cached) => cached || res);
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
