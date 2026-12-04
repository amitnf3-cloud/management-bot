"""
השוואת דפי הציוד הפלוגתיים (5.12.2026) מול המערכת, והכנסת החסר למלאי מול הגדוד.

בלי פרמטרים: רק מדפיס טבלה של "בדף" מול "במערכת". לא משנה כלום.
עם --apply --holder "<שם איש המפל״ג>": מכניס למלאי מול הגדוד את הפריטים מדף "ציוד פלוגתי"
שאינם ברשימת ההחתמה לחיילים, בכמות החסרה בלבד (בדף פחות במערכת), כרישום אחד אצל איש המפל״ג.
רישום חוזר לא יוצר כפילות (מזהה קבוע). כמויות ברשימת ההחתמה לחיילים לא משתנות: רק מוצגות.

השם של איש המפל״ג נשלח כפרמטר ולא כתוב כאן, כי המאגר ציבורי.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from db import battalion  # noqa: E402
from db.operations import get_conn  # noqa: E402

OP_ID = "reconcile-2026-12-05-sheet"
FORM = "דף ציוד פלוגתי 5.12"

# דף 1: ציוד פלוגתי (שם בדף, כמות, שמות אפשריים במערכת)
SHEET_COMPANY = [
    ("חצובה למאג", 0, []),
    ("חצובה למקל\"ר + שושנה + סל + תושבת קדמית", 0, []),
    ("ערכת עמית", 0, []),
    ("ערכת פריצה קרה", 3, []),
    ("ערכת פריצה הידראולית", 1, ["ערכת פריצה הידרו"]),
    ("ערכת ניצן", 1, []),
    ("רשת ענבר", 4, []),
    ("מנשא ח\"יר", 0, []),
    ("תרמוקן", 3, []),
    ("מצנפת", 23, []),
    ("נצנץ", 26, []),
    ("רשת הסוואה", 20, []),
    ("את חפירה", 10, []),
    ("פלציף", 29, []),
    ("מכנס", 43, []),
    ("חולצה", 50, []),
    ("אלונקות 8", 8, ["אלונקות"]),
    ("אלונקות רגיל", 2, []),
    ("ח\"ע", 42, []),
    ("ת\"א", 27, ["תא - ציוד רפואי אישי"]),
    ("ג'ריקן מים 20 ל'", 2, ["גריקן מים"]),
    ("ג'ריקן סולר", 1, ["גריקן סולר"]),
    ("רשת הסוואה גדולה", 20, []),
    ("רשת הצללה", 0, []),
    ("כיסוי גשם למאג", 0, []),
    ("רצועה לנשק", 44, ["רצועת נשק"]),
    ("כובע ב'", 6, []),
    ("חגורה ב'", 0, []),
    ("אוהל צבאי", 13, []),
    ("אוהל אזרחי", 11, []),
    ("דגל טרמי", 5, []),
]

# דף 2: רשמ"צ פלוגתי (סה"כ כפי שכתוב בדף). רק להשוואה.
SHEET_PERSONAL = [
    ("ערכה אפוד מודולרי לוחם", 60, ["וסט לוחם", "אפוד לוחם"]),
    ("ערכה אפוד מודולרי נגב", 9, ["אפוד נגב"]),
    ("ערכה אפוד מודולרי 528 חובש", 6, ["אפוד חובש"]),
    ("ערכה אפוד מודולרי מטול", 4, ["אפוד מטול"]),
    ("פאוץ' גב ווסט", 64, ["פאוץ גב"]),
    ("פלטות קרמי", 139, ["פלטות", "לוח מיגון"]),
    ("חזיה קרמי", 4, []),
    ("תיק לואו", 88, ["תיק לאו"]),
    ("קסדה טקטית צבאית", 70, ["קסדה"]),
    ("קסדה טקטית תרומה", 11, []),
    ("ברכיות", 158, ["בירכיות"]),
    ("מחסניות", 373, []),
    ("שלוקר", 69, []),
    ("שומר אחי", 60, []),
    ("מדונה", 2, []),
    ("תוף לנגב", 35, ["תוף"]),
    ("תוף למא\"ג", 20, []),
    ("ערכת כלבו למא\"ג", 3, []),
    ("ערכת כלבו לנגב", 4, []),
]


def norm(s: str) -> str:
    for ch in "\"'״׳ -.":
        s = s.replace(ch, "")
    return s


def load(cur, layer):
    cur.execute("SELECT id, name, total_quantity FROM equipment_types WHERE layer = %s AND is_active = 1", (layer,))
    return {norm(r["name"]): r for r in cur.fetchall()}


def find(index, name, aliases):
    for n in [name] + aliases:
        r = index.get(norm(n))
        if r:
            return r
    return None


def row(cols):
    print(" | ".join(str(c) for c in cols))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--holder", help="שם איש המפל״ג שהציוד נרשם אצלו")
    args = ap.parse_args()
    if args.apply and not args.holder:
        sys.exit("עם --apply צריך גם --holder \"<שם>\"")

    conn = get_conn()
    try:
        cur = conn.cursor()
        personal = load(cur, "personal")
        bat = load(cur, "battalion")
    finally:
        conn.close()

    print("\n=== דף ציוד פלוגתי ===")
    row(["פריט", "בדף", "במערכת", "איפה", "מה יקרה"])
    lines = []
    for name, qty, aliases in SHEET_COMPANY:
        p = find(personal, name, aliases)
        if p:
            diff = qty - p["total_quantity"]
            row([name, qty, p["total_quantity"], "החתמה לחיילים (" + p["name"] + ")",
                 "תואם" if diff == 0 else "⚠️ הפרש " + format(diff, "+d") + " · לא משתנה, לבדוק"])
            continue
        b = find(bat, name, aliases)
        have = b["total_quantity"] if b else 0
        diff = qty - have
        if diff > 0:
            action = "יתווסף מול הגדוד: " + str(diff)
            lines.append({"item_id": b["id"]} if b else {"item_name": name})
            lines[-1]["qty"] = diff
        elif diff < 0:
            action = "⚠️ במערכת יותר מבדף (" + str(-diff) + ") · לא משתנה"
        else:
            action = "תואם" if qty else "0 בדף"
        row([name, qty, have if b else "אין", "מול הגדוד" + (" (" + b["name"] + ")" if b else ""), action])

    print("\n=== דף רשמ\"צ פלוגתי (השוואה בלבד) ===")
    row(["פריט", "בדף", "במערכת", "שם במערכת", "מצב"])
    for name, qty, aliases in SHEET_PERSONAL:
        p = find(personal, name, aliases)
        if not p:
            row([name, qty, "אין", "-", "⚠️ לא נמצא ברשימת ההחתמה"])
        else:
            diff = qty - p["total_quantity"]
            row([name, qty, p["total_quantity"], p["name"], "תואם" if diff == 0 else "⚠️ הפרש " + format(diff, "+d")])

    print("\nפריטים ברשימת ההחתמה שלא מופיעים באף דף:")
    seen = set()
    for name, _, aliases in SHEET_COMPANY + SHEET_PERSONAL:
        p = find(personal, name, aliases)
        if p:
            seen.add(p["id"])
    for r in sorted(personal.values(), key=lambda r: r["name"]):
        if r["id"] not in seen:
            print("  " + r["name"] + " (" + str(r["total_quantity"]) + ")")

    units = sum(ln["qty"] for ln in lines)
    print("\nסיכום: " + str(len(lines)) + " פריטים, " + str(units) + " יחידות להוספה מול הגדוד.")
    if not args.apply:
        print("זו הייתה רק בדיקה. כדי להכניס: אותה פקודה עם --apply --holder \"<שם>\"")
        return
    if not lines:
        print("אין מה להוסיף.")
        return
    res = battalion.record(OP_ID, "issue", lines, None, args.holder, FORM, "script", "השוואת דפים", None)
    print("✅ נרשם" if res["status"] == "saved" else "⏭️  כבר נרשם קודם, לא נוסף שוב")


if __name__ == "__main__":
    main()
