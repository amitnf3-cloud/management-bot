"""
שרת אפליקציית ההחתמות.

מגיש את דפי האפליקציה ואת ממשק הנתונים שלה. רץ על השרת לצד הבוט, מאחורי
שרת הצפנה (Caddy) שמקבל את הבקשות מבחוץ. הפעלה מקומית:
    python webapp/server.py
"""
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
import logging
import shutil
import tempfile
from urllib.parse import quote
from typing import List, Literal, Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from db import app_auth, app_users, battalion, signoffs, soldier_ops, soldiers_admin, stock
from db.operations import get_conn
from db.excel_export import build_battalion_inventory_report, build_full_report, build_shortage_report

log = logging.getLogger("webapp")

STATIC_DIR = Path(__file__).parent / "static"
COOKIE_NAME = "sid"
# בפיתוח מקומי בלי הצפנה אפשר לכבות את דגל Secure. בשרת האמיתי לא נוגעים בזה.
COOKIE_SECURE = os.getenv("WEBAPP_INSECURE_COOKIE") != "1"

LEVEL_LABELS = {"full": "הרשאה מלאה", "mefaleg": "מפל״ג", "view_only": "צפייה בלבד"}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


# ---------------------------------------------------------------------------
# הגבלת ניסיונות כניסה: מונע ניחוש קודים.
# לכל כתובת: עד 10 ניסיונות כושלים ב־10 דקות. לכל השרת: עד 30 ב־5 דקות.
# ---------------------------------------------------------------------------
_fail_lock = threading.Lock()
_fails_by_ip = {}
_fails_global = deque()


def _prune(q: deque, window: float, now: float) -> None:
    while q and now - q[0] > window:
        q.popleft()


def _login_blocked(ip: str) -> bool:
    now = time.monotonic()
    with _fail_lock:
        q = _fails_by_ip.get(ip)
        if q is not None:
            _prune(q, 600, now)
            if not q:
                del _fails_by_ip[ip]
                q = None
        _prune(_fails_global, 300, now)
        # המגבלה העיקרית היא לפי כתובת. המגבלה הכללית גבוהה מאוד, כדי שתוקף אחד לא יוכל לנעול את כולם.
        return (q is not None and len(q) >= 10) or len(_fails_global) >= 500


def _record_fail(ip: str, phone: Optional[str] = None) -> None:
    now = time.monotonic()
    with _fail_lock:
        _fails_by_ip.setdefault(ip, deque()).append(now)
        if phone:
            # גם לפי מספר: מונע ניחוש סיסמה של משתמש אחד מהרבה כתובות.
            _fails_by_ip.setdefault("phone:" + phone, deque()).append(now)
        _fails_global.append(now)


def _client_ip(request: Request) -> str:
    # השרת סומך על כותרת הכתובת רק כשהבקשה הגיעה מ־Caddy על אותה מכונה (ראו forwarded_allow_ips למטה),
    # כך ש־request.client כבר מחזיק את הכתובת האמיתית של המשתמש.
    return request.client.host if request.client else "unknown"


def _can_sign_soldiers(user: dict) -> bool:
    # השכבה הרגישה (החתמת חיילים) רק להרשאה מלאה. מפל״ג עובד מול הגדוד (החלטה 4 בתוכנית).
    return user["access_level"] == "full"


def _can_edit(user: dict) -> bool:
    return user["access_level"] in ("full", "mefaleg")


def _can_manage_users(user: dict) -> bool:
    return user["access_level"] == "full"


def _only_platoon(user: dict) -> Optional[int]:
    """משתמש צפייה ששויך למחלקה רואה רק אותה. כל השאר (וצפייה בלי מחלקה) רואים את כל הפלוגה."""
    if user["access_level"] == "view_only":
        return user.get("platoon_id")
    return None


def _public_user(user: dict) -> dict:
    level = user["access_level"]
    label = LEVEL_LABELS.get(level, level)
    if _only_platoon(user) is not None and user.get("platoon_name"):
        label += ", " + user["platoon_name"]
    return {
        "name": user.get("display_name") or "משתמש",
        "level": level,
        "level_label": label,
        "platoon_id": _only_platoon(user),
        "can_edit": level in ("full", "mefaleg"),
        "can_sign_soldiers": _can_sign_soldiers({"access_level": level}),
        "can_manage_users": _can_manage_users({"access_level": level}),
    }


