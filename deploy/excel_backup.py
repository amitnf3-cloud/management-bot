"""גיבוי אקסל אוטומטי: שומר את שלושת דוחות האקסל של האפליקציה בשרת, ומעתיק אותם לדלי האחסון באמזון.

רץ כל 20 דקות מטיימר (deploy/local-db.sh excel-timer מתקין אותו), ושומר עותק חדש רק כשמשהו בנתונים השתנה
מאז העותק הקודם. כך ביום הגיוס יש עותק עדכני כל 20 דקות לכל היותר, ובימים שקטים לא נוצרים קבצים כפולים.

    .venv/bin/python deploy/excel_backup.py           עותק עכשיו אם משהו השתנה
    .venv/bin/python deploy/excel_backup.py --force   עותק עכשיו בכל מקרה

Files: ~/excel-backups/<date>/<HH-MM>-<report>.xlsx (Israel time), kept 14 days.
With BACKUP_S3_BUCKET in .env, also s3://<bucket>/db-backups/excel/<date>/..., where the bucket's
30-day rule for db-backups/ deletes them. The files hold real soldier data: folders are 700, files 600.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

from db.excel_export import build_battalion_inventory_report, build_full_report, build_shortage_report  # noqa: E402
from db.operations import get_battalion_inventory, get_full_report_matrix, get_shortage_report  # noqa: E402

BACKUP_DIR = Path(os.getenv("EXCEL_BACKUP_DIR", str(Path.home() / "excel-backups")))
KEEP_DAYS = 14
S3_PREFIX = "db-backups/excel"
REPORTS = [
    ("דוח_ציוד_מלא", build_full_report),
    ("דוח_חוסרים", build_shortage_report),
    ("ציוד_מול_הגדוד", build_battalion_inventory_report),
]


def fingerprint():
    """טביעה של כל הנתונים שבדוחות. אותה טביעה = אותם דוחות, אין צורך בעותק חדש."""
    data = [get_full_report_matrix("personal"), get_shortage_report(), get_battalion_inventory()]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def prune():
    limit = time.time() - KEEP_DAYS * 86400
    for day in BACKUP_DIR.iterdir():
        if day.is_dir() and day.stat().st_mtime < limit:
            shutil.rmtree(day, ignore_errors=True)


def upload(files, day):
    bucket = os.getenv("BACKUP_S3_BUCKET", "").strip().strip("'\"")
    if not bucket:
        print("Not copied off the server: BACKUP_S3_BUCKET is not set in .env")
        return True
    ok = True
    for f in files:
        dest = f"s3://{bucket}/{S3_PREFIX}/{day}/{f.name}"
        if subprocess.run(["aws", "s3", "cp", "--only-show-errors", str(f), dest]).returncode != 0:
            print(f"!! Copy to S3 failed: {f.name}", file=sys.stderr)
            ok = False
    if ok:
        print(f"Copied to s3://{bucket}/{S3_PREFIX}/{day}/")
    return ok


def main():
    force = "--force" in sys.argv[1:]
    os.umask(0o077)
    BACKUP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    BACKUP_DIR.chmod(0o700)
    last_file = BACKUP_DIR / ".last-fingerprint"

    fp = fingerprint()
    if not force and last_file.exists() and last_file.read_text().strip() == fp:
        print("No change since the last Excel backup")
        return 0

    now = datetime.now(ZoneInfo("Asia/Jerusalem"))
    day = now.strftime("%Y-%m-%d")
    day_dir = BACKUP_DIR / day
    day_dir.mkdir(mode=0o700, exist_ok=True)
    saved = []
    with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as tmp:
        for name, build in REPORTS:
            part = Path(tmp) / "report.xlsx"
            build(str(part))
            final = day_dir / f"{now:%H-%M}-{name}.xlsx"
            part.replace(final)
            final.chmod(0o600)
            saved.append(final)
    print(f"Excel backup: {day_dir} ({', '.join(f.name for f in saved)})")
    prune()

    if not upload(saved, day):
        return 1  # the fingerprint is not saved, so the next run tries again
    last_file.write_text(fp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
