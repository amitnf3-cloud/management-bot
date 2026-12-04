"""
מיגרציה: רישום פעולות "מול הגדוד" מהאפליקציה.
- battalion_ops: כל רישום (חתמנו / זיכינו), אולי של כמה פריטים יחד, עם client_op_id ייחודי,
  כך שרישום שנשלח פעמיים מהתור הלא מקוון נרשם פעם אחת, ואפשר לבטל אותו בדיוק.
- transactions.battalion_op_id: שורות ההיסטוריה של כל רישום מקושרות אליו.
מוסיפה בלבד, לא משנה או מוחקת נתונים קיימים. בטוח להריץ כמה פעמים.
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
            CREATE TABLE IF NOT EXISTS battalion_ops (
                id                  SERIAL PRIMARY KEY,
                client_op_id        TEXT NOT NULL UNIQUE,
                kind                TEXT NOT NULL CHECK (kind IN ('issue', 'return')),
                holder_id           INTEGER NOT NULL REFERENCES holders(id),
                form_number         TEXT,
                performed_by_tg_id  TEXT,
                performed_by_name   TEXT,
                client_time         TIMESTAMP,
                created_at          TIMESTAMP NOT NULL DEFAULT NOW(),
                voided_at           TIMESTAMP,
                voided_by_tg_id     TEXT,
                void_client_op_id   TEXT UNIQUE
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_battalion_ops_performer ON battalion_ops(performed_by_tg_id, created_at)")
        print("✅ טבלת battalion_ops קיימת")
        cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS battalion_op_id INTEGER REFERENCES battalion_ops(id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transactions_battalion_op ON transactions(battalion_op_id)")
        print("✅ transactions מקושר לרישומים מול הגדוד")
        conn.commit()
        print("\nהמיגרציה הושלמה.")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
