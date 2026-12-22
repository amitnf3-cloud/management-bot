import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from db.operations import get_full_report_matrix, get_shortage_report, get_battalion_inventory

HEADER_FILL = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
BAD_SHEET_CHARS = set("[]:*?/\\")


def _sheet_title(name, used):
    """שם גיליון שאקסל מקבל: בלי התווים [ ] : * ? / \\, עד 31 תווים, לא ריק ולא כפול.
    בלי זה מחלקה ששמה כולל לוכסן מפילה את כל הדוח."""
    base = "".join("-" if ch in BAD_SHEET_CHARS else ch for ch in ILLEGAL_CHARACTERS_RE.sub("", name or ""))
    # אקסל לא מקבל גם שם שמתחיל או נגמר בגרש, אז מורידים גרשים בקצוות אחרי הקיצור
    base = base.strip()[:31].strip().strip("'").strip() or "מחלקה"
    title, n = base, 2
    while title.casefold() in used:
        suffix = " (" + str(n) + ")"
        title = base[:31 - len(suffix)].rstrip() + suffix
        n += 1
    used.add(title.casefold())
    return title


def _append(ws, values):
    """שורה לגיליון. טקסט נשמר תמיד כטקסט: גם כשהוא מתחיל ב־= (אחרת אקסל מריץ אותו כנוסחה),
    ובלי תווי בקרה שאקסל לא מקבל."""
    ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values])
    for cell in ws[ws.max_row]:
        if cell.data_type == "f":
            cell.data_type = "s"


def _print_setup(ws, landscape=False, fit_width=True, name_column=False):
    """הדפסה: נייר A4, שורת הכותרת חוזרת בכל עמוד, ובדוח המלא גם עמודת השם."""
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    if fit_width:
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:1"
    if name_column:
        ws.print_title_cols = "A:A"
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5


def _style_header(ws, ncols):
    for cell in ws[1]:
        cell.font = Font(name="Arial", bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center")
    for idx in range(1, ncols + 1):
        ws.column_dimensions[get_column_letter(idx)].width = 20


def build_full_report(output_path: str, layer: str = "personal"):
    item_names, platoons_data = get_full_report_matrix(layer)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    used = set()
    for platoon in platoons_data:
        ws = wb.create_sheet(title=_sheet_title(platoon["platoon_name"], used))
        ws.sheet_view.rightToLeft = True
        headers = ["שם חייל"] + item_names
        _append(ws, headers)
        _style_header(ws, len(headers))
        for soldier in platoon["soldiers"]:
            row = [soldier["full_name"]] + [soldier["items"].get(name, "") for name in item_names]
            _append(ws, row)
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.font = Font(name="Arial")
                if cell.column > 1:
                    cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions["A"].width = 22
        for idx in range(2, len(headers) + 1):
            ws.column_dimensions[get_column_letter(idx)].width = 13
        ws.freeze_panes = "B2"
        _print_setup(ws, landscape=True, fit_width=False, name_column=True)
    if not wb.sheetnames:
        wb.create_sheet(title="דוח ציוד")
    wb.save(output_path)
    return output_path


def build_shortage_report(output_path: str):
    rows = get_shortage_report()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "חוסרים"
    ws.sheet_view.rightToLeft = True
    headers = ["מחלקה", "שם חייל", "פריט", "כמות"]
    _append(ws, headers)
    _style_header(ws, len(headers))
    for r in rows:
        # חייל שהוסר מהמערכת והחוסר שלו עוד פתוח: מסומן, כמו בדוח החוסרים באפליקציה.
        name = r["full_name"] + ("" if r.get("is_active", 1) else " (הוסר)")
        _append(ws, [r["platoon"], name, r["item"], r["quantity"]])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name="Arial")
    ws.freeze_panes = "A2"
    _print_setup(ws)
    wb.save(output_path)
    return output_path


def build_battalion_inventory_report(output_path: str):
    """דוח ציוד מול הגדוד - פריט, סה'כ, אצל מי, מוחתם, נשאר במחסן"""
    inventory = get_battalion_inventory()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "ציוד מול הגדוד"
    ws.sheet_view.rightToLeft = True
    headers = ["פריט", "סה\"כ", "מוחתם", "נשאר במחסן", "אצל מי"]
    _append(ws, headers)
    _style_header(ws, len(headers))
    for item in inventory:
        holders_text = ", ".join(f"{h['name']} ({h['quantity']})" for h in item["held_by"]) or "-"
        _append(ws, [item["name"], item["total"], item["issued"], item["available"], holders_text])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name="Arial")
            if cell.column == 5:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.column_dimensions["E"].width = 40
    ws.freeze_panes = "A2"
    _print_setup(ws, landscape=True)
    wb.save(output_path)
    return output_path
