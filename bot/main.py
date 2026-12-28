"""
בוט טלגרם לניהול חתימות ציוד - צנחנים.

מדצמבר 2026 הבוט לקריאה בלבד: דוחות, קבצי אקסל, קוד כניסה לאפליקציה וחיבור לפי מספר טלפון.
החתמה, זיכוי, חוסרים, ניהול חיילים ורישום מול הגדוד נעשים רק באפליקציה. כך יש מקום אחד
שכותב למסד, עם נעילות, שמירה כפולה מוגנת ובדיקת הרשאות אחידה.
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
from db.excel_export import build_full_report, build_shortage_report, build_battalion_inventory_report
from bot import access
from db import app_auth, app_users

load_dotenv(Path(__file__).parent.parent / ".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CHOOSE_ACTION, CHOOSE_PLATOON = range(2)

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN לא נמצא - ודא שקובץ .env קיים ומכיל BOT_TOKEN=...")

MAIN_MENU_BUTTON = [InlineKeyboardButton("🔄 תפריט ראשי", callback_data="menu")]
MOVED_TEXT = "החתמה, זיכוי, חוסרים וניהול חיילים עברו לאפליקציה. בבוט נשארו דוחות וקוד כניסה."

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



async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, via_message=False):
    user = update.effective_user
    tg_id = str(user.id)
    level = access.get_access_level(tg_id)

    if level is None:
        await ask_for_phone(update)
        return ConversationHandler.END

    buttons = [[InlineKeyboardButton("📊 דוח מחלקה", callback_data="report")]]
    if level in ("full", "mefaleg"):
        buttons.append([
            InlineKeyboardButton("⚠️ דוח חוסרים", callback_data="missing"),
            InlineKeyboardButton("📦 מצב מחסן", callback_data="warehouse"),
        ])
        buttons.append([InlineKeyboardButton("📋 מול הגדוד", callback_data="battalion_inventory")])
        buttons.append([
            InlineKeyboardButton("📥 אקסל ציוד מלא", callback_data="export_excel"),
            InlineKeyboardButton("📥 אקסל דוח חוסרים", callback_data="export_shortage"),
        ])
        buttons.append([InlineKeyboardButton("📥 אקסל ציוד מול הגדוד", callback_data="export_battalion")])
    buttons.append([InlineKeyboardButton("🔑 קוד כניסה לאפליקציה", callback_data="app_login")])

    text = "מה תרצה לעשות?\n\n" + MOVED_TEXT
    if via_message:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))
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



async def stale_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """כפתור מהודעה ישנה (החתמה, זיכוי, ביטול וכו׳) שכבר לא קיים בבוט: לא עושים כלום במסד, רק מסבירים."""
    query = update.callback_query
    try:
        await query.answer(MOVED_TEXT, show_alert=True)
    except Exception:
        logger.exception("answering stale button failed")
    return ConversationHandler.END


async def _moved(query):
    """כפתור ישן אחרי שכבר ענינו לטלגרם: מחליפים את ההודעה בהסבר."""
    await query.edit_message_text(MOVED_TEXT, reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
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
            text = "📋 מול הגדוד:\n\n" + "\n".join(lines)
        await send_private_report(context, update.effective_user.id, text, kind="battalion_inventory")
        await query.edit_message_text("✅ נשלח אליך בהודעה פרטית.",
                                       reply_markup=InlineKeyboardMarkup([MAIN_MENU_BUTTON]))
        return ConversationHandler.END

    return await _moved(query)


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
            # לפי מזהה החייל ולא לפי השם: שני חיילים עם אותו שם מקבלים כל אחד שורה משלו.
            grouped = {}
            for r in rows:
                grouped.setdefault(r["soldier_id"], (r["full_name"], []))[1].append(f"{r['item']} x{r['quantity']}")
            lines = [f"{name}: {', '.join(items)}" for name, items in grouped.values()]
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

    return await _moved(query)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("בוטל.")
    return ConversationHandler.END


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    """כל תקלה (מסד לא זמין, טלגרם לא עונה) נרשמת ביומן, והמשתמש מקבל הודעה במקום שקט."""
    logger.error("bot handler failed", exc_info=context.error)
    try:
        if isinstance(update, Update) and update.effective_chat:
            await update.effective_chat.send_message("משהו השתבש. נסה שוב בעוד רגע.")
    except Exception:
        pass


def main():
    app = Application.builder().token(BOT_TOKEN).build()

    common = [
        CommandHandler("start", start),
        CommandHandler("login", send_app_login_code),
        MessageHandler(filters.CONTACT, receive_contact),
        CallbackQueryHandler(back_to_menu, pattern="^menu$"),
        MessageHandler(filters.TEXT & ~filters.COMMAND, start),
        # כל כפתור אחר הוא מהודעה ישנה מלפני שהבוט עבר לקריאה בלבד
        CallbackQueryHandler(stale_button),
    ]

    conv = ConversationHandler(
        entry_points=common,
        states={
            CHOOSE_ACTION: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_action),
            ],
            CHOOSE_PLATOON: [
                CallbackQueryHandler(back_to_menu, pattern="^menu$"),
                CallbackQueryHandler(choose_platoon, pattern="^(rp|ms)_"),
                CallbackQueryHandler(stale_button),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)] + common,
    )
    app.add_handler(conv)
    app.add_error_handler(on_error)

    logger.info("הבוט עולה...")
    app.run_polling()


if __name__ == "__main__":
    main()
