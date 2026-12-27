/* עמדת החתמה למחשב (יום גיוס): רשימת חיילים, סל ואישור החייל באותו מסך, הכל מהמקלדת.
   נטען לפני app.js ומשתמש בפונקציות שלו רק בזמן ריצה. */
"use strict";

const DESK_MIN_WIDTH = 900;
const isWide = () => window.matchMedia("(min-width: " + DESK_MIN_WIDTH + "px)").matches;

function deskState() {
  if (!state.desk) state.desk = { q: "", platoon: 0, onlyEmpty: false, hi: 0, sel: null, iq: "", ihi: 0, iopen: false, notes: {}, sig: null, err: "", last: null, drawing: false };
  return state.desk;
}

function deskFocus(key) {
  const find = () => document.querySelector('[data-keep="' + key + '"]');
  const el = find();
  if (el) el.focus();
  else setTimeout(() => { const later = find(); if (later) later.focus(); }, 0);
}

function deskBasketBusy() {
  const d = deskState();
  return d.sel && state.basket && state.basket.soldierId === d.sel && state.basket.items.size > 0;
}

async function deskSelect(id) {
  const d = deskState();
  if (d.sel === id) { deskFocus("ditem"); return; }
  if (deskBasketBusy()) {
    const cur = soldierById(d.sel);
    const ok = await askConfirm({
      title: "הסל של " + (cur ? cur.name : "החייל") + " עוד לא נחתם",
      text: "אם תעבור לחייל אחר, הסל יימחק:", lines: itemLines(Array.from(state.basket.items, ([id2, qty]) => ({ id: id2, qty }))),
      ok: "עבור ומחק את הסל", danger: true, cancel: "הישאר בסל",
    });
    if (!ok) return;
  }
  d.sel = id;
  state.basket = { soldierId: id, items: new Map(), kits: new Set(), adding: false, q: "" };
  d.sig = { strokes: [], digits: "" };
  d.err = ""; d.iq = ""; d.ihi = 0; d.iopen = false; d.notes = {};
  render(false);
  deskFocus("ditem");
}

async function deskClear() {
  const d = deskState();
  if (deskBasketBusy() && !(await askConfirm({ title: "למחוק את הסל ולחזור לרשימה?", text: "הפריטים שבחרת לא יישמרו.", ok: "מחק את הסל", danger: true, cancel: "הישאר בסל" }))) return;
  d.sel = null; d.sig = null; d.err = ""; d.iq = ""; d.iopen = false; d.notes = {};
  state.basket = null;
  render(false);
  deskFocus("dq");
}

function deskSoldiers(d) {
  const q = d.q.trim();
  const digits = q.replace(/\D/g, "");
  return state.snap.soldiers.filter((s) => {
    if (d.platoon && s.platoon_id !== d.platoon) return false;
    if (d.onlyEmpty && holdingsOf(s.id).length) return false;
    if (!q) return true;
    if (digits.length >= 3 && s.last4 && s.last4.includes(digits)) return true;
    // מספר אישי מלא: בטלפון שמורות רק 4 הספרות האחרונות, אז משווים אותן
    if (digits.length > 4 && s.last4 && digits.slice(-4) === s.last4) return true;
    return s.name.includes(q);
  });
}

/* "מחסניות 6" מוסיף 6 מחסניות */
function deskParseItemQuery(text) {
  const m = text.trim().match(/^(.*?)\s+(\d{1,3})$/);
  if (m && m[1]) return { q: m[1].trim(), qty: Math.max(1, Number(m[2])) };
  return { q: text.trim(), qty: 1 };
}

/* בלי טקסט: כל הציוד, כשהרשימה פתוחה (לחיצה על השדה, על הפלוס או חץ למטה) */
function deskItemOptions(d) {
  const { q } = deskParseItemQuery(d.iq);
  if (!q) return d.iopen ? state.snap.items.slice() : [];
  return state.snap.items
    .filter((i) => i.name.includes(q))
    .sort((a, b) => (a.name.startsWith(q) ? 0 : 1) - (b.name.startsWith(q) ? 0 : 1) || a.name.length - b.name.length)
    .slice(0, 8);
}

