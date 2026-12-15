"""
מיגרציה:
1. שיוך משתמש צפייה למחלקה (bot_users.platoon_id). משתמש "צפייה בלבד" עם מחלקה רואה
   רק את המחלקה שלו. בלי מחלקה: כל הפלוגה, כמו עד היום.
2. מספר טלפון לחייל (soldiers.phone), לשליחת סיכום ההחתמה בוואטסאפ.
מוסיפה בלבד. בטוח להריץ כמה פעמים.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from db.operations import get_conn


def migrate():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("ALTER TABLE bot_users ADD COLUMN IF NOT EXISTS platoon_id INTEGER REFERENCES platoons(id)")
        cur.execute("ALTER TABLE soldiers ADD COLUMN IF NOT EXISTS phone TEXT")
        conn.commit()
        print("✅ עמודת מחלקה למשתמשים ועמודת טלפון לחיילים קיימות")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
