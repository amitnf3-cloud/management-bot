/* מערכת החתמות: החתמת חיילים מהטלפון, גם בלי קליטה.
   כל פעולה נשמרת קודם בטלפון (תור), מוצגת מיד, ונשלחת לשרת לבד כשיש רשת. */
"use strict";

const APP_VERSION = "0.15.1";
const SYNC_EVERY_MS = 15000;
// כל המכשירים רואים פעולות של מכשירים אחרים תוך 20 שניות. הנתונים קטנים, והעומס על השרת זניח.
const SNAPSHOT_EVERY_MS = 20000;

const $ = (id) => document.getElementById(id);

/* ---------- בניית רכיבים בלי innerHTML (שמות מגיעים מהשרת) ---------- */
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "text") el.textContent = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const ICONS = {
  back: ["M9 6l6 6-6 6"],
  chev: ["M15 6l-6 6 6 6"],
  search: ["M20 20l-3.5-3.5", "C11,11,7"],
  plus: ["M12 5v14M5 12h14"],
  minus: ["M5 12h14"],
  check: ["M5 12.5l4.5 4.5L19 7.5"],
  undo: ["M9 14L4 9l5-5", "M4 9h11a5 5 0 0 1 0 10h-3"],
  down: ["M12 4v12M6 10l6 6 6-6", "M4 20h16"],
  wifiOff: ["M2 8.5a15 15 0 0 1 20 0M5 12a10 10 0 0 1 14 0M8.5 15.5a5 5 0 0 1 7 0", "M3 3l18 18"],
  wifi: ["M2 8.5a15 15 0 0 1 20 0M5 12a10 10 0 0 1 14 0M8.5 15.5a5 5 0 0 1 7 0", "M12 19v.5"],
  info: ["C12,12,9", "M12 11v6M12 7.5v.5"],
  warn: ["M12 3l10 18H2z", "M12 10v5M12 18v.5"],
  chart: ["M5 20V10M12 20V4M19 20v-7"],
  people: ["C9,8,3.5", "C17,9,2.5", "M3 20c0-3.5 2.7-5.5 6-5.5s6 2 6 5.5M15 14.5c3 0 6 1.5 6 5"],
  box: ["M3 8l9-5 9 5v12H3z", "M3 8h18M9 20v-6h6v6"],
  home: ["M3 11l9-8 9 8", "M5 9.5V21h14V9.5", "M10 21v-6h4v6"],
  up: ["M12 20V8M6 14l6-6 6 6", "M4 4h16"],
  person: ["C12,8,4", "M4 21c0-4 4-6 8-6s8 2 8 6"],
  file: ["M6 3h9l4 4v14H6z", "M14 3v5h5", "M9 13h6M9 17h6"],
  menu: ["M4 6h16M4 12h16M4 18h16"],
  x: ["M6 6l12 12M18 6L6 18"],
  key: ["C8,15,4", "M11 12l9-9M17 6l3 3M15 8l2 2"],
  chat: ["M4 5h16v11H10l-6 4z", "M8 9.5h8M8 12.5h5"],
  copy: ["M9 9h11v11H9z", "M5 15H4V4h11v1"],
};
function icon(name, size = 22, cls = "") {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2.3");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  if (cls) svg.setAttribute("class", cls);
  for (const d of ICONS[name] || []) {
    let el;
    if (d.startsWith("C")) {
      const [cx, cy, r] = d.slice(1).split(",");
      el = document.createElementNS(SVG_NS, "circle");
      el.setAttribute("cx", cx); el.setAttribute("cy", cy); el.setAttribute("r", r);
    } else {
      el = document.createElementNS(SVG_NS, "path");
      el.setAttribute("d", d);
    }
    svg.append(el);
  }
  return svg;
}

/* ---------- אחסון בטלפון (IndexedDB): תור פעולות ותמונת מצב ---------- */
const db = (() => {
  let p = null;
  function open() {
    if (!p) {
      p = new Promise((resolve, reject) => {
        const req = indexedDB.open("signoff", 2);
        req.onupgradeneeded = () => {
          const d = req.result;
          if (d.objectStoreNames.contains("outbox")) d.deleteObjectStore("outbox"); // תור הבדיקה של שלב 1
          if (!d.objectStoreNames.contains("ops")) d.createObjectStore("ops", { keyPath: "client_op_id" });
          if (!d.objectStoreNames.contains("kv")) d.createObjectStore("kv");
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
    }
    return p;
  }
  async function run(store, mode, fn) {
    const d = await open();
    return new Promise((resolve, reject) => {
      const t = d.transaction(store, mode);
      const r = fn(t.objectStore(store));
      t.oncomplete = () => resolve(r && "result" in r ? r.result : undefined);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error);
    });
  }
  return {
    putOp: (op) => run("ops", "readwrite", (s) => s.put(op)),
    delOp: (id) => run("ops", "readwrite", (s) => s.delete(id)),
    allOps: () => run("ops", "readonly", (s) => s.getAll()),
    clearOps: () => run("ops", "readwrite", (s) => s.clear()),
    get: (k) => run("kv", "readonly", (s) => s.get(k)),
    set: (k, v) => run("kv", "readwrite", (s) => s.put(v, k)),
    del: (k) => run("kv", "readwrite", (s) => s.delete(k)),
  };
})();

function newId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

/* ---------- פנייה לשרת ---------- */
class Offline extends Error {}

async function api(path, body) {
  let res;
  try {
    res = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch (e) {
    throw new Offline();
  }
  const data = await res.json().catch(() => ({}));
  return { status: res.status, data };
}

/* ---------- מצב ---------- */
const state = {
  user: null,
  snap: null,         // תמונת מצב מהשרת (נשמרת בטלפון)
  ops: [],            // התור המקומי
  syncing: false,
  stack: [],          // מסכים פתוחים
  basket: null,       // { soldierId, items: Map(id -> qty), kits: Set }
  sig: null,          // מצב מסך החתימה
  bat: null,          // רישום מול הגדוד שבעריכה
  users: null,        // רשימת משתמשים (נטענת רק במסך המשתמשים, לא נשמרת בטלפון)
};

function cachedUser() {
  try { return JSON.parse(localStorage.getItem("user") || "null"); } catch (e) { return null; }
}
function saveUser(u) {
  try { u ? localStorage.setItem("user", JSON.stringify(u)) : localStorage.removeItem("user"); } catch (e) { /* מצב פרטי */ }
}

function showView(view) {
  for (const v of ["loading", "login", "main"]) $("view-" + v).hidden = v !== view;
}

let toastTimer = null;
function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3500);
}

/* ---------- נתונים נגזרים ---------- */
const soldierById = (id) => state.snap && state.snap.soldiers.find((s) => s.id === id);
/* גם חייל שהוסר מהמערכת ונשאר לו חוסר פתוח (מסומן removed). רק לכרטיס, לדוח החוסרים ולסגירת חוסר:
   אי אפשר להחתים אותו או לזכות אותו. */
const anySoldierById = (id) => soldierById(id) || (state.snap && (state.snap.former_soldiers || []).find((s) => s.id === id));
const itemById = (id) => state.snap && state.snap.items.find((i) => i.id === id);
const platoonName = (id) => {
  const p = state.snap && state.snap.platoons.find((x) => x.id === id);
  return p ? p.name : "";
};
const shortPlatoon = (name) => name.replace(/^מחלקה\s*/, "מח׳ ");

/* חלון אישור בתוך האפליקציה, במקום חלון הדפדפן: אומר בדיוק מה ייעשה.
   הכפתור הבטוח (חזרה) מקבל את המיקוד, כך ש־Enter בטעות לא מאשר. */
function askConfirm(o) {
  return new Promise((resolve) => {
    const prev = document.activeElement;
    let wrap = null;
    const key = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); } };
    const done = (v) => {
      if (!wrap) return;
      wrap.remove(); wrap = null;
      document.removeEventListener("keydown", key, true);
      try { if (prev && prev.focus) prev.focus(); } catch (e) { /* */ }
      resolve(v);
    };
    const cancelBtn = h("button", { type: "button", class: "btn btn-ghost btn-xl", onclick: () => done(false) }, o.cancel || "חזרה בלי שינוי");
    const panel = h("div", { class: "dialog", role: "alertdialog", "aria-modal": "true", "aria-labelledby": "dlg-title" },
      h("h2", { id: "dlg-title", class: "dialog-title" }, o.title),
      o.text ? h("p", { class: "muted-dark" }, o.text) : null,
      o.lines && o.lines.length ? h("ul", { class: "list dialog-list" }, o.lines.map((l) =>
        h("li", { class: "row row-tight" }, h("span", { class: "row-title grow" }, l.name), l.qty ? h("b", { class: "qty" }, String(l.qty)) : null))) : null,
      o.note ? h("p", { class: "note note-warn" }, icon("warn", 18), h("span", null, o.note)) : null,
      h("div", { class: "dialog-actions" },
        h("button", { type: "button", class: "btn btn-xl " + (o.danger ? "btn-danger-solid" : "btn-primary"), onclick: () => done(true) }, o.ok || "אישור"),
        cancelBtn));
    wrap = h("div", { class: "dialog-wrap", onclick: (e) => { if (e.target === wrap) done(false); } }, panel);
    document.addEventListener("keydown", key, true);
    $("app").appendChild(wrap);
    cancelBtn.focus();
  });
}

function itemLines(items) {
  return (items || []).map((it) => { const x = itemById(it.id); return { name: x ? x.name : "פריט", qty: it.qty }; });
}

function initials(name) {
  const parts = name.trim().split(/\s+/);
  return (parts[0] || "").charAt(0) + (parts[1] || "").charAt(0);
}

/* פעולות מקומיות שעוד לא משתקפות בתמונת המצב מהשרת */
function overlayOps() {
  const fetchedAt = (state.snap && state.snap.fetched_at) || 0;
  return state.ops.filter((o) => o.status === "pending" || ((o.status === "saved" || o.status === "duplicate") && (o.synced_at || 0) > fetchedAt));
}

function holdingsOf(soldierId) {
  const base = Object.assign({}, (state.snap && state.snap.holdings[String(soldierId)]) || {});
  const opsById = new Map(state.ops.map((o) => [o.client_op_id, o]));
  for (const op of overlayOps()) {
    if (op.type === "issue" && op.soldier_id === soldierId) {
      for (const it of op.items) base[it.id] = (base[it.id] || 0) + it.qty;
    } else if (op.type === "void") {
      const target = opsById.get(op.target_client_op_id);
      if (target && target.soldier_id === soldierId && target.items) {
        for (const it of target.items) base[it.id] = Math.max(0, (base[it.id] || 0) - it.qty);
      }
    } else if (op.type === "soldier_op" && op.soldier_id === soldierId && op.kind !== "found") {
      for (const it of op.items) base[it.id] = Math.max(0, (base[it.id] || 0) - it.qty);
    } else if (op.type === "soldier_op_void") {
      const t = soldierOpById(op.target_client_op_id);
      if (t && t.soldier_id === soldierId && t.kind !== "found") for (const it of t.items) base[it.id] = (base[it.id] || 0) + it.qty;
    }
  }
  const out = [];
  for (const [id, qty] of Object.entries(base)) {
    const item = itemById(Number(id));
    if (qty > 0 && item) out.push({ id: Number(id), name: item.name, qty });
  }
  return out.sort((a, b) => a.name.localeCompare(b.name, "he"));
}

function availableOf(itemId) {
  const item = itemById(itemId);
  if (!item) return 0;
  let avail = item.available;
  for (const op of overlayOps()) {
    if (op.type === "issue") for (const it of op.items) if (it.id === itemId) avail -= it.qty;
    // זיכוי ו"נמצא" מחזירים למחסן. דיווח חוסר לא משנה את מה שבמחסן.
    if (op.type === "soldier_op" && op.kind !== "shortage") for (const it of op.items) if (it.id === itemId) avail += it.qty;
    if (op.type === "soldier_op_void") {
      const t = soldierOpById(op.target_client_op_id);
      if (t && t.kind !== "shortage") for (const it of t.items) if (it.id === itemId) avail -= it.qty;
    }
  }
  return avail;
}

/* זיכוי / חוסר / נמצא: מהתור המקומי או מהשרת */
function soldierOpById(id) {
  return state.ops.find((o) => o.client_op_id === id && o.type === "soldier_op")
    || ((state.snap && state.snap.my_soldier_ops) || []).find((o) => o.client_op_id === id) || null;
}
const SOP_LABEL = { return: "זיכוי", shortage: "דיווח חוסר", found: "חוסר נמצא" };

function pendingCount() { return state.ops.filter((o) => o.status === "pending").length; }

function isVoided(clientOpId) {
  return state.ops.some((o) => (o.type === "void" || o.type === "soldier_op_void") && o.target_client_op_id === clientOpId && o.status !== "rejected");
}

/* הפעולות האחרונות שלי: מהשרת ומהתור המקומי */
function recentActivity() {
  const rows = [];
  const seen = new Set();
  const local = state.ops.filter((o) => o.type === "issue").sort((a, b) => b.client_time.localeCompare(a.client_time));
  for (const op of local) {
    seen.add(op.client_op_id);
    rows.push({
      id: op.client_op_id, soldier_id: op.soldier_id, time: op.client_time,
      units: op.items.reduce((n, i) => n + i.qty, 0), kinds: op.items.length,
      status: op.status, error: op.error, voided: isVoided(op.client_op_id), local: op, needs_review: !!op.needs_review,
    });
  }
  for (const s of (state.snap && state.snap.my_signoffs) || []) {
    if (seen.has(s.client_op_id)) continue;
    rows.push({
      id: s.client_op_id, soldier_id: s.soldier_id, soldier_name: s.soldier_name, time: s.time, units: s.units, kinds: s.kinds,
      status: "saved", voided: s.voided || isVoided(s.client_op_id), local: null, needs_review: !!s.needs_review,
    });
  }
  for (const op of state.ops.filter((o) => o.type === "soldier_op")) {
    seen.add(op.client_op_id);
    rows.push({
      id: op.client_op_id, soldier_id: op.soldier_id, time: op.client_time, kind: op.kind,
      units: op.items.reduce((n, i) => n + i.qty, 0), kinds: op.items.length,
      status: op.status, error: op.error, voided: isVoided(op.client_op_id), local: op,
    });
  }
  for (const o of (state.snap && state.snap.my_soldier_ops) || []) {
    if (seen.has(o.client_op_id)) continue;
    rows.push({
      id: o.client_op_id, soldier_id: o.soldier_id, soldier_name: o.soldier_name, time: o.time, kind: o.kind,
      units: o.items.reduce((n, i) => n + i.qty, 0), kinds: o.items.length,
      status: "saved", voided: o.voided || isVoided(o.client_op_id), local: null,
    });
  }
  return rows.sort((a, b) => b.time.localeCompare(a.time)).slice(0, 8);
}

function timeLabel(iso) {
  const d = new Date(iso);
  const now = new Date();
  const mins = Math.round((now - d) / 60000);
  if (mins < 1) return "עכשיו";
  if (mins < 60) return "לפני " + mins + " דק׳";
  const sameDay = d.toDateString() === now.toDateString();
  const t = d.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" });
  return sameDay ? t : d.toLocaleDateString("he-IL", { day: "numeric", month: "numeric" }) + " " + t;
}

function dateLabel(iso) {
  return new Date(iso).toLocaleDateString("he-IL", { day: "numeric", month: "numeric" });
}

/* ---------- ניווט בין מסכים (כולל כפתור חזרה של הטלפון) ---------- */
function go(screen, params) {
  state.stack.push(Object.assign({ name: screen }, params || {}));
  try { history.pushState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
  render(true);
}
function back() {
  if (state.stack.length > 1) history.back();
}
function resetTo(screen, params) {
  // חוזר לבית ופותח משם מסך. כפתור החזרה יוביל לבית.
  state.stack = [{ name: "home" }];
  if (screen && screen !== "home") state.stack.push(Object.assign({ name: screen }, params || {}));
  try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
  render(true);
}
window.addEventListener("popstate", () => {
  if (state.stack.length > 1) {
    const leaving = state.stack.pop();
    if (leaving.name === "sign") state.sig = null;
    render(true);
  }
});

const current = () => state.stack[state.stack.length - 1] || { name: "home" };

function render(scrollTop) {
  if (!state.user || !state.snap) return;
  const scr = current();
  const fn = SCREENS[scr.name] || SCREENS.home;
  const root = $("view-main");
  document.body.classList.toggle("is-desk", scr.name === "desk");
  const active = document.activeElement;
  const keepFocus = active && active.dataset && active.dataset.keep;
  // מיקום הסמן לפני הבנייה מחדש, כדי שרענון ברקע לא יקפיץ אותו לסוף הטקסט באמצע הקלדה
  let sel = null;
  if (keepFocus) {
    try { if (active.selectionStart !== null) sel = { start: active.selectionStart, end: active.selectionEnd, value: active.value }; } catch (e) { /* שדה בלי סמן */ }
  }
  root.replaceChildren(fn(scr));
  if (keepFocus) {
    const el = root.querySelector('[data-keep="' + keepFocus + '"]');
    if (el) {
      el.focus();
      try {
        if (sel && el.value === sel.value) el.setSelectionRange(sel.start, sel.end);
        else { const v = el.value; el.value = ""; el.value = v; }
      } catch (e) { /* שדה בלי סמן */ }
    }
  }
  if (scr.name === "batsign") batFooter();
  fitFooter();
  if (scrollTop) window.scrollTo(0, 0);
}

/* פס תחתון קבוע: הריווח בתחתית המסך שווה לגובה האמיתי שלו (שתי שורות, הודעת "אין קליטה"),
   כדי שהשורה האחרונה והכפתורים שמעליו לא יוסתרו מאחוריו */
const footerObserver = "ResizeObserver" in window ? new ResizeObserver(() => fitFooter()) : null;
function fitFooter() {
  const scr = document.querySelector("#view-main > .screen-footer");
  const foot = scr && scr.querySelector(":scope > .footer");
  if (!scr || !foot) return;
  scr.style.paddingBottom = (foot.offsetHeight + 16) + "px";
  if (footerObserver && !foot.dataset.watched) { foot.dataset.watched = "1"; footerObserver.observe(foot); }
}

/* רענון חלקי: רק פס הקליטה, בלי לבנות את המסך מחדש (חשוב במסך החתימה) */
function refreshNet() {
  for (const el of document.querySelectorAll("[data-net]")) el.replaceWith(netPill(el.dataset.net));
}

function netPill(variant) {
  const online = navigator.onLine;
  const pending = pendingCount();
  let text = online ? (pending ? "שולח…" : "מחובר") : "בלי קליטה";
  if (pending) text += " · " + pending + " ממתינות";
  return h("button", {
    type: "button", "data-net": variant || "dark",
    class: "pill " + (online && !pending ? "online" : "offline"),
    onclick: () => { if (navigator.onLine) sync(true, true); else toast("אין קליטה. הפעולות שמורות בטלפון ויישלחו לבד."); },
  }, icon(online ? "wifi" : "wifiOff", 14), text);
}

function topbar(title, sub, opts) {
  opts = opts || {};
  return h("header", { class: "bar" + (opts.dark ? " bar-dark" : "") },
    h("div", { class: "bar-row" },
      h("button", { type: "button", class: "icon-btn", "aria-label": "חזרה", onclick: opts.onBack || back }, icon("back")),
      h("div", { class: "bar-titles" },
        sub ? h("span", { class: "bar-sub" + (opts.subWarn ? " bar-sub-warn" : "") }, sub) : null,
        h("h1", { class: "bar-title" }, title)),
      opts.right || null,
      opts.noMenu ? null : menuBtn()),
    opts.below || null);
}

/* ---------- מסך בית ---------- */
function screenHome() {
  const u = state.user;
  const canSign = u.can_sign_soldiers;
  const search = h("button", { type: "button", class: "search-fake", onclick: () => go("pick", { mode: canSign ? "issue" : "view" }) },
    icon("search", 20), h("span", null, "חפש חייל לפי שם"));

  const recentIds = (state.snap.recent_soldiers || []).filter((id) => soldierById(id)).slice(0, 4);
  const activity = recentActivity();

  return h("div", { class: "screen" },
    h("header", { class: "home-head" },
      h("div", { class: "bar-row" },
        menuBtn(),
        h("div", { class: "stack-xs grow" },
          h("span", { class: "bar-sub" }, u.level_label),
          h("span", { class: "home-hello" }, "שלום, " + u.name)),
        netPill("dark")),
      search),
    h("main", { class: "stack pad" },
      canSign
        ? h("button", { type: "button", class: "tile tile-go", onclick: () => go(isWide() ? "desk" : "pick", { mode: "issue" }) },
            icon("down", 30),
            h("span", { class: "tile-text" }, h("span", { class: "tile-title" }, isWide() ? "עמדת החתמה" : "החתמה"),
              h("span", { class: "tile-sub" }, isWide() ? "חיפוש, סל ואישור במסך אחד, מהמקלדת" : "ציוד יוצא לחייל")))
        : h("div", { class: "card soft" }, u.can_edit
            ? "אפשר לרשום ציוד מול הגדוד, לעדכן את המחסן ולנהל את רשימת החיילים, וגם לחפש חייל ולראות על מה הוא חתום. החתמה וזיכוי של חיילים רק בהרשאה מלאה."
            : u.platoon_id && state.snap.platoons.length
              ? "יש לך הרשאת צפייה ב" + platoonName(u.platoon_id) + ". אפשר לחפש חייל מהמחלקה ולראות על מה הוא חתום."
              : "יש לך הרשאת צפייה. אפשר לחפש חייל ולראות על מה הוא חתום."),
      canSign
        ? h("button", { type: "button", class: "tile tile-back", onclick: () => go("pick", { mode: "return" }) },
            icon("up", 28),
            h("span", { class: "tile-text" }, h("span", { class: "tile-title" }, "זיכוי"), h("span", { class: "tile-sub" }, "ציוד חוזר למחסן")))
        : null,
      h("button", { type: "button", class: "tile-sm", onclick: () => go("reports") },
        icon("chart", 24), h("span", { class: "tile-text" }, h("b", null, "דוחות"), h("span", { class: "row-sub" }, "דוח מחלקה, טרם חתמו, טרם זיכו" + (state.snap.has_stock ? ", מחסן וחוסרים" : ""))),
        icon("chev", 20, "chev")),
      batData() ? h("button", { type: "button", class: "tile-sm", onclick: () => go("battalion") },
        icon("file", 24), h("span", { class: "tile-text" }, h("b", null, "מול הגדוד"), h("span", { class: "row-sub" }, "מה חתום מול הגדוד ואצל מי, חתמנו וזיכינו")),
        icon("chev", 20, "chev")) : null,
      h("p", { class: "note" }, icon("info", 18), h("span", null, "הכל עובד גם בלי קליטה. פעולות נשמרות בטלפון ונשלחות כשהקליטה חוזרת.")),
      recentIds.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "חיילים אחרונים"),
        h("div", { class: "chips" }, recentIds.map((id) => {
          const s = soldierById(id);
          return h("button", { type: "button", class: "chip", onclick: () => go("soldier", { id }) },
            s.name + " · " + shortPlatoon(platoonName(s.platoon_id)));
        }))) : null,
      canSign ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "פעולות אחרונות שלי"),
        activity.length ? h("ul", { class: "list" }, activity.slice(0, state.homeAll ? 8 : 5).map(activityRow)) : h("p", { class: "muted" }, "עוד אין החתמות מהאפליקציה."),
        activity.length > 5 && !state.homeAll ? h("button", { type: "button", class: "btn-link", onclick: () => { state.homeAll = true; render(false); } }, "הצג עוד " + (activity.length - 5)) : null) : null,
      h("div", { class: "foot" },
        h("button", { type: "button", class: "btn-link", onclick: logout }, "התנתק מהמכשיר הזה"),
        h("span", { class: "muted" }, "גרסה " + APP_VERSION + " · נתונים מ־" + timeLabel(state.snap.server_time)))));
}

