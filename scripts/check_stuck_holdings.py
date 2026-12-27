"""
בודק אם יש ציוד שרשום על חיילים שכבר הוסרו מהמערכת.

ציוד כזה לא מופיע באף מסך, אי אפשר לזכות אותו מהאפליקציה, והוא מוריד מהמלאי הזמין במחסן.
זה יכול היה לקרות לפני דצמבר 2026, כשהסרת חייל ושמירת טופס החתמה שלו קרו באותו רגע,
או כשהבוט החתים חייל שכבר הוסר באפליקציה.

    python scripts/check_stuck_holdings.py          רק מציג, לא משנה כלום
    python scripts/check_stuck_holdings.py --fix    מחזיר את הציוד למחסן, כמו שהסרת חייל עושה,
                                                    ורושם את ההחזרה בהיסטוריה
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.operations import get_conn  # noqa: E402

NOTE = "הוחזר אוטומטית - ציוד שנשאר על חייל שהוסר"


def main(fix: bool) -> int:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT ch.id, ch.soldier_id, s.full_name, ch.equipment_type_id, et.name AS item, ch.quantity
               FROM current_holdings ch
               JOIN soldiers s ON s.id = ch.soldier_id
               JOIN equipment_types et ON et.id = ch.equipment_type_id
               WHERE s.is_active = 0 AND ch.quantity > 0
               ORDER BY s.full_name, et.name
               FOR UPDATE OF ch"""
        )
        rows = cur.fetchall()
        if not rows:
            print("אין ציוד תקוע. הכל תקין.")
            conn.rollback()
            return 0
        print(f"נמצאו {len(rows)} שורות ציוד על חיילים שהוסרו:")
        for r in rows:
            print(f"  {r['full_name']}: {r['item']} x{r['quantity']}")
        if not fix:
            print("\nלא שיניתי כלום. להחזרה למחסן: python scripts/check_stuck_holdings.py --fix")
            conn.rollback()
            return 1
        for r in rows:
            cur.execute(
                """INSERT INTO transactions
                   (action, soldier_id, equipment_type_id, quantity, performed_by_tg_id, performed_by_name, notes)
                   VALUES ('return', %s, %s, %s, 'script', 'בדיקת ציוד תקוע', %s)""",
                (r["soldier_id"], r["equipment_type_id"], r["quantity"], NOTE),
            )
            cur.execute("DELETE FROM current_holdings WHERE id = %s", (r["id"],))
        conn.commit()
        print(f"\nהוחזרו למחסן {sum(r['quantity'] for r in rows)} יחידות. ההחזרה רשומה בהיסטוריה.")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main("--fix" in sys.argv[1:]))
