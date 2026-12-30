"""
מיגרציה: פריטים חדשים להחתמה.
1. השק"ש הקיים נקרא מעכשיו "שקש חדש". ההחתמות שכבר נרשמו עליו נשארות כמו שהן (הן לפי מספר הפריט).
2. "שקש ישן", "חגורת ב'" ו"מדונה" נוספים עם כמות 0. את הכמות מעדכנים במסך "מצב מחסן" כשהציוד מגיע.
לא נוגעת בפריט שכבר קיים בשם הזה. בטוח להריץ כמה פעמים.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from db.operations import get_conn
from db.signoffs import _norm_name

NEW_ITEMS = ["שקש ישן", "חגורת ב'", "מדונה"]


def _log(cur, item_id, old, new, note):
    cur.execute(
        """INSERT INTO stock_adjustments (equipment_type_id, kind, old_total, new_total, note,
                                          performed_by_tg_id, performed_by_name)
           VALUES (%s, 'new', %s, %s, %s, 'system', 'עדכון מערכת')""",
        (item_id, old, new, note),
    )


def migrate():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, name, total_quantity FROM equipment_types WHERE layer = 'personal' AND is_active = 1")
        by_norm = {_norm_name(r["name"]): r for r in cur.fetchall()}

        old = by_norm.get(_norm_name("שקש"))
        if old and _norm_name("שקש חדש") not in by_norm:
            cur.execute("UPDATE equipment_types SET name = 'שקש חדש' WHERE id = %s", (old["id"],))
            _log(cur, old["id"], old["total_quantity"], old["total_quantity"], "שם קודם: " + old["name"])
            by_norm[_norm_name("שקש חדש")] = old

        for name in NEW_ITEMS:
            if _norm_name(name) in by_norm:
                continue
            cur.execute(
                "INSERT INTO equipment_types (name, layer, total_quantity) VALUES (%s, 'personal', 0) RETURNING id", (name,))
            _log(cur, cur.fetchone()["id"], 0, 0, "פריט חדש")
        conn.commit()
        print("✅ שקש חדש, שקש ישן, חגורת ב' ומדונה קיימים ברשימת הפריטים")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
