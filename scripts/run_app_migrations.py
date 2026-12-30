"""
מריץ את כל המיגרציות של האפליקציה לפי הסדר. כולן מוסיפות בלבד ובטוחות להרצה חוזרת.
רץ אוטומטית בכל עדכון (deploy/deploy.sh) ובהתקנה (deploy/webapp-setup.sh),
כך שטבלה חדשה נוצרת לבד ואין צורך להריץ פקודה ידנית אחרי מיזוג.
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).parent
MIGRATIONS = [
    "migrate_2026_12_03_webapp.py",
    "migrate_2026_12_04_signoffs.py",
    "migrate_2026_12_04_battalion.py",
    "migrate_2026_12_05_stock_log.py",
    "migrate_2026_12_05_soldier_ops.py",
    "migrate_2026_12_08_phone_login.py",
    "migrate_2026_12_08_soldier_notes.py",
    "migrate_2026_12_15_platoon_phone.py",
    "migrate_2026_12_30_new_items.py",
]


def main():
    sys.path.insert(0, str(HERE.parent))
    for name in MIGRATIONS:
        spec = importlib.util.spec_from_file_location(name[:-3], HERE / name)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.migrate()


if __name__ == "__main__":
    main()