function deskScrollHi() {
  setTimeout(() => { const el = document.querySelector(".desk-opts .desk-hi"); if (el) el.scrollIntoView({ block: "nearest" }); }, 0);
}

function deskAdd(item, qty) {
  const d = deskState();
  const b = state.basket;
  if (!b) return;
  b.items.set(item.id, Math.min((b.items.get(item.id) || 0) + qty, 999));
  /* מהרשימה המלאה ממשיכים לבחור עוד פריטים; מחיפוש חוזרים לשדה ריק */
  if (d.iq.trim()) { d.iq = ""; d.ihi = 0; d.iopen = false; }
  render(false);
  deskFocus("ditem");
}

/* ---------- עמודה 1: חיילים ---------- */
function deskListCol(d) {
  const list = deskSoldiers(d);
  if (d.hi >= list.length) d.hi = Math.max(0, list.length - 1);

  const input = h("input", {
    type: "search", "data-keep": "dq", class: "desk-input", placeholder: "שם חייל או ספרות מ״א", "aria-label": "חיפוש חייל",
    value: d.q, autocomplete: "off",
    oninput: (e) => { d.q = e.target.value; d.hi = 0; render(false); },
    onkeydown: (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); d.hi = Math.min(d.hi + 1, list.length - 1); render(false); }
      else if (e.key === "ArrowUp") { e.preventDefault(); d.hi = Math.max(d.hi - 1, 0); render(false); }
      else if (e.key === "Enter") { e.preventDefault(); if (list[d.hi]) deskSelect(list[d.hi].id); }
      else if (e.key === "Escape" && d.q) { e.preventDefault(); d.q = ""; render(false); }
    },
  });

  const counts = (pid) => {
    const mates = state.snap.soldiers.filter((x) => !pid || x.platoon_id === pid);
    return { signed: mates.filter((x) => holdingsOf(x.id).length > 0).length, all: mates.length };
  };

  const chips = h("div", { class: "chips", role: "group", "aria-label": "סינון לפי מחלקה" },
    [{ id: 0, name: "הכל" }].concat(state.snap.platoons).map((p) => {
      const c = counts(p.id);
      return h("button", {
        type: "button", class: "chip chip-sm" + (d.platoon === p.id ? " chip-on" : ""), "aria-pressed": d.platoon === p.id ? "true" : "false",
        onclick: () => { d.platoon = p.id; d.hi = 0; render(false); deskFocus("dq"); },
      }, (p.id ? shortPlatoon(p.name) : p.name) + " · " + c.signed + "/" + c.all);
    }));

  const rows = list.slice(0, 150).map((s, i) => {
    const held = holdingsOf(s.id).length;
    return h("button", {
      type: "button", class: "desk-person" + (i === d.hi ? " desk-hi" : "") + (s.id === d.sel ? " desk-sel" : ""),
      onclick: () => deskSelect(s.id),
    },
      h("span", { class: "desk-av" + (held ? " desk-av-ok" : ""), "aria-hidden": "true" }, held ? icon("check", 16) : initials(s.name)),
      h("span", { class: "row-main" },
        h("span", { class: "desk-pname" }, s.name),
        h("span", { class: "row-sub" }, shortPlatoon(platoonName(s.platoon_id)) + (held ? " · " + held + " פריטים" : ""))),
      held ? null : h("span", { class: "tag tag-warn" }, "טרם חתם"));
  });

  return h("section", { class: "desk-col", "aria-label": "בחירת חייל" },
    h("div", { class: "desk-col-head stack-sm" },
      h("label", { class: "search search-sm" }, icon("search", 18), input),
      chips,
      h("label", { class: "check-line" },
        h("input", { type: "checkbox", checked: d.onlyEmpty ? true : null, onchange: (e) => { d.onlyEmpty = e.target.checked; d.hi = 0; render(false); deskFocus("dq"); } }),
        h("span", null, "רק מי שטרם חתם"),
        h("span", { class: "muted small grow align-end" }, list.length + " חיילים"))),
    h("div", { class: "desk-scroll" },
      rows,
      list.length > 150 ? h("p", { class: "muted center pad-sm" }, "הקלד עוד אותיות כדי לצמצם.") : null,
      !list.length ? h("p", { class: "muted center pad-sm" }, "לא נמצא חייל.") : null));
}