/* שם של חייל שכבר לא ברשימה (הוסר מהמערכת), מהפעולות האחרונות שלי שהשרת שלח */
function historyName(soldierId) {
  const all = ((state.snap && state.snap.my_soldier_ops) || []).concat((state.snap && state.snap.my_signoffs) || []);
  const hit = all.find((x) => x.soldier_id === soldierId && x.soldier_name);
  return hit ? hit.soldier_name : null;
}

function activityRow(r) {
  const active = soldierById(r.soldier_id);
  const s = active || anySoldierById(r.soldier_id);
  const name = s ? s.name : r.soldier_name || historyName(r.soldier_id) || "חייל";
  // חייל שהוסר: כל הציוד שלו כבר זוכה בהסרה, אז אין מה לבטל. רק סגירת חוסר אפשר לבטל, והחוסר חוזר לדוח.
  const canUndo = !r.voided && r.status !== "rejected" && (active || r.kind === "found");
  let sub, dot;
  if (r.voided) { sub = "בוטל"; dot = "dot-void"; }
  else if (r.status === "pending") { sub = "ממתין לשליחה"; dot = "dot-pending"; }
  else if (r.status === "rejected") { sub = "נדחה: " + (r.error || ""); dot = "dot-error"; }
  else if (r.needs_review) { sub = "ספרות לא תואמות למ״א"; dot = "dot-pending"; }
  else { sub = "נשמר בשרת"; dot = "dot-ok"; }
  return h("li", { class: "row" },
    h("span", { class: "dot " + dot, "aria-hidden": "true" }),
    h("span", { class: "row-main" },
      h("span", { class: "row-title" }, (r.kind ? SOP_LABEL[r.kind] + " · " : "החתמה ← ") + name),
      h("span", { class: "row-sub" }, (r.kinds === 1 ? "סוג אחד" : r.kinds + " סוגים") + ", " + r.units + " יח׳ · " + sub + " · " + timeLabel(r.time))),
    canUndo
      ? h("button", { type: "button", class: "btn btn-ghost btn-sm btn-undo", "aria-label": "בטל את " + ({ return: "הזיכוי", shortage: "דיווח החוסר", found: "סגירת החוסר" }[r.kind] || "ההחתמה") + " של " + name, onclick: () => (r.kind ? confirmSoldierOpVoid(r.id, r.kind, name) : confirmVoid(r.id, name)) }, icon("undo", 16), "בטל")
      : null);
}

/* ---------- מסך 2: בחירת חייל ---------- */
function screenPick(scr) {
  scr.q = scr.q || "";
  scr.platoon = scr.platoon || 0;
  const q = scr.q.trim();
  const digits = q.replace(/\D/g, "");
  const returnMode = scr.mode === "return";
  const list = state.snap.soldiers.filter((s) => {
    if (scr.platoon && s.platoon_id !== scr.platoon) return false;
    if (returnMode && !holdingsOf(s.id).length) return false;
    if (!q) return true;
    if (digits.length >= 3 && s.last4 && s.last4.includes(digits)) return true;
    // מספר אישי מלא: בטלפון שמורות רק 4 הספרות האחרונות, אז משווים אותן
    if (digits.length > 4 && s.last4 && digits.slice(-4) === s.last4) return true;
    return s.name.includes(q);
  });
  const recentIds = new Set((state.snap.recent_soldiers || []).slice(0, 3));
  const recent = !q ? list.filter((s) => recentIds.has(s.id)) : [];
  const rest = list.filter((s) => !recent.includes(s));

  const input = h("input", {
    type: "search", "data-keep": "pick", "aria-label": "חיפוש חייל", placeholder: "שם החייל או 4 ספרות",
    value: scr.q, autocomplete: "off", enterkeyhint: "search",
    oninput: (e) => { scr.q = e.target.value; render(false); },
  });
  setTimeout(() => { if (!scr.focused) { scr.focused = true; input.focus(); } }, 0);

  const chips = h("div", { class: "chips chips-scroll", role: "group", "aria-label": "סינון לפי מחלקה" },
    [{ id: 0, name: "הכל" }].concat(state.snap.platoons).map((p) =>
      h("button", {
        type: "button", class: "chip" + (scr.platoon === p.id ? " chip-on" : ""), "aria-pressed": scr.platoon === p.id ? "true" : "false",
        onclick: () => { scr.platoon = p.id; render(false); },
      }, p.id ? shortPlatoon(p.name) : p.name)));

  const issueMode = scr.mode === "issue";
  const rowMode = issueMode ? "issue" : returnMode ? "return" : "view";
  return h("div", { class: "screen" },
    topbar(issueMode ? "למי מחתימים?" : returnMode ? "ממי מזכים?" : "חיפוש חייל", issueMode ? "החתמה · שלב 1 מתוך 3" : returnMode ? "זיכוי · רק חיילים שחתומים על ציוד" : null, {
      below: h("div", { class: "stack-sm" },
        h("label", { class: "search" }, icon("search", 20), input, h("span", { class: "muted small" }, list.length + " תוצאות")),
        chips),
    }),
    h("main", { class: "stack-sm pad" },
      recent.length ? h("h2", { class: "sec small" }, "אחרונים שלך") : null,
      recent.map((s) => soldierRow(s, rowMode)),
      recent.length && rest.length ? h("h2", { class: "sec small" }, "כל החיילים") : null,
      rest.slice(0, 80).map((s) => soldierRow(s, rowMode)),
      rest.length > 80 ? h("p", { class: "muted center" }, "מוצגים 80 הראשונים. הקלד עוד אותיות כדי לצמצם.") : null,
      !list.length ? h("div", { class: "card stack-sm center" },
        h("b", null, q ? (returnMode ? "אין חייל חתום על ציוד בשם הזה" : "לא נמצא חייל בשם הזה") : (returnMode ? "אף חייל לא חתום כרגע על ציוד" : "אין חיילים ברשימה")),
        q ? h("span", { class: "muted-dark" }, "אפשר לחפש לפי חלק מהשם או לפי 4 הספרות האחרונות של המספר האישי." + (scr.platoon ? " החיפוש כרגע רק במחלקה אחת." : "")) : null,
        q || scr.platoon ? h("button", { type: "button", class: "btn btn-ghost", onclick: () => { scr.q = ""; scr.platoon = 0; render(false); } }, "נקה חיפוש וסינון") : null,
        q && state.user.can_edit && !returnMode ? h("button", { type: "button", class: "btn-link", onclick: () => go("soldieredit", { id: 0, platoon: scr.platoon || 0 }) }, icon("plus", 16), "הוסף חייל חדש") : null) : null,
      h("p", { class: "note" }, icon("info", 18),
        h("span", null, "רשימת החיילים שמורה בטלפון, כך שהחיפוש עובד גם בלי קליטה. עודכנה " + timeLabel(state.snap.server_time) + "."))));
}

function soldierRow(s, mode) {
  const issueMode = mode === true || mode === "issue";
  const held = holdingsOf(s.id);
  const sub = shortPlatoon(platoonName(s.platoon_id)) + (held.length ? " · מחזיק " + held.length + " פריטים" : "");
  return h("button", {
    type: "button", class: "person",
    onclick: () => (issueMode ? startIssue(s.id, true) : mode === "return" ? (go("soldier", { id: s.id }), startSoldierOp(s.id, "return")) : go("soldier", { id: s.id })),
  },
    h("span", { class: "avatar" + (held.length ? "" : " avatar-empty"), "aria-hidden": "true" }, initials(s.name)),
    h("span", { class: "row-main" }, h("span", { class: "person-name" }, s.name), h("span", { class: "row-sub" }, sub)),
    held.length ? icon("chev", 20, "chev") : h("span", { class: "tag tag-warn" }, "טרם חתם"));
}

/* ---------- הערות בתיק החייל (טלפון ומחשב). st שומר את מצב העריכה ---------- */
function notesBox(s, st, opts) {
  opts = opts || {};
  const canEdit = state.user.can_edit;
  const text = s.notes || "";
  if (!st.editing) {
    if (!text && !canEdit) return null;
    const open = () => { st.editing = true; st.text = text; st.err = ""; render(false); setTimeout(() => { const t = document.querySelector('[data-keep="notes"]'); if (t) { t.focus(); t.setSelectionRange(t.value.length, t.value.length); } }, 0); };
    /* במחשב, כשאין הערות: שורה דקה בלבד כדי לא לתפוס מקום בזמן החתמה */
    if (!text && opts.compact) return h("button", { type: "button", class: "btn-link notes-add-slim", onclick: open }, icon("plus", 16), "הוסף הערה לחייל");
    return h("section", { class: "notes-box" + (opts.compact ? " notes-compact" : "") },
      h("div", { class: "row-between" },
        h("h2", { class: opts.compact ? "label" : "sec" }, "הערות"),
        canEdit ? h("button", { type: "button", class: "btn-link", onclick: open },
          text ? "עריכה" : "הוסף הערה") : null),
      text ? h("p", { class: "notes-text" }, text) : h("p", { class: "muted small" }, "אין הערות על החייל."));
  }
  const online = navigator.onLine;
  const save = async () => {
    if (st.busy) return;
    st.busy = true; st.err = ""; render(false);
    try {
      const { status, data } = await api("/api/soldiers/" + s.id + "/notes", { notes: st.text || "" });
      if (status === 401) { st.busy = false; needLogin(); return; }
      if (status === 200) {
        s.notes = data.notes || "";
        await db.set("snapshot", state.snap);
        st.editing = false;
        toast("ההערות נשמרו");
      } else {
        st.err = status === 403 ? "אין לך הרשאה לפעולה הזו." : (data.error || "השמירה נכשלה. נסה שוב.");
      }
    } catch (e) {
      st.err = "אין חיבור לשרת. נסה שוב כשיש קליטה.";
    }
    st.busy = false;
    render(false);
    if (!st.editing && opts.after) opts.after();
  };
  return h("section", { class: "notes-box notes-edit" + (opts.compact ? " notes-compact" : "") },
    h("span", { class: opts.compact ? "label" : "sec" }, "הערות"),
    h("textarea", {
      class: "field notes-field", rows: "4", maxlength: "1000", "data-keep": "notes", "aria-label": "הערות על " + s.name,
      placeholder: "למשל: מידה, ציוד שהובטח, מה חסר לו, מי אישר",
      oninput: (e) => { st.text = e.target.value; },
      onkeydown: (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); e.stopPropagation(); save(); }
        else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); st.editing = false; render(false); if (opts.after) opts.after(); }
      },
    }, st.text || ""),
    st.err ? h("p", { class: "error", role: "alert" }, st.err) : null,
    online ? null : h("span", { class: "offline-note" }, icon("wifiOff", 16), "שמירת הערות צריכה קליטה"),
    h("div", { class: "notes-actions" },
      h("button", { type: "button", class: "btn btn-primary btn-sm", disabled: online && !st.busy ? null : true, onclick: save }, st.busy ? "שומר…" : "שמור"),
      h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { st.editing = false; st.err = ""; render(false); if (opts.after) opts.after(); } }, "ביטול")));
}

/* ---------- מסך 3: כרטיס חייל ---------- */
function screenSoldier(scr) {
  // scr.former: אחרי שהחוסר האחרון נסגר החייל יוצא מהנתונים, והכרטיס נשאר פתוח עם ההודעה שאין חוסרים.
  const s = anySoldierById(scr.id) || scr.former;
  if (!s) return h("div", { class: "screen" }, topbar("החייל לא נמצא"), h("p", { class: "pad muted" }, "ייתכן שהוסר מהמערכת."));
  if (s.removed) { scr.former = s; return screenFormerSoldier(s); }
  const held = holdingsOf(s.id);
  const units = held.reduce((n, x) => n + x.qty, 0);
  const last = state.snap.last_signoff && state.snap.last_signoff[String(s.id)];
  scr.all = scr.all || false;
  const shown = scr.all ? held : held.slice(0, 7);
  const canSign = state.user.can_sign_soldiers;

  return h("div", { class: "screen" },
    h("header", { class: "bar bar-dark soldier-head" },
      h("div", { class: "bar-row" },
        h("button", { type: "button", class: "icon-btn", "aria-label": "חזרה", onclick: back }, icon("back")),
        h("span", { class: "grow" }),
        netPill("dark")),
      h("div", { class: "soldier-id" },
        h("span", { class: "avatar avatar-lg", "aria-hidden": "true" }, initials(s.name)),
        h("div", { class: "stack-xs" },
          h("h1", { class: "soldier-name" }, s.name),
          h("span", { class: "bar-sub" }, platoonName(s.platoon_id) + (canSign && !s.last4 ? " · מ״א לא רשום" : ""), canSign && s.last4 ? [" · מ״א ", h("bdi", { dir: "ltr" }, "••••" + s.last4)] : null))),
      h("div", { class: "stats" },
        h("div", { class: "stat" }, h("b", null, String(held.length)), h("span", null, "סוגי פריטים")),
        h("div", { class: "stat" }, h("b", null, String(units)), h("span", null, "יחידות")),
        h("div", { class: "stat" }, h("b", { class: "stat-sm" }, last ? dateLabel(last) : "—"), h("span", null, "טופס אחרון")))),
    canSign ? h("div", { class: "pad-x actions stack-sm" },
      h("button", { type: "button", class: "btn btn-primary btn-xl grow", onclick: () => startIssue(s.id, false) }, icon("plus", 20), "החתמה"),
      held.length ? h("div", { class: "two" },
        h("button", { type: "button", class: "btn btn-ghost", onclick: () => startSoldierOp(s.id, "return") }, icon("undo", 18), "זיכוי"),
        h("button", { type: "button", class: "btn btn-ghost", onclick: () => startSoldierOp(s.id, "shortage") }, icon("warn", 18), "דיווח חוסר")) : null) : null,
    h("main", { class: "stack-sm pad" },
      (() => {
        // טפסים שאושרו בספרות שלא תואמות למספר האישי השמור. נשמרו (הפעולה קרתה בשטח), אבל כדאי לבדוק.
        const n = canSign && state.snap.digit_review ? state.snap.digit_review[String(s.id)] || 0 : 0;
        return n ? h("p", { class: "card card-warn" },
          (n === 1 ? "טופס אחד אושר" : n + " טפסים אושרו") + " בארבע ספרות שלא תואמות למספר האישי השמור. כדאי לבדוק עם החייל.") : null;
      })(),
      h("h2", { class: "sec" }, "חתום כרגע על"),
      held.length ? h("ul", { class: "list" },
        shown.map((x) => h("li", { class: "row row-tight" }, h("span", { class: "row-title grow" }, x.name), h("b", { class: "qty" }, String(x.qty)))),
        held.length > shown.length ? h("li", { class: "row row-tight" },
          h("span", { class: "muted grow" }, "ועוד " + (held.length - shown.length) + " פריטים"),
          h("button", { type: "button", class: "btn-link", onclick: () => { scr.all = true; render(false); } }, "הצג הכל")) : null)
        : h("p", { class: "card muted" }, "החייל לא חתום על ציוד."),
      (() => {
        const sh = state.snap.has_stock ? (shortagesBySoldier().get(s.id) || []) : [];
        return sh.length ? h("section", { class: "stack-sm" },
          h("div", { class: "row-between" },
            h("h2", { class: "sec" }, "חוסרים פתוחים"),
            canSign ? h("button", { type: "button", class: "btn-link", onclick: () => startSoldierOp(s.id, "found") }, "נמצא? סגירת חוסר") : null),
          h("div", { class: "chips" }, sh.map((x) => h("span", { class: "ichip ichip-danger" }, x.name + (x.qty > 1 ? " " + x.qty : ""))))) : null;
      })(),
      notesBox(s, scr.notes || (scr.notes = {})),
      canSign ? soldierRecentOps(s) : null));
}

/* כרטיס של חייל שהוסר מהמערכת ונשאר לו חוסר פתוח. הציוד שלו זוכה בהסרה, ונשאר רק לסגור את החוסרים. */
function screenFormerSoldier(s) {
  const sh = shortagesBySoldier().get(s.id) || [];
  const canSign = state.user.can_sign_soldiers;
  return h("div", { class: "screen" },
    h("header", { class: "bar bar-dark soldier-head" },
      h("div", { class: "bar-row" },
        h("button", { type: "button", class: "icon-btn", "aria-label": "חזרה", onclick: back }, icon("back")),
        h("span", { class: "grow" }),
        netPill("dark")),
      h("div", { class: "soldier-id" },
        h("span", { class: "avatar avatar-lg", "aria-hidden": "true" }, initials(s.name)),
        h("div", { class: "stack-xs" },
          h("h1", { class: "soldier-name" }, s.name),
          h("span", { class: "bar-sub" }, (platoonName(s.platoon_id) ? platoonName(s.platoon_id) + " · " : "") + "הוסר מהמערכת")))),
    h("main", { class: "stack-sm pad" },
      h("p", { class: "note note-warn" }, icon("warn", 18), h("span", null, sh.length
        ? "החייל הוסר מהמערכת והציוד שהיה רשום עליו זוכה. החוסרים שלו נשארים פתוחים ונספרים במחסן עד שייסגרו."
        : "החייל הוסר מהמערכת ואין לו יותר חוסרים פתוחים.")),
      sh.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "חוסרים פתוחים"),
        h("div", { class: "chips" }, sh.map((x) => h("span", { class: "ichip ichip-danger" }, x.name + (x.qty > 1 ? " " + x.qty : "")))),
        canSign ? h("button", { type: "button", class: "btn btn-ghost", onclick: () => startSoldierOp(s.id, "found") }, icon("check", 18), "נמצא? סגירת חוסר") : null) : null,
      s.notes ? h("section", { class: "notes-box" }, h("h2", { class: "sec" }, "הערות"), h("p", { class: "notes-text" }, s.notes)) : null,
      canSign ? soldierRecentOps(s) : null));
}

/* ---------- מסך 4: בחירת ציוד (סל) ---------- */
function startIssue(soldierId, fromPick) {
  if (!state.basket || state.basket.soldierId !== soldierId) {
    state.basket = { soldierId, items: new Map(), kits: new Set(), adding: false, q: "" };
  }
  if (fromPick) go("soldier", { id: soldierId });
  go("issue", { id: soldierId });
}

function basketTotals(b) {
  let units = 0;
  for (const q of b.items.values()) units += q;
  return { units, kinds: b.items.size };
}

function toggleKit(kit) {
  const b = state.basket;
  if (b.kits.has(kit.id)) {
    b.kits.delete(kit.id);
    for (const it of kit.items) {
      const left = (b.items.get(it.id) || 0) - it.qty;
      if (left > 0) b.items.set(it.id, left); else b.items.delete(it.id);
    }
  } else {
    b.kits.add(kit.id);
    for (const it of kit.items) b.items.set(it.id, (b.items.get(it.id) || 0) + it.qty);
  }
  render(false);
}

