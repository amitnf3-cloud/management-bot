"""
טופסי החתמה של אפליקציית ההחתמות: חייל מקבל כמה פריטים יחד ומאשר בחתימה או ב־4 ספרות.

כל טופס נרשם בפעולה אחת במסד הנתונים: או שכל הפריטים נרשמו, או ששום דבר לא נרשם.
הטפסים מגיעים מתור לא מקוון בטלפון, ולכן:
- client_op_id ייחודי: טופס שנשלח פעמיים נרשם פעם אחת.
- השרת לא דוחה החתמה בגלל מלאי. מה שקרה בשטח קובע.
"""
from datetime import datetime, timezone
from typing import Optional

from db.catalog import ITEM_ALIASES, KITS, QTY_ITEMS
from db.operations import get_conn

MAX_ITEMS = 60
MAX_QTY = 999
MAX_SIGNATURE_CHARS = 40000


class SignoffError(ValueError):
    """בקשה לא תקינה. ההודעה מוצגת למשתמש."""


def _norm_name(name: str) -> str:
    """שם פריט להשוואה: בלי גרשיים, מרכאות ורווחים, כדי ש״שק״ש״ ו״שקש״ ייחשבו אותו פריט."""
    return "".join(ch for ch in (name or "") if ch not in "\"'״׳` ")


def _last4(personal_number: Optional[str]) -> Optional[str]:
    digits = "".join(ch for ch in (personal_number or "") if ch.isdigit())
    return digits[-4:] if len(digits) >= 4 else None


