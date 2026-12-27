"""
זיכוי, דיווח חוסר וסגירת חוסר מהאפליקציה. אותה לוגיקה כמו בבוט:
- זיכוי (return): הציוד יורד מהחייל וחוזר למחסן.
- דיווח חוסר (shortage): הציוד יורד מהחייל ונרשם כחסר (לא חוזר למחסן).
- נמצא (found): חוסר פתוח נסגר והפריט חוזר למחסן.
כל פעולה נשמרת ב־soldier_ops עם client_op_id ייחודי (תור לא מקוון), וניתנת לביטול מדויק.
"""
from datetime import datetime, timezone
from typing import Optional

from db.operations import get_conn
from db.signoffs import SignoffError, _clean_items

LABEL = {"return": "זיכוי", "shortage": "דיווח חוסר", "found": "חוסר נמצא"}


def _naive_utc(t: Optional[datetime]) -> Optional[datetime]:
    if t is not None and t.tzinfo is not None:
        return t.astimezone(timezone.utc).replace(tzinfo=None)
    return t


def _take_from_soldier(cur, soldier_id, item_id, qty, what):
    cur.execute(
        "SELECT id, quantity FROM current_holdings WHERE soldier_id = %s AND equipment_type_id = %s FOR UPDATE",
        (soldier_id, item_id),
    )
    h = cur.fetchone()
    if not h or h["quantity"] < qty:
        raise SignoffError("אי אפשר: " + what + " יותר ממה שהחייל מחזיק")
    if h["quantity"] == qty:
        cur.execute("DELETE FROM current_holdings WHERE id = %s", (h["id"],))
    else:
        cur.execute("UPDATE current_holdings SET quantity = quantity - %s, updated_at = NOW() WHERE id = %s", (qty, h["id"]))


def _give_to_soldier(cur, soldier_id, item_id, qty):
    cur.execute(
        "SELECT id FROM current_holdings WHERE soldier_id = %s AND equipment_type_id = %s FOR UPDATE",
        (soldier_id, item_id),
    )
    h = cur.fetchone()
    if h:
        cur.execute("UPDATE current_holdings SET quantity = quantity + %s, updated_at = NOW() WHERE id = %s", (qty, h["id"]))
    else:
        cur.execute("INSERT INTO current_holdings (soldier_id, equipment_type_id, quantity) VALUES (%s, %s, %s)",
                    (soldier_id, item_id, qty))


def _shortage_qty(cur, soldier_id, item_id) -> int:
    cur.execute("SELECT COALESCE(SUM(quantity), 0) AS q FROM shortages WHERE soldier_id = %s AND equipment_type_id = %s",
                (soldier_id, item_id))
    return int(cur.fetchone()["q"])


def _remove_shortage(cur, soldier_id, item_id, qty):
    """מוריד כמות מהחוסרים הפתוחים, מהחדש לישן."""
    if _shortage_qty(cur, soldier_id, item_id) < qty:
        raise SignoffError("אי אפשר: אין חוסר פתוח בכמות הזו")
    cur.execute(
        "SELECT id, quantity FROM shortages WHERE soldier_id = %s AND equipment_type_id = %s ORDER BY created_at DESC, id DESC FOR UPDATE",
        (soldier_id, item_id),
    )
    left = qty
    for r in cur.fetchall():
        if left <= 0:
            break
        if r["quantity"] <= left:
            cur.execute("DELETE FROM shortages WHERE id = %s", (r["id"],))
            left -= r["quantity"]
        else:
            cur.execute("UPDATE shortages SET quantity = quantity - %s WHERE id = %s", (left, r["id"]))
            left = 0


def _apply(cur, kind, soldier_id, item_id, qty, tg, name, sign):
    """sign=1: הפעולה עצמה. sign=-1: ביטול שלה."""
    if kind == "return":
        if sign > 0:
            _take_from_soldier(cur, soldier_id, item_id, qty, "לזכות")
        else:
            _give_to_soldier(cur, soldier_id, item_id, qty)
    elif kind == "shortage":
        if sign > 0:
            _take_from_soldier(cur, soldier_id, item_id, qty, "לדווח חוסר על")
            cur.execute(
                "INSERT INTO shortages (soldier_id, equipment_type_id, quantity, reported_by_tg_id, reported_by_name, notes) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (soldier_id, item_id, qty, str(tg), name, "דיווח באפליקציה"),
            )
        else:
            _remove_shortage(cur, soldier_id, item_id, qty)
            _give_to_soldier(cur, soldier_id, item_id, qty)
    elif kind == "found":
        if sign > 0:
            _remove_shortage(cur, soldier_id, item_id, qty)
        else:
            cur.execute(
                "INSERT INTO shortages (soldier_id, equipment_type_id, quantity, reported_by_tg_id, reported_by_name, notes) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (soldier_id, item_id, qty, str(tg), name, "ביטול סגירת חוסר באפליקציה"),
            )


TX_ACTION = {"return": "return", "shortage": "missing", "found": "return"}