/* ---------- עמודה 2: החייל והסל ---------- */
function deskBasketCol(d) {
  const s = soldierById(d.sel);
  if (!s) return deskOverview(d);
  const b = state.basket;
  const held = holdingsOf(s.id);
  const sh = state.snap.has_stock ? (shortagesBySoldier().get(s.id) || []) : [];
  const opts = deskItemOptions(d);
  if (d.ihi >= opts.length) d.ihi = 0;
  const parsed = deskParseItemQuery(d.iq);

  const itemInput = h("input", {
    type: "search", "data-keep": "ditem", class: "desk-input", placeholder: "הקלד פריט, אפשר עם כמות: מחסניות 6", "aria-label": "הוספת פריט",
    value: d.iq, autocomplete: "off",
    oninput: (e) => { d.iq = e.target.value; d.ihi = 0; render(false); },
    onclick: () => { if (!d.iq.trim() && !d.iopen) { d.iopen = true; d.ihi = 0; render(false); deskFocus("ditem"); } },
    onkeydown: (e) => {
      if (e.key === "ArrowDown" && !opts.length && !d.iq.trim()) { e.preventDefault(); d.iopen = true; d.ihi = 0; render(false); }
      else if (e.key === "ArrowDown" && opts.length) { e.preventDefault(); d.ihi = Math.min(d.ihi + 1, opts.length - 1); render(false); deskScrollHi(); }
      else if (e.key === "ArrowUp" && opts.length) { e.preventDefault(); d.ihi = Math.max(d.ihi - 1, 0); render(false); deskScrollHi(); }
      else if (e.key === "Enter") {
        e.preventDefault();
        if (opts[d.ihi]) deskAdd(opts[d.ihi], parsed.qty);
        else if (!d.iq.trim() && b.items.size) deskFocus("ddig");
      } else if (e.key === "Escape") { e.preventDefault(); if (d.iq) { d.iq = ""; render(false); } else if (d.iopen) { d.iopen = false; render(false); } else deskClear(); }
    },
  });

  const rows = [];
  for (const [id, qty] of b.items) {
    const item = itemById(id);
    if (!item) continue;
    const avail = availableOf(id);
    const low = avail - qty < 0;
    rows.push(h("li", { class: "row desk-brow" + (low ? " row-warn" : "") },
      h("span", { class: "row-main" },
        h("span", { class: "row-title" }, item.name),
        h("span", { class: "row-sub" + (low ? " warn-text" : "") }, low ? "לפי הרישום חסר במחסן (" + Math.max(avail, 0) + ")" : "במחסן " + avail)),
      h("span", { class: "stepper" },
        h("button", { type: "button", class: "step-btn step-sm", "aria-label": "הפחת " + item.name, onclick: () => setQty(id, qty - 1) }, icon("minus", 18)),
        h("input", {
          class: "qty-input", type: "number", min: "0", max: "999", inputmode: "numeric", value: String(qty), "data-keep": "dqty" + id, "aria-label": "כמות " + item.name,
          // הכמות נכנסת לסל כבר בזמן ההקלדה. אחרת רענון ברקע בונה את התיבה מחדש עם המספר הקודם,
          // והחייל רואה כמות אחת בזמן שנרשמת אחרת. תיבה ריקה נשארת כמו שהיא עד שיוצאים ממנה.
          oninput: (e) => { const v = parseInt(e.target.value, 10); if (Number.isFinite(v) && v > 0 && v !== qty) setQty(id, v); },
          onchange: (e) => { const v = parseInt(e.target.value, 10); setQty(id, Number.isFinite(v) ? v : 0); },
          onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); deskFocus("ditem"); } },
        }),
        h("button", { type: "button", class: "step-btn step-sm step-plus", "aria-label": "הוסף " + item.name, onclick: () => setQty(id, qty + 1) }, icon("plus", 18))),
      h("button", { type: "button", class: "icon-btn icon-sm", "aria-label": "הסר " + item.name, onclick: () => setQty(id, 0) }, icon("x", 18))));
  }

  return h("section", { class: "desk-col", "aria-label": "סל של " + s.name },
    h("div", { class: "desk-col-head desk-soldier" },
      h("span", { class: "avatar", "aria-hidden": "true" }, initials(s.name)),
      h("div", { class: "stack-xs grow" },
        h("h2", { class: "desk-sname" }, s.name),
        h("span", { class: "muted" }, platoonName(s.platoon_id) + (s.last4 ? " · מ״א ••••" + s.last4 : " · מ״א לא רשום"))),
      h("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: deskClear }, "חייל אחר")),
    h("div", { class: "desk-scroll stack" },
      notesBox(s, d.notes, { compact: true, after: () => deskFocus("ditem") }),
      held.length || sh.length ? h("div", { class: "stack-xs" },
        held.length ? h("div", { class: "chips" }, h("span", { class: "muted small" }, "כבר חתום על:"),
          held.map((x) => h("span", { class: "ichip" }, x.name + (x.qty > 1 ? " " + x.qty : "")))) : null,
        sh.length ? h("div", { class: "chips" }, h("span", { class: "muted small" }, "חוסרים פתוחים:"),
          sh.map((x) => h("span", { class: "ichip ichip-danger" }, x.name + (x.qty > 1 ? " " + x.qty : "")))) : null) : null,
      state.snap.kits.length ? h("div", { class: "desk-kits" }, state.snap.kits.map((k) => {
        const on = b.kits.has(k.id);
        return h("button", { type: "button", class: "kit kit-sm" + (on ? " kit-on" : ""), "aria-pressed": on ? "true" : "false", onclick: () => { toggleKit(k); deskFocus("ditem"); } },
          h("span", { class: "kit-top" }, h("span", { class: "kit-name" }, k.label), on ? h("span", { class: "kit-check" }, icon("check", 14)) : null),
          h("span", { class: "row-sub" }, k.items.length + " פריטים"));
      })) : null,
      h("div", { class: "desk-add" },
        h("div", { class: "desk-add-row" },
          h("button", {
            type: "button", class: "desk-plus" + (d.iopen && !d.iq.trim() ? " desk-plus-on" : ""), "aria-label": d.iopen ? "סגור את רשימת הציוד" : "פתח את כל הציוד", "aria-expanded": d.iopen ? "true" : "false",
            onclick: () => { d.iq = ""; d.iopen = !d.iopen; d.ihi = 0; render(false); deskFocus("ditem"); },
          }, icon(d.iopen && !d.iq.trim() ? "x" : "plus", 20)),
          h("label", { class: "search search-sm grow" }, itemInput)),
        opts.length ? h("div", { class: "desk-opts-wrap" },
          !d.iq.trim() ? h("div", { class: "desk-opts-head" },
            h("span", null, "כל הציוד · " + opts.length + " פריטים"),
            h("span", { class: "muted small" }, "לחיצה מוסיפה 1, אפשר כמה ברצף")) : null,
          h("ul", { class: "desk-opts" + (d.iq.trim() ? "" : " desk-opts-all"), role: "listbox" }, opts.map((i, n) => {
            const inBasket = b.items.get(i.id) || 0;
            return h("li", null, h("button", {
              type: "button", class: "desk-opt" + (n === d.ihi ? " desk-hi" : "") + (inBasket ? " desk-opt-in" : ""), role: "option", "aria-selected": n === d.ihi ? "true" : "false",
              onclick: () => deskAdd(i, parsed.qty),
            },
              h("span", { class: "desk-opt-mark", "aria-hidden": "true" }, inBasket ? icon("check", 14) : icon("plus", 14)),
              h("span", { class: "grow" }, i.name + (parsed.qty > 1 ? " × " + parsed.qty : "")),
              inBasket ? h("span", { class: "desk-opt-qty" }, "בסל " + inBasket) : null,
              h("span", { class: "muted small" }, "במחסן " + availableOf(i.id))));
          }))) : null,
        d.iq.trim() && !opts.length ? h("p", { class: "muted small" }, "אין פריט כזה ברשימה.") : null),
      rows.length ? h("ul", { class: "list" }, rows) : h("p", { class: "muted center" }, "הסל ריק. בחר ערכה או הקלד פריט.")));
}

/* כשאין חייל נבחר: מצב ההחתמה לפי מחלקה והחתמות אחרונות */
function deskOverview(d) {
  const rows = state.snap.platoons.map((p) => {
    const mates = state.snap.soldiers.filter((x) => x.platoon_id === p.id);
    const signed = mates.filter((x) => holdingsOf(x.id).length > 0).length;
    return { p, signed, all: mates.length };
  }).filter((r) => r.all > 0);
  const recent = recentActivity().filter((r) => !r.kind).slice(0, 6);
  return h("section", { class: "desk-col", "aria-label": "מצב ההחתמה" },
    h("div", { class: "desk-col-head" },
      h("h2", null, "בחר חייל מהרשימה"),
      h("span", { class: "muted" }, "מקלידים שם או ספרות מהמספר האישי, חצים ואנטר. לחיצה על מחלקה מסננת את הרשימה.")),
    h("div", { class: "desk-scroll stack" },
      h("section", { class: "stack-sm" },
        h("h3", { class: "desk-h3" }, "מצב ההחתמה לפי מחלקה"),
        h("div", { class: "plt-list" }, rows.map((r) => {
          const pct = r.all ? Math.round((r.signed / r.all) * 100) : 0;
          const fill = h("span", { class: "plt-fill" + (pct === 100 ? " plt-done" : "") });
          fill.style.width = pct + "%";
          return h("button", {
            type: "button", class: "plt-row" + (d.platoon === r.p.id ? " plt-on" : ""),
            onclick: () => { d.platoon = d.platoon === r.p.id ? 0 : r.p.id; d.onlyEmpty = d.platoon !== 0; d.hi = 0; render(false); deskFocus("dq"); },
          },
            h("span", { class: "plt-name" }, r.p.name),
            h("span", { class: "plt-track" }, fill),
            h("span", { class: "plt-num" }, h("b", null, String(r.signed)), " / " + r.all),
            h("span", { class: "plt-left" }, r.all - r.signed ? (r.all - r.signed) + " נותרו" : "הושלם"));
        }))),
      h("section", { class: "stack-sm" },
        h("h3", { class: "desk-h3" }, "החתמות אחרונות שלי"),
        recent.length ? h("ul", { class: "list" }, recent.map(activityRow))
          : h("p", { class: "muted" }, "עוד אין החתמות. החייל הראשון מחכה."))));
}

function kbd(text) { return h("kbd", { class: "kbd" }, text); }

/* ---------- עמודה 3: אישור החייל ---------- */
function deskLastStrip(d) {
  const op = d.last && state.ops.find((o) => o.client_op_id === d.last);
  if (!op) return null;
  const s = soldierById(op.soldier_id);
  const name = s ? s.name : "החייל";
  const units = op.items.reduce((n, i) => n + i.qty, 0);
  const voided = isVoided(op.client_op_id);
  let status;
  if (voided) status = "בוטל";
  else if (op.status === "pending") status = navigator.onLine ? "שולח…" : "שמור במכשיר, יישלח כשתחזור רשת";
  else if (op.status === "rejected") status = "נדחה: " + (op.error || "");
  else status = "נשמר בשרת";
  return h("div", { class: "desk-last" + (voided ? " desk-last-void" : op.status === "rejected" ? " desk-last-err" : "") },
    icon(voided ? "undo" : "check", 20),
    h("span", { class: "grow" }, h("b", null, (voided ? "בוטלה ההחתמה ל" : "הוחתם ") + name), " · " + units + " יח׳ · " + status),
    !voided ? waDeskLink(op) : null,
    !voided && op.status !== "rejected" ? h("button", { type: "button", class: "btn-link", onclick: () => confirmVoid(op.client_op_id, name) }, "ביטול") : null);
}

function waDeskLink(op) {
  // בעמדת המחשב: נפתח וואטסאפ במחשב עם ההודעה המוכנה לחייל.
  const href = waSummaryHref(op);
  return href ? h("a", { class: "btn-link desk-wa", href, target: "_blank", rel: "noopener noreferrer" }, icon("chat", 18), "סיכום בוואטסאפ") : null;
}

function deskSignCol(d) {
  const s = soldierById(d.sel);
  const b = state.basket;
  if (!s || !b) {
    return h("section", { class: "desk-col desk-empty", "aria-label": "אישור" },
      h("div", { class: "stack desk-guide" },
        h("h2", null, "החתמה בחמישה צעדים"),
        h("ol", { class: "desk-steps" },
          h("li", null, h("b", null, "חייל"), h("span", null, "שם או ספרות מ״א, ואז ", kbd("אנטר"))),
          h("li", null, h("b", null, "ציוד"), h("span", null, "ערכה בלחיצה, או פריט עם כמות: מחסניות 6 ", kbd("אנטר"))),
          h("li", null, h("b", null, "לאישור"), h("span", null, kbd("אנטר"), " בשדה הפריט כשהוא ריק")),
          h("li", null, h("b", null, "החייל מאשר"), h("span", null, "4 ספרות ו", kbd("אנטר"), ", או חתימה בעכבר")),
          h("li", null, h("b", null, "הבא בתור"), h("span", null, "המסך חוזר לבד לחיפוש"))),
        h("p", { class: "muted small" }, kbd("F2"), " קופץ לחיפוש בכל רגע. הכל נשמר גם בלי רשת.")));
  }
  if (!d.sig) d.sig = { strokes: [], digits: "" };
  const sig = d.sig;
  const tot = basketTotals(b);
  const lines = [];
  for (const [id, qty] of b.items) {
    const item = itemById(id);
    if (item) lines.push(h("li", null, h("span", null, item.name), h("b", null, String(qty))));
  }
  const ready = () => tot.units > 0 && (sigOk(sig.strokes) || /^\d{4}$/.test(sig.digits));
  const confirmBtn = h("button", { type: "button", class: "btn btn-primary btn-xl", onclick: deskSubmit }, icon("check", 22), "אישור והחתמה");
  const update = () => { confirmBtn.disabled = !ready(); };

  const pad = signaturePad(sig, update);
  const hint = pad.el.querySelector(".sig-hint");
  if (hint) hint.textContent = "חתום כאן בעכבר";
  pad.el.addEventListener("pointerdown", () => { d.drawing = true; });
  const stop = () => { if (d.drawing) { d.drawing = false; } };
  pad.el.addEventListener("pointerup", stop);
  pad.el.addEventListener("pointercancel", stop);
  pad.el.addEventListener("pointerleave", stop);

  const cells = [0, 1, 2, 3].map(() => h("span", { class: "pin-cell" }));
  const paint = () => cells.forEach((c, i) => { c.textContent = sig.digits[i] || ""; c.classList.toggle("pin-next", i === sig.digits.length); });
  const digits = h("input", {
    class: "pin-input", inputmode: "numeric", maxlength: "4", autocomplete: "off", dir: "ltr", "data-keep": "ddig",
    "aria-label": "4 ספרות אחרונות של המספר האישי", value: sig.digits,
    oninput: (e) => { sig.digits = e.target.value.replace(/\D/g, "").slice(0, 4); e.target.value = sig.digits; d.err = ""; errEl.hidden = true; paint(); update(); },
    // stopPropagation: אחרת קונטרול+אנטר כאן מגיע גם לקיצור הכללי בתחתית הקובץ, והטופס נשלח פעמיים
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); deskSubmit(); } else if (e.key === "Escape") { e.preventDefault(); deskFocus("ditem"); } },
  });
  const errEl = h("p", { class: "error", role: "alert", hidden: !d.err }, d.err);

  const view = h("section", { class: "desk-col", "aria-label": "אישור החייל" },
    h("div", { class: "desk-col-head desk-sign-head" },
      h("span", { class: "desk-eyebrow" }, "המסך לחייל · בדוק ואשר"),
      h("h2", { class: "desk-sign-name" }, s.name),
      h("span", { class: "muted" }, "מקבל " + tot.kinds + " סוגי פריטים, " + tot.units + " יחידות")),
    h("div", { class: "desk-scroll stack" },
      lines.length ? h("ul", { class: "desk-sum" }, lines) : h("p", { class: "muted" }, "עוד אין פריטים בסל."),
      h("p", { class: "declare small-declare" }, "אני מאשר שקיבלתי את הציוד המפורט, תקין ושלם, ושאני אחראי עליו עד לזיכוי."),
      h("div", { class: "stack-xs" },
        h("span", { class: "label" }, "4 ספרות אחרונות של המספר האישי"),
        h("label", { class: "pin", dir: "ltr" }, cells, digits),
        s.last4 ? null : h("span", { class: "muted small" }, "המספר האישי לא שמור, הספרות יישמרו כמו שהוקלדו.")),
      h("div", { class: "stack-xs" },
        h("div", { class: "row-between" },
          h("span", { class: "label" }, "או חתימה בעכבר"),
          h("button", { type: "button", class: "btn-link", onclick: () => { sig.strokes = []; pad.redraw(); update(); } }, "נקה")),
        pad.el),
      errEl),
    h("div", { class: "desk-col-foot" },
      navigator.onLine ? null : h("span", { class: "offline-note" }, icon("wifiOff", 16), "אין רשת: ההחתמה תישמר ותישלח לבד"),
      confirmBtn));
  paint();
  update();
  return view;
}

