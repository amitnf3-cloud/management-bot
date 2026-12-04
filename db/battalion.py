"""
"מול הגדוד" באפליקציה: מה חתמנו מול הגדוד, אצל איזה איש מפל"ג, וזיכויים.

אותה לוגיקה כמו בבוט:
- "חתמנו": הפריט נוסף לסה"כ שלנו ונרשם אצל איש המפל"ג. פריט או שם חדש נוצרים לפי שם.
- "זיכינו": יורד מהמחזיק וגם מהסה"כ, כי הציוד עוזב את הפלוגה.
כל רישום נשמר ב־battalion_ops עם client_op_id ייחודי (תור לא מקוון), וניתן לביטול.
"""
from datetime import datetime, timezone
from typing import Optional

from db.operations import get_conn
from db.signoffs import SignoffError

MAX_QTY = 99999
MAX_LINES = 200
MAX_NAME = 80


def _naive_utc(t: Optional[datetime]) -> Optional[datetime]:
    if t is not None and t.tzinfo is not None:
        return t.astimezone(timezone.utc).replace(tzinfo=None)
    return t


def _clean_name(name: Optional[str]) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise SignoffError("חסר שם")
    if len(name) > MAX_NAME:
        raise SignoffError("השם ארוך מדי")
    return name


def snapshot_part(cur, telegram_id: str) -> dict:
    cur.execute(
        "SELECT id, name, total_quantity FROM equipment_types WHERE layer = 'battalion' AND is_active = 1 ORDER BY name"
    )
    items = [{"id": r["id"], "name": r["name"], "total": int(r["total_quantity"])} for r in cur.fetchall()]
    cur.execute("SELECT id, name FROM holders WHERE holder_type = 'battalion' ORDER BY name")
    holders = [dict(r) for r in cur.fetchall()]
    cur.execute(
        """SELECT ch.holder_id, ch.equipment_type_id, ch.quantity FROM current_holdings ch
           JOIN holders h ON h.id = ch.holder_id WHERE h.holder_type = 'battalion' AND ch.quantity > 0"""
    )
    holdings = [{"holder_id": r["holder_id"], "item_id": r["equipment_type_id"], "qty": r["quantity"]} for r in cur.fetchall()]
    cur.execute(
        """SELECT bo.id, bo.client_op_id, bo.kind, bo.holder_id, bo.form_number, bo.client_time, bo.created_at,
                  bo.voided_at
           FROM battalion_ops bo WHERE bo.performed_by_tg_id = %s ORDER BY bo.created_at DESC LIMIT 15""",
        (str(telegram_id),),
    )
    rows = cur.fetchall()
    lines = {}
    if rows:
        cur.execute(
            """SELECT battalion_op_id, equipment_type_id, quantity FROM transactions
               WHERE battalion_op_id = ANY(%s) AND notes NOT LIKE 'ביטול%%' ORDER BY id""",
            ([r["id"] for r in rows],),
        )
        for t in cur.fetchall():
            lines.setdefault(t["battalion_op_id"], []).append({"item_id": t["equipment_type_id"], "qty": t["quantity"]})
    mine = [{
        "client_op_id": r["client_op_id"], "kind": r["kind"], "holder_id": r["holder_id"],
        "lines": lines.get(r["id"], []), "form_number": r["form_number"],
        "time": (r["client_time"] or r["created_at"]).isoformat() + "Z", "voided": r["voided_at"] is not None,
    } for r in rows]
    return {"items": items, "holders": holders, "holdings": holdings, "my_ops": mine}


def get_battalion_snapshot(telegram_id: str) -> dict:
    conn = get_conn()
    try:
        return snapshot_part(conn.cursor(), telegram_id)
    finally:
        conn.close()


def _holder_id(cur, holder_id: Optional[int], holder_name: Optional[str]) -> int:
    if holder_id:
        cur.execute("SELECT id FROM holders WHERE id = %s AND holder_type = 'battalion'", (holder_id,))
        row = cur.fetchone()
        if not row:
            raise SignoffError("איש המפל״ג לא נמצא")
        return row["id"]
    name = _clean_name(holder_name)
    cur.execute("SELECT id FROM holders WHERE holder_type = 'battalion' AND name = %s ORDER BY id LIMIT 1", (name,))
    row = cur.fetchone()
    if row:
        return row["id"]
    cur.execute("INSERT INTO holders (name, holder_type, platoon_id) VALUES (%s, 'battalion', NULL) RETURNING id", (name,))
    return cur.fetchone()["id"]


def _item_id(cur, item_id: Optional[int], item_name: Optional[str], create: bool) -> int:
    if item_id:
        cur.execute("SELECT id FROM equipment_types WHERE id = %s AND layer = 'battalion'", (item_id,))
        row = cur.fetchone()
        if not row:
            raise SignoffError("הפריט לא נמצא")
        return row["id"]
    name = _clean_name(item_name)
    cur.execute("SELECT id FROM equipment_types WHERE name = %s AND layer = 'battalion' ORDER BY id LIMIT 1", (name,))
    row = cur.fetchone()
    if row:
        return row["id"]
    if not create:
        raise SignoffError("הפריט לא נמצא")
    cur.execute("INSERT INTO equipment_types (name, layer, total_quantity) VALUES (%s, 'battalion', 0) RETURNING id", (name,))
    return cur.fetchone()["id"]


