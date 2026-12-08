"""
מיגרציה: הערות חופשיות בתיק של כל חייל (soldiers.notes).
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
        cur.execute("ALTER TABLE soldiers ADD COLUMN IF NOT EXISTS notes TEXT")
        conn.commit()
        print("✅ עמודת הערות לחיילים קיימת")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