function setQty(id, qty) {
  const b = state.basket;
  if (qty <= 0) b.items.delete(id); else b.items.set(id, Math.min(qty, 999));
  render(false);
}

function screenIssue(scr) {
  const s = soldierById(scr.id);
  const b = state.basket;
  if (!s || !b) return screenHome();
  const first = s.name.split(" ")[0];
  const tot = basketTotals(b);

  const rows = [];
  let lowCount = 0;
  for (const [id, qty] of b.items) {
    const item = itemById(id);
    if (!item) continue;
    const avail = availableOf(id);
    const low = avail - qty < 0;
    if (low) lowCount++;
    rows.push(h("li", { class: "row basket-row" },
      h("span", { class: "row-main" },
        h("span", { class: "row-title" }, item.name),
        h("span", { class: "row-sub" + (low ? " warn-text" : "") }, low ? "במחסן לפי הרישום: " + Math.max(avail, 0) : "במחסן " + avail)),
      h("span", { class: "stepper" },
        h("button", { type: "button", class: "step-btn", "aria-label": "הפחת " + item.name, onclick: () => setQty(id, qty - 1) }, icon(qty === 1 ? "minus" : "minus", 20)),
        h("span", { class: "step-val", "aria-live": "polite" }, String(qty)),
        h("button", { type: "button", class: "step-btn step-plus", "aria-label": "הוסף " + item.name, onclick: () => setQty(id, qty + 1) }, icon("plus", 20)))));
  }

  let picker = null;
  if (b.adding) {
    const q = b.q.trim();
    const options = state.snap.items.filter((i) => !b.items.has(i.id) && (!q || i.name.includes(q)));
    picker = h("div", { class: "card stack-sm picker" },
      h("label", { class: "search search-sm" }, icon("search", 18),
        h("input", {
          type: "search", "data-keep": "item", placeholder: "חפש פריט", value: b.q, "aria-label": "חיפוש פריט",
          oninput: (e) => { b.q = e.target.value; render(false); },
        })),
      h("div", { class: "pick-grid" }, options.map((i) =>
        h("button", { type: "button", class: "pick-item", onclick: () => { b.items.set(i.id, 1); b.adding = false; b.q = ""; render(false); } },
          h("span", null, i.name), h("span", { class: "muted small" }, "במחסן " + availableOf(i.id))))),
      h("button", { type: "button", class: "btn-link", onclick: () => { b.adding = false; render(false); } }, "סגור"));
  }

  return h("div", { class: "screen screen-footer" },
    topbar("מה יוצא ל" + first + "?", "החתמה · שלב 2 מתוך 3", { noMenu: true }),
    h("main", { class: "stack pad" },
      state.snap.kits.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, "ערכות בנגיעה אחת"),
        h("div", { class: "kits" }, state.snap.kits.map((k) => {
          const on = b.kits.has(k.id);
          return h("button", { type: "button", class: "kit" + (on ? " kit-on" : ""), "aria-pressed": on ? "true" : "false", onclick: () => toggleKit(k) },
            h("span", { class: "kit-top" }, h("span", { class: "kit-name" }, k.label), on ? h("span", { class: "kit-check" }, icon("check", 16)) : null),
            h("span", { class: "row-sub" }, k.items.length + " פריטים" + (on ? " · בסל" : "")));
        }))) : null,
      lowCount ? h("p", { class: "note note-warn" }, icon("warn", 18), h("span", null,
        (lowCount === 1 ? "פריט אחד בסל" : lowCount + " פריטים בסל") + " לפי הרישום לא נמצאים מספיק במחסן. אפשר להחתים בכל זאת, אבל כדאי לבדוק את ספירת המחסן.")) : null,
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, rows.length ? "בסל (אפשר לשנות כמות)" : "הסל ריק"),
        h("ul", { class: "list" }, rows,
          h("li", null, h("button", { type: "button", class: "add-row", onclick: () => { b.adding = !b.adding; render(false); } },
            icon("plus", 18), "הוסף פריט בודד מהרשימה")))),
      picker),
    h("footer", { class: "footer" },
      h("button", {
        type: "button", class: "btn btn-primary btn-xl btn-split", disabled: tot.units ? null : true,
        onclick: () => { state.sig = null; go("sign", { id: s.id }); },
      }, h("span", null, "המשך לאישור החייל"), tot.units ? h("span", { class: "badge" }, tot.units + " יח׳ · " + tot.kinds + " סוגים") : null)));
}

/* ---------- מסך 5: אישור וחתימת החייל ---------- */
function screenSign(scr) {
  const s = soldierById(scr.id);
  const b = state.basket;
  if (!s || !b || !b.items.size) return screenHome();
  if (!state.sig) state.sig = { mode: "signature", strokes: [], digits: "", error: "" };
  const sig = state.sig;
  const first = s.name.split(" ")[0];
  const tot = basketTotals(b);

  const lines = [];
  for (const [id, qty] of b.items) {
    const item = itemById(id);
    if (item) lines.push(h("span", { class: "sum-line" }, h("span", null, item.name), h("b", null, String(qty))));
  }

  const confirmBtn = h("button", { type: "button", class: "btn btn-primary btn-xl", onclick: submitSignoff }, icon("check", 22), "אני מאשר וחותם");

  function updateReady() {
    const ready = sig.mode === "signature" ? sigOk(sig.strokes) : /^\d{4}$/.test(sig.digits);
    confirmBtn.disabled = !ready;
  }

  let body;
  if (sig.mode === "signature") {
    const pad = signaturePad(sig, updateReady);
    body = h("div", { class: "stack-xs" },
      h("div", { class: "row-between" },
        h("span", { class: "label" }, "חתימה"),
        h("button", { type: "button", class: "btn-link", onclick: () => { sig.strokes = []; pad.redraw(); updateReady(); } }, "נקה")),
      pad.el,
      h("button", { type: "button", class: "btn-link btn-link-dark", onclick: () => { sig.mode = "digits"; sig.error = ""; render(false); } },
        "אין זמן לחתימה? אישור בארבע ספרות מ״א"));
  } else {
    const input = h("input", {
      class: "digits-input", inputmode: "numeric", maxlength: "4", autocomplete: "off", "aria-label": "4 ספרות אחרונות של המספר האישי",
      value: sig.digits, dir: "ltr",
      oninput: (e) => { sig.digits = e.target.value.replace(/\D/g, "").slice(0, 4); e.target.value = sig.digits; sig.error = ""; errEl.hidden = true; updateReady(); },
    });
    const errEl = h("p", { class: "error", role: "alert", hidden: !sig.error }, sig.error);
    setTimeout(() => input.focus(), 0);
    body = h("div", { class: "stack-sm" },
      h("span", { class: "label" }, first + ", הקלד 4 ספרות אחרונות של המספר האישי שלך"),
      input,
      s.last4 ? null : h("p", { class: "muted small" }, "המספר האישי של החייל לא שמור במערכת, לכן הספרות יישמרו בטופס כמו שהוקלדו."),
      errEl,
      h("button", { type: "button", class: "btn-link btn-link-dark", onclick: () => { sig.mode = "signature"; sig.error = ""; render(false); } }, "חזרה לחתימה באצבע"));
  }

  const view = h("div", { class: "screen screen-white screen-footer" },
    h("header", { class: "bar bar-light" },
      h("div", { class: "bar-row" },
        h("button", { type: "button", class: "icon-btn", "aria-label": "חזרה לעריכת הסל", onclick: back }, icon("back")),
        h("span", { class: "bar-sub bar-sub-go grow" }, "החתמה · שלב 3 מתוך 3 · המסך לחייל"))),
    h("main", { class: "stack pad" },
      h("div", { class: "stack-xs" },
        h("h1", { class: "sign-title" }, first + ", בדוק ואשר"),
        h("span", { class: "muted-dark" }, "אתה מקבל עכשיו " + tot.kinds + " סוגי פריטים, " + tot.units + " יחידות")),
      h("div", { class: "summary" }, lines),
      h("p", { class: "declare" }, "אני מאשר שקיבלתי את הציוד המפורט למעלה, תקין ושלם, ושאני אחראי עליו עד לזיכוי."),
      body),
    h("footer", { class: "footer footer-plain" },
      navigator.onLine ? null : h("span", { class: "offline-note" }, icon("wifiOff", 16), "אין קליטה: הטופס יישמר בטלפון ויישלח לבד"),
      confirmBtn));
  updateReady();
  return view;
}

/* חתימה ולא נגיעה מקרית: אורך הקו הכולל, ביחידות של המשטח (הרוחב כולו הוא 1000).
   150 יחידות הן בערך 15% מרוחב המשטח. נקודה אחת או שריטה קצרה לא נחשבות חתימה. */
const SIG_MIN_INK = 150;
function sigInk(strokes) {
  let len = 0;
  for (const st of strokes) for (let i = 1; i < st.length; i++) len += Math.hypot(st[i][0] - st[i - 1][0], st[i][1] - st[i - 1][1]);
  return len;
}
const sigOk = (strokes) => sigInk(strokes) >= SIG_MIN_INK;

/* משטח חתימה: נקודות נשמרות ביחס לרוחב (0 עד 1000), כך שהחתימה קטנה ונראית אותו דבר בכל מסך */
function signaturePad(sig, onChange) {
  const canvas = h("canvas", { class: "sig-canvas", "aria-label": "משטח חתימה, חתום באצבע", role: "img" });
  const hint = h("span", { class: "sig-hint" }, "חתום כאן באצבע");
  const short = h("span", { class: "sig-short", role: "status", hidden: true }, "קצר מדי בשביל חתימה. חתום את השם שלך");
  const wrap = h("div", { class: "sig-wrap" }, canvas, hint, short);
  let ctx = null, scale = 1, drawing = null;

  function size() {
    const r = canvas.getBoundingClientRect();
    if (!r.width) return false;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(r.width * dpr);
    canvas.height = Math.round(r.height * dpr);
    ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    scale = r.width / 1000;
    return true;
  }
  function redraw() {
    if (!ctx && !size()) return;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.lineWidth = 3;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = "#15191A";
    for (const st of sig.strokes) {
      ctx.beginPath();
      st.forEach(([x, y], i) => (i ? ctx.lineTo(x * scale, y * scale) : ctx.moveTo(x * scale, y * scale)));
      if (st.length === 1) ctx.lineTo(st[0][0] * scale + 0.5, st[0][1] * scale);
      ctx.stroke();
    }
    hint.hidden = sig.strokes.length > 0;
    short.hidden = !sig.strokes.length || !!drawing || sigOk(sig.strokes);
  }
  function point(e) {
    const r = canvas.getBoundingClientRect();
    return [Math.round((e.clientX - r.left) / scale), Math.round((e.clientY - r.top) / scale)];
  }
  canvas.addEventListener("pointerdown", (e) => {
    if (!ctx) size();
    canvas.setPointerCapture(e.pointerId);
    drawing = [point(e)];
    sig.strokes.push(drawing);
    redraw();
    onChange();
    e.preventDefault();
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const p = point(e);
    const last = drawing[drawing.length - 1];
    if (Math.abs(p[0] - last[0]) + Math.abs(p[1] - last[1]) < 4) return;
    drawing.push(p);
    ctx.beginPath();
    ctx.moveTo(last[0] * scale, last[1] * scale);
    ctx.lineTo(p[0] * scale, p[1] * scale);
    ctx.stroke();
    e.preventDefault();
  });
  // בסוף כל קו: בודקים שוב אם זו כבר חתימה (הכפתור נפתח) או שהיא עוד קצרה מדי (הודעה במשטח)
  const end = () => {
    if (!drawing) return;
    drawing = null;
    short.hidden = sigOk(sig.strokes);
    onChange();
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  requestAnimationFrame(() => { size(); redraw(); });
  return { el: wrap, redraw };
}

function encodeSignature(strokes) {
  return strokes.map((st) => st.map(([x, y]) => x + "," + y).join(" ")).join(";");
}

/* נעילה בזמן ששומרים טופס החתמה, בטלפון ובעמדת המחשב: לחיצה כפולה או אנטר כפול
   מגיעים לפני שהטופס הראשון נשמר, ובלי הנעילה נוצרים שני טפסים עם כפל ציוד. */
let issueBusy = false;

/* טופס החתמה לתור. משותף לטלפון ולעמדת המחשב. */
function issueOp(soldierId, b, method, strokes, digits) {
  return {
    client_op_id: newId(),
    type: "issue",
    soldier_id: soldierId,
    items: Array.from(b.items, ([id, qty]) => ({ id, qty })),
    method,
    signature: method === "signature" ? encodeSignature(strokes) : null,
    digits: method === "digits" ? digits : null,
    client_time: new Date().toISOString(),
    status: "pending",
    kits: Array.from(b.kits),
  };
}

async function submitSignoff() {
  if (issueBusy) return; // לחיצה כפולה על האישור: טופס אחד בלבד
  const scr = current();
  const s = soldierById(scr.id);
  const b = state.basket;
  const sig = state.sig;
  if (!s || !b || !sig) return;
  if (sig.mode === "digits") {
    if (!/^\d{4}$/.test(sig.digits)) return;
    if (s.last4 && sig.digits !== s.last4) {
      sig.error = "הספרות לא תואמות למספר האישי של " + s.name + ". נסה שוב או חתום באצבע.";
      sig.digits = "";
      render(false);
      return;
    }
  } else if (!sigOk(sig.strokes)) return;

  issueBusy = true;
  let op;
  try {
    op = issueOp(s.id, b, sig.mode, sig.strokes, sig.digits);
    await db.putOp(op);
    state.ops.push(op);
    state.basket = null;
    state.sig = null;
  } finally {
    issueBusy = false;
  }
  if (navigator.vibrate) navigator.vibrate([20, 40, 20]);
  // מסך הסיום מחליף את שלבי ההחתמה, כך שכפתור החזרה יוביל לכרטיס החייל ולא לחתימה.
  state.stack = [{ name: "home" }, { name: "soldier", id: s.id }, { name: "done", op: op.client_op_id }];
  try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
  render(true);
  sync();
}

/* ---------- סיכום לחייל בוואטסאפ, בסוף החתמה ובסוף זיכוי ----------
   פותח את הוואטסאפ של המחתים עם הודעה מוכנה למספר של החייל. ההודעה נשלחת רק כשלוחצים שלח
   בוואטסאפ עצמו. בלי שירות חיצוני ובלי עלות. */
function waSummaryText(op) {
  const s = soldierById(op.soldier_id);
  if (!s) return null;
  const d = new Date(op.client_time || Date.now());
  const date = d.getDate() + "." + (d.getMonth() + 1) + "." + d.getFullYear();
  const line = (name, qty) => "• " + name + (qty > 1 ? " × " + qty : "");
  const lines = op.items.map((it) => { const item = itemById(it.id); return line(item ? item.name : "פריט", it.qty); });
  const units = op.items.reduce((n, i) => n + i.qty, 0);
  const hello = "שלום " + s.name.split(" ")[0] + ",";
  if (op.type !== "soldier_op") {
    // מה נוסף עכשיו, ומתחת כל מה שחתום עליו (גם מימים קודמים). בחתימה ראשונה: רשימה אחת.
    const held = holdingsOf(s.id);
    const heldUnits = held.reduce((n, x) => n + x.qty, 0);
    const missing = (shortagesBySoldier().get(s.id) || []).map((x) => line(x.name, x.qty));
    const tail = missing.length ? ["", "רשום עליך חוסר:"].concat(missing) : [];
    const end = ["", "שמור את ההודעה. אם משהו לא נכון, פנה לרס״פ."];
    if (heldUnits <= units) {
      return [hello, "זה הציוד שחתמת עליו היום (" + date + "):", ""]
        .concat(lines, ["", "סה״כ " + units + " פריטים."], tail, end).join("\n");
    }
    return [hello, "נוסף עכשיו לחתימה שלך (" + date + "):", ""]
      .concat(lines, ["", "סה״כ הציוד שאתה חתום עליו (" + heldUnits + " פריטים):"],
        held.map((x) => line(x.name, x.qty)), tail, end).join("\n");
  }
  // זיכוי: מה החזיר היום, ומה עדיין רשום עליו אחריו (כולל חוסרים פתוחים)
  const left = holdingsOf(s.id).map((x) => line(x.name, x.qty));
  const missing = (shortagesBySoldier().get(s.id) || []).map((x) => line(x.name, x.qty));
  const text = [hello, "זה הציוד שהחזרת היום (" + date + "):", ""].concat(lines, [""],
    [units === 1 ? "פריט אחד זוכה, והוא כבר לא רשום עליך." : "סה״כ " + units + " פריטים זוכו, והם כבר לא רשומים עליך.", ""],
    left.length ? ["עדיין חתום עליך:"].concat(left) : ["אין עליך יותר ציוד חתום."],
    missing.length ? ["", "רשום עליך חוסר:"].concat(missing) : [],
    ["", "שמור את ההודעה. אם משהו לא נכון, פנה לרס״פ."]).join("\n");
  return text;
}

function waSummaryHref(op) {
  const s = soldierById(op.soldier_id);
  const text = s && s.phone ? waSummaryText(op) : null;
  return text ? waLink(s.phone, text) : null;
}

/* העתקת ההודעה, למי שאין לו מספר וואטסאפ תקין: מדביקים אותה בכל צ׳אט ומעבירים לבד */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e2) { /* */ }
    ta.remove();
    return ok;
  }
}

/* קישור שפותח וואטסאפ עם הודעה מוכנה. הטלפון שמור כ־05XXXXXXXX */
const waLink = (phone, text) => "https://wa.me/972" + phone.slice(1) + "?text=" + encodeURIComponent(text);

function waSummaryButton(op, cls) {
  const s = soldierById(op.soldier_id);
  if (!s) return null;
  const href = waSummaryHref(op);
  const copyBtn = h("button", {
    type: "button", class: "btn btn-ghost btn-xl btn-copy",
    onclick: async () => {
      const text = waSummaryText(op);
      if (text && await copyText(text)) toast("ההודעה הועתקה. הדבק אותה בצ׳אט ושלח לחייל.");
      else toast("לא הצלחתי להעתיק. נסה שוב.");
    },
  }, icon("copy", 20), "העתק את ההודעה");
  const addPhone = !s.phone && state.user.can_edit
    ? h("button", { type: "button", class: "btn-link", onclick: () => go("soldieredit", { id: s.id }) },
      "אין טלפון ל" + s.name.split(" ")[0] + ". הוסף כדי לשלוח לו סיכום בוואטסאפ")
    : null;
  return h("div", { class: "stack-sm" },
    href ? h("a", { class: cls, href, target: "_blank", rel: "noopener noreferrer" }, icon("chat", 20), "שלח לחייל סיכום בוואטסאפ") : null,
    copyBtn,
    addPhone);
}

/* ---------- מסך 6: בוצע ---------- */
function screenDone(scr) {
  const op = state.ops.find((o) => o.client_op_id === scr.op);
  if (!op) return screenHome();
  const s = soldierById(op.soldier_id);
  const name = s ? s.name : "החייל";
  const first = name.split(" ")[0];
  const units = op.items.reduce((n, i) => n + i.qty, 0);
  const voided = isVoided(op.client_op_id);

  let status;
  if (voided) status = h("span", { class: "pill pill-void" }, "ההחתמה בוטלה");
  else if (op.status === "pending") status = h("span", { class: "pill offline" }, navigator.onLine ? "שולח לשרת…" : "שמור בטלפון · יישלח כשתחזור קליטה");
  else if (op.status === "rejected") status = h("span", { class: "pill pill-error" }, "השרת דחה: " + (op.error || ""));
  else status = h("span", { class: "pill online" }, icon("check", 14), "נשמר בשרת");

  // מצב ההחתמה במחלקה
  let progress = null;
  if (s) {
    const mates = state.snap.soldiers.filter((x) => x.platoon_id === s.platoon_id);
    const signed = mates.filter((x) => holdingsOf(x.id).length > 0);
    const left = mates.filter((x) => holdingsOf(x.id).length === 0);
    const pct = mates.length ? Math.round((signed.length / mates.length) * 100) : 0;
    progress = h("section", { class: "card stack-sm" },
      h("h2", { class: "sec" }, "מצב ההחתמה ב" + platoonName(s.platoon_id)),
      h("div", { class: "bar-track", role: "img", "aria-label": signed.length + " מתוך " + mates.length + " חיילים חתומים" },
        (() => { const f = h("div", { class: "bar-fill" }); f.style.width = pct + "%"; return f; })()),
      h("span", { class: "muted-dark" }, signed.length + " מתוך " + mates.length + " חיילים חתומים על ציוד" +
        (left.length ? ". טרם חתמו: " + left.slice(0, 5).map((x) => x.name).join(", ") + (left.length > 5 ? " ועוד " + (left.length - 5) : "") : ".")));
    scr.next = left.find((x) => x.id !== s.id);
  }

  return h("div", { class: "screen" },
    h("section", { class: "done-head" + (voided ? " done-void" : "") },
      h("span", { class: "done-icon", "aria-hidden": "true" }, icon(voided ? "undo" : "check", 46)),
      h("h1", null, (voided ? "בוטלה ההחתמה ל" : "הוחתם ל") + name),
      h("span", { class: "done-sub" }, op.items.length + " סוגי פריטים · " + units + " יחידות · " + (op.method === "signature" ? "חתימה התקבלה" : "אושר בספרות")),
      status),
    h("main", { class: "stack pad" },
      voided ? null : waSummaryButton(op, "btn btn-ghost btn-xl btn-wa"),
      voided ? null : h("button", { type: "button", class: "btn btn-danger btn-xl", onclick: () => confirmVoid(op.client_op_id, name) },
        icon("undo", 20), "בטל את ההחתמה הזו"),
      h("div", { class: "two" },
        h("button", { type: "button", class: "big-link", onclick: () => { state.stack.pop(); history.replaceState(null, ""); startIssueReplace(op.soldier_id); } },
          h("b", null, "עוד פריט ל" + first), h("span", { class: "muted small" }, "סל חדש לאותו חייל")),
        h("button", {
          type: "button", class: "big-link big-link-dark",
          onclick: () => { if (scr.next) resetTo("soldier", { id: scr.next.id }); else resetTo("pick", { mode: "issue", platoon: s ? s.platoon_id : 0 }); },
        }, h("b", null, "החייל הבא"), h("span", { class: "small" }, scr.next ? scr.next.name : "בחירה מהרשימה"))),
      progress,
      h("button", { type: "button", class: "btn-link center-block", onclick: () => resetTo("home") }, "חזרה לבית")));
}