# ---------------------------------------------------------------------------
# תמונת מצב לטלפון: כל מה שצריך כדי לעבוד בלי קליטה
# ---------------------------------------------------------------------------
def get_snapshot(telegram_id: str, include_last4: bool, include_stock: bool = False,
                 only_platoon: Optional[int] = None) -> dict:
    """include_stock: מלאי וחוסרים לדוחות, רק למי שרואה אותם גם בבוט.
    only_platoon: משתמש שמוגבל למחלקה אחת מקבל רק את המחלקה הזו, את החיילים שלה ואת הציוד שלהם.
    שאר המחלקות לא נשלחות לטלפון בכלל, כך שגם מי שפותח את הנתונים בעצמו לא יראה אותן."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        if only_platoon is not None:
            cur.execute("SELECT id, name FROM platoons WHERE id = %s", (only_platoon,))
        else:
            cur.execute("SELECT id, name FROM platoons ORDER BY id")
        platoons = [dict(r) for r in cur.fetchall()]

        cur.execute(
            "SELECT id, full_name, platoon_id, personal_number, notes, phone FROM soldiers "
            "WHERE is_active = 1 AND (%s::int IS NULL OR platoon_id = %s::int) ORDER BY full_name",
            (only_platoon, only_platoon),
        )
        soldiers = []
        for r in cur.fetchall():
            s = {"id": r["id"], "name": r["full_name"], "platoon_id": r["platoon_id"]}
            if include_last4:
                s["last4"] = _last4(r["personal_number"])
            if include_stock and r["notes"]:
                s["notes"] = r["notes"]
            if include_stock and r["phone"]:
                s["phone"] = r["phone"]
            soldiers.append(s)

        cur.execute(
            """SELECT et.id, et.name, et.unit, et.total_quantity,
                      COALESCE((SELECT SUM(quantity) FROM current_holdings WHERE equipment_type_id = et.id), 0) AS issued,
                      COALESCE((SELECT SUM(quantity) FROM shortages WHERE equipment_type_id = et.id), 0) AS missing
               FROM equipment_types et
               WHERE et.layer = 'personal' AND et.is_active = 1
               ORDER BY et.name"""
        )
        items = []
        by_name = {}
        for r in cur.fetchall():
            item = {
                "id": r["id"], "name": r["name"], "unit": r["unit"],
                "ask_qty": r["name"] in QTY_ITEMS,
                "available": int(r["total_quantity"]) - int(r["issued"]) - int(r["missing"]),
            }
            if include_stock:
                item.update(total=int(r["total_quantity"]), issued=int(r["issued"]), missing=int(r["missing"]))
            items.append(item)
            by_name[_norm_name(r["name"])] = item["id"]

        kits = []
        for kit_id, kit in KITS.items():
            kit_items = []
            for n, q in kit["items"]:
                found = next((by_name[_norm_name(a)] for a in [n] + ITEM_ALIASES.get(n, []) if _norm_name(a) in by_name), None)
                if found is not None:
                    kit_items.append({"id": found, "qty": q})
            if kit_items:
                kits.append({"id": kit_id, "label": kit["short_label"], "items": kit_items})

        cur.execute(
            """SELECT ch.soldier_id, ch.equipment_type_id, ch.quantity
               FROM current_holdings ch JOIN soldiers s ON s.id = ch.soldier_id
               WHERE s.is_active = 1 AND ch.quantity > 0"""
        )
        visible = {s["id"] for s in soldiers}
        holdings = {}
        for r in cur.fetchall():
            if r["soldier_id"] not in visible:
                continue
            holdings.setdefault(str(r["soldier_id"]), {})[str(r["equipment_type_id"])] = r["quantity"]

        cur.execute(
            """SELECT soldier_id FROM transactions
               WHERE performed_by_tg_id = %s AND soldier_id IS NOT NULL
               GROUP BY soldier_id ORDER BY MAX(created_at) DESC LIMIT 6""",
            (str(telegram_id),),
        )
        recent_soldiers = [r["soldier_id"] for r in cur.fetchall() if r["soldier_id"] in visible]

        cur.execute(
            """SELECT sg.soldier_id, MAX(sg.created_at) AS last_at
               FROM signoffs sg WHERE sg.voided_at IS NULL GROUP BY sg.soldier_id"""
        )
        last_signoff = {str(r["soldier_id"]): r["last_at"].isoformat() + "Z" for r in cur.fetchall()
                        if r["soldier_id"] in visible}

        # טפסים שאושרו בספרות שלא תואמות למספר האישי השמור: רק למי שמחתים חיילים.
        digit_review = {}
        if include_last4:
            cur.execute(
                """SELECT soldier_id, COUNT(*) AS n FROM signoffs
                   WHERE needs_review AND voided_at IS NULL GROUP BY soldier_id"""
            )
            digit_review = {str(r["soldier_id"]): int(r["n"]) for r in cur.fetchall() if r["soldier_id"] in visible}

        shortages = []
        former_soldiers = []
        if include_stock:
            cur.execute(
                """SELECT soldier_id, equipment_type_id, SUM(quantity) AS qty, MIN(created_at) AS since
                   FROM shortages GROUP BY soldier_id, equipment_type_id HAVING SUM(quantity) > 0"""
            )
            rows = cur.fetchall()
            # חייל שהוסר מהמערכת כשהיה לו חוסר פתוח: החוסר עדיין נספר במחסן, לכן הוא נשלח
            # עם החוסרים שלו, מסומן שהוסר, כדי שאפשר יהיה לראות אותו בדוח ולסגור את החוסר.
            gone = sorted({r["soldier_id"] for r in rows if r["soldier_id"] not in visible})
            if gone:
                cur.execute(
                    "SELECT id, full_name, platoon_id, notes FROM soldiers WHERE id = ANY(%s) AND is_active = 0 "
                    "AND (%s::int IS NULL OR platoon_id = %s::int) ORDER BY full_name",
                    (gone, only_platoon, only_platoon),
                )
                for r in cur.fetchall():
                    s = {"id": r["id"], "name": r["full_name"], "platoon_id": r["platoon_id"], "removed": True}
                    if r["notes"]:
                        s["notes"] = r["notes"]
                    former_soldiers.append(s)
            shown = visible | {s["id"] for s in former_soldiers}
            # since: מתי נפתח החוסר, כדי שבדוח יראו כמה זמן הוא פתוח
            shortages = [{"soldier_id": r["soldier_id"], "item_id": r["equipment_type_id"], "qty": int(r["qty"]),
                          "since": r["since"].isoformat() + "Z" if r["since"] else None}
                         for r in rows if r["soldier_id"] in shown]

        return {
            "server_time": datetime.utcnow().isoformat() + "Z",
            "platoons": platoons,
            "soldiers": soldiers,
            "items": items,
            "kits": kits,
            "holdings": holdings,
            "recent_soldiers": recent_soldiers,
            "last_signoff": last_signoff,
            "digit_review": digit_review,
            "my_signoffs": _my_signoffs(cur, telegram_id),
            "shortages": shortages,
            "former_soldiers": former_soldiers,
            "has_stock": include_stock,
        }
    finally:
        conn.close()


def _my_signoffs(cur, telegram_id: str, limit: int = 15) -> list:
    cur.execute(
        """SELECT sg.id, sg.client_op_id, sg.soldier_id, sg.method, sg.created_at, sg.client_time,
                  sg.voided_at, sg.needs_review, s.full_name AS soldier_name,
                  COALESCE(SUM(t.quantity), 0) AS units, COUNT(t.id) AS kinds
           FROM signoffs sg
           LEFT JOIN soldiers s ON s.id = sg.soldier_id
           LEFT JOIN transactions t ON t.signoff_id = sg.id AND t.action = 'issue'
           WHERE sg.performed_by_tg_id = %s
           GROUP BY sg.id, s.full_name ORDER BY sg.created_at DESC LIMIT %s""",
        (str(telegram_id), limit),
    )
    out = []
    for r in cur.fetchall():
        out.append({
            "client_op_id": r["client_op_id"],
            "soldier_id": r["soldier_id"],
            "soldier_name": r["soldier_name"],
            "method": r["method"],
            "time": (r["client_time"] or r["created_at"]).isoformat() + "Z",
            "units": int(r["units"]),
            "kinds": int(r["kinds"]),
            "voided": r["voided_at"] is not None,
            "needs_review": bool(r["needs_review"]),
        })
    return out


# ---------------------------------------------------------------------------
# החתמה
# ---------------------------------------------------------------------------
def _clean_items(items) -> list:
    merged = {}
    for it in items or []:
        try:
            eid, qty = int(it["id"]), int(it["qty"])
        except (KeyError, TypeError, ValueError):
            raise SignoffError("פריט לא תקין בטופס")
        if qty <= 0:
            continue
        if qty > MAX_QTY:
            raise SignoffError("כמות גדולה מדי")
        merged[eid] = merged.get(eid, 0) + qty
    if not merged:
        raise SignoffError("הטופס ריק")
    if len(merged) > MAX_ITEMS:
        raise SignoffError("יותר מדי פריטים בטופס אחד")
    return sorted(merged.items())


def create_issue_signoff(client_op_id: str, soldier_id: int, items, method: str,
                         signature: Optional[str], digits: Optional[str],
                         performed_by_tg_id: str, performed_by_name: str,
                         client_time: Optional[datetime]) -> dict:
    """רושם טופס החתמה. מחזיר {"status": "saved"|"duplicate", ...}."""
    items = _clean_items(items)
    if client_time is not None and client_time.tzinfo is not None:
        client_time = client_time.astimezone(timezone.utc).replace(tzinfo=None)
    if method == "signature":
        if not signature or len(signature) > MAX_SIGNATURE_CHARS:
            raise SignoffError("חסרה חתימה")
        digits = None
    elif method == "digits":
        if not digits or len(digits) != 4 or not digits.isdigit():
            raise SignoffError("צריך 4 ספרות")
        signature = None
    else:
        raise SignoffError("שיטת אישור לא מוכרת")

    conn = get_conn()
    try:
        cur = conn.cursor()
        # טופס שכבר נשמר (התשובה אבדה והטלפון שלח שוב) הוא כפול, גם אם החייל הוסר מאז.
        cur.execute("SELECT 1 FROM signoffs WHERE client_op_id = %s", (client_op_id,))
        if cur.fetchone():
            return {"status": "duplicate"}
        # נעילה משותפת על שורת החייל עד סוף השמירה: הסרה של אותו חייל באותו רגע מחכה לטופס,
        # ולא יכולה להסתיים באמצע כך שהציוד יירשם על חייל שכבר הוסר.
        cur.execute("SELECT id, personal_number FROM soldiers WHERE id = %s AND is_active = 1 FOR SHARE", (soldier_id,))
        soldier = cur.fetchone()
        if not soldier:
            raise SignoffError("החייל לא נמצא (אולי הוסר מהמערכת)")

        # ספרות שלא תואמות למספר האישי השמור לא נדחות (הפעולה כבר קרתה בשטח),
        # אבל מסומנות לבדיקה. הטלפון בודק את זה מראש, כך שזה כמעט לא יקרה.
        expected = _last4(soldier["personal_number"])
        needs_review = method == "digits" and expected is not None and digits != expected

        cur.execute(
            "SELECT id FROM equipment_types WHERE id = ANY(%s) AND layer = 'personal' AND is_active = 1",
            ([eid for eid, _ in items],)
        )
        known = {r["id"] for r in cur.fetchall()}
        if len(known) != len(items):
            raise SignoffError("פריט לא מוכר בטופס")

        cur.execute(
            """INSERT INTO signoffs (client_op_id, kind, soldier_id, method, signature, digits, needs_review,
                                     performed_by_tg_id, performed_by_name, client_time)
               VALUES (%s, 'issue', %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (client_op_id) DO NOTHING RETURNING id""",
            (client_op_id, soldier_id, method, signature, digits, needs_review,
             str(performed_by_tg_id), performed_by_name, client_time),
        )
        row = cur.fetchone()
        if not row:
            conn.rollback()
            return {"status": "duplicate"}
        signoff_id = row["id"]

        for eid, qty in items:
            cur.execute(
                "SELECT id FROM current_holdings WHERE soldier_id = %s AND equipment_type_id = %s FOR UPDATE",
                (soldier_id, eid),
            )
            h = cur.fetchone()
            if h:
                cur.execute(
                    "UPDATE current_holdings SET quantity = quantity + %s, updated_at = NOW() WHERE id = %s",
                    (qty, h["id"]),
                )
            else:
                cur.execute(
                    "INSERT INTO current_holdings (soldier_id, equipment_type_id, quantity) VALUES (%s, %s, %s)",
                    (soldier_id, eid, qty),
                )
            cur.execute(
                """INSERT INTO transactions (action, soldier_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, signoff_id)
                   VALUES ('issue', %s, %s, %s, %s, %s, %s, %s)""",
                (soldier_id, eid, qty, str(performed_by_tg_id), performed_by_name,
                 "החתמה באפליקציה", signoff_id),
            )
        conn.commit()
        return {"status": "saved", "needs_review": needs_review}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def void_signoff(target_client_op_id: str, void_client_op_id: str,
                 performed_by_tg_id: str, performed_by_name: str) -> dict:
    """מבטל טופס החתמה: מזכה את כל הפריטים שלו. שום דבר לא נמחק מההיסטוריה."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, soldier_id, voided_at, void_client_op_id FROM signoffs WHERE client_op_id = %s FOR UPDATE",
            (target_client_op_id,),
        )
        sg = cur.fetchone()
        if not sg:
            # אם הטופס עצמו עוד לא הגיע, הטלפון שולח אותו קודם (התור שומר על הסדר).
            raise SignoffError("טופס ההחתמה לא נמצא")
        if sg["voided_at"] is not None:
            conn.rollback()
            return {"status": "duplicate"}
        cur.execute("SELECT is_active FROM soldiers WHERE id = %s FOR SHARE", (sg["soldier_id"],))
        srow = cur.fetchone()
        if not srow or srow["is_active"] != 1:
            # בהסרה כל הציוד של החייל כבר זוכה למחסן, כך שאין מה לבטל.
            raise SignoffError("אי אפשר לבטל: החייל הוסר מהמערכת והציוד שלו כבר זוכה")

        cur.execute(
            """SELECT equipment_type_id, SUM(quantity) AS qty FROM transactions
               WHERE signoff_id = %s AND action = 'issue' GROUP BY equipment_type_id""",
            (sg["id"],),
        )
        lines = cur.fetchall()
        for ln in lines:
            cur.execute(
                """SELECT id, quantity FROM current_holdings
                   WHERE soldier_id = %s AND equipment_type_id = %s FOR UPDATE""",
                (sg["soldier_id"], ln["equipment_type_id"]),
            )
            h = cur.fetchone()
            if not h or h["quantity"] < ln["qty"]:
                raise SignoffError("אי אפשר לבטל: החייל כבר לא מחזיק את כל הציוד מהטופס הזה")
            if h["quantity"] == ln["qty"]:
                cur.execute("DELETE FROM current_holdings WHERE id = %s", (h["id"],))
            else:
                cur.execute(
                    "UPDATE current_holdings SET quantity = quantity - %s, updated_at = NOW() WHERE id = %s",
                    (ln["qty"], h["id"]),
                )
            cur.execute(
                """INSERT INTO transactions (action, soldier_id, equipment_type_id, quantity,
                                             performed_by_tg_id, performed_by_name, notes, signoff_id)
                   VALUES ('return', %s, %s, %s, %s, %s, %s, %s)""",
                (sg["soldier_id"], ln["equipment_type_id"], ln["qty"], str(performed_by_tg_id),
                 performed_by_name, "ביטול החתמה באפליקציה", sg["id"]),
            )
        cur.execute(
            "UPDATE signoffs SET voided_at = NOW(), voided_by_tg_id = %s, void_client_op_id = %s WHERE id = %s",
            (str(performed_by_tg_id), void_client_op_id, sg["id"]),
        )
        conn.commit()
        return {"status": "saved"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