async function deskSubmit() {
  if (issueBusy) return; // הטופס הקודם עוד נשמר: אנטר כפול לא יוצר טופס שני
  const d = deskState();
  const s = soldierById(d.sel);
  const b = state.basket;
  const sig = d.sig;
  if (!s || !b || !sig) return;
  if (!b.items.size) { d.err = "הסל ריק."; render(false); return; }
  let method;
  if (sigOk(sig.strokes)) method = "signature";
  else if (/^\d{4}$/.test(sig.digits)) {
    if (s.last4 && sig.digits !== s.last4) {
      d.err = "הספרות לא תואמות למספר האישי של " + s.name + ". נסה שוב או חתום בעכבר.";
      sig.digits = "";
      render(false);
      deskFocus("ddig");
      return;
    }
    method = "digits";
  } else {
    d.err = sig.strokes.length ? "החתימה קצרה מדי. חתום שוב, או הקלד 4 ספרות של המספר האישי." : "צריך 4 ספרות של המספר האישי או חתימה.";
    render(false);
    deskFocus("ddig");
    return;
  }
  issueBusy = true;
  try {
    const op = issueOp(s.id, b, method, sig.strokes, sig.digits);
    await db.putOp(op);
    state.ops.push(op);
    d.last = op.client_op_id;
    d.sel = null; d.sig = null; d.err = ""; d.iq = ""; d.q = ""; d.hi = 0;
    state.basket = null;
  } finally {
    issueBusy = false;
  }
  render(false);
  deskFocus("dq");
  sync();
}

