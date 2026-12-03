"""
מיגרציה: טבלאות לאפליקציית ההחתמות (שלב ראשון).
- app_login_codes: קודי כניסה חד־פעמיים שהבוט שולח
- app_sessions: מכשירים מחוברים (נשמר רק גיבוב של המפתח, לא המפתח עצמו)
- app_test_ops: פעולות בדיקה מהתור הלא מקוון, כדי לוודא שאין כפילויות
מוסיפה בלבד, לא משנה טבלאות קיימות. בטוח להריץ כמה פעמים.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from db.operations import get_conn


def migrate():
    conn = get_conn()
    try:
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_login_codes (
                id            SERIAL PRIMARY KEY,
                code_hash     TEXT NOT NULL,
                telegram_id   TEXT NOT NULL,
                expires_at    TIMESTAMP NOT NULL,
                used_at       TIMESTAMP,
                created_at    TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_app_login_codes_hash ON app_login_codes(code_hash)")
        print("✅ טבלת app_login_codes קיימת")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_sessions (
                id            SERIAL PRIMARY KEY,
                token_hash    TEXT NOT NULL UNIQUE,
                telegram_id   TEXT NOT NULL,
                user_agent    TEXT,
                created_at    TIMESTAMP NOT NULL DEFAULT NOW(),
                last_seen_at  TIMESTAMP NOT NULL DEFAULT NOW(),
                expires_at    TIMESTAMP NOT NULL,
                revoked_at    TIMESTAMP
            )
        """)
        print("✅ טבלת app_sessions קיימת")

        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_test_ops (
                id            SERIAL PRIMARY KEY,
                client_op_id  TEXT NOT NULL UNIQUE,
                telegram_id   TEXT NOT NULL,
                note          TEXT,
                client_time   TIMESTAMP,
                created_at    TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """)
        print("✅ טבלת app_test_ops קיימת")

        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
    print("\nהמיגרציה הושלמה.")