/* ---------- סיום זיכוי ----------
   כמו בסוף החתמה: סיכום לחייל בוואטסאפ, ביטול, והמעבר לבא בתור. */
function screenReturnDone(scr) {
  const op = state.ops.find((o) => o.client_op_id === scr.op);
  if (!op) return screenHome();
  const s = soldierById(op.soldier_id);
  const name = s ? s.name : "החייל";
  const first = name.split(" ")[0];
  const units = op.items.reduce((n, i) => n + i.qty, 0);
  const voided = isVoided(op.client_op_id);
  const rejected = op.status === "rejected";

  let status;
  if (voided) status = h("span", { class: "pill pill-void" }, "הזיכוי בוטל");
  else if (op.status === "pending") status = h("span", { class: "pill offline" }, navigator.onLine ? "שולח לשרת…" : "שמור בטלפון · יישלח כשתחזור קליטה");
  else if (rejected) status = h("span", { class: "pill pill-error" }, "השרת דחה: " + (op.error || ""));
  else status = h("span", { class: "pill online" }, icon("check", 14), "נשמר בשרת");

  const left = s ? holdingsOf(s.id) : [];
  // מי עוד חתום על ציוד במחלקה שלו
  const others = s ? state.snap.soldiers.filter((x) => x.platoon_id === s.platoon_id && x.id !== s.id && holdingsOf(x.id).length) : [];
  const next = others[0] || null;
  const names = others.slice(0, 5).map((x) => x.name).join(", ") + (others.length > 5 ? " ועוד " + (others.length - 5) : "");
  // מחליפים את מסך הסיום (והכרטיס שמתחתיו), כדי שחזרה תוביל לרשימה שממנה הגיעו
  const replaceTop = (count, entry) => {
    state.stack.splice(-count, count, entry);
    try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
    render(true);
  };
  const progress = s ? h("section", { class: "card stack-sm" },
    h("h2", { class: "sec" }, "מצב הזיכוי ב" + platoonName(s.platoon_id)),
    h("span", { class: "muted-dark" }, others.length === 1 ? "עוד חייל אחד חתום על ציוד: " + names + "."
      : others.length ? "עוד " + others.length + " חיילים חתומים על ציוד: " + names + "."
        : left.length ? "חוץ מ" + first + ", אף חייל לא חתום על ציוד." : "אף חייל כבר לא חתום על ציוד."),
    others.length || left.length ? h("button", { type: "button", class: "btn-link", onclick: () => go("unreturned", { platoon: s.platoon_id }) }, "לרשימת טרם זיכו") : null) : null;

  return h("div", { class: "screen" },
    h("section", { class: "done-head" + (voided ? " done-void" : "") },
      h("span", { class: "done-icon", "aria-hidden": "true" }, icon(voided ? "undo" : "check", 46)),
      h("h1", null, (voided ? "בוטל הזיכוי של " : "נרשם זיכוי ל") + name),
      h("span", { class: "done-sub" }, voided ? "הפריטים נרשמו שוב על " + first : op.items.length + " סוגי פריטים · " + units + " יחידות חזרו למחסן"),
      status),
    h("main", { class: "stack pad" },
      voided || rejected ? null : waSummaryButton(op, "btn btn-ghost btn-xl btn-wa"),
      voided || rejected ? null : h("button", { type: "button", class: "btn btn-danger btn-xl", onclick: () => confirmSoldierOpVoid(op.client_op_id, "return", name) },
        icon("undo", 20), "בטל את הזיכוי הזה"),
      h("div", { class: "two" },
        s && left.length ? h("button", {
          type: "button", class: "big-link",
          onclick: () => { state.sop = { soldierId: s.id, kind: "return", qty: new Map(), busy: false, review: false }; replaceTop(1, { name: "soldierop", id: s.id, kind: "return" }); },
        }, h("b", null, "עוד זיכוי ל" + first), h("span", { class: "muted small" }, "עדיין חתום על " + (left.length === 1 ? "סוג אחד" : left.length + " סוגים")))
          : h("button", { type: "button", class: "big-link", onclick: back },
            h("b", null, "לכרטיס של " + first), h("span", { class: "muted small" }, "אין עליו יותר ציוד חתום")),
        h("button", {
          type: "button", class: "big-link big-link-dark",
          onclick: () => { if (next) replaceTop(2, { name: "soldier", id: next.id }); else resetTo("unreturned"); },
        }, h("b", null, "החייל הבא"), h("span", { class: "small" }, next ? next.name : "מי עוד חתום על ציוד בפלוגה"))),
      progress,
      h("button", { type: "button", class: "btn-link center-block", onclick: () => resetTo("home") }, "חזרה לבית")));
}

function startIssueReplace(soldierId) {
  // מתוך מסך הסיום: חוזר לכרטיס החייל ופותח סל חדש.
  state.basket = { soldierId, items: new Map(), kits: new Set(), adding: false, q: "" };
  state.stack.push({ name: "issue", id: soldierId });
  try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
  render(true);
}

/* ---------- ביטול החתמה ---------- */
async function confirmVoid(clientOpId, name) {
  const local = state.ops.find((o) => o.client_op_id === clientOpId);
  const saved = ((state.snap && state.snap.my_signoffs) || []).find((x) => x.client_op_id === clientOpId);
  const ok = await askConfirm({
    title: "לבטל את ההחתמה של " + name + "?",
    text: local ? "כל הפריטים בטופס יחזרו למחסן:" : saved ? "כל הפריטים בטופס (" + saved.kinds + " סוגים, " + saved.units + " יח׳) יחזרו למחסן." : "כל הפריטים בטופס יחזרו למחסן.",
    lines: local ? itemLines(local.items) : null,
    note: "הביטול נרשם בהיסטוריה.",
    ok: "כן, בטל את ההחתמה", danger: true,
  });
  if (!ok) return;
  voidSignoff(clientOpId, local);
}

async function voidSignoff(clientOpId, local) {
  if (local && local.status === "pending" && !local.sent && !state.syncing) {
    // הטופס עוד לא יצא מהטלפון: פשוט לא שולחים אותו. נשאר רישום מקומי שבוטל.
    local.status = "cancelled";
    await db.putOp(local);
    const v = { client_op_id: newId(), type: "void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "saved", local_only: true, synced_at: 0 };
    await db.putOp(v);
    state.ops.push(v);
    toast("ההחתמה בוטלה. היא לא נשלחה לשרת.");
  } else {
    const v = { client_op_id: newId(), type: "void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "pending" };
    await db.putOp(v);
    state.ops.push(v);
    toast(navigator.onLine ? "מבטל…" : "הביטול שמור בטלפון ויישלח כשתחזור קליטה.");
    sync();
  }
  render(false);
}

/* ---------- שליחת התור לשרת, לפי הסדר ---------- */
function wireOp(o) {
  const out = { client_op_id: o.client_op_id, type: o.type, client_time: o.client_time };
  if (o.type === "issue") Object.assign(out, { soldier_id: o.soldier_id, items: o.items, method: o.method, signature: o.signature, digits: o.digits });
  else if (o.type === "soldier_op") Object.assign(out, { kind: o.kind, soldier_id: o.soldier_id, items: o.items });
  else if (o.type === "battalion") Object.assign(out, { kind: o.kind, holder_id: o.holder_id, holder_name: o.holder_name, form_number: o.form_number, lines: o.lines.map((l) => (l.item_id ? { item_id: l.item_id, qty: l.qty } : { item_name: l.item_name, qty: l.qty })) });
  else out.target_client_op_id = o.target_client_op_id;
  return out;
}

/* refresh: לטעון נתונים מהשרת בסוף גם אם לא נשלחה שום פעולה (לחיצה על הכפתור, חזרה לאפליקציה) */
async function sync(manual, refresh) {
  if (state.syncing || !state.user) return;
  state.syncing = true;
  let sent = false;
  try {
    for (;;) {
      const pending = state.ops.filter((o) => o.status === "pending").sort((a, b) => a.client_time.localeCompare(b.client_time)).slice(0, 20);
      if (!pending.length) break;
      // מסמנים לפני השליחה: אם התשובה תאבד, אולי השרת כבר שמר, ואז ביטול חייב לעבור דרך השרת
      for (const o of pending) if (!o.sent) { o.sent = true; await db.putOp(o); }
      const { status, data } = await api("/api/ops", { ops: pending.map(wireOp) });
      if (status === 401) { needLogin(); return; }
      if (status === 403) { toast("אין לך הרשאה לפעולה הזו."); break; }
      if (status !== 200) break;
      let stop = false;
      for (const r of data.results || []) {
        const op = state.ops.find((o) => o.client_op_id === r.client_op_id);
        if (!op) continue;
        if (r.status === "saved" || r.status === "duplicate") {
          op.status = r.status; op.synced_at = Date.now(); sent = true;
          if (r.needs_review) op.needs_review = true;
        } else if (r.status === "rejected") {
          op.status = "rejected"; op.error = r.error; sent = true;
          toast("פעולה נדחתה: " + r.error);
        } else { stop = true; }
        await db.putOp(op);
      }
      if (stop || !(data.results || []).length) break;
    }
  } catch (e) {
    if (manual) toast("אין חיבור לשרת. ננסה שוב בעוד רגע.");
  } finally {
    state.syncing = false;
  }
  if (sent || refresh) await loadSnapshot();
  else refreshCurrent();
}

/* בונה מחדש את המסך הנוכחי, חוץ ממסך החתימה (לא מוחקים לחייל את מה שצייר) */
function refreshCurrent() {
  if (current().name === "sign" || (current().name === "desk" && state.desk && state.desk.drawing)) refreshNet();
  else render(false);
}

async function loadSnapshot() {
  try {
    const { status, data } = await api("/api/snapshot");
    if (status === 401) { needLogin(); return false; }
    if (status !== 200) return false;
    data.fetched_at = Date.now();
    state.snap = data;
    state.user = data.me;
    saveUser(data.me);
    await db.set("snapshot", data);
    await pruneOps();
    refreshCurrent();
    return true;
  } catch (e) {
    refreshCurrent();
    return false;
  }
}

/* מנקה פעולות ישנות שכבר משתקפות בשרת */
async function pruneOps() {
  const fetchedAt = state.snap.fetched_at;
  const dayAgo = Date.now() - 86400000;
  const keep = [];
  for (const o of state.ops) {
    const done = o.status === "saved" || o.status === "duplicate" || o.status === "cancelled";
    if (done && (o.synced_at || 0) < fetchedAt && o.client_time < new Date(dayAgo).toISOString()) await db.delOp(o.client_op_id);
    else keep.push(o);
  }
  state.ops = keep;
}

function needLogin() {
  state.user = null;
  saveUser(null);
  showView("login");
  loginError(pendingCount() ? "צריך להיכנס שוב. הפעולות שלך שמורות ויישלחו אחרי הכניסה." : "");
}

async function logout() {
  const pending = pendingCount();
  const ok = await askConfirm({
    title: "להתנתק מהמכשיר הזה?",
    text: pending ? null : "כדי לחזור צריך להיכנס שוב עם הטלפון והסיסמה.",
    note: pending ? "יש " + pending + " פעולות שעוד לא נשלחו לשרת. אם תתנתק עכשיו הן יימחקו ולא יישמרו." : null,
    ok: pending ? "התנתק ומחק " + pending + " פעולות" : "התנתק", danger: !!pending,
  });
  if (!ok) return;
  try { await api("/api/logout", {}); } catch (e) { /* בלי רשת: מנתקים מקומית */ }
  await db.clearOps();
  await db.del("snapshot");
  state.ops = []; state.snap = null; state.user = null; state.users = null; state.stack = [{ name: "home" }];
  saveUser(null);
  showView("login");
}

/* ===================== דוחות ===================== */
function shortagesBySoldier() {
  const qty = new Map();  // "soldier:item" -> כמות
  const add = (sid, iid, d) => { const k = sid + ":" + iid; qty.set(k, Math.max(0, (qty.get(k) || 0) + d)); };
  for (const sh of state.snap.shortages || []) add(sh.soldier_id, sh.item_id, sh.qty);
  for (const op of overlayOps()) {
    if (op.type === "soldier_op" && op.kind !== "return") for (const it of op.items) add(op.soldier_id, it.id, op.kind === "shortage" ? it.qty : -it.qty);
    if (op.type === "soldier_op_void") {
      const t = soldierOpById(op.target_client_op_id);
      if (t && t.kind !== "return") for (const it of t.items) add(t.soldier_id, it.id, t.kind === "shortage" ? -it.qty : it.qty);
    }
  }
  const map = new Map();
  for (const [k, q] of qty) {
    if (q <= 0) continue;
    const [sid, iid] = k.split(":").map(Number);
    if (!map.has(sid)) map.set(sid, []);
    const item = itemById(iid);
    map.get(sid).push({ id: iid, name: item ? item.name : "פריט", qty: q });
  }
  return map;
}

function notSignedSoldiers(platoonId) {
  return state.snap.soldiers.filter((s) => (!platoonId || s.platoon_id === platoonId) && holdingsOf(s.id).length === 0);
}

function offlineDataNote() {
  return h("p", { class: "note" }, icon("info", 18),
    h("span", null, (navigator.onLine ? "הנתונים עודכנו " : "בלי קליטה: מוצגים הנתונים השמורים בטלפון מ־") + timeLabel(state.snap.server_time) + "."));
}

function screenReports() {
  const stock = state.snap.has_stock;
  const shortCount = (state.snap.shortages || []).reduce((n, x) => n + x.qty, 0);
  const notSigned = notSignedSoldiers(0).length;
  const lowItems = stock ? state.snap.items.filter((i) => i.total > 0 && availableOf(i.id) <= Math.max(1, Math.round(i.total * 0.1))).length : 0;

  const tile = (ic, title, sub, onclick, count, warn) =>
    h("button", { type: "button", class: "rtile", onclick },
      h("span", { class: "rtile-top" }, icon(ic, 26), count ? h("span", { class: "count" + (warn ? " count-warn" : "") }, String(count)) : null),
      h("b", null, title), h("span", { class: "row-sub" }, sub));

  const exportRow = (kind, title, sub) =>
    h("li", { class: "row" },
      icon("file", 22, "muted-ic"),
      h("span", { class: "row-main" }, h("span", { class: "row-title" }, title), h("span", { class: "row-sub" }, sub)),
      navigator.onLine
        ? h("a", { class: "btn btn-ghost btn-sm", href: "/api/export/" + kind }, "הורד")
        : h("span", { class: "muted small" }, "צריך קליטה"));

  return h("div", { class: "screen" },
    topbar("דוחות"),
    h("main", { class: "stack pad" },
      h("div", { class: "rtiles" },
        tile("people", "דוח מחלקה", "מי חתום על מה, לפי חייל", () => go("platoon", {})),
        tile("person", "טרם חתמו", "חיילים בלי אף פריט", () => go("platoon", { onlyEmpty: true }), notSigned, true),
        stock ? tile("box", "מצב מחסן", "במחסן, מוחתם, חסר", () => go("warehouse"), lowItems, true) : null,
        stock ? tile("warn", "דוח חוסרים", "פריטים שדווחו חסרים", () => go("shortages"), shortCount, true) : null,
        tile("undo", "טרם זיכו", "מי עוד חתום על ציוד" + (stock ? ", עם תזכורת בוואטסאפ" : ""), () => go("unreturned"), stillHolding().length, false)),
      stock ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "יצוא לאקסל"),
        h("ul", { class: "list" },
          exportRow("full", "דוח ציוד מלא", "גיליון לכל מחלקה"),
          exportRow("shortage", "דוח חוסרים", "כל הפלוגה"),
          exportRow("battalion", "ציוד מול הגדוד", "מלאי ומי מחזיק")),
        h("span", { class: "muted small" }, "אותם קבצים שהבוט שולח. הקובץ יורד ישירות לטלפון או למחשב.")) : null,
      offlineDataNote()));
}

function screenPlatoon(scr) {
  if (!scr.platoon) {
    const recent = (state.snap.recent_soldiers || []).map(soldierById).find(Boolean);
    scr.platoon = recent ? recent.platoon_id : (state.snap.platoons[0] || {}).id;
  }
  scr.open = scr.open || {};
  const shorts = state.snap.has_stock ? shortagesBySoldier() : new Map();
  const mates = state.snap.soldiers.filter((s) => s.platoon_id === scr.platoon);
  const rows = mates.map((s) => ({ s, held: holdingsOf(s.id), sh: shorts.get(s.id) || [] }));
  const signed = rows.filter((r) => r.held.length).length;
  const openShort = rows.reduce((n, r) => n + r.sh.reduce((m, x) => m + x.qty, 0), 0);
  const pct = mates.length ? Math.round((signed / mates.length) * 100) : 0;
  const shown = (scr.onlyEmpty ? rows.filter((r) => !r.held.length) : rows)
    .sort((a, b) => (a.held.length ? 1 : 0) - (b.held.length ? 1 : 0) || a.s.name.localeCompare(b.s.name, "he"));

  const fill = h("div", { class: "bar-fill" });
  fill.style.width = pct + "%";

  const chips = h("div", { class: "chips chips-scroll", role: "group", "aria-label": "בחירת מחלקה" },
    state.snap.platoons.map((p) => h("button", {
      type: "button", class: "chip" + (scr.platoon === p.id ? " chip-on" : ""), "aria-pressed": scr.platoon === p.id ? "true" : "false",
      onclick: () => { scr.platoon = p.id; scr.open = {}; render(false); },
    }, shortPlatoon(p.name))));

  return h("div", { class: "screen" },
    topbar("דוח מחלקה", null, { below: chips }),
    h("main", { class: "stack-sm pad" },
      h("div", { class: "card stack-sm" },
        h("div", { class: "row-between" },
          h("span", null, h("b", { class: "big-num" }, String(signed)), " מתוך " + mates.length + " חתומים על ציוד"),
          state.snap.has_stock ? h("span", { class: openShort ? "warn-text" : "muted" }, openShort ? openShort + " חוסרים פתוחים" : "אין חוסרים") : null),
        h("div", { class: "bar-track", role: "img", "aria-label": pct + " אחוז חתומים" }, fill)),
      h("div", { class: "seg", role: "group", "aria-label": "סינון" },
        h("button", { type: "button", class: "seg-btn" + (!scr.onlyEmpty ? " seg-on" : ""), "aria-pressed": !scr.onlyEmpty ? "true" : "false", onclick: () => { scr.onlyEmpty = false; render(false); } }, "כל החיילים"),
        h("button", { type: "button", class: "seg-btn" + (scr.onlyEmpty ? " seg-on" : ""), "aria-pressed": scr.onlyEmpty ? "true" : "false", onclick: () => { scr.onlyEmpty = true; render(false); } }, "טרם חתמו (" + (mates.length - signed) + ")")),
      shown.length ? h("ul", { class: "list" }, shown.map((r) => reportRow(r, scr)))
        : h("p", { class: "card muted center" }, scr.onlyEmpty ? "כל החיילים במחלקה חתומים על ציוד." : "אין חיילים במחלקה."),
      offlineDataNote()));
}

function reportRow(r, scr) {
  const units = r.held.reduce((n, x) => n + x.qty, 0);
  const open = !!scr.open[r.s.id];
  const sub = r.held.length ? r.held.length + " סוגים · " + units + " יח׳" : null;
  return h("li", null,
    h("button", {
      type: "button", class: "row report-row", "aria-expanded": open ? "true" : "false",
      onclick: () => { scr.open[r.s.id] = !open; render(false); },
    },
      h("span", { class: "row-main" },
        h("span", { class: "row-title" }, r.s.name),
        sub ? h("span", { class: "row-sub" }, sub) : null),
      r.sh.length ? h("span", { class: "tag tag-danger" }, "חוסר " + r.sh.reduce((n, x) => n + x.qty, 0)) : null,
      r.held.length ? icon(open ? "minus" : "plus", 18, "chev") : h("span", { class: "tag tag-warn" }, "טרם חתם")),
    open || (!r.held.length && r.sh.length) ? h("div", { class: "report-detail" },
      h("div", { class: "chips" },
        r.held.map((x) => h("span", { class: "ichip" }, x.name + " " + x.qty)),
        r.sh.map((x) => h("span", { class: "ichip ichip-danger" }, "חסר: " + x.name + (x.qty > 1 ? " " + x.qty : "")))),
      h("button", { type: "button", class: "btn-link", onclick: () => go("soldier", { id: r.s.id }) }, "לכרטיס החייל")) : null);
}

