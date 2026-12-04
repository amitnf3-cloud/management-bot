"""
מיגרציה: טופסי החתמה של אפליקציית ההחתמות (שלבים 2 ו־3).
- signoffs: טופס החתמה אחד לחייל (כמה פריטים יחד), עם אישור החייל: חתימה באצבע או 4 ספרות.
  client_op_id ייחודי, כך שטופס שנשלח פעמיים מהתור הלא מקוון נרשם פעם אחת.
- transactions.signoff_id: כל שורת היסטוריה שנוצרה מטופס מקושרת אליו.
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
            CREATE TABLE IF NOT EXISTS signoffs (
                id                  SERIAL PRIMARY KEY,
                client_op_id        TEXT NOT NULL UNIQUE,
                kind                TEXT NOT NULL CHECK (kind IN ('issue')),
                soldier_id          INTEGER NOT NULL REFERENCES soldiers(id),
                method              TEXT NOT NULL CHECK (method IN ('signature', 'digits')),
                signature           TEXT,
                digits              TEXT,
                needs_review        BOOLEAN NOT NULL DEFAULT FALSE,
                performed_by_tg_id  TEXT,
                performed_by_name   TEXT,
                client_time         TIMESTAMP,
                created_at          TIMESTAMP NOT NULL DEFAULT NOW(),
                voided_at           TIMESTAMP,
                voided_by_tg_id     TEXT,
                void_client_op_id   TEXT UNIQUE
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_signoffs_soldier ON signoffs(soldier_id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_signoffs_performer ON signoffs(performed_by_tg_id, created_at)")
        print("✅ טבלת signoffs קיימת")

        cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS signoff_id INTEGER REFERENCES signoffs(id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transactions_signoff ON transactions(signoff_id)")
        print("✅ transactions מקושר לטופסי החתמה")

        conn.commit()
        print("\nהמיגרציה הושלמה.")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
