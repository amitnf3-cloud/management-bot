"""
שכבת גישה למסד הנתונים - PostgreSQL (RDS)

כאן רק חיבור וקריאות לדוחות. כל הכתיבה למסד נעשית מהאפליקציה (db/signoffs.py, db/soldier_ops.py,
db/battalion.py, db/stock.py, db/soldiers_admin.py), עם נעילות ומזהה פעולה ייחודי.
"""
import os
from pathlib import Path
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

# טוענים את ה-.env כאן, ברמת המודול - כך שכל סקריפט שמייבא את הקובץ הזה
# (לא רק bot/main.py) יקבל אוטומטית את פרטי ההתחברות, בלי לזכור לקרוא load_dotenv() בעצמו
load_dotenv(Path(__file__).parent.parent / ".env")


# זמן המתנה מוגבל: כשהמסד לא עונה, בקשה נכשלת אחרי כמה שניות במקום להיתקע דקות ולתפוס את כל השרת.
CONNECT_TIMEOUT = int(os.getenv("DB_CONNECT_TIMEOUT", "5"))
STATEMENT_TIMEOUT_MS = int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "15000"))


def get_conn():
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "database-1.c7ggwak60lzg.eu-north-1.rds.amazonaws.com"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "postgres"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD"),
        connect_timeout=CONNECT_TIMEOUT,
        options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
        cursor_factory=psycopg2.extras.RealDictCursor
    )
    return conn


def get_shortage_report(platoon_id=None):
    conn = get_conn()
    try:
        cur = conn.cursor()
        query = """SELECT s.full_name, s.is_active, p.name AS platoon, et.name AS item, sh.quantity
                   FROM shortages sh
                   JOIN soldiers s ON s.id = sh.soldier_id
                   JOIN platoons p ON p.id = s.platoon_id
                   JOIN equipment_types et ON et.id = sh.equipment_type_id"""
        params = ()
        if platoon_id:
            query += " WHERE s.platoon_id = %s"
            params = (platoon_id,)
        query += " ORDER BY s.full_name, et.name"
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_platoon_report(platoon_id):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT s.id AS soldier_id, s.full_name, et.name AS item, ch.quantity
               FROM soldiers s
               JOIN current_holdings ch ON ch.soldier_id = s.id
               JOIN equipment_types et ON et.id = ch.equipment_type_id
               WHERE s.platoon_id = %s AND s.is_active = 1
               ORDER BY s.full_name, et.name""",
            (platoon_id,)
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_soldiers_with_nothing(platoon_id=None):
    conn = get_conn()
    try:
        cur = conn.cursor()
        query = """SELECT s.id, s.full_name, p.name AS platoon
                   FROM soldiers s
                   JOIN platoons p ON p.id = s.platoon_id
                   WHERE s.is_active = 1
                   AND s.id NOT IN (SELECT DISTINCT soldier_id FROM current_holdings WHERE soldier_id IS NOT NULL)"""
        params = ()
        if platoon_id:
            query += " AND s.platoon_id = %s"
            params = (platoon_id,)
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_recent_soldier_ids(performed_by_tg_id, platoon_id, limit=3):
    """3 החיילים האחרונים שהמשתמש הזה עבד איתם, במחלקה הזו - כדי שיופיעו ראשונים ברשימה"""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT t.soldier_id, MAX(t.created_at) AS last_at
               FROM transactions t
               JOIN soldiers s ON s.id = t.soldier_id
               WHERE t.performed_by_tg_id = %s AND s.platoon_id = %s AND t.soldier_id IS NOT NULL
               GROUP BY t.soldier_id
               ORDER BY last_at DESC
               LIMIT %s""",
            (performed_by_tg_id, platoon_id, limit)
        )
        return [r["soldier_id"] for r in cur.fetchall()]
    finally:
        conn.close()


def get_battalion_inventory():
    """מלאי הציוד מול הגדוד - לכל פריט: סה'כ, אצל איזה איש מפל'ג, וכמה נשאר במחסן"""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, name, total_quantity FROM equipment_types "
            "WHERE layer = 'battalion' AND is_active = 1 ORDER BY name"
        )
        items = [dict(r) for r in cur.fetchall()]
        result = []
        for item in items:
            cur.execute(
                """SELECT h.name, ch.quantity FROM current_holdings ch
                   JOIN holders h ON h.id = ch.holder_id
                   WHERE ch.equipment_type_id = %s""",
                (item["id"],)
            )
            holdings = [dict(r) for r in cur.fetchall()]
            issued = sum(h["quantity"] for h in holdings)
            result.append({
                "name": item["name"], "total": item["total_quantity"],
                "held_by": holdings, "issued": issued,
                "available": item["total_quantity"] - issued,
            })
        return result
    finally:
        conn.close()


def get_platoons():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, name FROM platoons ORDER BY id")
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_soldiers_by_platoon(platoon_id, recent_tg_id=None):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, full_name FROM soldiers WHERE platoon_id = %s AND is_active = 1 ORDER BY full_name",
            (platoon_id,)
        )
        soldiers = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()

    if recent_tg_id:
        recent_ids = get_recent_soldier_ids(recent_tg_id, platoon_id, limit=3)
        if recent_ids:
            by_id = {s["id"]: s for s in soldiers}
            recent_sorted = [by_id[rid] for rid in recent_ids if rid in by_id]
            rest = [s for s in soldiers if s["id"] not in set(recent_ids)]
            return recent_sorted + rest
    return soldiers


def get_equipment_types(layer="personal"):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, name, unit FROM equipment_types WHERE layer = %s AND is_active = 1 ORDER BY name",
            (layer,)
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_warehouse_status(layer="personal"):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT et.id, et.name, et.total_quantity, COALESCE(SUM(ch.quantity), 0) AS issued
               FROM equipment_types et
               LEFT JOIN current_holdings ch ON ch.equipment_type_id = et.id
               WHERE et.layer = %s AND et.is_active = 1
               GROUP BY et.id ORDER BY et.name""",
            (layer,)
        )
        rows = [dict(r) for r in cur.fetchall()]
        result = []
        for r in rows:
            cur.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS missing FROM shortages WHERE equipment_type_id = %s",
                (r["id"],)
            )
            missing = cur.fetchone()["missing"]
            total, issued = r["total_quantity"], r["issued"]
            result.append({
                "name": r["name"], "total": total, "issued": issued,
                "missing": missing, "available": total - issued - missing
            })
        return result
    finally:
        conn.close()


def get_full_report_matrix(layer="personal"):
    item_names = [i["name"] for i in get_equipment_types(layer)]
    platoons_data = []
    for platoon in get_platoons():
        soldiers = get_soldiers_by_platoon(platoon["id"])
        rows = get_platoon_report(platoon["id"])
        # לפי מזהה החייל ולא לפי השם: שני חיילים עם אותו שם באותה מחלקה מקבלים כל אחד את השורה שלו.
        by_soldier = {}
        for r in rows:
            by_soldier.setdefault(r["soldier_id"], {})[r["item"]] = r["quantity"]
        platoons_data.append({
            "platoon_name": platoon["name"],
            "soldiers": [
                {"full_name": s["full_name"], "items": by_soldier.get(s["id"], {})}
                for s in soldiers
            ],
        })
    return item_names, platoons_data