function screenWarehouse(scr) {
  scr.q = scr.q || "";
  const q = scr.q.trim();
  const items = state.snap.items
    .filter((i) => !q || i.name.includes(q))
    .map((i) => {
      const avail = availableOf(i.id);
      const issued = i.issued + (i.available - avail);
      return Object.assign({}, i, { avail, issuedNow: issued, low: i.total > 0 && avail <= Math.max(1, Math.round(i.total * 0.1)) });
    })
    .sort((a, b) => (b.low ? 1 : 0) - (a.low ? 1 : 0) || a.name.localeCompare(b.name, "he"));

  const seg = (cls, value, total) => {
    const el = h("span", { class: "wseg " + cls });
    el.style.width = (total > 0 ? Math.max(0, Math.min(100, (value / total) * 100)) : 0) + "%";
    return el;
  };

  const canEdit = state.user.can_edit;
  return h("div", { class: "screen" + (canEdit ? " screen-footer" : "") },
    topbar("מצב מחסן", null, {
      below: h("label", { class: "search search-sm" }, icon("search", 18),
        h("input", { type: "search", "data-keep": "wh", placeholder: "חפש פריט", value: scr.q, "aria-label": "חיפוש פריט", oninput: (e) => { scr.q = e.target.value; render(false); } })),
    }),
    h("main", { class: "stack-sm pad" },
      h("div", { class: "legend" },
        h("span", null, h("i", { class: "wseg-key wseg-issued" }), "מוחתם"),
        h("span", null, h("i", { class: "wseg-key wseg-missing" }), "חסר"),
        h("span", null, h("i", { class: "wseg-key wseg-free" }), "במחסן")),
      h("ul", { class: "list" }, items.map((i) => h("li", { class: "wrow" + (i.low ? " row-warn" : "") },
        canEdit ? h("button", { type: "button", class: "wrow-edit", "aria-label": "עדכון כמות: " + i.name, onclick: () => go("stockedit", { id: i.id }) }) : null,
        h("div", { class: "row-between" },
          h("span", { class: "row-title" }, i.name),
          h("span", { class: i.low ? "warn-text" : "" }, h("b", { class: "big-num-sm" }, String(Math.max(i.avail, 0))), " במחסן")),
        i.total > 0 ? h("div", { class: "wbar", role: "img", "aria-label": i.issuedNow + " מוחתם, " + i.missing + " חסר, " + i.avail + " במחסן, מתוך " + i.total },
          seg("wseg-issued", i.issuedNow, i.total), seg("wseg-missing", i.missing, i.total)) : null,
        h("span", { class: "row-sub" }, "סה״כ " + i.total + " · מוחתם " + i.issuedNow + (i.missing ? " · חסר " + i.missing : "") + (i.avail < 0 ? " · לפי הרישום יצאו יותר ממה שיש" : ""))))),
      canEdit ? h("p", { class: "muted small center" }, "לחיצה על פריט: עדכון כמות, תרומה או ספירה") : null,
      offlineDataNote()),
    canEdit ? h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-ghost btn-xl", onclick: () => go("stockedit", { id: 0 }) }, icon("plus", 20), "פריט חדש במחסן")) : null);
}

/* מתי נפתח החוסר הראשון של כל חייל (מהשרת). חוסר שעוד לא נשלח מהטלפון: היום. */
function shortageSince() {
  const m = new Map();
  for (const sh of state.snap.shortages || []) {
    if (!sh.since) continue;
    const cur = m.get(sh.soldier_id);
    if (!cur || sh.since < cur) m.set(sh.soldier_id, sh.since);
  }
  return m;
}

function screenShortages() {
  const shorts = shortagesBySoldier();
  const since = shortageSince();
  const byItem = new Map();
  for (const list of shorts.values()) for (const x of list) {
    const cur = byItem.get(x.id) || { name: x.name, qty: 0, people: 0 };
    cur.qty += x.qty; cur.people += 1; byItem.set(x.id, cur);
  }
  const itemRows = Array.from(byItem.values()).sort((a, b) => b.qty - a.qty || a.name.localeCompare(b.name, "he"));
  // גם חיילים שהוסרו מהמערכת ונשאר להם חוסר פתוח, מסומנים "הוסר", בסוף המחלקה שלהם
  const people = state.snap.soldiers.concat(state.snap.former_soldiers || []);
  const groups = state.snap.platoons.map((p) => ({
    p, rows: people.filter((s) => s.platoon_id === p.id && shorts.has(s.id)).map((s) => ({ s, sh: shorts.get(s.id) })),
  })).filter((g) => g.rows.length);
  const total = itemRows.reduce((n, x) => n + x.qty, 0);
  const nPeople = groups.reduce((n, g) => n + g.rows.length, 0);

  return h("div", { class: "screen" },
    topbar("דוח חוסרים", total ? (total === 1 ? "פריט אחד חסר" : total + " פריטים חסרים") + " אצל " + (nPeople === 1 ? "חייל אחד" : nPeople + " חיילים") : null, { subWarn: true }),
    h("main", { class: "stack pad" },
      itemRows.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "מה חסר"),
        h("ul", { class: "list" }, itemRows.map((x) => h("li", { class: "row row-tight" },
          h("span", { class: "row-main" }, h("span", { class: "row-title" }, x.name),
            h("span", { class: "row-sub" }, x.people === 1 ? "אצל חייל אחד" : "אצל " + x.people + " חיילים")),
          h("b", { class: "qty qty-danger" }, String(x.qty)))))) : null,
      groups.length ? h("h2", { class: "sec" }, "אצל מי") : null,
      groups.length ? groups.map((g) => h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, g.p.name + " · " + g.rows.length),
        h("ul", { class: "list" }, g.rows.map((r) => h("li", null,
          h("button", { type: "button", class: "row report-row", onclick: () => go("soldier", { id: r.s.id }) },
            h("span", { class: "row-main" },
              h("span", { class: "row-title" }, r.s.name),
              h("span", { class: "row-sub row-sub-danger" }, r.sh.map((x) => x.name + " " + x.qty).join(", ")),
              h("span", { class: "row-sub" }, since.get(r.s.id) ? "חסר מאז " + dateLabel(since.get(r.s.id)) : "דווח עכשיו, עוד לא נשלח")),
            r.s.removed ? h("span", { class: "tag tag-warn" }, "הוסר") : null,
            icon("chev", 20, "chev"))))))) : h("p", { class: "card muted center" }, "אין חוסרים פתוחים."),
      h("p", { class: "note" }, icon("info", 18), h("span", null, "דיווח חוסר וסגירה שלו: מכרטיס החייל.")),
      offlineDataNote()));
}

/* ===================== טרם זיכו =====================
   מי עוד מחזיק ציוד, לפי מחלקה, עם תזכורת בוואטסאפ לכל חייל. התאריך האחרון לזיכוי ומי כבר קיבל
   תזכורת נשמרים במכשיר בלבד: זה כלי עבודה של מי שמזכיר, ולא נתון של הפלוגה. */
const RETURN_BY_KEY = "returnBy";
const REMINDED_KEY = "returnReminded";
const HEB_DAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"];

function readLocal(key, fallback) {
  try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch (e) { return fallback; }
}
function writeLocal(key, value) {
  try { value === null || value === undefined ? localStorage.removeItem(key) : localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* מצב פרטי */ }
}
function todayYmd() {
  const t = new Date();
  return t.getFullYear() + "-" + String(t.getMonth() + 1).padStart(2, "0") + "-" + String(t.getDate()).padStart(2, "0");
}
/* "2026-12-24" -> "יום חמישי, 24.12" */
function dayLabel(ymd) {
  const [y, m, d] = ymd.split("-").map(Number);
  return "יום " + HEB_DAYS[new Date(y, m - 1, d).getDay()] + ", " + d + "." + m;
}

/* חיילים שעדיין חתומים על ציוד (כולל פעולות שעוד לא נשלחו) */
function stillHolding() {
  return state.snap.soldiers.map((s) => ({ s, held: holdingsOf(s.id) })).filter((r) => r.held.length);
}

function waReturnHref(s, held, by) {
  if (!s.phone) return null;
  const lines = held.map((x) => "• " + x.name + (x.qty > 1 ? " × " + x.qty : ""));
  const late = by && todayYmd() > by;
  const ask = !by ? "נא להחזיר אותו לרס״פ בהקדם."
    : late ? "התאריך האחרון לזיכוי היה " + dayLabel(by) + ". נא להחזיר אותו לרס״פ בהקדם."
      : "נא להחזיר אותו לרס״פ עד " + dayLabel(by) + ".";
  const text = ["שלום " + s.name.split(" ")[0] + ",", "לפי הרישום, עדיין חתום עליך ציוד של הפלוגה:", ""]
    .concat(lines, ["", ask, "אם כבר החזרת או שמשהו ברשימה לא נכון, עדכן אותי."]).join("\n");
  return waLink(s.phone, text);
}

function screenUnreturned(scr) {
  if (scr.platoon === undefined) scr.platoon = 0;
  const canRemind = !!state.snap.has_stock;  // טלפונים של חיילים נשלחים רק להרשאה מלאה ולמפל״ג
  const by = readLocal(RETURN_BY_KEY, null);
  const late = !!by && todayYmd() > by;
  const all = stillHolding();
  // סימון "קיבל תזכורת" נמחק כשהחייל כבר לא מחזיק ציוד, כדי שלא יופיע בגיוס הבא.
  // רק אצל מי ששולח תזכורות: סמל שרואה מחלקה אחת לא ימחק סימונים של מחלקות אחרות באותו מכשיר.
  const keep = {};
  if (canRemind) {
    const reminded = readLocal(REMINDED_KEY, {});
    const holding = new Set(all.map((r) => String(r.s.id)));
    for (const [id, day] of Object.entries(reminded)) if (holding.has(id)) keep[id] = day;
    if (Object.keys(keep).length !== Object.keys(reminded).length) writeLocal(REMINDED_KEY, keep);
  }

  const rows = all.filter((r) => !scr.platoon || r.s.platoon_id === scr.platoon);
  const groups = state.snap.platoons.map((p) => ({ p, rows: rows.filter((r) => r.s.platoon_id === p.id) })).filter((g) => g.rows.length);
  const count = (pid) => all.filter((r) => r.s.platoon_id === pid).length;
  const chips = state.snap.platoons.length > 1 ? h("div", { class: "chips chips-scroll", role: "group", "aria-label": "סינון לפי מחלקה" },
    [{ id: 0, name: "הכל" }].concat(state.snap.platoons).map((p) => h("button", {
      type: "button", class: "chip" + (scr.platoon === p.id ? " chip-on" : ""), "aria-pressed": scr.platoon === p.id ? "true" : "false",
      onclick: () => { scr.platoon = p.id; render(false); },
    }, (p.id ? shortPlatoon(p.name) : p.name) + " · " + (p.id ? count(p.id) : all.length)))) : null;

  const dateBox = canRemind ? h("div", { class: "card stack-sm" + (late ? " card-warn" : "") },
    h("div", { class: "row-between" },
      h("label", { class: "label", for: "return-by" }, "תאריך אחרון לזיכוי"),
      by ? h("button", { type: "button", class: "btn-link", onclick: () => { writeLocal(RETURN_BY_KEY, null); render(false); } }, "הסר תאריך") : null),
    h("input", {
      id: "return-by", type: "date", class: "field", value: by || "",
      onchange: (e) => { writeLocal(RETURN_BY_KEY, e.target.value || null); render(false); },
    }),
    h("span", { class: late ? "warn-text" : "muted small" },
      !by ? "לא חובה. אם תבחר תאריך, הוא ייכנס להודעת התזכורת."
        : late ? "התאריך עבר, וכל מי שברשימה באיחור. ההודעה תבקש להחזיר בהקדם."
          : "ההודעה תבקש להחזיר עד " + dayLabel(by) + ".")) : null;

  return h("div", { class: "screen" },
    topbar("טרם זיכו", !all.length ? null : all.length === 1 ? "חייל אחד עדיין חתום על ציוד" : all.length + " חיילים עדיין חתומים על ציוד", { below: chips }),
    h("main", { class: "stack pad" },
      dateBox,
      groups.length ? groups.map((g) => h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, g.p.name + " · " + g.rows.length),
        h("ul", { class: "list" }, g.rows.map((r) => unreturnedRow(r, by, keep, canRemind)))))
        : h("p", { class: "card muted center" }, all.length ? "כל החיילים במחלקה זיכו." : "אף חייל לא חתום על ציוד."),
      canRemind ? h("p", { class: "note" }, icon("info", 18), h("span", null,
        "\"תזכורת\" פותח את הוואטסאפ שלך עם הודעה מוכנה לחייל, עם רשימת הציוד שלו. ההודעה נשלחת רק כשלוחצים שלח בוואטסאפ.")) : null,
      offlineDataNote()));
}

function unreturnedRow(r, by, reminded, canRemind) {
  const units = r.held.reduce((n, x) => n + x.qty, 0);
  const day = reminded[String(r.s.id)];
  const href = canRemind ? waReturnHref(r.s, r.held, by) : null;
  const mark = () => {
    const all = readLocal(REMINDED_KEY, {});
    all[String(r.s.id)] = todayYmd();
    writeLocal(REMINDED_KEY, all);
    // אחרי שהקישור נפתח, ולא בזמן הלחיצה, כדי לא להחליף את הקישור באמצע
    setTimeout(() => render(false), 400);
  };
  return h("li", { class: "row" },
    h("button", { type: "button", class: "row-main row-pick", onclick: () => go("soldier", { id: r.s.id }) },
      h("span", { class: "row-title" }, r.s.name),
      h("span", { class: "row-sub" }, (r.held.length === 1 ? "סוג אחד" : r.held.length + " סוגים") + " · " + units + " יח׳"
        + (day ? " · תזכורת " + (day === todayYmd() ? "היום" : dayLabel(day).split(", ")[1]) : ""))),
    href ? h("a", {
      class: "btn btn-ghost btn-sm" + (day ? " btn-done" : ""), href, target: "_blank", rel: "noopener noreferrer",
      "aria-label": "תזכורת בוואטסאפ ל" + r.s.name, onclick: mark,
    }, icon(day ? "check" : "chat", 18), "תזכורת")
      : canRemind ? h("span", { class: "muted small" }, "אין טלפון") : null);
}

/* ===================== מול הגדוד ===================== */
const batData = () => (state.snap && state.snap.battalion) || null;
function cleanName(s) { return (s || "").split(/\s+/).filter(Boolean).join(" "); }

/* מלאי מול הגדוד, כולל רישומים שעוד לא נשלחו או שעוד לא משתקפים בשרת */
function batView() {
  const b = batData() || { items: [], holders: [], holdings: [], my_ops: [] };
  const holders = new Map(b.holders.map((x) => [String(x.id), { key: String(x.id), id: x.id, name: x.name }]));
  const items = new Map(b.items.map((x) => [String(x.id), { key: String(x.id), id: x.id, name: x.name, total: x.total }]));
  const hold = new Map();
  const cell = (hk) => { if (!hold.has(hk)) hold.set(hk, new Map()); return hold.get(hk); };
  for (const x of b.holdings) cell(String(x.holder_id)).set(String(x.item_id), x.qty);

  const holderKey = (id, name) => {
    if (id) return String(id);
    const n = cleanName(name);
    for (const x of holders.values()) if (x.name === n) return x.key;
    const k = "n:" + n;
    if (!holders.has(k)) holders.set(k, { key: k, id: null, name: n });
    return k;
  };
  const itemKey = (id, name) => {
    if (id) return String(id);
    const n = cleanName(name);
    for (const x of items.values()) if (x.name === n) return x.key;
    const k = "n:" + n;
    if (!items.has(k)) items.set(k, { key: k, id: null, name: n, total: 0 });
    return k;
  };
  const apply = (op, sign) => {
    const hk = holderKey(op.holder_id, op.holder_name);
    for (const ln of op.lines || []) {
      const ik = itemKey(ln.item_id, ln.item_name);
      const d = (op.kind === "issue" ? 1 : -1) * sign * ln.qty;
      const m = cell(hk);
      m.set(ik, Math.max(0, (m.get(ik) || 0) + d));
      const it = items.get(ik);
      if (it) it.total = Math.max(0, it.total + d);
    }
  };
  const localById = new Map(state.ops.map((o) => [o.client_op_id, o]));
  const serverById = new Map(b.my_ops.map((o) => [o.client_op_id, o]));
  for (const op of overlayOps()) {
    if (op.type === "battalion") apply(op, 1);
    else if (op.type === "battalion_void") {
      const t = localById.get(op.target_client_op_id) || serverById.get(op.target_client_op_id);
      if (t) apply(t, -1);
    }
  }
  const held = (hk) => Array.from(hold.get(hk) || [], ([ik, qty]) => ({ key: ik, item: items.get(ik), qty }))
    .filter((x) => x.qty > 0 && x.item).sort((a, c) => a.item.name.localeCompare(c.item.name, "he"));
  return { holders, items, hold, held, holderKey, itemKey };
}

function batVoided(id) {
  return state.ops.some((o) => o.type === "battalion_void" && o.target_client_op_id === id && o.status !== "rejected");
}

function batRecent() {
  const rows = [];
  const seen = new Set();
  for (const op of state.ops.filter((o) => o.type === "battalion")) {
    seen.add(op.client_op_id);
    rows.push({ op, status: op.status, error: op.error, voided: batVoided(op.client_op_id) });
  }
  for (const op of (batData() || { my_ops: [] }).my_ops) {
    if (seen.has(op.client_op_id)) continue;
    rows.push({ op, status: "saved", voided: op.voided || batVoided(op.client_op_id) });
  }
  return rows.sort((a, b) => (b.op.client_time || b.op.time).localeCompare(a.op.client_time || a.op.time)).slice(0, 8);
}

function batOpLabel(op, v) {
  const holder = op.holder_name || (v.holders.get(String(op.holder_id)) || {}).name || "איש מפל״ג";
  const units = (op.lines || []).reduce((n, l) => n + l.qty, 0);
  const names = (op.lines || []).map((l) => (l.item_name || (v.items.get(String(l.item_id)) || {}).name || "פריט") + " " + l.qty);
  return { holder, units, names };
}

function batRow(r, v) {
  const op = r.op;
  const { holder, names } = batOpLabel(op, v);
  let sub, dot;
  if (r.voided) { sub = "בוטל"; dot = "dot-void"; }
  else if (r.status === "pending") { sub = "ממתין לשליחה"; dot = "dot-pending"; }
  else if (r.status === "rejected") { sub = "נדחה: " + (r.error || ""); dot = "dot-error"; }
  else { sub = "נשמר"; dot = "dot-ok"; }
  return h("li", { class: "row" },
    h("span", { class: "dot " + dot, "aria-hidden": "true" }),
    h("span", { class: "row-main" },
      h("span", { class: "row-title" }, (op.kind === "issue" ? "חתמנו · " : "זיכינו · ") + holder),
      h("span", { class: "row-sub" }, names.slice(0, 3).join(", ") + (names.length > 3 ? " ועוד " + (names.length - 3) : "")),
      h("span", { class: "row-sub" }, (op.form_number ? "טופס " + op.form_number + " · " : "") + sub + " · " + timeLabel(op.client_time || op.time))),
    !r.voided && r.status !== "rejected"
      ? h("button", { type: "button", class: "btn btn-ghost btn-sm btn-undo", "aria-label": "בטל את הרישום של " + holder, onclick: () => batConfirmVoid(op, holder) }, icon("undo", 16), "בטל")
      : null);
}

