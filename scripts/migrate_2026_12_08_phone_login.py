"""
מיגרציה: כניסה לפי מספר טלפון וסיסמה.
מוסיפה לטבלת bot_users עמודת טלפון (ייחודית) ועמודת גיבוב סיסמה.
מוסיפה בלבד, לא משנה נתונים קיימים. בטוח להריץ כמה פעמים.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from db.operations import get_conn


def migrate():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("ALTER TABLE bot_users ADD COLUMN IF NOT EXISTS phone TEXT")
        cur.execute("ALTER TABLE bot_users ADD COLUMN IF NOT EXISTS password_hash TEXT")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_bot_users_phone ON bot_users(phone) WHERE phone IS NOT NULL")
        conn.commit()
        print("✅ עמודות טלפון וסיסמה קיימות בטבלת bot_users")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
    print("\nהמיגרציה הושלמה.")
