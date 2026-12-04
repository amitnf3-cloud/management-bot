"""
עדכון ידני של מלאי המחסן מהאפליקציה: קיבלנו עוד (תרומה), ספירה (הסה"כ האמיתי), ופריט חדש.
כל שינוי נרשם ב־stock_adjustments, כך שרואים מי שינה, מתי ולמה.
"""
from typing import Optional

from db.operations import get_conn
from db.signoffs import SignoffError

MAX_TOTAL = 100000


def _note(note: Optional[str]) -> Optional[str]:
    note = " ".join((note or "").split())[:120]
    return note or None


def _log(cur, item_id, kind, old, new, note, tg, name):
    cur.execute(
        """INSERT INTO stock_adjustments (equipment_type_id, kind, old_total, new_total, note, performed_by_tg_id, performed_by_name)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (item_id, kind, old, new, note, str(tg), name),
    )


def adjust(item_id: int, mode: str, qty: int, note: Optional[str], tg: str, name: str) -> dict:
    if mode not in ("add", "set"):
        raise SignoffError("פעולה לא מוכרת")
    if not isinstance(qty, int) or qty < 0 or qty > MAX_TOTAL or (mode == "add" and qty == 0):
        raise SignoffError("כמות לא תקינה")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, total_quantity FROM equipment_types WHERE id = %s AND layer = 'personal' AND is_active = 1 FOR UPDATE",
            (item_id,),
        )
        row = cur.fetchone()
        if not row:
            raise SignoffError("הפריט לא נמצא")
        old = row["total_quantity"]
        new = old + qty if mode == "add" else qty
        if new > MAX_TOTAL:
            raise SignoffError("כמות לא תקינה")
        if new != old:
            cur.execute("UPDATE equipment_types SET total_quantity = %s WHERE id = %s", (new, item_id))
            _log(cur, item_id, mode, old, new, _note(note), tg, name)
        conn.commit()
        return {"total": new}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create(name_: str, qty: int, note: Optional[str], tg: str, name: str) -> dict:
    item = " ".join((name_ or "").split())
    if len(item) < 2 or len(item) > 80:
        raise SignoffError("שם פריט לא תקין")
    if not isinstance(qty, int) or qty < 0 or qty > MAX_TOTAL:
        raise SignoffError("כמות לא תקינה")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM equipment_types WHERE name = %s AND layer = 'personal' AND is_active = 1", (item,))
        if cur.fetchone():
            raise SignoffError("כבר יש פריט בשם הזה")
        cur.execute(
            "INSERT INTO equipment_types (name, layer, total_quantity) VALUES (%s, 'personal', %s) RETURNING id", (item, qty))
        item_id = cur.fetchone()["id"]
        _log(cur, item_id, "new", 0, qty, _note(note), tg, name)
        conn.commit()
        return {"id": item_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def history(item_id: int, limit: int = 10) -> list:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT kind, old_total, new_total, note, performed_by_name, created_at FROM stock_adjustments
               WHERE equipment_type_id = %s ORDER BY created_at DESC LIMIT %s""",
            (item_id, limit),
        )
        return [{
            "kind": r["kind"], "old": r["old_total"], "new": r["new_total"], "note": r["note"],
            "by": r["performed_by_name"], "time": r["created_at"].isoformat() + "Z",
        } for r in cur.fetchall()]
    finally:
        conn.close()