function screenBattalion(scr) {
  if (!batData()) return screenHome();
  scr.tab = scr.tab || "items";
  scr.q = scr.q || "";
  const v = batView();
  const q = scr.q.trim();
  const holderList = Array.from(v.holders.values()).map((x) => ({ x, held: v.held(x.key) }))
    .filter((r) => r.held.length || r.x.id).sort((a, b) => a.x.name.localeCompare(b.x.name, "he"));
  const byItem = new Map();
  for (const r of holderList) for (const hi of r.held) {
    if (!byItem.has(hi.key)) byItem.set(hi.key, []);
    byItem.get(hi.key).push({ name: r.x.name, qty: hi.qty });
  }
  const itemList = Array.from(v.items.values()).filter((i) => i.total > 0 || byItem.has(i.key))
    .sort((a, b) => a.name.localeCompare(b.name, "he"));
  const totalUnits = itemList.reduce((n, i) => n + i.total, 0);
  const activeHolders = holderList.filter((r) => r.held.length).length;

  const stats = h("div", { class: "stats" },
    h("div", { class: "stat" }, h("b", null, String(itemList.length)), h("span", null, "סוגי פריטים")),
    h("div", { class: "stat" }, h("b", null, totalUnits.toLocaleString("he-IL")), h("span", null, "יחידות חתומות")),
    h("div", { class: "stat" }, h("b", null, String(activeHolders)), h("span", null, "אנשי מפל״ג")));

  const tabs = h("div", { class: "seg", role: "group", "aria-label": "תצוגה" },
    [["items", "לפי פריט"], ["holders", "לפי איש מפל״ג"]].map(([k, t]) =>
      h("button", { type: "button", class: "seg-btn" + (scr.tab === k ? " seg-on" : ""), "aria-pressed": scr.tab === k ? "true" : "false", onclick: () => { scr.tab = k; render(false); } }, t)));

  let list;
  if (scr.tab === "items") {
    const shown = itemList.filter((i) => !q || i.name.includes(q));
    list = shown.length ? h("ul", { class: "list" }, shown.map((i) => {
      const hs = byItem.get(i.key) || [];
      const inHand = hs.reduce((n, x) => n + x.qty, 0);
      const free = i.total - inHand;
      return h("li", { class: "wrow" },
        h("div", { class: "row-between" },
          h("span", { class: "row-title" }, i.name),
          h("span", null, h("b", { class: "big-num-sm" }, i.total.toLocaleString("he-IL")), " סה״כ")),
        hs.length ? h("div", { class: "chips" }, hs.map((x) => h("span", { class: "ichip" }, x.name + " " + x.qty))) : null,
        free > 0 ? h("span", { class: "row-sub" }, free + " לא משויכים לאיש מפל״ג") : null);
    })) : h("p", { class: "card muted center" }, q ? "לא נמצא פריט." : "עוד לא נרשם ציוד מול הגדוד.");
  } else {
    const shown = holderList.filter((r) => r.held.length && (!q || r.x.name.includes(q) || r.held.some((x) => x.item.name.includes(q))));
    list = shown.length ? h("ul", { class: "list" }, shown.map((r) => h("li", { class: "wrow" },
      h("div", { class: "row-between" },
        h("span", { class: "row-title" }, r.x.name),
        h("span", null, h("b", { class: "big-num-sm" }, String(r.held.reduce((n, x) => n + x.qty, 0))), " יח׳")),
      h("div", { class: "chips" }, r.held.map((x) => h("span", { class: "ichip" }, x.item.name + " " + x.qty))),
      h("button", { type: "button", class: "btn-link", onclick: () => batStart("return", r.x) }, "זיכוי מ" + r.x.name))))
      : h("p", { class: "card muted center" }, q ? "לא נמצא." : "אף איש מפל״ג לא מחזיק ציוד.");
  }

  const recent = batRecent();
  return h("div", { class: "screen screen-footer" },
    topbar("מול הגדוד", "מה חתום מול הגדוד ואצל מי", { dark: true, below: stats, right: netPill("dark") }),
    h("main", { class: "stack pad" },
      tabs,
      h("label", { class: "search search-sm" }, icon("search", 18),
        h("input", { type: "search", "data-keep": "batq", placeholder: scr.tab === "items" ? "חפש פריט" : "חפש איש מפל״ג או פריט", value: scr.q, "aria-label": "חיפוש", oninput: (e) => { scr.q = e.target.value; render(false); } })),
      list,
      recent.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "רישומים אחרונים שלי"),
        h("ul", { class: "list" }, recent.map((r) => batRow(r, v)))) : null,
      offlineDataNote()),
    h("footer", { class: "footer" },
      h("div", { class: "two" },
        h("button", { type: "button", class: "btn btn-primary btn-xl", onclick: () => batStart("issue") }, icon("plus", 20), "חתמנו"),
        h("button", { type: "button", class: "btn btn-ghost btn-xl", onclick: () => batStart("return") }, icon("undo", 20), "זיכינו"))));
}

function batStart(kind, holder) {
  state.bat = { kind, holderKey: holder ? holder.key : null, newHolder: "", addingHolder: false, lines: [], q: "", form: "", error: "" };
  go("batsign", {});
}

function batLineKey(ln) { return ln.item_id ? String(ln.item_id) : "n:" + ln.item_name; }

function batAddLine(item, name, max) {
  const b = state.bat;
  const ln = item ? { item_id: item.id, item_name: item.name, qty: 1 } : { item_id: null, item_name: cleanName(name), qty: 1 };
  if (!ln.item_name) return;
  const k = batLineKey(ln);
  const ex = b.lines.find((x) => batLineKey(x) === k);
  if (ex) ex.qty = Math.min(ex.qty + 1, max || 99999);
  else b.lines.push(ln);
  b.q = "";
  b.error = "";
  render(false);
}

function screenBatSign() {
  const b = state.bat;
  if (!b || !batData()) return screenHome();
  const v = batView();
  const isIssue = b.kind === "issue";
  const holders = Array.from(v.holders.values()).filter((x) => isIssue || v.held(x.key).length)
    .sort((a, c) => a.name.localeCompare(c.name, "he"));
  const heldNow = b.holderKey ? v.held(b.holderKey) : [];
  const maxOf = (ln) => {
    if (isIssue) return 99999;
    const x = heldNow.find((hi) => hi.item.id === ln.item_id);
    return x ? x.qty : 0;
  };

  const holderChips = h("div", { class: "chips" },
    holders.map((x) => h("button", {
      type: "button", class: "chip" + (b.holderKey === x.key ? " chip-on" : ""), "aria-pressed": b.holderKey === x.key ? "true" : "false",
      onclick: () => { b.holderKey = x.key; b.addingHolder = false; b.newHolder = ""; if (!isIssue) b.lines = []; render(false); },
    }, x.name)),
    isIssue ? h("button", { type: "button", class: "chip" + (b.addingHolder ? " chip-on" : ""), onclick: () => { b.addingHolder = true; b.holderKey = null; render(false); } }, "+ שם חדש") : null);

  const newHolder = b.addingHolder ? h("input", {
    class: "field", type: "text", "data-keep": "newholder", maxlength: "80", placeholder: "שם איש המפל״ג", value: b.newHolder, "aria-label": "שם איש מפל״ג חדש",
    oninput: (e) => { b.newHolder = e.target.value; batFooter(); },
  }) : null;

  const rows = b.lines.map((ln, idx) => {
    const max = maxOf(ln);
    const set = (q) => { ln.qty = Math.max(0, Math.min(q, max)); if (!ln.qty) b.lines.splice(idx, 1); render(false); };
    const isNew = !ln.item_id;
    return h("li", { class: "row basket-row" },
      h("span", { class: "row-main" },
        h("span", { class: "row-title" }, ln.item_name),
        h("span", { class: "row-sub" }, isNew ? "פריט חדש · יתווסף לרשימה" : (isIssue ? "סה״כ כרגע " + ((v.items.get(String(ln.item_id)) || {}).total || 0) : "רשום אצלו " + max))),
      h("span", { class: "stepper" },
        h("button", { type: "button", class: "step-btn", "aria-label": "הפחת " + ln.item_name, onclick: () => set(ln.qty - 1) }, icon("minus", 20)),
        h("input", {
          class: "qty-input", type: "text", inputmode: "numeric", "data-keep": "bq" + idx, value: String(ln.qty), "aria-label": "כמות " + ln.item_name,
          oninput: (e) => { const n = parseInt(e.target.value.replace(/\D/g, ""), 10); ln.qty = isNaN(n) ? 0 : Math.min(n, max); batFooter(); },
          onblur: (e) => { if (!ln.qty) { b.lines.splice(idx, 1); render(false); } else e.target.value = String(ln.qty); },
        }),
        h("button", { type: "button", class: "step-btn step-plus", "aria-label": "הוסף " + ln.item_name, onclick: () => set(ln.qty + 1) }, icon("plus", 20))));
  });

  // הוספת שורה: חיפוש פריט קיים או שם חדש
  let adder = null;
  if (isIssue || b.holderKey) {
    const q = cleanName(b.q);
    const inLines = new Set(b.lines.map(batLineKey));
    let options;
    if (isIssue) options = Array.from(v.items.values()).filter((i) => i.id && !inLines.has(String(i.id)) && (!q || i.name.includes(q)))
      .sort((a, c) => a.name.localeCompare(c.name, "he")).map((i) => ({ item: i, sub: "סה״כ " + i.total, max: 99999 }));
    else options = heldNow.filter((x) => x.item.id && !inLines.has(String(x.item.id)) && (!q || x.item.name.includes(q)))
      .map((x) => ({ item: x.item, sub: "רשום אצלו " + x.qty, max: x.qty }));
    const exact = Array.from(v.items.values()).some((i) => i.name === q);
    adder = h("div", { class: "card stack-sm picker" },
      h("label", { class: "search search-sm" }, icon("search", 18),
        h("input", {
          type: "search", "data-keep": "batitem", maxlength: "80", placeholder: isIssue ? "שם פריט (קיים או חדש)" : "חפש פריט שרשום אצלו", value: b.q, "aria-label": "פריט",
          oninput: (e) => { b.q = e.target.value; render(false); },
          onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); if (options.length === 1) batAddLine(options[0].item, null, options[0].max); else if (isIssue && q && !exact) batAddLine(null, q); } },
        })),
      isIssue && q && !exact ? h("button", { type: "button", class: "add-row", onclick: () => batAddLine(null, q) }, icon("plus", 18), "הוסף פריט חדש: " + q) : null,
      options.length ? h("div", { class: "pick-grid" }, options.slice(0, 30).map((o) =>
        h("button", { type: "button", class: "pick-item", onclick: () => batAddLine(o.item, null, o.max) },
          h("span", null, o.item.name), h("span", { class: "muted small" }, o.sub)))) : null);
  }


  return h("div", { class: "screen screen-footer" },
    topbar(isIssue ? "חתמנו מול הגדוד" : "זיכינו מול הגדוד", isIssue ? "ציוד שנכנס לפלוגה" : "ציוד שחוזר לגדוד", { noMenu: true }),
    h("main", { class: "stack pad" },
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, isIssue ? "אצל איזה איש מפל״ג?" : "מאיזה איש מפל״ג?"),
        holders.length || isIssue ? holderChips : h("p", { class: "muted" }, "אף איש מפל״ג לא מחזיק ציוד."),
        newHolder),
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, rows.length ? "פריטים ברישום (אפשר להקליד כמות)" : (isIssue || b.holderKey ? "הוסף פריטים" : "בחר קודם איש מפל״ג")),
        rows.length ? h("ul", { class: "list" }, rows) : null,
        adder),
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, "מספר טופס (לא חובה)"),
        h("input", { class: "field", type: "text", inputmode: "numeric", "data-keep": "batform", maxlength: "40", placeholder: "לדוגמה 4471", value: b.form, "aria-label": "מספר טופס", oninput: (e) => { b.form = e.target.value; } })),
      h("p", { class: "note" }, icon("info", 18), h("span", null, isIssue
        ? "בלי חתימה: זה רישום למעקב. הפריטים נוספים לסה״כ של הפלוגה ונרשמים אצל איש המפל״ג."
        : "הפריטים יורדים מאיש המפל״ג ומהסה״כ של הפלוגה.")),
      b.error ? h("p", { class: "error", role: "alert" }, b.error) : null),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl btn-split", "data-batsave": "1", onclick: batSubmit },
        h("span", null, isIssue ? "שמור רישום" : "שמור זיכוי"),
        h("span", { class: "badge", "data-batbadge": "1" }))));
}

/* מעדכן את כפתור השמירה בלי לבנות את המסך מחדש (כדי לא לאבד את המקלדת בזמן הקלדה) */
function batFooter() {
  const b = state.bat;
  const btn = document.querySelector("[data-batsave]");
  const badge = document.querySelector("[data-batbadge]");
  if (!b || !btn || !badge) return;
  const units = b.lines.reduce((n, l) => n + (l.qty || 0), 0);
  const holderOk = b.holderKey || (b.addingHolder && cleanName(b.newHolder));
  btn.disabled = !(holderOk && units > 0);
  badge.textContent = units ? units.toLocaleString("he-IL") + " יח׳ · " + b.lines.filter((l) => l.qty > 0).length + " סוגים" : "";
  badge.hidden = !units;
}

async function batSubmit() {
  const b = state.bat;
  if (!b) return;
  const v = batView();
  const lines = b.lines.filter((l) => l.qty > 0).map((l) => ({ item_id: l.item_id || null, item_name: l.item_name, qty: l.qty }));
  if (!lines.length) return;
  let holder_id = null, holder_name = null;
  if (b.holderKey) {
    const x = v.holders.get(b.holderKey);
    if (!x) return;
    if (x.id) holder_id = x.id; else holder_name = x.name;
  } else {
    holder_name = cleanName(b.newHolder);
    if (!holder_name) { b.error = "חסר שם איש מפל״ג"; render(false); return; }
  }
  const op = {
    client_op_id: newId(), type: "battalion", kind: b.kind, lines, holder_id, holder_name,
    form_number: cleanName(b.form) || null, client_time: new Date().toISOString(), status: "pending",
  };
  await db.putOp(op);
  state.ops.push(op);
  state.bat = null;
  const units = lines.reduce((n, l) => n + l.qty, 0);
  const holderName = holder_name || v.holders.get(String(holder_id)).name;
  toast((b.kind === "issue" ? "נרשם: " : "זוכה: ") + units + " יח׳ · " + holderName + (navigator.onLine ? "" : " · יישלח כשתחזור קליטה"));
  if (navigator.vibrate) navigator.vibrate(20);
  state.stack = [{ name: "home" }, { name: "battalion", tab: "holders" }];
  try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
  render(true);
  sync();
}

async function batConfirmVoid(op, holder) {
  const ok = await askConfirm({
    title: "לבטל את הרישום \"" + (op.kind === "issue" ? "חתמנו" : "זיכינו") + "\" של " + holder + "?",
    lines: (op.lines || []).map((l) => ({ name: l.item_name || (batView().items.get(String(l.item_id)) || {}).name || "פריט", qty: l.qty })),
    note: "הביטול נרשם בהיסטוריה.",
    ok: "כן, בטל את הרישום", danger: true,
  });
  if (!ok) return;
  const local = state.ops.find((o) => o.client_op_id === op.client_op_id);
  batVoid(op.client_op_id, local);
}

async function batVoid(clientOpId, local) {
  if (local && local.status === "pending" && !local.sent && !state.syncing) {
    local.status = "cancelled";
    await db.putOp(local);
    const v = { client_op_id: newId(), type: "battalion_void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "saved", local_only: true, synced_at: 0 };
    await db.putOp(v);
    state.ops.push(v);
    toast("הרישום בוטל. הוא לא נשלח לשרת.");
  } else {
    const v = { client_op_id: newId(), type: "battalion_void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "pending" };
    await db.putOp(v);
    state.ops.push(v);
    toast(navigator.onLine ? "מבטל…" : "הביטול שמור בטלפון ויישלח כשתחזור קליטה.");
    sync();
  }
  render(false);
}

/* ===================== תפריט צד ===================== */
function menuBtn() {
  return h("button", { type: "button", class: "icon-btn", "aria-label": "תפריט", "aria-haspopup": "dialog", onclick: openMenu }, icon("menu"));
}

function closeMenu() {
  const el = document.querySelector(".drawer-wrap");
  if (el) el.remove();
}

function openMenu() {
  closeMenu();
  const u = state.user;
  const stock = state.snap.has_stock;
  const now = current().name;
  const nav = (ic, label, screen, params, sub) => {
    const on = now === screen && (!params || !params.onlyEmpty || current().onlyEmpty) && (!params || !params.mode || current().mode === params.mode);
    return h("button", {
      type: "button", class: "drawer-item" + (sub ? " drawer-sub" : "") + (on ? " drawer-on" : ""), "aria-current": on ? "page" : null,
      onclick: () => { closeMenu(); resetTo(screen, params); },
    }, ic ? icon(ic, 22) : h("span", { class: "drawer-dot", "aria-hidden": "true" }), h("span", null, label));
  };
  const panel = h("nav", { class: "drawer", role: "dialog", "aria-modal": "true", "aria-label": "תפריט" },
    h("div", { class: "drawer-head" },
      h("span", { class: "avatar" }, initials(u.name)),
      h("span", { class: "stack-xs grow" }, h("b", null, u.name), h("span", { class: "bar-sub" }, u.level_label)),
      h("button", { type: "button", class: "icon-btn", "aria-label": "סגור תפריט", onclick: closeMenu }, icon("x"))),
    h("div", { class: "drawer-body" },
      nav("home", "בית", "home"),
      u.can_sign_soldiers ? nav("down", "החתמה", "pick", { mode: "issue" }) : nav("search", "חיפוש חייל", "pick", { mode: "view" }),
      u.can_sign_soldiers ? nav("up", "זיכוי", "pick", { mode: "return" }) : null,
      u.can_sign_soldiers && isWide() ? nav("file", "עמדת החתמה (מחשב)", "desk") : null,
      h("span", { class: "drawer-sec" }, "דוחות"),
      nav("chart", "כל הדוחות", "reports"),
      nav(null, "דוח מחלקה", "platoon", {}, true),
      nav(null, "טרם חתמו", "platoon", { onlyEmpty: true }, true),
      nav(null, "טרם זיכו", "unreturned", null, true),
      stock ? nav(null, "מצב מחסן", "warehouse", null, true) : null,
      stock ? nav(null, "דוח חוסרים", "shortages", null, true) : null,
      batData() || u.can_edit ? h("span", { class: "drawer-sec" }, "ניהול") : null,
      batData() ? nav("file", "מול הגדוד", "battalion") : null,
      u.can_edit ? nav("people", "ניהול חיילים", "soldiers") : null,
      u.can_manage_users ? nav("person", "משתמשים והרשאות", "users") : null,
      h("span", { class: "drawer-sec" }, "החשבון שלי"),
      nav("key", "החלפת סיסמה", "password")),
    h("div", { class: "drawer-foot" },
      h("button", { type: "button", class: "btn-link", onclick: () => { closeMenu(); logout(); } }, "התנתק מהמכשיר הזה"),
      h("span", { class: "muted small" }, "גרסה " + APP_VERSION)));
  const wrap = h("div", { class: "drawer-wrap", onclick: (e) => { if (e.target === wrap) closeMenu(); } }, panel);
  $("app").appendChild(wrap);
  const first = panel.querySelector(".drawer-on") || panel.querySelector(".drawer-item");
  if (first) first.focus();
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
window.addEventListener("popstate", closeMenu);

/* ===================== ניהול חיילים ===================== */
function screenSoldiers(scr) {
  if (!state.user.can_edit) return screenHome();
  scr.q = scr.q || "";
  if (scr.platoon === undefined) scr.platoon = 0;
  const q = scr.q.trim();
  const all = state.snap.soldiers;
  const shown = all.filter((s) => (!scr.platoon || s.platoon_id === scr.platoon) && (!q || s.name.includes(q)))
    .sort((a, b) => a.name.localeCompare(b.name, "he"));
  const count = (pid) => all.filter((s) => s.platoon_id === pid).length;

  const chips = h("div", { class: "chips chips-scroll", role: "group", "aria-label": "סינון לפי מחלקה" },
    [{ id: 0, name: "הכל" }].concat(state.snap.platoons).map((p) => h("button", {
      type: "button", class: "chip" + (scr.platoon === p.id ? " chip-on" : ""), "aria-pressed": scr.platoon === p.id ? "true" : "false",
      onclick: () => { scr.platoon = p.id; render(false); },
    }, (p.id ? shortPlatoon(p.name) : p.name) + " · " + (p.id ? count(p.id) : all.length))));

  return h("div", { class: "screen screen-footer" },
    topbar("ניהול חיילים", all.length + " חיילים פעילים", {
      below: h("div", { class: "stack-sm" },
        h("label", { class: "search search-sm" }, icon("search", 18),
          h("input", { type: "search", "data-keep": "sq", placeholder: "חפש חייל", value: scr.q, "aria-label": "חיפוש חייל", oninput: (e) => { scr.q = e.target.value; render(false); } })),
        chips),
    }),
    h("main", { class: "stack-sm pad" },
      shown.length ? h("ul", { class: "list" }, shown.map((s) => {
        const held = holdingsOf(s.id);
        return h("li", null, h("button", { type: "button", class: "row report-row", onclick: () => go("soldieredit", { id: s.id }) },
          h("span", { class: "avatar" }, initials(s.name)),
          h("span", { class: "row-main" },
            h("span", { class: "row-title" }, s.name),
            h("span", { class: "row-sub" }, platoonName(s.platoon_id) + (held.length ? " · חתום על " + held.length + " סוגים" : ""))),
          icon("chev", 20, "chev")));
      })) : h("p", { class: "card muted center" }, q ? "לא נמצא חייל בשם הזה." : "אין חיילים במחלקה."),
      navigator.onLine ? null : h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, "בלי קליטה: אפשר לראות, אבל הוספה, עריכה והסרה דורשות קליטה."))),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", onclick: () => go("soldieredit", { id: 0, platoon: scr.platoon || 0 }) }, icon("plus", 20), "הוסף חייל")));
}

function screenSoldierEdit(scr) {
  if (!state.user.can_edit) return screenHome();
  const isNew = !scr.id;
  const s = isNew ? null : soldierById(scr.id);
  if (!isNew && !s) return h("div", { class: "screen" }, topbar("החייל לא נמצא"), h("p", { class: "pad muted" }, "ייתכן שהוסר מהמערכת."));
  if (!scr.form) scr.form = { name: s ? s.name : "", platoon: s ? s.platoon_id : (scr.platoon || 0), pn: "", phone: s && s.phone ? s.phone : "", error: "", busy: false };
  const f = scr.form;
  const held = s ? holdingsOf(s.id) : [];
  const online = navigator.onLine;

  return h("div", { class: "screen screen-footer" },
    topbar(isNew ? "חייל חדש" : "עריכת חייל", isNew ? "ניהול חיילים" : s.name),
    h("main", { class: "stack pad" },
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "שם מלא"),
        h("input", { class: "field", type: "text", "data-keep": "sname", maxlength: "80", autocomplete: "off", value: f.name, placeholder: "שם פרטי ומשפחה", oninput: (e) => { f.name = e.target.value; } })),
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, isNew ? "מחלקה" : "מחלקה (לחיצה מעבירה אותו)"),
        h("div", { class: "chips", role: "group", "aria-label": "בחירת מחלקה" }, state.snap.platoons.map((p) => h("button", {
          type: "button", class: "chip" + (f.platoon === p.id ? " chip-on" : ""), "aria-pressed": f.platoon === p.id ? "true" : "false",
          onclick: () => { f.platoon = p.id; render(false); },
        }, p.name)))),
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "מספר אישי (לא חובה)"),
        h("input", {
          class: "field", type: "text", inputmode: "numeric", "data-keep": "spn", maxlength: "12", autocomplete: "off", value: f.pn,
          placeholder: s && s.last4 ? "שמור, מסתיים ב־" + s.last4 + ". השאר ריק כדי לא לשנות" : "מאפשר אישור ב־4 ספרות עם בדיקה", oninput: (e) => { f.pn = e.target.value; },
        })),
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "טלפון (לא חובה)"),
        h("input", {
          class: "field field-ltr", type: "tel", inputmode: "numeric", "data-keep": "sphone", maxlength: "16", autocomplete: "off", value: f.phone,
          placeholder: "05X-XXXXXXX", oninput: (e) => { f.phone = e.target.value; },
        }),
        h("span", { class: "muted small" }, "בסוף ההחתמה אפשר לשלוח לו בוואטסאפ את רשימת הציוד שחתם עליו.")),
      !isNew && held.length ? h("section", { class: "card stack-sm" },
        h("h2", { class: "sec small" }, "חתום כרגע על"),
        h("div", { class: "chips" }, held.map((x) => h("span", { class: "ichip" }, x.name + " " + x.qty))),
        h("span", { class: "muted small" }, "בהעברת מחלקה הציוד נשאר רשום עליו.")) : null,
      f.error ? h("p", { class: "error", role: "alert" }, f.error) : null,
      online ? null : h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, "צריך קליטה כדי לשמור.")),
      !isNew ? h("button", { type: "button", class: "btn btn-danger", disabled: online && !f.busy ? null : true, onclick: () => soldierRemove(s, held) },
        "הסר את " + s.name.split(" ")[0] + " מהמערכת") : null),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", disabled: online && !f.busy ? null : true, onclick: () => soldierSave(scr, s) },
        icon("check", 20), f.busy ? "שומר…" : (isNew ? "הוסף חייל" : "שמור שינויים"))));
}

