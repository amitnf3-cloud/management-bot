"""
מיגרציה: יומן שינויי מלאי במחסן מהאפליקציה (תרומות, ספירות, פריטים חדשים).
מוסיפה טבלה בלבד. בטוח להריץ כמה פעמים.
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
            CREATE TABLE IF NOT EXISTS stock_adjustments (
                id                  SERIAL PRIMARY KEY,
                client_op_id        TEXT UNIQUE,
                equipment_type_id   INTEGER NOT NULL REFERENCES equipment_types(id),
                kind                TEXT NOT NULL CHECK (kind IN ('add', 'set', 'new')),
                old_total           INTEGER NOT NULL,
                new_total           INTEGER NOT NULL,
                note                TEXT,
                performed_by_tg_id  TEXT,
                performed_by_name   TEXT,
                created_at          TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_stock_adjustments_item ON stock_adjustments(equipment_type_id, created_at)")
        conn.commit()
        print("✅ טבלת stock_adjustments קיימת")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
