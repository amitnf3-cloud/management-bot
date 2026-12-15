"""
כניסה לאפליקציית ההחתמות: קודים חד־פעמיים מהבוט, ומכשירים מחוברים.
כניסה בטלפון וסיסמה נבדקת ב־db/app_users.py, ואחריה נוצר מכשיר מחובר (create_session).

הבוט יוצר קוד (create_login_code), האפליקציה מחליפה אותו במפתח מכשיר
(redeem_login_code), ובכל בקשה השרת בודק את המפתח (get_session_user).
במסד נשמר רק גיבוב של הקוד ושל המפתח, כך שגם מי שקורא את המסד לא יכול להתחבר.
"""
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Optional

from db.operations import get_conn

CODE_TTL = timedelta(minutes=5)
SESSION_TTL = timedelta(days=60)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_login_code(telegram_id: str) -> str:
    """קוד בן 6 ספרות, תקף 5 דקות. קוד קודם של אותו משתמש מבוטל."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    now = datetime.utcnow()
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE app_login_codes SET used_at = %s WHERE telegram_id = %s AND used_at IS NULL",
            (now, str(telegram_id)),
        )
        cur.execute(
            "INSERT INTO app_login_codes (code_hash, telegram_id, expires_at) VALUES (%s, %s, %s)",
            (_hash(code), str(telegram_id), now + CODE_TTL),
        )
        conn.commit()
    finally:
        conn.close()
    return code


def redeem_login_code(code: str, user_agent: Optional[str] = None) -> Optional[dict]:
    """מחזיר {"token", "telegram_id", "expires_at"} אם הקוד תקין, אחרת None."""
    code = (code or "").strip()
    if len(code) != 6 or not code.isdigit():
        return None
    now = datetime.utcnow()
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT id, telegram_id FROM app_login_codes
               WHERE code_hash = %s AND used_at IS NULL AND expires_at > %s
               ORDER BY id DESC LIMIT 1 FOR UPDATE""",
            (_hash(code), now),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return None
        cur.execute("UPDATE app_login_codes SET used_at = %s WHERE id = %s", (now, row["id"]))
        result = _insert_session(cur, row["telegram_id"], user_agent, now)
        conn.commit()
        return result
    finally:
        conn.close()


def _insert_session(cur, telegram_id: str, user_agent: Optional[str], now: datetime) -> dict:
    token = secrets.token_urlsafe(32)
    expires_at = now + SESSION_TTL
    cur.execute(
        """INSERT INTO app_sessions (token_hash, telegram_id, user_agent, expires_at)
           VALUES (%s, %s, %s, %s)""",
        (_hash(token), telegram_id, (user_agent or "")[:300], expires_at),
    )
    return {"token": token, "telegram_id": telegram_id, "expires_at": expires_at}


def create_session(telegram_id: str, user_agent: Optional[str] = None) -> dict:
    """מכשיר חדש אחרי כניסה בטלפון וסיסמה."""
    conn = get_conn()
    try:
        result = _insert_session(conn.cursor(), telegram_id, user_agent, datetime.utcnow())
        conn.commit()
        return result
    finally:
        conn.close()


def token_hash(token: Optional[str]) -> str:
    return _hash(token) if token else ""


def get_session_user(token: Optional[str]) -> Optional[dict]:
    """מחזיר את המשתמש (מזהה, שם, רמת הרשאה, מחלקה) למפתח תקף של משתמש שעדיין רשום."""
    if not token:
        return None
    now = datetime.utcnow()
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT s.id AS session_id, s.telegram_id, u.display_name, u.access_level,
                      u.platoon_id, p.name AS platoon_name
               FROM app_sessions s JOIN bot_users u ON u.telegram_id = s.telegram_id
               LEFT JOIN platoons p ON p.id = u.platoon_id
               WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > %s""",
            (_hash(token), now),
        )
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("UPDATE app_sessions SET last_seen_at = %s WHERE id = %s", (now, row["session_id"]))
        conn.commit()
        return dict(row)
    finally:
        conn.close()


def revoke_session(token: Optional[str]) -> None:
    if not token:
        return
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE app_sessions SET revoked_at = %s WHERE token_hash = %s AND revoked_at IS NULL",
            (datetime.utcnow(), _hash(token)),
        )
        conn.commit()
    finally:
        conn.close()