def _change_holding(cur, holder_id: int, item_id: int, delta: int) -> None:
    cur.execute(
        "SELECT id, quantity FROM current_holdings WHERE holder_id = %s AND equipment_type_id = %s FOR UPDATE",
        (holder_id, item_id),
    )
    h = cur.fetchone()
    new_qty = (h["quantity"] if h else 0) + delta
    if new_qty < 0:
        raise SignoffError("אי אפשר: רשום אצלו פחות ממה שמנסים לזכות")
    if h and new_qty == 0:
        cur.execute("DELETE FROM current_holdings WHERE id = %s", (h["id"],))
    elif h:
        cur.execute("UPDATE current_holdings SET quantity = %s, updated_at = NOW() WHERE id = %s", (new_qty, h["id"]))
    elif new_qty > 0:
        cur.execute(
            "INSERT INTO current_holdings (holder_id, equipment_type_id, quantity) VALUES (%s, %s, %s)",
            (holder_id, item_id, new_qty),
        )
    cur.execute("UPDATE equipment_types SET total_quantity = total_quantity + %s WHERE id = %s", (delta, item_id))


def record(client_op_id: str, kind: str, lines, holder_id: Optional[int], holder_name: Optional[str],
           form_number: Optional[str], performed_by_tg_id: str, performed_by_name: str,
           client_time: Optional[datetime]) -> dict:
    """lines: [{"item_id" או "item_name", "qty"}]. כל השורות נרשמות יחד או ששום דבר לא נרשם."""
    if kind not in ("issue", "return"):
        raise SignoffError("סוג פעולה לא מוכר")
    if not lines:
        raise SignoffError("הרישום ריק")
    if len(lines) > MAX_LINES:
        raise SignoffError("יותר מדי שורות ברישום אחד")
    form_number = (form_number or "").strip()[:40] or None

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM battalion_ops WHERE client_op_id = %s", (client_op_id,))
        if cur.fetchone():
            return {"status": "duplicate"}
        hid = _holder_id(cur, holder_id, holder_name)
        merged = {}
        for ln in lines:
            qty = ln.get("qty")
            if not isinstance(qty, int) or qty <= 0 or qty > MAX_QTY:
                raise SignoffError("כמות לא תקינה")
            iid = _item_id(cur, ln.get("item_id"), ln.get("item_name"), create=(kind == "issue"))
            merged[iid] = merged.get(iid, 0) + qty

        cur.execute(
            """INSERT INTO battalion_ops (client_op_id, kind, holder_id, form_number,
                                          performed_by_tg_id, performed_by_name, client_time)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (client_op_id) DO NOTHING RETURNING id""",
            (client_op_id, kind, hid, form_number, str(performed_by_tg_id), performed_by_name, _naive_utc(client_time)),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return {"status": "duplicate"}
        op_id = row["id"]
        note = "מול הגדוד באפליקציה" + (" · טופס " + form_number if form_number else "")
        for iid, qty in merged.items():
            _change_holding(cur, hid, iid, qty if kind == "issue" else -qty)
            cur.execute(
                """INSERT INTO transactions (action, holder_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, battalion_op_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (kind, hid, iid, qty, str(performed_by_tg_id), performed_by_name, note, op_id),
            )
        conn.commit()
        return {"status": "saved"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def void(target_client_op_id: str, void_client_op_id: str, performed_by_tg_id: str, performed_by_name: str) -> dict:
    """מבטל רישום: פעולה הפוכה שנרשמת בהיסטוריה. שום דבר לא נמחק."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM battalion_ops WHERE client_op_id = %s FOR UPDATE", (target_client_op_id,))
        op = cur.fetchone()
        if not op:
            raise SignoffError("הרישום לא נמצא")
        if op["voided_at"] is not None:
            conn.rollback()
            return {"status": "duplicate"}
        cur.execute(
            "SELECT equipment_type_id, quantity FROM transactions WHERE battalion_op_id = %s AND action = %s",
            (op["id"], op["kind"]),
        )
        for ln in cur.fetchall():
            delta = -ln["quantity"] if op["kind"] == "issue" else ln["quantity"]
            try:
                _change_holding(cur, op["holder_id"], ln["equipment_type_id"], delta)
            except SignoffError:
                raise SignoffError("אי אפשר לבטל: חלק מהציוד כבר זוכה מאיש המפל״ג")
            cur.execute(
                """INSERT INTO transactions (action, holder_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, battalion_op_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                ("return" if op["kind"] == "issue" else "issue", op["holder_id"], ln["equipment_type_id"],
                 ln["quantity"], str(performed_by_tg_id), performed_by_name, "ביטול רישום מול הגדוד באפליקציה", op["id"]),
            )
        cur.execute(
            "UPDATE battalion_ops SET voided_at = NOW(), voided_by_tg_id = %s, void_client_op_id = %s WHERE id = %s",
            (str(performed_by_tg_id), void_client_op_id, op["id"]),
        )
        conn.commit()
        return {"status": "saved"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
