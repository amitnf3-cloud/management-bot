"""
בוט טלגרם לניהול חתימות ציוד - צנחנים
"""
import os
import sys
import logging
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
                      ReplyKeyboardMarkup, ReplyKeyboardRemove)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ConversationHandler, ContextTypes, MessageHandler, filters
)

from db import operations as ops
from db.catalog import ITEM_ALIASES, KITS, QTY_ITEMS
from db.excel_export import build_full_report, build_shortage_report, build_battalion_inventory_report
from bot import access
from db import app_auth, app_users

load_dotenv(Path(__file__).parent.parent / ".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

(CHOOSE_ACTION, CHOOSE_PLATOON, CHOOSE_SOLDIER, CHOOSE_ITEM, CHOOSE_QTY,
 ADD_SOLDIER_NAME, ADD_SOLDIER_PLATOON, REMOVE_SOLDIER_CONFIRM,
 BATTALION_ITEM_NAME, BATTALION_ITEM_QTY, BATTALION_ITEM_HOLDER, BATTALION_NEW_HOLDER_NAME,
 BATTALION_RETURN_HOLDER, BATTALION_RETURN_ITEM, BATTALION_RETURN_QTY) = range(15)

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN לא נמצא - ודא שקובץ .env קיים ומכיל BOT_TOKEN=...")

MAIN_MENU_BUTTON = [InlineKeyboardButton("🔄 תפריט ראשי", callback_data="menu")]
CONTINUE_BUTTON = [InlineKeyboardButton("➕ עוד פריט לאותו חייל", callback_data="continue_soldier")]


def _make_undo_button(action: str, soldier_id: int, item_id: int, qty: int):
    """כפתור ביטול שנושא בתוכו את פרטי הפעולה המדויקת - כך שהוא תמיד מבטל
    בדיוק את מה שהוא מציג, גם אם המשתמש כבר ביצע פעולות נוספות אחריו"""
    return [InlineKeyboardButton(
        "↩️ בטל פעולה זו",
        callback_data=f"undo_{action}_{soldier_id}_{item_id}_{qty}"
    )]

ACTION_LABELS = {"issue": "החתמה", "return": "זיכוי", "shortage": "דיווח חוסר"}

async def send_private_report(context: ContextTypes.DEFAULT_TYPE, user_id: int, text: str, kind: str):
    prev_id = context.user_data.get(f"last_msg_{kind}")
    if prev_id:
        try:
            await context.bot.delete_message(chat_id=user_id, message_id=prev_id)
        except Exception:
            pass
    msg = await context.bot.send_message(chat_id=user_id, text=text)
    context.user_data[f"last_msg_{kind}"] = msg.message_id


async def send_private_document(context: ContextTypes.DEFAULT_TYPE, user_id: int, file_path: str,
                                 filename: str, caption: str, kind: str):
    prev_id = context.user_data.get(f"last_msg_{kind}")
    if prev_id:
        try:
            await context.bot.delete_message(chat_id=user_id, message_id=prev_id)
        except Exception:
            pass
    with open(file_path, "rb") as f:
        msg = await context.bot.send_document(chat_id=user_id, document=f, filename=filename, caption=caption)
    context.user_data[f"last_msg_{kind}"] = msg.message_id


def _do_battalion_issue(context: ContextTypes.DEFAULT_TYPE, holder_id: int, tg_id: str, performer_name: str) -> str:
    name = context.user_data["battalion_item_name"]
    qty = context.user_data["battalion_item_qty"]
    item_id, created = ops.get_or_create_battalion_equipment(name)
    ops.increase_total_quantity(item_id, qty)
    ops.issue_to_holder(holder_id, item_id, qty, tg_id, performer_name)
    note = " (פריט חדש נוצר במערכת)" if created else ""
    return f"✅ נקלט מול הגדוד: {name} x{qty}{note}"


def _build_item_buttons(action: str, soldier_id: int):
    """בונה את כפתורי בחירת הפריט - קיטים+כל הרשימה בהחתמה, רק מוחזק בזיכוי/חוסר.
    מחזיר None אם אין מה להציג (זיכוי/חוסר לחייל שלא מחזיק כלום)."""
    if action in ("return", "shortage"):
        holdings = ops.get_soldier_holdings_with_ids(soldier_id)
        if not holdings:
            return None
        buttons = [[InlineKeyboardButton(f"{h['name']} (יש: {h['quantity']})", callback_data=f"it_{h['id']}")]
                   for h in holdings]
    else:
        kit_buttons = [[InlineKeyboardButton(kit["label"], callback_data=kit_id)]
                       for kit_id, kit in KITS.items()]
        items = ops.get_equipment_types(layer="personal")
        item_buttons = [[InlineKeyboardButton(i["name"], callback_data=f"it_{i['id']}")]
                        for i in items]
        buttons = kit_buttons + item_buttons
    buttons.append(MAIN_MENU_BUTTON)
    return buttons


async def _finalize_item_action(update: Update, context: ContextTypes.DEFAULT_TYPE, qty: int):
    query = update.callback_query
    action = context.user_data["action"]
    soldier_id = context.user_data["soldier_id"]
    item_id = context.user_data["item_id"]
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name

    undo_button = _make_undo_button(action, soldier_id, item_id, qty)
    extra_buttons = [CONTINUE_BUTTON, undo_button, MAIN_MENU_BUTTON]

    try:
        if action == "issue":
            ops.issue_equipment(soldier_id, item_id, qty, tg_id, performer_name)
            text = f"✅ הוחתם בהצלחה ({qty} יח')"
        elif action == "return":
            ops.return_equipment(soldier_id, item_id, qty, tg_id, performer_name)
            text = f"✅ זוכה בהצלחה ({qty} יח')"
        elif action == "shortage":
            ops.report_shortage(soldier_id, item_id, qty, tg_id, performer_name)
            text = f"✅ דווח חוסר ({qty} יח') - יופיע בדוח החוסרים"
        else:
            text = "פעולה לא מזוהה."
            extra_buttons = [MAIN_MENU_BUTTON]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(extra_buttons))
    except ValueError as e:
        await query.edit_message_text(f"❌ שגיאה: {e}", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))

    return ConversationHandler.END


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, via_message=False):
    user = update.effective_user
    tg_id = str(user.id)
    level = access.get_access_level(tg_id)

    if level is None:
        await ask_for_phone(update)
        return ConversationHandler.END

    buttons = []
    if access.can_edit(tg_id):
        buttons.append([
            InlineKeyboardButton("📤 החתמה", callback_data="issue"),
            InlineKeyboardButton("📥 זיכוי", callback_data="return"),
        ])
        buttons.append([
            InlineKeyboardButton("📊 דוח מחלקה", callback_data="report"),
            InlineKeyboardButton("⚠️ חוסרים", callback_data="sub_shortage"),
        ])
        buttons.append([
            InlineKeyboardButton("👥 ניהול חיילים", callback_data="sub_soldiers"),
            InlineKeyboardButton("🎖️ מול הגדוד", callback_data="sub_battalion"),
        ])
        buttons.append([
            InlineKeyboardButton("📦 מלאי ודוחות", callback_data="sub_reports"),
        ])
    else:
        buttons.append([InlineKeyboardButton("📊 דוח מחלקה", callback_data="report")])
    buttons.append([InlineKeyboardButton("🔑 קוד כניסה לאפליקציה", callback_data="app_login")])

    if via_message:
        await update.message.reply_text("מה תרצה לעשות?", reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await update.callback_query.edit_message_text("מה תרצה לעשות?", reply_markup=InlineKeyboardMarkup(buttons))
    return CHOOSE_ACTION


SHARE_PHONE_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton("📱 שתף את מספר הטלפון שלי", request_contact=True)]],
    resize_keyboard=True, one_time_keyboard=True,
)