def record(client_op_id: str, kind: str, soldier_id: int, items, tg: str, name: str,
           client_time: Optional[datetime]) -> dict:
    if kind not in LABEL:
        raise SignoffError("סוג פעולה לא מוכר")
    items = _clean_items(items)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM soldier_ops WHERE client_op_id = %s", (client_op_id,))
        if cur.fetchone():
            return {"status": "duplicate"}
        # נעילה משותפת על שורת החייל, כמו בהחתמה: הסרה באותו רגע מחכה לסוף הפעולה.
        cur.execute("SELECT is_active FROM soldiers WHERE id = %s FOR SHARE", (soldier_id,))
        srow = cur.fetchone()
        # לחייל שהוסר אפשר רק לסגור חוסר שנשאר פתוח: הציוד שלו כבר זוכה בהסרה.
        if not srow or (srow["is_active"] != 1 and kind != "found"):
            raise SignoffError("החייל לא נמצא (אולי הוסר מהמערכת)")
        cur.execute(
            """INSERT INTO soldier_ops (client_op_id, kind, soldier_id, performed_by_tg_id, performed_by_name, client_time)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (client_op_id) DO NOTHING RETURNING id""",
            (client_op_id, kind, soldier_id, str(tg), name, _naive_utc(client_time)),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return {"status": "duplicate"}
        op_id = row["id"]
        for item_id, qty in items:
            _apply(cur, kind, soldier_id, item_id, qty, tg, name, 1)
            cur.execute(
                """INSERT INTO transactions (action, soldier_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, soldier_op_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (TX_ACTION[kind], soldier_id, item_id, qty, str(tg), name, LABEL[kind] + " באפליקציה", op_id),
            )
        conn.commit()
        return {"status": "saved"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def void(target_client_op_id: str, void_client_op_id: str, tg: str, name: str) -> dict:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM soldier_ops WHERE client_op_id = %s FOR UPDATE", (target_client_op_id,))
        op = cur.fetchone()
        if not op:
            raise SignoffError("הפעולה לא נמצאה")
        if op["voided_at"] is not None:
            conn.rollback()
            return {"status": "duplicate"}
        cur.execute("SELECT is_active FROM soldiers WHERE id = %s FOR SHARE", (op["soldier_id"],))
        srow = cur.fetchone()
        if (not srow or srow["is_active"] != 1) and op["kind"] != "found":
            # ביטול זיכוי או חוסר היה מחזיר ציוד לחייל שכבר לא מופיע באפליקציה, והציוד היה נתקע אצלו.
            if op["kind"] == "shortage":
                raise SignoffError("אי אפשר לבטל: החייל הוסר מהמערכת. אם הפריט נמצא, סגור את החוסר מדוח החוסרים")
            raise SignoffError("אי אפשר לבטל: החייל הוסר מהמערכת והציוד שלו כבר זוכה")
        cur.execute(
            "SELECT equipment_type_id, quantity FROM transactions WHERE soldier_op_id = %s AND notes NOT LIKE 'ביטול%%'",
            (op["id"],),
        )
        for ln in cur.fetchall():
            try:
                _apply(cur, op["kind"], op["soldier_id"], ln["equipment_type_id"], ln["quantity"], tg, name, -1)
            except SignoffError:
                raise SignoffError("אי אפשר לבטל: המצב של הפריט השתנה מאז")
            back = {"return": "issue", "shortage": "return", "found": "missing"}[op["kind"]]
            cur.execute(
                """INSERT INTO transactions (action, soldier_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, soldier_op_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (back, op["soldier_id"], ln["equipment_type_id"], ln["quantity"], str(tg), name,
                 "ביטול " + LABEL[op["kind"]] + " באפליקציה", op["id"]),
            )
        cur.execute("UPDATE soldier_ops SET voided_at = NOW(), voided_by_tg_id = %s, void_client_op_id = %s WHERE id = %s",
                    (str(tg), void_client_op_id, op["id"]))
        conn.commit()
        return {"status": "saved"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def my_ops(cur, telegram_id: str, limit: int = 15) -> list:
    cur.execute(
        """SELECT so.id, so.client_op_id, so.kind, so.soldier_id, so.client_time, so.created_at, so.voided_at,
                  s.full_name AS soldier_name
           FROM soldier_ops so LEFT JOIN soldiers s ON s.id = so.soldier_id
           WHERE so.performed_by_tg_id = %s ORDER BY so.created_at DESC LIMIT %s""",
        (str(telegram_id), limit),
    )
    rows = cur.fetchall()
    lines = {}
    if rows:
        cur.execute(
            """SELECT soldier_op_id, equipment_type_id, quantity FROM transactions
               WHERE soldier_op_id = ANY(%s) AND notes NOT LIKE 'ביטול%%' ORDER BY id""",
            ([r["id"] for r in rows],),
        )
        for t in cur.fetchall():
            lines.setdefault(t["soldier_op_id"], []).append({"id": t["equipment_type_id"], "qty": t["quantity"]})
    return [{
        "client_op_id": r["client_op_id"], "kind": r["kind"], "soldier_id": r["soldier_id"],
        # השם נשלח גם כאן, כדי שפעולה על חייל שהוסר מהמערכת תוצג עם השם שלו ולא "חייל"
        "soldier_name": r["soldier_name"],
        "items": lines.get(r["id"], []), "time": (r["client_time"] or r["created_at"]).isoformat() + "Z",
        "voided": r["voided_at"] is not None,
    } for r in rows]


def get_my_ops(telegram_id: str) -> list:
    conn = get_conn()
    try:
        return my_ops(conn.cursor(), telegram_id)
    finally:
        conn.close()
