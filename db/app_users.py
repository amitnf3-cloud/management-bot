"""
משתמשי המערכת: כניסה לפי מספר טלפון וסיסמה, וניהול המשתמשים מהאפליקציה.

כל משתמש הוא שורה בטבלת bot_users (אותה טבלה שהבוט בודק). משתמש שנוסף מהאפליקציה
ועוד לא חיבר טלגרם מקבל מזהה פנימי שמתחיל ב־"app:". כשהוא משתף את מספר הטלפון שלו
בבוט, המזהה מוחלף במזהה הטלגרם שלו (link_telegram), כך שהוא מקבל גישה גם לבוט.

מספרי הטלפון נשמרים רק במסד הנתונים, לא בקוד. הסיסמה נשמרת רק כגיבוב עם מלח
(PBKDF2), כך שגם מי שקורא את המסד לא יכול לדעת אותה.
"""
import hashlib
import hmac
import secrets
from typing import Optional

from db.operations import get_conn
from db.signoffs import SignoffError

LEVELS = ("full", "mefaleg", "view_only")
MIN_PASSWORD = 6
MAX_PASSWORD = 128
MAX_NAME = 60
_ITERATIONS = 310_000
APP_ID_PREFIX = "app:"

# טבלאות שרושמות מי ביצע פעולה. כשמשתמש מחבר טלגרם, ההיסטוריה שלו עוברת איתו.
_PERFORMER_COLUMNS = (
    ("transactions", "performed_by_tg_id"),
    ("signoffs", "performed_by_tg_id"), ("signoffs", "voided_by_tg_id"),
    ("soldier_ops", "performed_by_tg_id"), ("soldier_ops", "voided_by_tg_id"),
    ("battalion_ops", "performed_by_tg_id"), ("battalion_ops", "voided_by_tg_id"),
    ("stock_adjustments", "performed_by_tg_id"),
    ("app_sessions", "telegram_id"), ("app_login_codes", "telegram_id"),
)


# ---------------------------------------------------------------------------
# טלפון וסיסמה
# ---------------------------------------------------------------------------
def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """מחזיר מספר ישראלי בצורה אחידה (0521234567), או None אם המספר לא תקין.
    מקבל גם +972, 972, רווחים ומקפים (כך טלגרם שולח מספרים)."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if digits.startswith("972"):
        digits = "0" + digits[3:]
    if len(digits) == 9 and not digits.startswith("0"):
        digits = "0" + digits
    if len(digits) != 10 or not digits.startswith("0"):
        return None
    return digits


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    try:
        algo, iterations, salt_hex, digest_hex = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                     bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


# גיבוב קבוע לבדיקה כשהמספר לא קיים, כדי שזמן התגובה לא יגלה אילו מספרים רשומים.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def check_password_rules(password: Optional[str]) -> str:
    password = password or ""
    if len(password) < MIN_PASSWORD:
        raise SignoffError(f"הסיסמה צריכה לפחות {MIN_PASSWORD} תווים")
    if len(password) > MAX_PASSWORD:
        raise SignoffError("הסיסמה ארוכה מדי")
    return password


def find_by_credentials(phone: str, password: str) -> Optional[dict]:
    """מחזיר את המשתמש אם הטלפון והסיסמה נכונים, אחרת None."""
    norm = normalize_phone(phone)
    row = None
    if norm:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT telegram_id, password_hash FROM bot_users WHERE phone = %s", (norm,))
            row = cur.fetchone()
        finally:
            conn.close()
    if not row or not row["password_hash"]:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return {"telegram_id": row["telegram_id"]}


# ---------------------------------------------------------------------------
# ניהול משתמשים
# ---------------------------------------------------------------------------
def _clean_name(name: Optional[str]) -> str:
    name = " ".join((name or "").split())
    if len(name) < 2:
        raise SignoffError("חסר שם")
    if len(name) > MAX_NAME:
        raise SignoffError("השם ארוך מדי")
    return name


def _clean_level(level: Optional[str]) -> str:
    if level not in LEVELS:
        raise SignoffError("רמת הרשאה לא מוכרת")
    return level


def _clean_phone(phone: Optional[str]) -> str:
    norm = normalize_phone(phone)
    if not norm:
        raise SignoffError("מספר טלפון לא תקין")
    return norm


def _clean_platoon(cur, level: str, platoon_id: Optional[int]) -> Optional[int]:
    """מחלקה למשתמש צפייה: מספר מחלקה, או 0 לכל הפלוגה. לשאר ההרשאות אין מחלקה."""
    if level != "view_only":
        return None
    if platoon_id is None:
        raise SignoffError("בחר מחלקה, או כל הפלוגה")
    if platoon_id == 0:
        return None
    cur.execute("SELECT id FROM platoons WHERE id = %s", (platoon_id,))
    if not cur.fetchone():
        raise SignoffError("המחלקה לא נמצאה")
    return platoon_id


def _claim_phone(cur, phone: str, user_id: Optional[int] = None) -> None:
    cur.execute("SELECT id FROM bot_users WHERE phone = %s AND id <> %s", (phone, user_id or 0))
    if cur.fetchone():
        raise SignoffError("המספר הזה כבר שייך למשתמש אחר")


def _row_public(row: dict, me_id: str) -> dict:
    return {
        "id": row["id"],
        "name": row["display_name"] or "משתמש",
        "phone": row["phone"],
        "level": row["access_level"],
        "platoon_id": row["platoon_id"],
        "platoon_name": row["platoon_name"],
        "has_password": bool(row["password_hash"]),
        "telegram": not str(row["telegram_id"]).startswith(APP_ID_PREFIX),
        "me": row["telegram_id"] == me_id,
    }


def list_users(me_id: str) -> list:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT u.id, u.telegram_id, u.display_name, u.access_level, u.phone, u.password_hash,
                      u.platoon_id, p.name AS platoon_name
               FROM bot_users u LEFT JOIN platoons p ON p.id = u.platoon_id"""
        )
        rows = [_row_public(r, me_id) for r in cur.fetchall()]
    finally:
        conn.close()
    rows.sort(key=lambda r: (not r["me"], r["name"]))
    return rows