async function soldierCall(path, body, scr) {
  if (scr) { scr.form.busy = true; scr.form.error = ""; render(false); }
  try {
    const { status, data } = await api(path, body);
    if (status === 401) { needLogin(); return null; }
    if (status === 200) return data;
    const msg = status === 403 ? "אין לך הרשאה לפעולה הזו." : status === 429 ? "יותר מדי ניסיונות. חכה כמה דקות ונסה שוב." : (data.error || "השמירה נכשלה. נסה שוב.");
    if (scr) scr.form.error = msg; else toast(msg);
  } catch (e) {
    const msg = "אין חיבור לשרת. נסה שוב כשיש קליטה.";
    if (scr) scr.form.error = msg; else toast(msg);
  } finally {
    if (scr) scr.form.busy = false;
  }
  render(false);
  return null;
}

async function soldierSave(scr, s) {
  const f = scr.form;
  const name = cleanName(f.name);
  if (name.length < 2) { f.error = "חסר שם"; render(false); return; }
  if (!f.platoon) { f.error = "בחר מחלקה"; render(false); return; }
  const pn = f.pn.replace(/\D/g, "");
  if (pn && (pn.length < 4 || pn.length > 12)) { f.error = "מספר אישי לא תקין"; render(false); return; }
  let phone = f.phone.replace(/\D/g, "");
  if (phone.startsWith("972")) phone = "0" + phone.slice(3);
  if (phone && !/^0\d{9}$/.test(phone)) { f.error = "מספר טלפון לא תקין"; render(false); return; }
  let res;
  if (!s) res = await soldierCall("/api/soldiers", { name, platoon_id: f.platoon, personal_number: pn || null, phone: phone || null }, scr);
  else res = await soldierCall("/api/soldiers/" + s.id, {
    name: name !== s.name ? name : null, platoon_id: f.platoon !== s.platoon_id ? f.platoon : null, personal_number: pn || null,
    phone: phone !== (s.phone || "") ? phone : null,
  }, scr);
  if (!res) return;
  await loadSnapshot();
  if (!s) toast(name + " נוסף ל" + platoonName(f.platoon));
  else if (f.platoon !== s.platoon_id) toast(name + " עבר ל" + platoonName(f.platoon));
  else toast("נשמר");
  back();
}

async function soldierRemove(s, held) {
  const units = held.reduce((n, x) => n + x.qty, 0);
  const missing = (state.snap.has_stock ? (shortagesBySoldier().get(s.id) || []) : []).reduce((n, x) => n + x.qty, 0);
  const ok = await askConfirm({
    title: "להסיר את " + s.name + " מהמערכת?",
    text: units ? "הוא חתום על " + units + " יחידות. הן יחזרו למחסן, וזה נרשם בהיסטוריה:" : "הוא לא חתום על ציוד.",
    lines: units ? held.map((x) => ({ name: x.name, qty: x.qty })) : null,
    note: missing ? "יש לו " + (missing === 1 ? "פריט אחד" : missing + " פריטים") + " בחוסר פתוח. החוסר יישאר בדוח החוסרים, מסומן \"הוסר\", עד שייסגר." : null,
    ok: "כן, הסר מהמערכת", danger: true,
  });
  if (!ok) return;
  const res = await soldierCall("/api/soldiers/" + s.id + "/remove", {}, current());
  if (!res) return;
  await loadSnapshot();
  toast(s.name + " הוסר" + (res.returned_units ? ". " + res.returned_units + " יחידות חזרו למחסן" : ""));
  back();
}

/* ===================== משתמשים והרשאות ===================== */
const LEVEL_NAMES = { full: "הרשאה מלאה", mefaleg: "מפל״ג", view_only: "צפייה בלבד" };
const LEVEL_HINTS = {
  full: "הכל: החתמת חיילים, מחסן, מול הגדוד, וניהול משתמשים",
  mefaleg: "מול הגדוד, מחסן וניהול חיילים. בלי החתמת חיילים",
  view_only: "רק צפייה בדוחות, בלי אפשרות לשנות שום דבר",
};
const userScope = (u) => (u.level !== "view_only" ? null : u.platoon_name || "כל הפלוגה");
const phoneLabel = (p) => (p && p.length === 10 ? p.slice(0, 3) + "-" + p.slice(3) : p || "");

async function loadUsers(scr) {
  scr.loading = true;
  try {
    const { status, data } = await api("/api/users");
    if (status === 401) { needLogin(); return; }
    if (status === 200) { state.users = data.users; scr.error = ""; }
    else scr.error = status === 403 ? "אין לך הרשאה לניהול משתמשים." : "הטעינה נכשלה. נסה שוב.";
  } catch (e) {
    scr.error = "צריך קליטה כדי לראות ולנהל משתמשים.";
  } finally {
    scr.loading = false;
    scr.loaded = true;
  }
  if (current() === scr) render(false);
}

function screenUsers(scr) {
  if (!state.user.can_manage_users) return screenHome();
  if (!scr.loaded && !scr.loading) loadUsers(scr);
  const users = state.users || [];
  return h("div", { class: "screen screen-footer" },
    topbar("משתמשים והרשאות", users.length ? users.length + " משתמשים" : "ניהול"),
    h("main", { class: "stack-sm pad" },
      scr.error ? h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, scr.error)) : null,
      !scr.loaded ? h("p", { class: "card muted center" }, "טוען…") : null,
      users.length ? h("ul", { class: "list" }, users.map((u) => h("li", null,
        h("button", { type: "button", class: "row report-row", onclick: () => go("useredit", { id: u.id }) },
          h("span", { class: "avatar" }, initials(u.name)),
          h("span", { class: "row-main" },
            h("span", { class: "row-title" }, u.name + (u.me ? " (אתה)" : "")),
            h("span", { class: "row-sub" }, [LEVEL_NAMES[u.level] || u.level, userScope(u),
              u.phone ? phoneLabel(u.phone) : "בלי טלפון",
              u.phone && !u.has_password ? "בלי סיסמה" : null,
              u.telegram ? "מחובר לבוט" : null].filter(Boolean).join(" · "))),
          icon("chev", 20, "chev"))))) : null,
      scr.loaded && !scr.error ? h("p", { class: "muted small" },
        "כל משתמש נכנס לאפליקציה עם מספר הטלפון והסיסמה שלו. כדי לקבל גישה גם לבוט, הוא שולח לבוט /start ומשתף את מספר הטלפון.") : null),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", disabled: navigator.onLine ? null : true, onclick: () => go("useredit", { id: 0 }) },
        icon("plus", 20), "הוסף משתמש")));
}

function screenUserEdit(scr) {
  if (!state.user.can_manage_users) return screenHome();
  const isNew = !scr.id;
  const u = isNew ? null : (state.users || []).find((x) => x.id === scr.id);
  if (!isNew && !u) return h("div", { class: "screen" }, topbar("המשתמש לא נמצא"), h("p", { class: "pad muted" }, "ייתכן שהוסר."));
  if (!scr.form) scr.form = {
    name: u ? u.name : "", phone: u && u.phone ? u.phone : "", level: u ? u.level : "full", password: "", error: "", busy: false,
    // מחלקה לצפייה בלבד: מספר מחלקה, 0 = כל הפלוגה, null = עוד לא נבחר.
    platoon: u && u.level === "view_only" ? (u.platoon_id || 0) : null,
  };
  const f = scr.form;
  const online = navigator.onLine;
  const pwLabel = isNew ? "סיסמה (לפחות 6 תווים)" : (u.has_password ? "סיסמה חדשה (השאר ריק כדי לא לשנות)" : "סיסמה (עוד לא נקבעה)");

  return h("div", { class: "screen screen-footer" },
    topbar(isNew ? "משתמש חדש" : "עריכת משתמש", isNew ? "משתמשים והרשאות" : u.name),
    h("main", { class: "stack pad" },
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "שם"),
        h("input", { class: "field", type: "text", "data-keep": "uname", maxlength: "60", autocomplete: "off", value: f.name, placeholder: "שם פרטי ומשפחה", oninput: (e) => { f.name = e.target.value; } })),
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "מספר טלפון"),
        h("input", { class: "field field-ltr", type: "tel", inputmode: "numeric", "data-keep": "uphone", maxlength: "16", autocomplete: "off", value: f.phone, placeholder: "05X-XXXXXXX", oninput: (e) => { f.phone = e.target.value; } })),
      h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, "הרשאה"),
        u && u.me ? h("p", { class: "muted-dark" }, LEVEL_NAMES[u.level] + ". אי אפשר לשנות את ההרשאה של עצמך.") :
          h("div", { class: "chips", role: "group", "aria-label": "בחירת הרשאה" }, Object.keys(LEVEL_NAMES).map((lv) => h("button", {
            type: "button", class: "chip" + (f.level === lv ? " chip-on" : ""), "aria-pressed": f.level === lv ? "true" : "false",
            onclick: () => { f.level = lv; render(false); },
          }, LEVEL_NAMES[lv]))),
        h("span", { class: "muted small" }, LEVEL_HINTS[f.level])),
      f.level === "view_only" ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec small" }, "מה הוא רואה"),
        h("div", { class: "chips", role: "group", "aria-label": "בחירת מחלקה" },
          state.snap.platoons.map((p) => ({ id: p.id, label: shortPlatoon(p.name) })).concat([{ id: 0, label: "כל הפלוגה" }]).map((p) => h("button", {
            type: "button", class: "chip" + (f.platoon === p.id ? " chip-on" : ""), "aria-pressed": f.platoon === p.id ? "true" : "false",
            onclick: () => { f.platoon = p.id; render(false); },
          }, p.label))),
        h("span", { class: "muted small" }, f.platoon === null ? "בחר את המחלקה שלו. הוא יראה רק את החיילים והציוד שלה."
          : f.platoon === 0 ? "יראה את הדוחות של כל המחלקות, למשל מ״פ או סמ״פ."
          : "יראה רק את החיילים והציוד של המחלקה הזו, באפליקציה ובבוט.")) : null,
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, pwLabel),
        h("input", { class: "field field-ltr", type: "text", "data-keep": "upw", maxlength: "128", autocomplete: "new-password", autocapitalize: "off", spellcheck: "false", value: f.password, oninput: (e) => { f.password = e.target.value; } }),
        h("span", { class: "muted small" }, isNew ? "תעביר לו את הסיסמה בעצמך. הוא יוכל להחליף אותה מהתפריט." : "סיסמה חדשה מנתקת את המכשירים שלו, והוא ייכנס שוב עם הסיסמה החדשה.")),
      f.error ? h("p", { class: "error", role: "alert" }, f.error) : null,
      online ? null : h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, "צריך קליטה כדי לשמור.")),
      u && !u.me ? h("button", { type: "button", class: "btn btn-danger", disabled: online && !f.busy ? null : true, onclick: () => userRemove(u) },
        "הסר את " + u.name.split(" ")[0] + " מהמשתמשים") : null),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", disabled: online && !f.busy ? null : true, onclick: () => userSave(scr, u) },
        icon("check", 20), f.busy ? "שומר…" : (isNew ? "הוסף משתמש" : "שמור שינויים"))));
}

function markUsersStale() {
  // המסך הקודם (רשימת המשתמשים) ייטען מחדש כשחוזרים אליו.
  const list = state.stack[state.stack.length - 2];
  if (list && list.name === "users") list.loaded = false;
}

async function userSave(scr, u) {
  const f = scr.form;
  const name = cleanName(f.name);
  const phone = f.phone.replace(/\D/g, "");
  if (name.length < 2) { f.error = "חסר שם"; render(false); return; }
  if (phone.length < 9) { f.error = "חסר מספר טלפון"; render(false); return; }
  if ((!u || f.password) && f.password.length < 6) { f.error = "הסיסמה צריכה לפחות 6 תווים"; render(false); return; }
  if (f.level === "view_only" && f.platoon === null) { f.error = "בחר מחלקה, או כל הפלוגה"; render(false); return; }
  const platoon = f.level === "view_only" ? f.platoon : null;
  let res;
  if (!u) res = await soldierCall("/api/users", { name, phone, level: f.level, password: f.password, platoon_id: platoon }, scr);
  else res = await soldierCall("/api/users/" + u.id, {
    name: name !== u.name ? name : null,
    phone: phone !== (u.phone || "") ? phone : null,
    level: !u.me && f.level !== u.level ? f.level : null,
    password: f.password || null,
    platoon_id: platoon !== null && (f.level !== u.level || platoon !== (u.platoon_id || 0)) ? platoon : null,
  }, scr);
  if (!res) return;
  f.password = "";
  toast(u ? "נשמר" : name + " נוסף");
  markUsersStale();
  back();
}

async function userRemove(u) {
  const ok = await askConfirm({
    title: "להסיר את המשתמש " + u.name + "?",
    text: "הוא לא יוכל להיכנס לאפליקציה ולבוט. ההיסטוריה של הפעולות שלו נשארת.",
    ok: "כן, הסר משתמש", danger: true,
  });
  if (!ok) return;
  const res = await soldierCall("/api/users/" + u.id + "/remove", {}, current());
  if (!res) return;
  toast(u.name + " הוסר");
  markUsersStale();
  back();
}

/* ===================== החלפת סיסמה ===================== */
function screenPassword(scr) {
  if (!scr.form) scr.form = { old: "", pw: "", pw2: "", error: "", busy: false };
  if (!scr.account && !scr.loading && navigator.onLine) {
    scr.loading = true;
    api("/api/account").then(({ status, data }) => {
      if (status === 401) { needLogin(); return; }
      if (status === 200) scr.account = data;
    }).catch(() => {}).finally(() => { scr.loading = false; if (current() === scr) render(false); });
  }
  const f = scr.form;
  const acc = scr.account;
  const online = navigator.onLine;
  const noPhone = acc && !acc.phone;
  return h("div", { class: "screen screen-footer" },
    topbar("החלפת סיסמה", "החשבון שלי"),
    h("main", { class: "stack pad" },
      acc && acc.phone ? h("p", { class: "muted-dark" }, "נכנסים עם הטלפון " + phoneLabel(acc.phone) + " והסיסמה.") : null,
      noPhone ? h("p", { class: "note" }, icon("info", 18), h("span", null,
        state.user.can_manage_users ? "אין לך עדיין מספר טלפון. הוסף אותו במסך משתמשים והרשאות, ליד השם שלך." : "אין לך מספר טלפון במערכת. בקש מהרס״פ להוסיף אותו.")) : null,
      acc && acc.has_password ? h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "הסיסמה הנוכחית"),
        h("input", { class: "field field-ltr", type: "password", "data-keep": "pold", maxlength: "128", autocomplete: "current-password", value: f.old, oninput: (e) => { f.old = e.target.value; } })) : null,
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "סיסמה חדשה (לפחות 6 תווים)"),
        h("input", { class: "field field-ltr", type: "password", "data-keep": "pnew", maxlength: "128", autocomplete: "new-password", value: f.pw, oninput: (e) => { f.pw = e.target.value; } })),
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "שוב את הסיסמה החדשה"),
        h("input", { class: "field field-ltr", type: "password", "data-keep": "pnew2", maxlength: "128", autocomplete: "new-password", value: f.pw2, oninput: (e) => { f.pw2 = e.target.value; } })),
      h("span", { class: "muted small" }, "אחרי ההחלפה, שאר המכשירים שלך יתנתקו. המכשיר הזה נשאר מחובר."),
      f.error ? h("p", { class: "error", role: "alert" }, f.error) : null,
      online ? null : h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, "צריך קליטה כדי להחליף סיסמה."))),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", disabled: online && acc && !noPhone && !f.busy ? null : true, onclick: () => passwordSave(scr) },
        icon("check", 20), f.busy ? "שומר…" : "החלף סיסמה")));
}

async function passwordSave(scr) {
  const f = scr.form;
  if (f.pw.length < 6) { f.error = "הסיסמה צריכה לפחות 6 תווים"; render(false); return; }
  if (f.pw !== f.pw2) { f.error = "שתי הסיסמאות לא זהות"; render(false); return; }
  const res = await soldierCall("/api/password", { old: f.old || null, new: f.pw }, scr);
  if (!res) return;
  scr.form = null;
  toast("הסיסמה הוחלפה");
  back();
}