function screenDesk(scr) {
  const d = deskState();
  if (!scr.focused) { scr.focused = true; setTimeout(() => deskFocus(d.sel ? "ditem" : "dq"), 0); }
  const all = state.snap.soldiers.length;
  const signed = state.snap.soldiers.filter((x) => holdingsOf(x.id).length > 0).length;
  return h("div", { class: "desk-screen" },
    h("header", { class: "bar bar-dark desk-head" },
      h("div", { class: "bar-row" },
        menuBtn(),
        h("div", { class: "bar-titles" },
          h("span", { class: "bar-sub" }, "יום גיוס · מחשב"),
          h("h1", { class: "bar-title" }, "עמדת החתמה")),
        (() => {
          const fill = h("span", { class: "desk-prog-fill" });
          fill.style.width = (all ? Math.round((signed / all) * 100) : 0) + "%";
          return h("span", { class: "desk-progress", role: "img", "aria-label": signed + " מתוך " + all + " חתומים על ציוד" },
            h("span", { class: "desk-prog-text" }, h("b", null, String(signed)), " מתוך " + all + " חתומים"),
            h("span", { class: "desk-prog-track" }, fill));
        })(),
        deskLastStrip(d),
        netPill("dark"))),
    h("div", { class: "desk" }, deskListCol(d), deskBasketCol(d), deskSignCol(d)));
}

/* קיצורים: F2 קופץ לחיפוש חייל, קונטרול+אנטר מאשר */
document.addEventListener("keydown", (e) => {
  if (!state.user || !state.snap || current().name !== "desk") return;
  if (e.key === "F2") { e.preventDefault(); deskFocus("dq"); }
  else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); deskSubmit(); }
});