def _full_count(cur) -> int:
    cur.execute("SELECT COUNT(*) AS n FROM bot_users WHERE access_level = 'full'")
    return cur.fetchone()["n"]


def add_user(name: str, phone: str, level: str, password: str, platoon_id: Optional[int] = None) -> dict:
    name, phone, level = _clean_name(name), _clean_phone(phone), _clean_level(level)
    pw_hash = hash_password(check_password_rules(password))
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("LOCK TABLE bot_users IN SHARE ROW EXCLUSIVE MODE")
        _claim_phone(cur, phone)
        platoon = _clean_platoon(cur, level, platoon_id)
        cur.execute(
            """INSERT INTO bot_users (telegram_id, display_name, access_level, phone, password_hash, platoon_id)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (APP_ID_PREFIX + secrets.token_hex(8), name, level, phone, pw_hash, platoon),
        )
        new_id = cur.fetchone()["id"]
        conn.commit()
        return {"ok": True, "id": new_id}
    finally:
        conn.close()


def update_user(user_id: int, me_id: str, name: Optional[str] = None, phone: Optional[str] = None,
                level: Optional[str] = None, password: Optional[str] = None,
                platoon_id: Optional[int] = None) -> dict:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("LOCK TABLE bot_users IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("SELECT id, telegram_id, access_level FROM bot_users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            raise SignoffError("המשתמש לא נמצא")
        if name is not None:
            cur.execute("UPDATE bot_users SET display_name = %s WHERE id = %s", (_clean_name(name), user_id))
        if phone is not None:
            norm = _clean_phone(phone)
            _claim_phone(cur, norm, user_id)
            cur.execute("UPDATE bot_users SET phone = %s WHERE id = %s", (norm, user_id))
        if level is not None and level != row["access_level"]:
            level = _clean_level(level)
            if row["telegram_id"] == me_id:
                raise SignoffError("אי אפשר לשנות את ההרשאה של עצמך")
            if row["access_level"] == "full" and _full_count(cur) <= 1:
                raise SignoffError("חייב להישאר לפחות משתמש אחד עם הרשאה מלאה")
            cur.execute("UPDATE bot_users SET access_level = %s WHERE id = %s", (level, user_id))
        new_level = level if level is not None else row["access_level"]
        if new_level != "view_only":
            # מחלקה שייכת רק לצפייה בלבד. משתמש שקיבל הרשאה אחרת רואה את כל הפלוגה.
            cur.execute("UPDATE bot_users SET platoon_id = NULL WHERE id = %s", (user_id,))
        elif platoon_id is not None or level == "view_only" and row["access_level"] != "view_only":
            # מי שהופך לצפייה בלבד חייב לקבל מחלקה (או כל הפלוגה) באותה שמירה.
            cur.execute("UPDATE bot_users SET platoon_id = %s WHERE id = %s",
                        (_clean_platoon(cur, "view_only", platoon_id), user_id))
        if password is not None:
            cur.execute("UPDATE bot_users SET password_hash = %s WHERE id = %s",
                        (hash_password(check_password_rules(password)), user_id))
            if row["telegram_id"] != me_id:
                # סיסמה חדשה מנתקת את המכשירים של המשתמש, למקרה שהקודמת דלפה.
                cur.execute("UPDATE app_sessions SET revoked_at = NOW() WHERE telegram_id = %s AND revoked_at IS NULL",
                            (row["telegram_id"],))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def remove_user(user_id: int, me_id: str) -> dict:
    """מוחק את ההרשאה בלבד. ההיסטוריה של הפעולות שלו נשארת כמו שהיא."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("LOCK TABLE bot_users IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("SELECT id, telegram_id, access_level FROM bot_users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            raise SignoffError("המשתמש לא נמצא")
        if row["telegram_id"] == me_id:
            raise SignoffError("אי אפשר להסיר את עצמך")
        if row["access_level"] == "full" and _full_count(cur) <= 1:
            raise SignoffError("חייב להישאר לפחות משתמש אחד עם הרשאה מלאה")
        cur.execute("UPDATE app_sessions SET revoked_at = NOW() WHERE telegram_id = %s AND revoked_at IS NULL",
                    (row["telegram_id"],))
        cur.execute("DELETE FROM bot_users WHERE id = %s", (user_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def change_own_password(me_id: str, old: str, new: str, keep_token_hash: Optional[str] = None) -> dict:
    """משתמש מחליף לעצמו סיסמה. אם כבר יש לו סיסמה, צריך את הישנה.
    שאר המכשירים שלו מתנתקים, המכשיר הנוכחי נשאר מחובר."""
    new = check_password_rules(new)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, phone, password_hash FROM bot_users WHERE telegram_id = %s FOR UPDATE", (me_id,))
        row = cur.fetchone()
        if not row:
            raise SignoffError("המשתמש לא נמצא")
        if not row["phone"]:
            raise SignoffError("אין לך מספר טלפון במערכת. בקש מהרס״פ להוסיף אותו")
        if row["password_hash"] and not verify_password(old or "", row["password_hash"]):
            raise SignoffError("הסיסמה הנוכחית לא נכונה")
        cur.execute("UPDATE bot_users SET password_hash = %s WHERE id = %s", (hash_password(new), row["id"]))
        cur.execute(
            """UPDATE app_sessions SET revoked_at = NOW()
               WHERE telegram_id = %s AND revoked_at IS NULL AND token_hash <> %s""",
            (me_id, keep_token_hash or ""),
        )
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


def get_own(me_id: str) -> dict:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT phone, password_hash FROM bot_users WHERE telegram_id = %s", (me_id,))
        row = cur.fetchone() or {}
        return {"phone": row.get("phone"), "has_password": bool(row.get("password_hash"))}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# חיבור טלגרם לפי מספר טלפון (מהבוט)
# ---------------------------------------------------------------------------
def link_telegram(phone: str, telegram_id: str) -> str:
    """מחבר חשבון טלגרם למשתמש לפי הטלפון שטלגרם אימת.
    מחזיר: "linked", "already" (כבר מחובר), "not_found", או "conflict"."""
    norm = normalize_phone(phone)
    if not norm:
        return "not_found"
    telegram_id = str(telegram_id)
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("LOCK TABLE bot_users IN SHARE ROW EXCLUSIVE MODE")
        cur.execute("SELECT id, telegram_id FROM bot_users WHERE phone = %s", (norm,))
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return "not_found"
        old_id = row["telegram_id"]
        if old_id == telegram_id:
            conn.rollback()
            return "already"
        cur.execute("SELECT id FROM bot_users WHERE telegram_id = %s", (telegram_id,))
        if cur.fetchone() or not old_id.startswith(APP_ID_PREFIX):
            # חשבון הטלגרם כבר רשום כמשתמש אחר, או שהמספר כבר מחובר לחשבון טלגרם אחר.
            conn.rollback()
            return "conflict"
        cur.execute("UPDATE bot_users SET telegram_id = %s WHERE id = %s", (telegram_id, row["id"]))
        for table, column in _PERFORMER_COLUMNS:
            cur.execute("SELECT to_regclass(%s) AS t", (table,))
            if cur.fetchone()["t"]:
                cur.execute(f"UPDATE {table} SET {column} = %s WHERE {column} = %s", (telegram_id, old_id))
        conn.commit()
        return "linked"
    finally:
        conn.close()
