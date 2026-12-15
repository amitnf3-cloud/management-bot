"""
ניהול חיילים מהאפליקציה: הוספה, עריכת שם, מספר אישי וטלפון, העברת מחלקה, והסרה.
אותה התנהגות כמו בבוט: הסרה מחזירה קודם את כל הציוד של החייל למחסן (נרשם בהיסטוריה)
ורק אז מסמנת אותו כלא פעיל. שום דבר לא נמחק.
"""
from typing import Optional

from db.operations import get_conn
from db.app_users import normalize_phone
from db.signoffs import SignoffError

MAX_NAME = 80
MAX_NOTES = 1000


def _clean_name(name: Optional[str]) -> str:
    name = " ".join((name or "").split())
    if len(name) < 2:
        raise SignoffError("חסר שם")
    if len(name) > MAX_NAME:
        raise SignoffError("השם ארוך מדי")
    return name


def _clean_pn(pn: Optional[str]) -> Optional[str]:
    if pn is None:
        return None
    digits = "".join(ch for ch in pn if ch.isdigit())
    if not digits:
        return None
    if len(digits) < 4 or len(digits) > 12:
        raise SignoffError("מספר אישי לא תקין")
    return digits


def _clean_phone(phone: Optional[str]) -> Optional[str]:
    """None = בלי שינוי. ריק = מחיקת הטלפון (מוחזר ""). אחרת מספר ישראלי אחיד."""
    if phone is None:
        return None
    if not "".join(ch for ch in phone if ch.isdigit()):
        return ""
    norm = normalize_phone(phone)
    if not norm:
        raise SignoffError("מספר טלפון לא תקין")
    return norm


def _check_platoon(cur, platoon_id: int) -> None:
    cur.execute("SELECT 1 FROM platoons WHERE id = %s", (platoon_id,))
    if not cur.fetchone():
        raise SignoffError("המחלקה לא נמצאה")


def _active_soldier(cur, soldier_id: int) -> dict:
    cur.execute("SELECT id, full_name, platoon_id FROM soldiers WHERE id = %s AND is_active = 1 FOR UPDATE", (soldier_id,))
    row = cur.fetchone()
    if not row:
        raise SignoffError("החייל לא נמצא (אולי כבר הוסר)")
    return row


def _check_duplicate(cur, name: str, platoon_id: int, except_id: Optional[int] = None) -> None:
    cur.execute(
        "SELECT id FROM soldiers WHERE full_name = %s AND platoon_id = %s AND is_active = 1 AND id <> %s",
        (name, platoon_id, except_id or 0),
    )
    if cur.fetchone():
        raise SignoffError("כבר יש חייל בשם הזה במחלקה")


def _claim_pn(cur, pn: Optional[str], soldier_id: Optional[int] = None) -> None:
    """המספר האישי ייחודי במסד. אם הוא שייך לחייל פעיל אחר: שגיאה ברורה.
    אם הוא שייך לחייל שהוסר (למשל חייל שחוזר): משחררים אותו מהרישום הישן."""
    if not pn:
        return
    cur.execute("SELECT id, full_name, is_active FROM soldiers WHERE personal_number = %s AND id <> %s",
                (pn, soldier_id or 0))
    for r in cur.fetchall():
        if r["is_active"]:
            raise SignoffError("המספר האישי הזה כבר רשום אצל " + r["full_name"])
        cur.execute("UPDATE soldiers SET personal_number = NULL WHERE id = %s", (r["id"],))


def add(name: str, platoon_id: int, personal_number: Optional[str], phone: Optional[str] = None) -> dict:
    name = _clean_name(name)
    pn = _clean_pn(personal_number)
    phone = _clean_phone(phone) or None
    conn = get_conn()
    try:
        cur = conn.cursor()
        _check_platoon(cur, platoon_id)
        _check_duplicate(cur, name, platoon_id)
        _claim_pn(cur, pn)
        cur.execute(
            "INSERT INTO soldiers (full_name, platoon_id, personal_number, phone) VALUES (%s, %s, %s, %s) RETURNING id",
            (name, platoon_id, pn, phone),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return {"id": new_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update(soldier_id: int, name: Optional[str], platoon_id: Optional[int], personal_number: Optional[str],
           phone: Optional[str] = None) -> dict:
    """שדה שלא נשלח (None) לא משתנה. ציוד ומחזיקים נשארים עם החייל גם כשהוא עובר מחלקה."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        s = _active_soldier(cur, soldier_id)
        new_name = _clean_name(name) if name is not None else s["full_name"]
        new_platoon = platoon_id if platoon_id is not None else s["platoon_id"]
        if platoon_id is not None:
            _check_platoon(cur, platoon_id)
        _check_duplicate(cur, new_name, new_platoon, soldier_id)
        cur.execute("UPDATE soldiers SET full_name = %s, platoon_id = %s WHERE id = %s", (new_name, new_platoon, soldier_id))
        pn = _clean_pn(personal_number)
        if pn:
            _claim_pn(cur, pn, soldier_id)
            cur.execute("UPDATE soldiers SET personal_number = %s WHERE id = %s", (pn, soldier_id))
        phone = _clean_phone(phone)
        if phone is not None:
            cur.execute("UPDATE soldiers SET phone = %s WHERE id = %s", (phone or None, soldier_id))
        conn.commit()
        return {"id": soldier_id}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def set_notes(soldier_id: int, notes: Optional[str]) -> dict:
    """הערות חופשיות בתיק החייל. טקסט ריק מוחק את ההערות."""
    text = (notes or "").strip()
    if len(text) > MAX_NOTES:
        raise SignoffError("ההערות ארוכות מדי (עד " + str(MAX_NOTES) + " תווים)")
    conn = get_conn()
    try:
        cur = conn.cursor()
        _active_soldier(cur, soldier_id)
        cur.execute("UPDATE soldiers SET notes = %s WHERE id = %s", (text or None, soldier_id))
        conn.commit()
        return {"id": soldier_id, "notes": text}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def remove(soldier_id: int, performed_by_tg_id: str, performed_by_name: str) -> dict:
    conn = get_conn()
    try:
        cur = conn.cursor()
        _active_soldier(cur, soldier_id)
        cur.execute("SELECT equipment_type_id, quantity FROM current_holdings WHERE soldier_id = %s AND quantity > 0", (soldier_id,))
        holdings = cur.fetchall()
        for h in holdings:
            cur.execute(
                """INSERT INTO transactions
                   (action, soldier_id, equipment_type_id, quantity, performed_by_tg_id, performed_by_name, notes)
                   VALUES ('return', %s, %s, %s, %s, %s, 'הוחזר אוטומטית - הסרת חייל באפליקציה')""",
                (soldier_id, h["equipment_type_id"], h["quantity"], str(performed_by_tg_id), performed_by_name),
            )
        cur.execute("DELETE FROM current_holdings WHERE soldier_id = %s", (soldier_id,))
        cur.execute("UPDATE soldiers SET is_active = 0 WHERE id = %s", (soldier_id,))
        conn.commit()
        return {"returned_kinds": len(holdings), "returned_units": sum(h["quantity"] for h in holdings)}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