def _require_user(request: Request) -> dict:
    user = app_auth.get_session_user(request.cookies.get(COOKIE_NAME))
    if not user:
        raise HTTPException(status_code=401, detail="not_logged_in")
    return user


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'"
    )
    if path.startswith("/api/") or path in ("/", "/index.html", "/sw.js"):
        # הדפים האלה תמיד נבדקים מול השרת כשיש רשת, כדי שעדכונים יגיעו מיד.
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------------------------------------------------------------------------
# ממשק נתונים
# ---------------------------------------------------------------------------
class LoginBody(BaseModel):
    code: Optional[str] = Field(default=None, max_length=12)
    phone: Optional[str] = Field(default=None, max_length=20)
    password: Optional[str] = Field(default=None, max_length=128)


class SignoffItem(BaseModel):
    id: int
    qty: int = Field(ge=1, le=999)


class BattalionLine(BaseModel):
    item_id: Optional[int] = None
    item_name: Optional[str] = Field(default=None, max_length=80)
    qty: int = Field(ge=1, le=99999)


class Op(BaseModel):
    client_op_id: str = Field(min_length=8, max_length=64)
    type: Literal["issue", "void", "battalion", "battalion_void", "soldier_op", "soldier_op_void"]
    client_time: Optional[datetime] = None
    # issue
    soldier_id: Optional[int] = None
    items: Optional[List[SignoffItem]] = Field(default=None, max_length=60)
    method: Optional[Literal["signature", "digits"]] = None
    signature: Optional[str] = Field(default=None, max_length=40000)
    digits: Optional[str] = Field(default=None, max_length=4)
    # void / battalion_void
    target_client_op_id: Optional[str] = Field(default=None, max_length=64)
    # battalion
    kind: Optional[Literal["issue", "return", "shortage", "found"]] = None
    lines: Optional[List[BattalionLine]] = Field(default=None, max_length=200)
    holder_id: Optional[int] = None
    holder_name: Optional[str] = Field(default=None, max_length=80)
    form_number: Optional[str] = Field(default=None, max_length=40)


class OpsBody(BaseModel):
    # כל פעולה נבדקת בנפרד ב־run_ops. אם הבדיקה הייתה כאן, פעולה אחת לא תקינה הייתה מפילה
    # את כל המשלוח, והתור בטלפון היה נתקע עליה לתמיד.
    ops: List[dict] = Field(max_length=50)


# שם השדה בהודעת הדחייה שמוצגת בטלפון
_FIELD_IN = {
    "item_name": "בשם הפריט", "holder_name": "בשם איש המפל״ג", "form_number": "במספר הטופס",
    "signature": "בחתימה", "digits": "בספרות", "client_op_id": "במזהה הפעולה", "target_client_op_id": "במזהה הפעולה",
}


def _invalid_op_text(e: ValidationError) -> str:
    """הסבר קצר בעברית לפעולה שלא עברה בדיקה."""
    errs = e.errors()
    err = errs[0] if errs else {}
    field = next((p for p in reversed(err.get("loc", ())) if isinstance(p, str)), "")
    if err.get("type") == "string_too_long" and field in _FIELD_IN:
        return "יותר מ־{} תווים {}".format(err.get("ctx", {}).get("max_length"), _FIELD_IN[field])
    if field == "qty":
        return "כמות לא תקינה"
    if err.get("type") == "too_long":
        return "יותר מדי שורות בפעולה אחת"
    return "הפעולה לא תקינה"


@app.get("/api/health")
def health():
    """תקין רק כשגם המסד עונה. כך רואים מיד אם התקלה היא בשרת או במסד."""
    try:
        conn = get_conn()
        try:
            conn.cursor().execute("SELECT 1")
        finally:
            conn.close()
    except Exception:
        log.exception("health: database unreachable")
        return JSONResponse({"ok": False, "db": False}, status_code=503)
    return {"ok": True, "db": True}