async def ask_for_phone(update: Update):
    """משתמש לא מזוהה: מבקשים ממנו לשתף את מספר הטלפון שלו, כדי לחבר אותו למשתמש שהרס״פ הוסיף."""
    text = ("לא זוהית עדיין כמשתמש במערכת.\n"
            "אם הרס״פ הוסיף אותך לפי מספר טלפון, לחץ על הכפתור למטה כדי לשתף את המספר שלך.")
    if update.callback_query:
        await update.callback_query.answer()
    if update.effective_chat.type != "private":
        # כפתור שיתוף מספר עובד רק בצ׳אט פרטי עם הבוט.
        await update.effective_chat.send_message("לא זוהית כמשתמש במערכת. פתח צ׳אט פרטי עם הבוט ושלח /start.")
        return
    await update.effective_chat.send_message(text, reply_markup=SHARE_PHONE_KEYBOARD)


async def receive_contact(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """מקבל את מספר הטלפון שהמשתמש שיתף, ומחבר את חשבון הטלגרם שלו למשתמש עם המספר הזה."""
    contact = update.message.contact
    user = update.effective_user
    # רק מספר שהמשתמש שיתף על עצמו. טלגרם מאמת אותו, ואי אפשר לשתף כך מספר של מישהו אחר.
    if not contact or contact.user_id != user.id:
        await update.message.reply_text("צריך לשתף את המספר שלך, דרך הכפתור.", reply_markup=SHARE_PHONE_KEYBOARD)
        return ConversationHandler.END
    try:
        result = app_users.link_telegram(contact.phone_number, str(user.id))
    except Exception:
        logger.exception("link_telegram failed")
        await update.message.reply_text("משהו השתבש. נסה שוב מאוחר יותר.", reply_markup=ReplyKeyboardRemove())
        return ConversationHandler.END
    if result in ("linked", "already"):
        await update.message.reply_text("✅ זוהית. ברוך הבא!", reply_markup=ReplyKeyboardRemove())
        return await show_main_menu(update, context, via_message=True)
    if result == "conflict":
        text = "המספר הזה כבר מחובר לחשבון טלגרם אחר. פנה לרס״פ."
    else:
        text = "המספר הזה לא רשום במערכת. פנה לרס״פ כדי להוסיף אותך."
    await update.message.reply_text(text, reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


async def send_app_login_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """שולח קוד כניסה חד־פעמי לאפליקציה, בהודעה פרטית, רק למשתמש רשום."""
    tg_id = str(update.effective_user.id)
    if access.get_access_level(tg_id) is None:
        await ask_for_phone(update)
        return ConversationHandler.END
    try:
        code = app_auth.create_login_code(tg_id)
    except Exception:
        logger.exception("create_login_code failed")
        text = "האפליקציה עוד לא הופעלה בשרת. נסה שוב מאוחר יותר."
        if update.callback_query:
            await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        else:
            await update.message.reply_text(text)
        return ConversationHandler.END
    text = (f"🔑 קוד הכניסה שלך לאפליקציה:\n\n{code}\n\n"
            "תקף ל־5 דקות ולשימוש אחד. אל תעביר אותו לאף אחד.")
    try:
        await send_private_report(context, update.effective_user.id, text, kind="app_login_code")
    except Exception:
        logger.exception("sending app login code failed")
        fail = "לא הצלחתי לשלוח לך הודעה פרטית. פתח צ׳אט פרטי עם הבוט, לחץ Start, ונסה שוב."
        if update.callback_query:
            await update.callback_query.edit_message_text(fail, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        else:
            await update.message.reply_text(fail)
        return ConversationHandler.END
    if update.callback_query:
        await update.callback_query.edit_message_text(
            "✅ הקוד נשלח אליך בהודעה פרטית.", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await show_main_menu(update, context, via_message=True)


async def back_to_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()
    return await show_main_menu(update, context, via_message=False)


async def continue_same_soldier(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    action = context.user_data.get("action")
    soldier_id = context.user_data.get("soldier_id")
    if not action or not soldier_id:
        return await show_main_menu(update, context, via_message=False)
    buttons = _build_item_buttons(action, soldier_id)
    if buttons is None:
        await query.edit_message_text("החייל הזה לא מחזיק כרגע שום ציוד.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END
    await query.edit_message_text("בחר פריט ציוד נוסף:", reply_markup=InlineKeyboardMarkup(buttons))
    return CHOOSE_ITEM


async def undo_specific_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    # פורמט: undo_<action>_<soldier_id>_<item_id>_<qty>
    parts = query.data.split("_")
    action, soldier_id, item_id, qty = parts[1], int(parts[2]), int(parts[3]), int(parts[4])
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name
    item_name = ops.get_equipment_type_name(item_id) or "הפריט"

    try:
        if action == "issue":
            ops.return_equipment(soldier_id, item_id, qty, tg_id, performer_name, notes="ביטול פעולה")
        elif action == "return":
            ops.issue_equipment(soldier_id, item_id, qty, tg_id, performer_name, notes="ביטול פעולה")
        elif action == "shortage":
            ops.undo_shortage(soldier_id, item_id, qty, tg_id, performer_name)
        else:
            await query.edit_message_text("לא ניתן לבטל פעולה מסוג זה.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END

        await query.edit_message_text(
            f"✅ בוטל: {item_name} ({qty} יח')",
            reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON])
        )
    except ValueError as e:
        await query.edit_message_text(f"❌ לא ניתן לבטל: {e}", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def choose_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    action = query.data
    context.user_data["action"] = action
    tg_id = str(update.effective_user.id)

    if action == "app_login":
        await send_app_login_code(update, context)
        return ConversationHandler.END

    # -------- תת-תפריטים --------
    if action == "sub_shortage":
        buttons = [
            [InlineKeyboardButton("🆘 דיווח חוסר", callback_data="shortage")],
            [InlineKeyboardButton("📊 דוח חוסרים", callback_data="missing")],
            [InlineKeyboardButton("📥 יצוא חוסרים", callback_data="export_shortage")],
            MAIN_MENU_BUTTON,
        ]
        await query.edit_message_text("ניהול חוסרים:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_ACTION

    if action == "sub_soldiers":
        buttons = [
            [InlineKeyboardButton("➕ הוסף חייל", callback_data="add_soldier")],
            [InlineKeyboardButton("🗑️ הסר חייל", callback_data="remove_soldier")],
            MAIN_MENU_BUTTON,
        ]
        await query.edit_message_text("ניהול חיילים:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_ACTION

    if action == "sub_battalion":
        buttons = [
            [InlineKeyboardButton("🎖️ חתמנו מול הגדוד", callback_data="battalion_add")],
            [InlineKeyboardButton("📤 זיכוי מול הגדוד", callback_data="battalion_return")],
            [InlineKeyboardButton("📋 מלאי מול הגדוד", callback_data="battalion_inventory")],
            [InlineKeyboardButton("📥 יצוא מול הגדוד", callback_data="export_battalion")],
            MAIN_MENU_BUTTON,
        ]
        await query.edit_message_text("ציוד מול הגדוד:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_ACTION

    if action == "sub_reports":
        buttons = [
            [InlineKeyboardButton("📦 מצב מחסן", callback_data="warehouse")],
            [InlineKeyboardButton("📥 יצוא אקסל - מחלקות", callback_data="export_excel")],
            MAIN_MENU_BUTTON,
        ]
        await query.edit_message_text("מלאי ודוחות:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_ACTION

    # -------- פעולות בפועל --------
    if action == "report":
        allowed = access.only_platoon(tg_id)
        buttons = [[InlineKeyboardButton(p["name"], callback_data=f"rp_{p['id']}")]
                   for p in ops.get_platoons() if allowed is None or p["id"] == allowed]
        buttons.append(MAIN_MENU_BUTTON)
        await query.edit_message_text("בחר מחלקה לדוח:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_PLATOON

    if action == "missing":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        buttons = [[InlineKeyboardButton("כל הפלוגה", callback_data="ms_all")]]
        buttons += [[InlineKeyboardButton(p["name"], callback_data=f"ms_{p['id']}")]
                    for p in ops.get_platoons()]
        buttons.append(MAIN_MENU_BUTTON)
        await query.edit_message_text("דוח חוסרים - בחר מחלקה:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_PLATOON

    if action == "add_soldier":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        await query.edit_message_text("כתוב את שם החייל המלא:",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ADD_SOLDIER_NAME

    if action == "remove_soldier":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        buttons = [[InlineKeyboardButton(p["name"], callback_data=f"pl_{p['id']}")]
                   for p in ops.get_platoons()]
        buttons.append(MAIN_MENU_BUTTON)
        await query.edit_message_text("הסרת חייל - בחר מחלקה:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_PLATOON

    if action == "warehouse":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        status = ops.get_warehouse_status("personal")
        lines = [f"{s['name']}: {s['available']} במחסן (מתוך {s['total']}, מוחתם {s['issued']}, אבד {s['missing']})"
                 for s in status]
        text = "📦 מצב מחסן (ציוד אישי):\n\n" + "\n".join(lines)
        await send_private_report(context, update.effective_user.id, text, kind="warehouse")
        await query.edit_message_text("✅ מצב המחסן נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if action == "export_excel":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        await query.edit_message_text("⏳ מכין את קובץ האקסל...")
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_path = os.path.join(tmp_dir, "דוח_ציוד_מלא.xlsx")
            build_full_report(file_path)
            await send_private_document(
                context, update.effective_user.id, file_path,
                filename="דוח_ציוד_מלא.xlsx", caption="📥 דוח ציוד מלא - גיליון לכל מחלקה",
                kind="export_excel"
            )
        await query.edit_message_text("✅ קובץ האקסל נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if action == "export_shortage":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        await query.edit_message_text("⏳ מכין את קובץ האקסל...")
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_path = os.path.join(tmp_dir, "דוח_חוסרים.xlsx")
            build_shortage_report(file_path)
            await send_private_document(
                context, update.effective_user.id, file_path,
                filename="דוח_חוסרים.xlsx", caption="📥 דוח חוסרים", kind="export_shortage"
            )
        await query.edit_message_text("✅ קובץ החוסרים נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if action == "export_battalion":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        await query.edit_message_text("⏳ מכין את קובץ האקסל...")
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_path = os.path.join(tmp_dir, "ציוד_מול_הגדוד.xlsx")
            build_battalion_inventory_report(file_path)
            await send_private_document(
                context, update.effective_user.id, file_path,
                filename="ציוד_מול_הגדוד.xlsx", caption="📥 ציוד מול הגדוד", kind="export_battalion"
            )
        await query.edit_message_text("✅ הקובץ נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if action == "battalion_inventory":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        inventory = ops.get_battalion_inventory()
        if not inventory:
            text = "אין עדיין ציוד רשום מול הגדוד."
        else:
            lines = []
            for item in inventory:
                holders_text = ", ".join(f"{h['name']}: {h['quantity']}" for h in item["held_by"]) or "אף אחד"
                lines.append(f"{item['name']}: סה\"כ {item['total']}, במחסן {item['available']} | אצל: {holders_text}")
            text = "📋 מלאי מול הגדוד:\n\n" + "\n".join(lines)
        await send_private_report(context, update.effective_user.id, text, kind="battalion_inventory")
        await query.edit_message_text("✅ נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if action == "battalion_add":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        await query.edit_message_text("על מה חתמנו מול הגדוד? (כתוב את שם הציוד)",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return BATTALION_ITEM_NAME

    if action == "battalion_return":
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        holders = ops.get_battalion_holders()
        if not holders:
            await query.edit_message_text("אין עדיין אף איש מפל\"ג רשום מול הגדוד.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        buttons = [[InlineKeyboardButton(h["name"], callback_data=f"brh_{h['id']}")] for h in holders]
        buttons.append(MAIN_MENU_BUTTON)
        await query.edit_message_text("זיכוי מול הגדוד - מי מחזיר?", reply_markup=InlineKeyboardMarkup(buttons))
        return BATTALION_RETURN_HOLDER

    if action in ("issue", "return", "shortage"):
        if not access.can_edit(tg_id):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        buttons = [[InlineKeyboardButton(p["name"], callback_data=f"pl_{p['id']}")]
                   for p in ops.get_platoons()]
        buttons.append(MAIN_MENU_BUTTON)
        label = ACTION_LABELS[action]
        await query.edit_message_text(f"{label} - בחר מחלקה:", reply_markup=InlineKeyboardMarkup(buttons))
        return CHOOSE_PLATOON

    return ConversationHandler.END


async def choose_platoon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    tg_id = update.effective_user.id

    if data.startswith("rp_"):
        platoon_id = int(data.split("_")[1])
        allowed = access.only_platoon(str(tg_id))
        if allowed is not None and platoon_id != allowed:
            await query.edit_message_text("אין לך הרשאה לדוח של מחלקה אחרת.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        rows = ops.get_platoon_report(platoon_id)
        if not rows:
            text = "אין נתונים למחלקה זו עדיין."
        else:
            grouped = {}
            for r in rows:
                grouped.setdefault(r["full_name"], []).append(f"{r['item']} x{r['quantity']}")
            lines = [f"{name}: {', '.join(items)}" for name, items in grouped.items()]
            text = "📊 דוח מחלקה:\n\n" + "\n".join(lines)
        await send_private_report(context, tg_id, text, kind="platoon_report")
        await query.edit_message_text("✅ הדוח נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    if data.startswith("ms_"):
        if not access.can_edit(str(tg_id)):
            await query.edit_message_text("אין לך הרשאה לפעולה הזו.",
                                           reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
            return ConversationHandler.END
        target = data.split("_", 1)[1]
        platoon_id = None if target == "all" else int(target)
        no_items_rows = ops.get_soldiers_with_nothing(platoon_id)
        shortage_rows = ops.get_shortage_report(platoon_id)
        lines = []
        if no_items_rows:
            lines.append("👤 טרם חתמו על כלום:")
            lines += [f"  {r['full_name']} ({r['platoon']})" for r in no_items_rows]
        if shortage_rows:
            if lines:
                lines.append("")
            lines.append("📉 פריטים שדווחו חסרים:")
            lines += [f"  {r['full_name']} ({r['platoon']}): {r['item']} x{r['quantity']}" for r in shortage_rows]
        text = "⚠️ דוח חוסרים:\n\n" + "\n".join(lines) if lines else "אין חוסרים כרגע - הכל תקין."
        await send_private_report(context, tg_id, text, kind="missing_report")
        await query.edit_message_text("✅ דוח החוסרים נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    platoon_id = int(data.split("_")[1])
    context.user_data["platoon_id"] = platoon_id
    soldiers = ops.get_soldiers_by_platoon(platoon_id, recent_tg_id=str(tg_id))
    if not soldiers:
        await query.edit_message_text("אין חיילים רשומים במחלקה זו עדיין.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    buttons = [[InlineKeyboardButton(s["full_name"], callback_data=f"sd_{s['id']}")]
               for s in soldiers]
    buttons.append(MAIN_MENU_BUTTON)
    await query.edit_message_text("בחר חייל:", reply_markup=InlineKeyboardMarkup(buttons))
    return CHOOSE_SOLDIER


async def choose_soldier(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    soldier_id = int(query.data.split("_")[1])
    context.user_data["soldier_id"] = soldier_id
    action = context.user_data["action"]

    if action == "remove_soldier":
        name = ops.get_soldier_name(soldier_id)
        buttons = [
            [InlineKeyboardButton("✅ כן, הסר", callback_data=f"confirm_remove_{soldier_id}")],
            [InlineKeyboardButton("❌ ביטול", callback_data="menu")],
        ]
        await query.edit_message_text(
            f"בטוח שאתה רוצה להסיר את {name}?\nזה לא מוחק היסטוריה, רק מסמן אותו כלא-פעיל.",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return REMOVE_SOLDIER_CONFIRM

    buttons = _build_item_buttons(action, soldier_id)
    if buttons is None:
        await query.edit_message_text("החייל הזה לא מחזיק כרגע שום ציוד.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END
    await query.edit_message_text("בחר פריט ציוד:", reply_markup=InlineKeyboardMarkup(buttons))
    return CHOOSE_ITEM


async def confirm_remove_soldier(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    soldier_id = int(query.data.split("_")[2])
    name = ops.get_soldier_name(soldier_id)
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name
    returned_count = ops.deactivate_soldier(soldier_id, tg_id, performer_name)
    text = f"✅ {name} הוסר בהצלחה."
    if returned_count:
        text += f"\n📦 {returned_count} סוגי פריטים הוחזרו אוטומטית למחסן."
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def choose_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data

    if data in KITS:
        soldier_id = context.user_data["soldier_id"]
        tg_id = str(update.effective_user.id)
        performer_name = update.effective_user.full_name
        kit = KITS[data]
        lines, missing = [], []
        for item_name, qty in kit["items"]:
            item_id = None
            for name in [item_name] + ITEM_ALIASES.get(item_name, []):
                item_id = ops.get_equipment_type_id_by_name(name)
                if item_id is not None:
                    break
            if item_id is None:
                missing.append(item_name)
                continue
            ops.issue_equipment(soldier_id, item_id, qty, tg_id, performer_name)
            lines.append(f"{item_name} x{qty}")
        text = f"✅ הוחתם {kit['label']}:\n\n" + "\n".join(lines)
        if missing:
            text += "\n\n⚠️ לא נמצאו במערכת (דולגו): " + ", ".join(missing)
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([CONTINUE_BUTTON, MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    item_id = int(data.split("_")[1])
    context.user_data["item_id"] = item_id
    item_name = ops.get_equipment_type_name(item_id)

    if item_name not in QTY_ITEMS:
        return await _finalize_item_action(update, context, qty=1)

    buttons = [
        [InlineKeyboardButton(str(n), callback_data=f"qty_{n}") for n in range(1, 6)],
        [InlineKeyboardButton(str(n), callback_data=f"qty_{n}") for n in range(6, 11)],
    ]
    buttons.append(MAIN_MENU_BUTTON)
    await query.edit_message_text("כמה יחידות?", reply_markup=InlineKeyboardMarkup(buttons))
    return CHOOSE_QTY


async def choose_qty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    qty = int(query.data.split("_")[1])
    return await _finalize_item_action(update, context, qty)


async def add_soldier_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["new_soldier_name"] = update.message.text.strip()
    buttons = [[InlineKeyboardButton(p["name"], callback_data=f"asp_{p['id']}")]
               for p in ops.get_platoons()]
    buttons.append(MAIN_MENU_BUTTON)
    await update.message.reply_text("לאיזו מחלקה?", reply_markup=InlineKeyboardMarkup(buttons))
    return ADD_SOLDIER_PLATOON


async def add_soldier_platoon(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    platoon_id = int(query.data.split("_")[1])
    name = context.user_data["new_soldier_name"]
    ops.add_soldier(name, platoon_id)
    await query.edit_message_text(f"✅ החייל {name} נוסף בהצלחה, חתום על 0 פריטים.",
                                   reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def battalion_item_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["battalion_item_name"] = update.message.text.strip()
    await update.message.reply_text(
        "כמה יחידות? (כתוב מספר)", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON])
    )
    return BATTALION_ITEM_QTY


async def battalion_item_qty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    if not text.isdigit() or int(text) <= 0:
        await update.message.reply_text(
            "צריך מספר חיובי. כמה יחידות?", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON])
        )
        return BATTALION_ITEM_QTY

    context.user_data["battalion_item_qty"] = int(text)
    holders = ops.get_battalion_holders()
    buttons = [[InlineKeyboardButton(h["name"], callback_data=f"hold_{h['id']}")] for h in holders]
    buttons.append([InlineKeyboardButton("➕ הוסף שם חדש", callback_data="new_holder")])
    buttons.append(MAIN_MENU_BUTTON)
    await update.message.reply_text("מי חתם על זה? (איש מפל\"ג)", reply_markup=InlineKeyboardMarkup(buttons))
    return BATTALION_ITEM_HOLDER


async def battalion_choose_holder(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "new_holder":
        await query.edit_message_text("מה השם המלא שלו?")
        return BATTALION_NEW_HOLDER_NAME

    holder_id = int(query.data.split("_")[1])
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name
    text = _do_battalion_issue(context, holder_id, tg_id, performer_name)
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def battalion_new_holder_name(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.strip()
    holder_id = ops.create_battalion_holder(name)
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name
    text = _do_battalion_issue(context, holder_id, tg_id, performer_name)
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def battalion_return_choose_holder(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    holder_id = int(query.data.split("_")[1])
    context.user_data["battalion_holder_id"] = holder_id
    holdings = ops.get_holder_holdings_with_ids(holder_id)
    if not holdings:
        await query.edit_message_text("האיש הזה לא מחזיק כרגע שום ציוד מול הגדוד.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END
    buttons = [[InlineKeyboardButton(f"{h['name']} (יש: {h['quantity']})", callback_data=f"bri_{h['id']}")]
               for h in holdings]
    buttons.append(MAIN_MENU_BUTTON)
    await query.edit_message_text("על איזה פריט מזכים?", reply_markup=InlineKeyboardMarkup(buttons))
    return BATTALION_RETURN_ITEM


async def battalion_return_choose_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    item_id = int(query.data.split("_")[1])
    context.user_data["battalion_return_item_id"] = item_id
    buttons = [
        [InlineKeyboardButton(str(n), callback_data=f"brq_{n}") for n in range(1, 6)],
        [InlineKeyboardButton(str(n), callback_data=f"brq_{n}") for n in range(6, 11)],
    ]
    buttons.append(MAIN_MENU_BUTTON)
    await query.edit_message_text("כמה יחידות מזכים?", reply_markup=InlineKeyboardMarkup(buttons))
    return BATTALION_RETURN_QTY


async def battalion_return_qty(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    qty = int(query.data.split("_")[1])
    holder_id = context.user_data["battalion_holder_id"]
    item_id = context.user_data["battalion_return_item_id"]
    tg_id = str(update.effective_user.id)
    performer_name = update.effective_user.full_name

    try:
        ops.return_from_battalion(holder_id, item_id, qty, tg_id, performer_name)
        await query.edit_message_text(
            f"✅ זוכה בהצלחה מול הגדוד ({qty} יח') - ירד גם מהתכולה הכוללת שלנו",
            reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON])
        )
    except ValueError as e:
        await query.edit_message_text(f"❌ שגיאה: {e}", reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("בוטל.")
    return ConversationHandler.END


def main():
    app = Application.builder().token(BOT_TOKEN).build()

    common_entry_points = [
        CommandHandler("start", start),
        CommandHandler("login", send_app_login_code),
        MessageHandler(filters.CONTACT, receive_contact),
        CallbackQueryHandler(back_to_menu, pattern="^menu$"),
        CallbackQueryHandler(continue_same_soldier, pattern="^continue_soldier$"),
        CallbackQueryHandler(undo_specific_action, pattern="^undo_"),
        MessageHandler(filters.TEXT & ~filters.COMMAND, start),
    ]

    conv = ConversationHandler(
        entry_points=common_entry_points,
        states={
            CHOOSE_ACTION: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_action),
            ],
            CHOOSE_PLATOON: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_platoon),
            ],
            CHOOSE_SOLDIER: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_soldier),
            ],
            CHOOSE_ITEM: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_item),
            ],
            CHOOSE_QTY: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_qty),
            ],
            ADD_SOLDIER_NAME: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_soldier_name),
            ],
            ADD_SOLDIER_PLATOON: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(add_soldier_platoon),
            ],
            REMOVE_SOLDIER_CONFIRM: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(confirm_remove_soldier, pattern="^confirm_remove_"),
            ],
            BATTALION_ITEM_NAME: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, battalion_item_name),
            ],
            BATTALION_ITEM_QTY: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, battalion_item_qty),
            ],
            BATTALION_ITEM_HOLDER: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(battalion_choose_holder),
            ],
            BATTALION_NEW_HOLDER_NAME: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, battalion_new_holder_name),
            ],
            BATTALION_RETURN_HOLDER: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(battalion_return_choose_holder),
            ],
            BATTALION_RETURN_ITEM: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(battalion_return_choose_item),
            ],
            BATTALION_RETURN_QTY: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(battalion_return_qty),
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel),
            CommandHandler("login", send_app_login_code),
            MessageHandler(filters.CONTACT, receive_contact),
            CallbackQueryHandler(back_to_menu, pattern="^menu$"),
            CallbackQueryHandler(continue_same_soldier, pattern="^continue_soldier$"),
            CallbackQueryHandler(undo_specific_action, pattern="^undo_"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, start),
        ],
    )
    app.add_handler(conv)

    logger.info("הבוט עולה...")
    app.run_polling()


if __name__ == "__main__":
    main()
