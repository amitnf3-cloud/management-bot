"""
השוואת דפי הציוד הפלוגתיים (5.12.2026) מול המערכת, והכנסת החסר למלאי מול הגדוד.

בלי פרמטרים: רק מדפיס טבלה של "בדף" מול "במערכת". לא משנה כלום.
עם --apply --holder "<שם איש המפל״ג>": מכניס למלאי מול הגדוד את הפריטים מדף "ציוד פלוגתי"
שאינם ברשימת ההחתמה לחיילים, בכמות החסרה בלבד (בדף פחות במערכת), כרישום אחד אצל איש המפל״ג.
רישום חוזר לא יוצר כפילות (מזהה קבוע). כמויות ברשימת ההחתמה לחיילים לא משתנות: רק מוצגות.

באותה הרצה עם --apply מתעדכנת גם רשימת ההחתמה לחיילים לפי המלאי שאושר (PERSONAL_TARGETS):
הסה"כ של כל פריט משתנה למספר שבדף, ופריטים חסרים נוספים. ברכיות נספרות מעכשיו בזוגות:
חייל שרשומות עליו 2 ברכיות יירשם עם זוג אחד (וגם דיווחי חוסר פתוחים).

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


# המלאי המעודכן של רשימת ההחתמה, כפי ש־AMIT אישר ב־5.12.2026
# (שם במערכת או שם לפריט חדש, שמות נוספים לחיפוש, סה"כ)
PERSONAL_TARGETS = [
    ("וסט לוחם", ["ערכה אפוד מודולרי לוחם"], 60),
    ("וסט מאג/נגב", ["ערכה אפוד מודולרי נגב"], 9),
    ("אפוד חובש 528", [], 6),
    ("אפוד מטול", [], 4),
    ("פאוץ גב", [], 64),
    ("פלטות קרמי", ["לוח מיגון"], 138),
    ("חזיה קרמי", [], 4),
    ("תיק לאו", ["תיק לואו"], 88),
    ("קסדה", [], 70),
    ("קסדה תרומה", ["קסדה טקטית תרומה"], 11),
    ("בירכיות", ["ברכיות"], 82),
    ("מחסניות", [], 370),
    ("שלוקר", [], 69),
    ("שומר אחי", [], 60),
    ("מדונה", [], 2),
    ("תוף", [], 55),
    ("ערכת כלבו למא\"ג", [], 3),
    ("ערכת כלבו לנגב", [], 4),
    ("מכנס", [], 43),
    ("ח\"ע", [], 42),
    ("תא - ציוד רפואי אישי", ["ת\"א"], 27),
]
PAIRS_ITEM = "בירכיות"


def norm(s: str) -> str:
    for ch in "\"'״׳ -.":
        s = s.replace(ch, "")
    return s


def load(cur, layer):
    cur.execute("SELECT id, name, unit, total_quantity FROM equipment_types WHERE layer = %s AND is_active = 1", (layer,))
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
    # פריטים שמופיעים ברשימת ההחתמה המעודכנת לא נכנסים מול הגדוד, גם אם עוד לא קיימים במערכת
    targeted = {norm(n) for t_name, t_aliases, _ in PERSONAL_TARGETS for n in [t_name] + t_aliases}
    for name, qty, aliases in SHEET_COMPANY:
        p = find(personal, name, aliases)
        if not p and any(norm(n) in targeted for n in [name] + aliases):
            row([name, qty, "אין", "החתמה לחיילים", "ייווצר ברשימת ההחתמה (למטה)"])
            continue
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

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT et.id, COALESCE(SUM(ch.quantity), 0) AS issued FROM equipment_types et
               LEFT JOIN current_holdings ch ON ch.equipment_type_id = et.id AND ch.soldier_id IS NOT NULL
               WHERE et.layer = 'personal' GROUP BY et.id"""
        )
        issued = {r["id"]: int(r["issued"]) for r in cur.fetchall()}
        pairs = find(personal, PAIRS_ITEM, [])
        pair_rows = []
        if pairs:
            cur.execute("SELECT quantity, COUNT(*) AS n FROM current_holdings WHERE equipment_type_id = %s AND soldier_id IS NOT NULL GROUP BY quantity ORDER BY quantity", (pairs["id"],))
            pair_rows = cur.fetchall()
    finally:
        conn.close()

    print("\n=== עדכון רשימת ההחתמה לפי המלאי שאושר ===")
    row(["פריט", "היום", "יהיה", "מוחתם כרגע", "מה יקרה"])
    updates, creates = [], []
    for name, aliases, target in PERSONAL_TARGETS:
        p = find(personal, name, aliases)
        if not p:
            creates.append((name, target))
            row([name, "אין", target, 0, "פריט חדש"])
            continue
        out = issued.get(p["id"], 0)
        if p["name"] == PAIRS_ITEM and p.get("unit") != "זוג":
            out = sum(((r["quantity"] + 1) // 2) * r["n"] for r in pair_rows)
        warn = " · ⚠️ מוחתם יותר מהמלאי" if out > target else ""
        if p["total_quantity"] != target:
            updates.append((p["id"], target))
            row([p["name"], p["total_quantity"], target, out, "יתעדכן" + warn])
        else:
            row([p["name"], p["total_quantity"], target, out, "תואם" + warn])
    if pair_rows and pairs.get("unit") != "זוג":
        print("ברכיות בזוגות: " + ", ".join(str(r["n"]) + " חיילים עם " + str(r["quantity"]) + " ← " + str((r["quantity"] + 1) // 2) + " זוג" for r in pair_rows))

    units = sum(ln["qty"] for ln in lines)
    print("\nסיכום: " + str(len(lines)) + " פריטים, " + str(units) + " יחידות להוספה מול הגדוד.")
    print("רשימת ההחתמה: " + str(len(updates)) + " פריטים יתעדכנו, " + str(len(creates)) + " פריטים חדשים.")
    if not args.apply:
        print("זו הייתה רק בדיקה. כדי להכניס: אותה פקודה עם --apply --holder \"<שם>\"")
        return

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT to_regclass('stock_adjustments') IS NOT NULL AS ok")
        has_log = cur.fetchone()["ok"]

        def log(item_id, kind, old, new):
            if has_log:
                cur.execute(
                    """INSERT INTO stock_adjustments (equipment_type_id, kind, old_total, new_total, note, performed_by_name)
                       VALUES (%s, %s, %s, %s, %s, %s)""", (item_id, kind, old, new, FORM, "השוואת דפים"))

        old_totals = {r["id"]: r["total_quantity"] for r in personal.values()}
        for item_id, target in updates:
            cur.execute("UPDATE equipment_types SET total_quantity = %s WHERE id = %s", (target, item_id))
            log(item_id, "set", old_totals.get(item_id, 0), target)
        for name, target in creates:
            cur.execute(
                "INSERT INTO equipment_types (name, layer, total_quantity) VALUES (%s, 'personal', %s) RETURNING id", (name, target))
            log(cur.fetchone()["id"], "new", 0, target)
        if pairs and pairs.get("unit") != "זוג":
            # המעבר לזוגות קורה פעם אחת בלבד: מסומן ביחידה "זוג"
            cur.execute("UPDATE current_holdings SET quantity = (quantity + 1) / 2 WHERE equipment_type_id = %s AND soldier_id IS NOT NULL", (pairs["id"],))
            # חוסרים: כל דיווח הוא שורה נפרדת, אז מחשבים לכל חייל את הסכום ורק אז ממירים לזוגות
            cur.execute(
                """SELECT soldier_id, SUM(quantity) AS q, MIN(id) AS keep FROM shortages
                   WHERE equipment_type_id = %s GROUP BY soldier_id""", (pairs["id"],))
            for g in cur.fetchall():
                cur.execute("DELETE FROM shortages WHERE equipment_type_id = %s AND soldier_id = %s AND id <> %s",
                            (pairs["id"], g["soldier_id"], g["keep"]))
                cur.execute("UPDATE shortages SET quantity = %s WHERE id = %s", ((int(g["q"]) + 1) // 2, g["keep"]))
            cur.execute("UPDATE equipment_types SET unit = 'זוג' WHERE id = %s", (pairs["id"],))
            print("✅ ברכיות הועברו לספירה בזוגות")
        conn.commit()
        print("✅ רשימת ההחתמה עודכנה")
    finally:
        conn.close()

    if not lines:
        print("מול הגדוד: אין מה להוסיף.")
        return
    res = battalion.record(OP_ID, "issue", lines, None, args.holder, FORM, "script", "השוואת דפים", None)
    print("✅ מול הגדוד נרשם" if res["status"] == "saved" else "⏭️  מול הגדוד כבר נרשם קודם, לא נוסף שוב")


if __name__ == "__main__":
    main()