def _has_nul(value) -> bool:
    """תו אפס (בלתי נראה, למשל מהדבקה) שהמסד מסרב לשמור, בכל מקום בפעולה."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_nul(v) for v in value)
    return False


@app.post("/api/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = _client_ip(request)
    ua = request.headers.get("user-agent")
    if body.phone is not None:
        # כניסה בטלפון וסיסמה
        phone = app_users.normalize_phone(body.phone)
        if _login_blocked(ip) or (phone and _login_blocked("phone:" + phone)):
            raise HTTPException(status_code=429, detail="too_many_attempts")
        found = app_users.find_by_credentials(body.phone, body.password or "")
        if not found:
            _record_fail(ip, phone)
            raise HTTPException(status_code=400, detail="bad_credentials")
        result = app_auth.create_session(found["telegram_id"], ua)
    else:
        # כניסה בקוד חד־פעמי מהבוט
        if _login_blocked(ip):
            raise HTTPException(status_code=429, detail="too_many_attempts")
        result = app_auth.redeem_login_code(body.code or "", ua)
        if not result:
            _record_fail(ip)
            raise HTTPException(status_code=400, detail="bad_code")
    user = app_auth.get_session_user(result["token"])
    if not user:
        # הקוד תקין אבל המשתמש כבר לא רשום בבוט.
        app_auth.revoke_session(result["token"])
        raise HTTPException(status_code=403, detail="not_registered")
    response.set_cookie(
        COOKIE_NAME, result["token"],
        max_age=int(app_auth.SESSION_TTL.total_seconds()),
        httponly=True, secure=COOKIE_SECURE, samesite="strict", path="/",
    )
    return _public_user(user)


@app.get("/api/me")
def me(request: Request):
    return _public_user(_require_user(request))


class PasswordIn(BaseModel):
    old: Optional[str] = Field(default=None, max_length=128)
    new: str = Field(max_length=128)


@app.get("/api/account")
def account(request: Request):
    user = _require_user(request)
    return app_users.get_own(user["telegram_id"])


@app.post("/api/password")
def change_password(body: PasswordIn, request: Request):
    user = _require_user(request)
    ip = _client_ip(request)
    if _login_blocked(ip):
        raise HTTPException(status_code=429, detail="too_many_attempts")
    try:
        return app_users.change_own_password(user["telegram_id"], body.old or "", body.new,
                                             app_auth.token_hash(request.cookies.get(COOKIE_NAME)))
    except signoffs.SignoffError as e:
        if "הנוכחית" in str(e):
            _record_fail(ip)
        return JSONResponse({"error": str(e)}, status_code=422)


@app.post("/api/logout")
def logout(request: Request, response: Response):
    app_auth.revoke_session(request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/api/snapshot")
def snapshot(request: Request):
    user = _require_user(request)
    data = signoffs.get_snapshot(user["telegram_id"], include_last4=_can_sign_soldiers(user),
                                 include_stock=_can_edit(user), only_platoon=_only_platoon(user))
    if _can_edit(user):
        data["battalion"] = battalion.get_battalion_snapshot(user["telegram_id"])
    data["my_soldier_ops"] = soldier_ops.get_my_ops(user["telegram_id"]) if _can_sign_soldiers(user) else []
    data["me"] = _public_user(user)
    return data


def _run_op(op: Op, user: dict) -> dict:
    name = user.get("display_name") or "אפליקציה"
    if op.type in ("battalion", "battalion_void"):
        if not _can_edit(user):
            raise signoffs.SignoffError("אין לך הרשאה לרישום מול הגדוד")
        if op.type == "battalion_void":
            if not op.target_client_op_id:
                raise signoffs.SignoffError("חסר רישום לביטול")
            return battalion.void(op.target_client_op_id, op.client_op_id, user["telegram_id"], name)
        if not op.kind or not op.lines:
            raise signoffs.SignoffError("רישום חסר")
        return battalion.record(op.client_op_id, op.kind, [ln.model_dump() for ln in op.lines], op.holder_id,
                                op.holder_name, op.form_number, user["telegram_id"], name, op.client_time)
    if not _can_sign_soldiers(user):
        raise signoffs.SignoffError("רק הרשאה מלאה יכולה לעדכן ציוד של חיילים")
    if op.type == "soldier_op_void":
        if not op.target_client_op_id:
            raise signoffs.SignoffError("חסרה פעולה לביטול")
        return soldier_ops.void(op.target_client_op_id, op.client_op_id, user["telegram_id"], name)
    if op.type == "soldier_op":
        if op.soldier_id is None or not op.items or op.kind not in ("return", "shortage", "found"):
            raise signoffs.SignoffError("פעולה חסרה")
        return soldier_ops.record(op.client_op_id, op.kind, op.soldier_id, [i.model_dump() for i in op.items],
                                  user["telegram_id"], name, op.client_time)
    if op.type == "issue":
        if op.soldier_id is None or not op.items or not op.method:
            raise signoffs.SignoffError("טופס חסר")
        return signoffs.create_issue_signoff(
            op.client_op_id, op.soldier_id, [i.model_dump() for i in op.items], op.method,
            op.signature, op.digits, user["telegram_id"], name, op.client_time,
        )
    if not op.target_client_op_id:
        raise signoffs.SignoffError("חסר טופס לביטול")
    return signoffs.void_signoff(op.target_client_op_id, op.client_op_id, user["telegram_id"], name)


@app.post("/api/ops")
def run_ops(body: OpsBody, request: Request):
    """מקבל פעולות מהתור של הטלפון, לפי הסדר. כל פעולה נשמרת בנפרד.
    saved / duplicate: נשמרה (או כבר נשמרה קודם). rejected: לא תקינה, לא לשלוח שוב.
    retry: תקלה זמנית בשרת, הטלפון ינסה שוב, והפעולות שאחריה מחכות."""
    user = _require_user(request)
    if not _can_edit(user):
        raise HTTPException(status_code=403, detail="no_permission")
    results = []
    for raw in body.ops:
        if _has_nul(raw):
            cid = raw.get("client_op_id")
            if isinstance(cid, str):
                results.append({"client_op_id": cid.replace("\x00", ""), "status": "rejected", "error": "תו לא חוקי בטקסט"})
            continue
        try:
            op = Op.model_validate(raw)
        except ValidationError as e:
            # רק הפעולה הזו נדחית. הטלפון מסמן אותה כנדחתה ומציג את הסיבה, והפעולות שאחריה ממשיכות.
            cid = raw.get("client_op_id")
            if isinstance(cid, str):
                results.append({"client_op_id": cid, "status": "rejected", "error": _invalid_op_text(e)})
            continue
        try:
            res = _run_op(op, user)
        except signoffs.SignoffError as e:
            res = {"status": "rejected", "error": str(e)}
        except ValueError:
            # נתון שהמסד לא מקבל. ניסיון חוזר ייכשל בדיוק אותו דבר, ולכן נדחה ולא "נסה שוב",
            # אחרת התור בטלפון נתקע עליו לתמיד.
            log.exception("op %s rejected: bad value", op.client_op_id)
            res = {"status": "rejected", "error": "הפעולה לא תקינה"}
        except Exception:
            log.exception("op %s failed", op.client_op_id)
            results.append({"client_op_id": op.client_op_id, "status": "retry"})
            break
        res["client_op_id"] = op.client_op_id
        results.append(res)
    return {"results": results}


class SoldierIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=80)
    platoon_id: Optional[int] = None
    personal_number: Optional[str] = Field(default=None, max_length=20)
    # None = בלי שינוי, ריק = מחיקה
    phone: Optional[str] = Field(default=None, max_length=20)


def _admin(request: Request) -> dict:
    user = _require_user(request)
    if not _can_edit(user):
        raise HTTPException(status_code=403, detail="no_permission")
    return user


def _admin_call(fn, *args):
    try:
        return fn(*args)
    except signoffs.SignoffError as e:
        return JSONResponse({"error": str(e)}, status_code=422)
    except ValueError:
        # למשל תו אפס בשם: המסד מסרב, וזו לא תקלה זמנית
        log.exception("admin call rejected: bad value")
        return JSONResponse({"error": "יש בטקסט תו לא חוקי"}, status_code=422)


@app.post("/api/soldiers")
def soldier_add(body: SoldierIn, request: Request):
    """ניהול חיילים דורש קליטה: פעולה נדירה, וחשוב שכל המכשירים יראו אותה מיד."""
    _admin(request)
    if not body.name or not body.platoon_id:
        return JSONResponse({"error": "חסר שם או מחלקה"}, status_code=422)
    return _admin_call(soldiers_admin.add, body.name, body.platoon_id, body.personal_number, body.phone)


@app.post("/api/soldiers/{soldier_id}")
def soldier_update(soldier_id: int, body: SoldierIn, request: Request):
    _admin(request)
    return _admin_call(soldiers_admin.update, soldier_id, body.name, body.platoon_id, body.personal_number, body.phone)


class NotesIn(BaseModel):
    notes: Optional[str] = Field(default=None, max_length=1000)


@app.post("/api/soldiers/{soldier_id}/notes")
def soldier_notes(soldier_id: int, body: NotesIn, request: Request):
    _admin(request)
    return _admin_call(soldiers_admin.set_notes, soldier_id, body.notes)


@app.post("/api/soldiers/{soldier_id}/remove")
def soldier_remove(soldier_id: int, request: Request):
    user = _admin(request)
    return _admin_call(soldiers_admin.remove, soldier_id, user["telegram_id"], user.get("display_name") or "משתמש")


class UserIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=60)
    phone: Optional[str] = Field(default=None, max_length=20)
    level: Optional[Literal["full", "mefaleg", "view_only"]] = None
    password: Optional[str] = Field(default=None, max_length=128)
    # רק לצפייה בלבד: מספר מחלקה, או 0 לכל הפלוגה. ריק בעדכון = בלי שינוי.
    platoon_id: Optional[int] = Field(default=None, ge=0)


def _users_admin(request: Request) -> dict:
    """ניהול משתמשים והרשאות: רק הרשאה מלאה."""
    user = _require_user(request)
    if not _can_manage_users(user):
        raise HTTPException(status_code=403, detail="no_permission")
    return user


@app.get("/api/users")
def users_list(request: Request):
    user = _users_admin(request)
    return {"users": app_users.list_users(user["telegram_id"])}


@app.post("/api/users")
def user_add(body: UserIn, request: Request):
    _users_admin(request)
    return _admin_call(app_users.add_user, body.name, body.phone, body.level, body.password, body.platoon_id)


@app.post("/api/users/{user_id}")
def user_update(user_id: int, body: UserIn, request: Request):
    user = _users_admin(request)
    return _admin_call(app_users.update_user, user_id, user["telegram_id"], body.name, body.phone, body.level,
                       body.password, body.platoon_id)


@app.post("/api/users/{user_id}/remove")
def user_remove(user_id: int, request: Request):
    user = _users_admin(request)
    return _admin_call(app_users.remove_user, user_id, user["telegram_id"])


class StockIn(BaseModel):
    mode: Literal["add", "set"] = "add"
    qty: int
    note: Optional[str] = Field(default=None, max_length=120)
    client_op_id: Optional[str] = Field(default=None, max_length=64)


class StockNew(BaseModel):
    name: str = Field(max_length=80)
    qty: int
    note: Optional[str] = Field(default=None, max_length=120)
    client_op_id: Optional[str] = Field(default=None, max_length=64)


def _user_name(user: dict) -> str:
    return user.get("display_name") or "משתמש"


@app.post("/api/stock")
def stock_new(body: StockNew, request: Request):
    user = _admin(request)
    return _admin_call(stock.create, body.name, body.qty, body.note, user["telegram_id"], _user_name(user), body.client_op_id)


@app.post("/api/stock/{item_id}")
def stock_adjust(item_id: int, body: StockIn, request: Request):
    user = _admin(request)
    return _admin_call(stock.adjust, item_id, body.mode, body.qty, body.note, user["telegram_id"], _user_name(user), body.client_op_id)


@app.get("/api/stock/{item_id}/log")
def stock_log(item_id: int, request: Request):
    _admin(request)
    return {"log": stock.history(item_id)}


EXPORTS = {
    "full": ("דוח_ציוד_מלא.xlsx", build_full_report),
    "shortage": ("דוח_חוסרים.xlsx", build_shortage_report),
    "battalion": ("ציוד_מול_הגדוד.xlsx", build_battalion_inventory_report),
}


@app.get("/api/export/{kind}")
def export(kind: str, request: Request):
    """אותם קבצי אקסל שהבוט שולח, יורדים ישירות לטלפון או למחשב."""
    user = _require_user(request)
    if not _can_edit(user):
        raise HTTPException(status_code=403, detail="no_permission")
    if kind not in EXPORTS:
        raise HTTPException(status_code=404, detail="unknown_report")
    filename, build = EXPORTS[kind]
    tmp_dir = tempfile.mkdtemp(prefix="export-")
    path = str(Path(tmp_dir) / "report.xlsx")
    try:
        build(path)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=report.xlsx; filename*=UTF-8''" + quote(filename)},
        background=BackgroundTask(shutil.rmtree, tmp_dir, ignore_errors=True),
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# הדפים עצמם. חייב להיות אחרון, כדי שכתובות /api לא ייבלעו בו.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("WEBAPP_HOST", "127.0.0.1"),
        port=int(os.getenv("WEBAPP_PORT", "8080")),
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
