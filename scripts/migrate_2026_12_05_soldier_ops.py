"""
מיגרציה: זיכוי, דיווח חוסר וסגירת חוסר מהאפליקציה.
- soldier_ops: כל פעולה (אולי כמה פריטים יחד) עם client_op_id ייחודי, כדי שלא תירשם פעמיים
  מהתור הלא מקוון ושאפשר יהיה לבטל אותה בדיוק.
- transactions.soldier_op_id, shortages.soldier_op_id: קישור השורות לפעולה.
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
        cur.execute("""
            CREATE TABLE IF NOT EXISTS soldier_ops (
                id                  SERIAL PRIMARY KEY,
                client_op_id        TEXT NOT NULL UNIQUE,
                kind                TEXT NOT NULL CHECK (kind IN ('return', 'shortage', 'found')),
                soldier_id          INTEGER NOT NULL REFERENCES soldiers(id),
                performed_by_tg_id  TEXT,
                performed_by_name   TEXT,
                client_time         TIMESTAMP,
                created_at          TIMESTAMP NOT NULL DEFAULT NOW(),
                voided_at           TIMESTAMP,
                voided_by_tg_id     TEXT,
                void_client_op_id   TEXT UNIQUE
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_soldier_ops_performer ON soldier_ops(performed_by_tg_id, created_at)")
        cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS soldier_op_id INTEGER REFERENCES soldier_ops(id)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_transactions_soldier_op ON transactions(soldier_op_id)")
        conn.commit()
        print("✅ טבלת soldier_ops קיימת")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