/* ===================== עדכון מלאי ידני ===================== */
function screenStockEdit(scr) {
  if (!state.user.can_edit || !state.snap.has_stock) return screenHome();
  const isNew = !scr.id;
  const item = isNew ? null : itemById(scr.id);
  if (!isNew && !item) return h("div", { class: "screen" }, topbar("הפריט לא נמצא"), h("p", { class: "pad muted" }, "ייתכן שהוסר."));
  if (!scr.form) {
    scr.form = { mode: "add", qty: "", note: isNew ? "" : "תרומה", name: "", error: "", busy: false, opId: newId(), done: false };
  }
  if (!isNew && !scr.logLoaded && !scr.logLoading && navigator.onLine) loadStockLog(scr);
  const f = scr.form;
  const online = navigator.onLine;
  const avail = item ? availableOf(item.id) : 0;
  const issued = item ? item.issued + (item.available - avail) : 0;
  const n = parseInt(String(f.qty).replace(/\D/g, ""), 10);
  const qty = isNaN(n) ? null : n;
  let preview = null;
  if (item && qty !== null) {
    const after = f.mode === "add" ? item.total + qty : qty;
    preview = h("p", { class: after < issued + item.missing ? "warn-text" : "muted-dark" },
      "הסה״כ יהיה " + after + " (היום " + item.total + ")" + (after < issued + item.missing ? ". שים לב: מוחתמים וחסרים " + (issued + item.missing) + ", יותר מהסה״כ" : ""));
  }
  const unit = item && item.unit && item.unit !== "יחידה" ? " (" + item.unit + ")" : "";

  return h("div", { class: "screen screen-footer" },
    topbar(isNew ? "פריט חדש במחסן" : item.name + unit, isNew ? "מצב מחסן" : "עדכון מלאי"),
    h("main", { class: "stack pad" },
      item ? h("div", { class: "stats stats-light" },
        h("div", { class: "stat" }, h("b", null, String(item.total)), h("span", null, "סה״כ")),
        h("div", { class: "stat" }, h("b", null, String(issued)), h("span", null, "מוחתם")),
        h("div", { class: "stat" }, h("b", null, String(Math.max(avail, 0))), h("span", null, "במחסן"))) : null,
      isNew ? h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "שם הפריט"),
        h("input", { class: "field", type: "text", "data-keep": "stname", maxlength: "80", autocomplete: "off", value: f.name, placeholder: "לדוגמה: כפפות טקטיות", oninput: (e) => { f.name = e.target.value; } })) : null,
      item ? h("div", { class: "seg", role: "group", "aria-label": "סוג העדכון" },
        h("button", { type: "button", class: "seg-btn" + (f.mode === "add" ? " seg-on" : ""), "aria-pressed": f.mode === "add" ? "true" : "false", onclick: () => { if (f.mode !== "add") f.opId = newId(); f.mode = "add"; if (!f.note || f.note === "ספירת מלאי") f.note = "תרומה"; render(false); } }, "קיבלנו עוד"),
        h("button", { type: "button", class: "seg-btn" + (f.mode === "set" ? " seg-on" : ""), "aria-pressed": f.mode === "set" ? "true" : "false", onclick: () => { if (f.mode !== "set") f.opId = newId(); f.mode = "set"; if (!f.note || f.note === "תרומה") f.note = "ספירת מלאי"; render(false); } }, "ספירה: הסה״כ הוא")) : null,
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, isNew ? "כמות במחסן" : (f.mode === "add" ? "כמה הגיעו?" : "כמה יש בסה״כ?")),
        h("input", { class: "field field-big", type: "text", inputmode: "numeric", "data-keep": "stqty", maxlength: "5", autocomplete: "off", value: f.qty, placeholder: "0", oninput: (e) => { f.qty = e.target.value.replace(/\D/g, "").slice(0, 5); e.target.value = f.qty; f.opId = newId(); render(false); } })),
      preview,
      h("label", { class: "stack-sm" },
        h("span", { class: "sec small" }, "הערה (לא חובה)"),
        h("input", { class: "field", type: "text", "data-keep": "stnote", maxlength: "120", autocomplete: "off", value: f.note, placeholder: "לדוגמה: תרומה מעמותה", oninput: (e) => { f.note = e.target.value; } })),
      f.error ? h("p", { class: "error", role: "alert" }, f.error) : null,
      online ? null : h("p", { class: "note" }, icon("wifiOff", 18), h("span", null, "צריך קליטה כדי לשמור.")),
      scr.log && scr.log.length ? h("section", { class: "stack-sm" },
        h("h2", { class: "sec" }, "שינויים אחרונים"),
        h("ul", { class: "list" }, scr.log.map((l) => h("li", { class: "row" },
          h("span", { class: "row-main" },
            h("span", { class: "row-title" }, (l.kind === "add" ? "+" + (l.new - l.old) : l.kind === "new" ? "נוסף · " + l.new : l.old + " ← " + l.new) + (l.note ? " · " + l.note : "")),
            h("span", { class: "row-sub" }, (l.by || "") + " · " + timeLabel(l.time))))))) : null),
    h("footer", { class: "footer" },
      h("button", { type: "button", class: "btn btn-primary btn-xl", disabled: online && !f.busy && !f.done && qty !== null && (isNew || f.mode === "set" || qty > 0) ? null : true, onclick: () => stockSave(scr, item) },
        icon("check", 20), f.busy ? "שומר…" : (isNew ? "הוסף פריט" : "שמור"))));
}

async function loadStockLog(scr) {
  scr.logLoading = true;
  try {
    const { status, data } = await api("/api/stock/" + scr.id + "/log");
    if (status === 200) { scr.log = data.log; scr.logLoaded = true; if (current() === scr) render(false); }
  } catch (e) { /* בלי רשת: ננסה שוב כשתחזור */ } finally { scr.logLoading = false; }
}

async function stockSave(scr, item) {
  const f = scr.form;
  const qty = parseInt(f.qty, 10);
  if (isNaN(qty)) return;
  let path, body;
  if (!item) {
    const name = cleanName(f.name);
    if (name.length < 2) { f.error = "חסר שם פריט"; render(false); return; }
    path = "/api/stock"; body = { name, qty, note: cleanName(f.note) || null, client_op_id: f.opId };
  } else {
    path = "/api/stock/" + item.id; body = { mode: f.mode, qty, note: cleanName(f.note) || null, client_op_id: f.opId };
  }
  if (qty > 100000) { f.error = "כמות גדולה מדי"; render(false); return; }
  const res = await soldierCall(path, body, scr);
  if (!res) return;
  f.done = true;  // לא לאפשר שמירה נוספת עד שהמסך נסגר
  await loadSnapshot();
  toast(item ? item.name + ": הסה״כ עכשיו " + res.total : cleanName(f.name) + " נוסף למחסן");
  back();
}

/* ===================== זיכוי, דיווח חוסר, נמצא ===================== */
function startSoldierOp(soldierId, kind) {
  state.sop = { soldierId, kind, qty: new Map(), busy: false, review: false };
  go("soldierop", { id: soldierId, kind });
}

function soldierRecentOps(s) {
  const rows = recentActivity().filter((r) => r.soldier_id === s.id).slice(0, 4);
  if (!rows.length) return null;
  return h("section", { class: "stack-sm" },
    h("h2", { class: "sec" }, "פעולות אחרונות שלי לחייל"),
    h("ul", { class: "list" }, rows.map(activityRow)));
}

function screenSoldierOp(scr) {
  const s = anySoldierById(scr.id);
  const b = state.sop;
  if (!s || !b || b.soldierId !== s.id || !state.user.can_sign_soldiers) return screenHome();
  if (s.removed && b.kind !== "found") return screenHome();  // לחייל שהוסר אפשר רק לסגור חוסר
  const kind = b.kind;
  const source = kind === "found" ? (shortagesBySoldier().get(s.id) || []) : holdingsOf(s.id);
  const first = s.name.split(" ")[0];
  const title = { return: "מה " + first + " מחזיר?", shortage: "מה חסר ל" + first + "?", found: "מה נמצא?" }[kind];
  const sub = { return: "זיכוי · חוזר למחסן", shortage: "דיווח חוסר · לא חוזר למחסן", found: "סגירת חוסר · חוזר למחסן" }[kind];
  if (b.review && b.qty.size) return screenSoldierOpReview(s, b, source);
  b.review = false;
  const set = (id, q, max) => { q = Math.max(0, Math.min(q, max)); if (q) b.qty.set(id, q); else b.qty.delete(id); render(false); };
  let units = 0;
  for (const q of b.qty.values()) units += q;
  const allOn = source.length && source.every((x) => b.qty.get(x.id) === x.qty);

  return h("div", { class: "screen screen-footer" },
    topbar(title, sub, { noMenu: true }),
    h("main", { class: "stack pad" },
      source.length ? h("div", { class: "row-between" },
        h("span", { class: "muted" }, kind === "found" ? "חוסרים פתוחים של " + s.name : s.name + " חתום על"),
        kind !== "shortage" ? h("button", {
          type: "button", class: "btn-link",
          onclick: () => { if (allOn) b.qty.clear(); else for (const x of source) b.qty.set(x.id, x.qty); render(false); },
        }, allOn ? "נקה הכל" : "בחר הכל") : null) : null,
      source.length ? h("ul", { class: "list" }, source.map((x) => {
        const q = b.qty.get(x.id) || 0;
        return h("li", { class: "row basket-row" + (q ? " row-on" : "") },
          h("button", { type: "button", class: "row-main row-pick", "aria-pressed": q ? "true" : "false", onclick: () => set(x.id, q ? 0 : x.qty, x.qty) },
            h("span", { class: "row-title" }, x.name),
            h("span", { class: "row-sub" }, (kind === "found" ? "חסר " : "רשום עליו ") + x.qty)),
          h("span", { class: "stepper" },
            h("button", { type: "button", class: "step-btn", "aria-label": "הפחת " + x.name, disabled: q ? null : true, onclick: () => set(x.id, q - 1, x.qty) }, icon("minus", 20)),
            x.qty > 1 ? h("input", {
              class: "qty-input", type: "text", inputmode: "numeric", maxlength: "4", autocomplete: "off",
              "data-keep": "sopq" + x.id, value: q ? String(q) : "", placeholder: "0", "aria-label": "כמות " + x.name,
              oninput: (e) => { const n = parseInt(e.target.value.replace(/\D/g, ""), 10); set(x.id, isNaN(n) ? 0 : n, x.qty); },
            }) : h("span", { class: "step-val", "aria-live": "polite" }, String(q)),
            h("button", { type: "button", class: "step-btn step-plus", "aria-label": "הוסף " + x.name, disabled: q < x.qty ? null : true, onclick: () => set(x.id, q + 1, x.qty) }, icon("plus", 20))));
      })) : h("p", { class: "card muted center" }, kind === "found" ? "אין חוסרים פתוחים." : "החייל לא חתום על ציוד."),
      h("p", { class: "note" }, icon("info", 18), h("span", null,
        kind === "shortage" ? "הפריט יורד מהחייל ונרשם כחסר. אם יימצא, סוגרים את החוסר מכרטיס החייל."
          : kind === "found" ? "החוסר נסגר והפריט חוזר למחסן."
            : "הציוד יורד מהחייל וחוזר למחסן. אפשר לבטל אחר כך."))),
    !source.length ? h("footer", { class: "footer" }, h("button", { type: "button", class: "btn btn-ghost btn-xl", onclick: back }, "חזרה לכרטיס החייל")) : h("footer", { class: "footer" },
      units ? null : h("span", { class: "muted small center" }, kind === "found" ? "בחר מה נמצא כדי להמשיך" : kind === "shortage" ? "בחר מה חסר כדי להמשיך" : "בחר מה הוחזר כדי להמשיך"),
      h("button", { type: "button", class: "btn btn-xl btn-split " + (kind === "shortage" ? "btn-danger-solid" : "btn-primary"), disabled: units && !b.busy ? null : true, onclick: () => { b.review = true; render(true); } },
        h("span", null, { return: "שמור זיכוי", shortage: "דווח חוסר", found: "סגור חוסר" }[kind]),
        units ? h("span", { class: "badge" }, units + " יח׳ · " + b.qty.size + " סוגים") : null)));
}

/* מסך אישור לפני שמירה: מציג בדיוק מה נרשם, כדי שלא יסמנו "החזיר" בטעות */
function screenSoldierOpReview(s, b, source) {
  const kind = b.kind;
  const first = s.name.split(" ")[0];
  const names = new Map(source.map((x) => [x.id, x.name]));
  const rows = Array.from(b.qty, ([id, qty]) => ({ id, qty, name: names.get(id) || "פריט" }));
  const units = rows.reduce((n, r) => n + r.qty, 0);
  const edit = () => { b.review = false; render(true); };
  const head = {
    return: "אלה הפריטים ש" + first + " מחזיר למחסן. בדוק שכל פריט באמת הוחזר לפני האישור.",
    shortage: "אלה הפריטים שיירשמו כחסרים אצל " + first + ".",
    found: "אלה החוסרים של " + first + " שייסגרו, והפריטים יחזרו למחסן.",
  }[kind];
  return h("div", { class: "screen screen-footer" },
    topbar("שים לב, לפני אישור", { return: "זיכוי", shortage: "דיווח חוסר", found: "סגירת חוסר" }[kind] + " · " + s.name, { noMenu: true, onBack: edit }),
    h("main", { class: "stack pad" },
      h("p", { class: "note note-warn" }, icon("warn", 18), h("span", null, head)),
      h("ul", { class: "list" }, rows.map((r) =>
        h("li", { class: "row" },
          h("span", { class: "row-main" }, h("span", { class: "row-title" }, r.name)),
          h("span", { class: "review-qty" }, r.qty + " יח׳")))),
      h("p", { class: "muted center" }, "סה״כ " + units + " יח׳ · " + rows.length + " סוגים")),
    h("footer", { class: "footer" },
      h("div", { class: "two" },
        h("button", { type: "button", class: "btn btn-xl " + (kind === "shortage" ? "btn-danger-solid" : "btn-primary"), disabled: b.busy ? true : null, onclick: submitSoldierOp },
          icon("check", 20), { return: "אישור זיכוי", shortage: "אישור חוסר", found: "אישור סגירה" }[kind]),
        h("button", { type: "button", class: "btn btn-ghost btn-xl", onclick: edit }, "חזרה לתיקון"))));
}

async function submitSoldierOp() {
  const b = state.sop;
  if (!b || b.busy || !b.qty.size) return;
  b.busy = true;
  const s = anySoldierById(b.soldierId);
  const op = {
    client_op_id: newId(), type: "soldier_op", kind: b.kind, soldier_id: b.soldierId,
    items: Array.from(b.qty, ([id, qty]) => ({ id, qty })), client_time: new Date().toISOString(), status: "pending",
  };
  await db.putOp(op);
  state.ops.push(op);
  state.sop = null;
  if (op.kind === "return" && s && !s.removed) {
    // מסך סיום עם סיכום לחייל בוואטסאפ. מחליף את מסך הזיכוי, כך שחזרה תוביל לכרטיס החייל.
    if (navigator.vibrate) navigator.vibrate([20, 40, 20]);
    state.stack[state.stack.length - 1] = { name: "retdone", op: op.client_op_id };
    try { history.replaceState({ depth: state.stack.length }, ""); } catch (e) { /* */ }
    render(true);
    sync();
    return;
  }
  const units = op.items.reduce((n, i) => n + i.qty, 0);
  toast(SOP_LABEL[op.kind] + ": " + units + " יח׳ · " + (s ? s.name : "") + (navigator.onLine ? "" : " · יישלח כשתחזור קליטה"));
  if (navigator.vibrate) navigator.vibrate(20);
  back();
  sync();
}

async function confirmSoldierOpVoid(clientOpId, kind, name) {
  const op = state.ops.find((o) => o.client_op_id === clientOpId)
    || ((state.snap && state.snap.my_soldier_ops) || []).find((o) => o.client_op_id === clientOpId);
  const effect = { return: "הפריטים יחזרו להיות רשומים על " + name + ":", shortage: "החוסר יימחק והפריטים יחזרו להיות רשומים על " + name + ":", found: "החוסר ייפתח מחדש אצל " + name + ":" }[kind];
  const what = { return: "הזיכוי", shortage: "דיווח החוסר", found: "סגירת החוסר" }[kind];
  const ok = await askConfirm({
    title: "לבטל את " + what + " של " + name + "?",
    text: effect, lines: op ? itemLines(op.items) : null,
    note: "הביטול נרשם בהיסטוריה.",
    ok: "כן, בטל את " + what, danger: true,
  });
  if (!ok) return;
  const local = state.ops.find((o) => o.client_op_id === clientOpId);
  soldierOpVoid(clientOpId, local);
}

async function soldierOpVoid(clientOpId, local) {
  if (local && local.status === "pending" && !local.sent && !state.syncing) {
    local.status = "cancelled";
    await db.putOp(local);
    const v = { client_op_id: newId(), type: "soldier_op_void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "saved", local_only: true, synced_at: 0 };
    await db.putOp(v);
    state.ops.push(v);
    toast("בוטל. הפעולה לא נשלחה לשרת.");
  } else {
    const v = { client_op_id: newId(), type: "soldier_op_void", target_client_op_id: clientOpId, client_time: new Date().toISOString(), status: "pending" };
    await db.putOp(v);
    state.ops.push(v);
    toast(navigator.onLine ? "מבטל…" : "הביטול שמור בטלפון ויישלח כשתחזור קליטה.");
    sync();
  }
  render(false);
}

const SCREENS = {
  home: screenHome, pick: screenPick, soldier: screenSoldier, issue: screenIssue, sign: screenSign, done: screenDone, retdone: screenReturnDone,
  reports: screenReports, platoon: screenPlatoon, warehouse: screenWarehouse, shortages: screenShortages, unreturned: screenUnreturned,
  battalion: screenBattalion, batsign: screenBatSign, soldiers: screenSoldiers, soldieredit: screenSoldierEdit, stockedit: screenStockEdit, soldierop: screenSoldierOp,
  desk: screenDesk, users: screenUsers, useredit: screenUserEdit, password: screenPassword,
};

/* ---------- מסך כניסה ---------- */
const otpInputs = () => Array.from($("otp").querySelectorAll("input"));
function otpValue() { return otpInputs().map((i) => i.value).join(""); }

function fillOtp(digits, from) {
  const inputs = otpInputs();
  let i = from;
  for (const d of digits) {
    if (i >= inputs.length) break;
    inputs[i].value = d;
    i++;
  }
  inputs.forEach((x) => x.classList.toggle("filled", x.value !== ""));
  inputs[Math.min(i, inputs.length - 1)].focus();
  if (otpValue().length === 6) submitLogin();
}

let loginMode = "password";  // "password" או "code"
function setLoginMode(mode) {
  loginMode = mode;
  $("login-pw").hidden = mode !== "password";
  $("login-code").hidden = mode !== "code";
  $("login-switch").textContent = mode === "password" ? "יש לי קוד מהבוט" : "כניסה עם טלפון וסיסמה";
  loginError("");
  if (mode === "password") $("login-phone").focus();
  else otpInputs()[0].focus();
}

function setupOtp() {
  otpInputs().forEach((input, idx, all) => {
    input.addEventListener("input", () => {
      const digits = input.value.replace(/\D/g, "");
      input.value = "";
      if (digits) fillOtp(digits, idx);
      else input.classList.remove("filled");
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Backspace" && !input.value && idx > 0) {
        all[idx - 1].value = "";
        all[idx - 1].classList.remove("filled");
        all[idx - 1].focus();
        e.preventDefault();
      }
    });
    input.addEventListener("paste", (e) => {
      const digits = (e.clipboardData.getData("text") || "").replace(/\D/g, "");
      if (digits) { e.preventDefault(); fillOtp(digits, 0); }
    });
  });
  $("login-form").addEventListener("submit", (e) => { e.preventDefault(); submitLogin(); });
  $("login-switch").addEventListener("click", () => setLoginMode(loginMode === "password" ? "code" : "password"));
}

function loginError(msg) {
  const el = $("login-error");
  el.textContent = msg;
  el.hidden = !msg;
}

async function submitLogin() {
  let body;
  if (loginMode === "password") {
    const phone = $("login-phone").value.replace(/\D/g, "");
    const password = $("login-password").value;
    if (phone.length < 9) { loginError("הקלד מספר טלפון."); $("login-phone").focus(); return; }
    if (!password) { loginError("הקלד סיסמה."); $("login-password").focus(); return; }
    body = { phone, password };
  } else {
    const code = otpValue();
    if (code.length !== 6) { loginError("צריך 6 ספרות."); return; }
    body = { code };
  }
  const btn = $("login-btn");
  if (btn.disabled) return;
  btn.disabled = true;
  loginError("");
  try {
    const { status, data } = await api("/api/login", body);
    if (status === 200) {
      state.user = data;
      saveUser(data);
      otpInputs().forEach((i) => { i.value = ""; i.classList.remove("filled"); });
      $("login-password").value = "";
      showView("loading");
      if (await loadSnapshot()) enterApp();
      else { showView("login"); loginError("נכנסת, אבל טעינת הנתונים נכשלה. נסה שוב בעוד רגע."); }
      sync();
    } else if (status === 429) {
      loginError("יותר מדי ניסיונות. חכה כמה דקות ונסה שוב.");
    } else if (status === 403) {
      loginError("המשתמש הזה לא רשום במערכת. פנה לרס״פ.");
    } else {
      loginError(loginMode === "password" ? "הטלפון או הסיסמה לא נכונים." : "הקוד לא נכון או שפג תוקפו. בקש קוד חדש בבוט.");
    }
  } catch (e) {
    loginError("אין קליטה. הכניסה הראשונה צריכה רשת, אחריה אפשר לעבוד גם בלי.");
  } finally {
    btn.disabled = false;
  }
}

function enterApp() {
  if (!state.stack.length) state.stack = [{ name: "home" }];
  try { history.replaceState({ depth: 1 }, ""); } catch (e) { /* */ }
  showView("main");
  render(true);
}

/* ---------- הפעלה ---------- */
async function start() {
  setupOtp();
  window.addEventListener("online", () => { refreshCurrent(); sync(); });
  window.addEventListener("offline", () => refreshCurrent());
  setInterval(() => { if (navigator.onLine && pendingCount()) sync(); }, SYNC_EVERY_MS);
  setInterval(() => { if (navigator.onLine && document.visibilityState === "visible" && !state.syncing && state.user) loadSnapshot(); }, SNAPSHOT_EVERY_MS);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && navigator.onLine && state.user) sync(false, true); });

  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  $("install-hint").hidden = !!standalone;

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

  // קודם מה ששמור בטלפון, כך שהאפליקציה נפתחת מיד גם בלי רשת.
  try {
    state.ops = (await db.allOps()) || [];
    state.snap = (await db.get("snapshot")) || null;
  } catch (e) { state.ops = []; state.snap = null; }
  state.user = cachedUser();
  state.stack = [{ name: "home" }];

  if (state.user && state.snap) enterApp();
  else if (!state.user) showView("login");
  else setTimeout(() => {  // טעינה ראשונה שלוקחת זמן: אומרים מה קורה ומה אפשר לעשות
    const el = document.querySelector("#view-loading .muted");
    if (el && !$("view-loading").hidden) el.textContent = navigator.onLine ? "טוען את רשימת החיילים מהשרת. זה לוקח יותר מהרגיל, כנראה קליטה חלשה." : "אין קליטה. צריך קליטה פעם אחת כדי לטעון את הנתונים לטלפון.";
  }, 6000);

  if (!state.user) return;
  const ok = await loadSnapshot();
  if (ok && $("view-main").hidden) enterApp();
  if (!ok && !state.snap && state.user) {
    showView("login");
    loginError(navigator.onLine ? "לא הצלחנו לטעון נתונים. נסה שוב." : "אין קליטה, ועוד אין נתונים שמורים בטלפון. התחבר פעם אחת עם קליטה.");
  }
  sync();
}

document.addEventListener("DOMContentLoaded", start);
