/* מערכת החתמות, שלב ראשון: כניסה בקוד מהבוט, ותור פעולות שעובד בלי קליטה. */
"use strict";

const APP_VERSION = "0.1.0";
const SYNC_EVERY_MS = 15000;

const $ = (id) => document.getElementById(id);

/* ---------- אחסון קטן בטלפון (IndexedDB) לתור הפעולות ---------- */
const store = (() => {
  let dbPromise = null;
  function open() {
    if (!dbPromise) {
      dbPromise = new Promise((resolve, reject) => {
        const req = indexedDB.open("signoff", 1);
        req.onupgradeneeded = () => req.result.createObjectStore("outbox", { keyPath: "client_op_id" });
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
    }
    return dbPromise;
  }
  async function tx(mode, fn) {
    const db = await open();
    return new Promise((resolve, reject) => {
      const t = db.transaction("outbox", mode);
      const result = fn(t.objectStore("outbox"));
      t.oncomplete = () => resolve(result && "result" in result ? result.result : undefined);
      t.onerror = () => reject(t.error);
    });
  }
  return {
    put: (op) => tx("readwrite", (s) => s.put(op)),
    all: () => tx("readonly", (s) => s.getAll()),
    clear: () => tx("readwrite", (s) => s.clear()),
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
const state = { user: null, syncing: false };

function cachedUser() {
  try { return JSON.parse(localStorage.getItem("user") || "null"); } catch (e) { return null; }
}
function saveUser(u) {
  try { u ? localStorage.setItem("user", JSON.stringify(u)) : localStorage.removeItem("user"); } catch (e) { /* פרטי */ }
}

function show(view) {
  for (const v of ["loading", "login", "home"]) $("view-" + v).hidden = v !== view;
}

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
  (inputs[Math.min(i, inputs.length - 1)]).focus();
  if (otpValue().length === 6) submitLogin();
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
}

function loginError(msg) {
  const el = $("login-error");
  el.textContent = msg;
  el.hidden = !msg;
}

async function submitLogin() {
  const code = otpValue();
  if (code.length !== 6) { loginError("צריך 6 ספרות."); return; }
  const btn = $("login-btn");
  btn.disabled = true;
  loginError("");
  try {
    const { status, data } = await api("/api/login", { code });
    if (status === 200) {
      state.user = data;
      saveUser(data);
      otpInputs().forEach((i) => { i.value = ""; i.classList.remove("filled"); });
      renderHome();
      show("home");
      sync();
    } else if (status === 429) {
      loginError("יותר מדי ניסיונות. חכה כמה דקות ונסה שוב.");
    } else if (status === 403) {
      loginError("המשתמש הזה לא רשום במערכת. פנה לרס״פ.");
    } else {
      loginError("הקוד לא נכון או שפג תוקפו. בקש קוד חדש בבוט.");
    }
  } catch (e) {
    loginError("אין קליטה. הכניסה הראשונה צריכה רשת, אחריה אפשר לעבוד גם בלי.");
  } finally {
    btn.disabled = false;
  }
}

/* ---------- מסך בית ---------- */
function timeLabel(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" });
}

async function renderOps() {
  const ops = (await store.all()).sort((a, b) => b.client_time.localeCompare(a.client_time));
  const list = $("ops-list");
  list.replaceChildren();
  for (const op of ops.slice(0, 30)) {
    const li = document.createElement("li");
    const dot = document.createElement("span");
    dot.className = "dot " + (op.status === "pending" ? "pending" : "synced");
    dot.setAttribute("aria-hidden", "true");
    const main = document.createElement("span");
    main.className = "op-main";
    const title = document.createElement("span");
    title.className = "op-title";
    title.textContent = op.note;
    const sub = document.createElement("span");
    sub.className = "op-sub";
    const statusText = { pending: "ממתין לשליחה", saved: "נשמר בשרת", duplicate: "נשמר בשרת (שליחה כפולה נחסמה)" };
    sub.textContent = statusText[op.status] + " · " + timeLabel(op.client_time);
    main.append(title, sub);
    li.append(dot, main);
    list.append(li);
  }
  $("ops-empty").hidden = ops.length > 0;
  renderNet(ops.filter((o) => o.status === "pending").length);
}

function renderNet(pending) {
  const pill = $("net-pill");
  const online = navigator.onLine;
  pill.className = "pill " + (online ? "online" : "offline");
  let text = online ? "מחובר" : "בלי קליטה";
  if (pending) text += " · " + pending + " ממתינות";
  pill.textContent = text;
}

function renderHome() {
  const u = state.user;
  $("home-name").textContent = "שלום, " + u.name;
  $("home-level").textContent = u.level_label;
  $("app-version").textContent = "גרסה " + APP_VERSION;
  renderOps();
}

async function addOp() {
  const ops = await store.all();
  const op = {
    client_op_id: newId(),
    note: "פעולת בדיקה " + (ops.length + 1),
    client_time: new Date().toISOString(),
    status: "pending",
  };
  await store.put(op);
  if (navigator.vibrate) navigator.vibrate(15);
  await renderOps();
  sync();
}

/* שולח את התור לפי הסדר. עוצר כשאין רשת, וממשיך בפעם הבאה. */
async function sync() {
  if (state.syncing || !state.user) return;
  state.syncing = true;
  try {
    const ops = (await store.all())
      .filter((o) => o.status === "pending")
      .sort((a, b) => a.client_time.localeCompare(b.client_time));
    for (const op of ops) {
      const { status, data } = await api("/api/test-ops", {
        client_op_id: op.client_op_id, note: op.note, client_time: op.client_time,
      });
      if (status === 200) {
        op.status = data.status;
        await store.put(op);
      } else if (status === 401) {
        // הכניסה פגה. הפעולות נשארות בתור ויישלחו אחרי כניסה מחדש.
        state.user = null;
        saveUser(null);
        show("login");
        loginError("צריך להיכנס שוב. הפעולות שלך שמורות ויישלחו אחרי הכניסה.");
        break;
      } else {
        break;
      }
    }
  } catch (e) {
    /* אין רשת: ננסה שוב בהמשך */
  } finally {
    state.syncing = false;
    if (state.user) renderOps();
  }
}

async function logout() {
  const pending = (await store.all()).filter((o) => o.status === "pending").length;
  if (pending) {
    loginError("");
    if (!window.confirm("יש " + pending + " פעולות שעוד לא נשלחו. להתנתק בכל זאת?")) return;
  }
  try { await api("/api/logout", {}); } catch (e) { /* בלי רשת: מנתקים מקומית */ }
  await store.clear();
  state.user = null;
  saveUser(null);
  show("login");
}

/* ---------- הפעלה ---------- */
async function start() {
  setupOtp();
  $("add-op").addEventListener("click", addOp);
  $("sync-now").addEventListener("click", sync);
  $("logout").addEventListener("click", logout);
  window.addEventListener("online", () => { renderOps(); sync(); });
  window.addEventListener("offline", () => renderOps());
  setInterval(() => { if (navigator.onLine) sync(); }, SYNC_EVERY_MS);

  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  $("install-hint").hidden = !!standalone;

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  // קודם מציגים את מה ששמור בטלפון, כך שהאפליקציה נפתחת מיד גם בלי רשת.
  state.user = cachedUser();
  if (state.user) { renderHome(); show("home"); } else { show("login"); }

  try {
    const { status, data } = await api("/api/me");
    if (status === 200) {
      state.user = data;
      saveUser(data);
      renderHome();
      show("home");
      sync();
    } else if (status === 401) {
      state.user = null;
      saveUser(null);
      show("login");
    }
  } catch (e) {
    /* בלי רשת: נשארים עם מה ששמור */
  }
}

document.addEventListener("DOMContentLoaded", start);
