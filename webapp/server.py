"""
שרת אפליקציית ההחתמות (שלב ראשון).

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
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from db import app_auth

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
        q = _fails_by_ip.setdefault(ip, deque())
        _prune(q, 600, now)
        _prune(_fails_global, 300, now)
        return len(q) >= 10 or len(_fails_global) >= 30


def _record_fail(ip: str) -> None:
    now = time.monotonic()
    with _fail_lock:
        _fails_by_ip.setdefault(ip, deque()).append(now)
        _fails_global.append(now)


def _client_ip(request: Request) -> str:
    # השרת סומך על כותרת הכתובת רק כשהבקשה הגיעה מ־Caddy על אותה מכונה (ראו forwarded_allow_ips למטה),
    # כך ש־request.client כבר מחזיק את הכתובת האמיתית של המשתמש.
    return request.client.host if request.client else "unknown"


def _public_user(user: dict) -> dict:
    level = user["access_level"]
    return {
        "name": user.get("display_name") or "משתמש",
        "level": level,
        "level_label": LEVEL_LABELS.get(level, level),
        "can_edit": level in ("full", "mefaleg"),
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
    code: str = Field(min_length=1, max_length=12)


class TestOpBody(BaseModel):
    client_op_id: str = Field(min_length=8, max_length=64)
    note: Optional[str] = Field(default=None, max_length=200)
    client_time: Optional[datetime] = None


@app.get("/api/health")
def health():
    return {"ok": True}


@app.post("/api/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = _client_ip(request)
    if _login_blocked(ip):
        raise HTTPException(status_code=429, detail="too_many_attempts")
    result = app_auth.redeem_login_code(body.code, request.headers.get("user-agent"))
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


@app.post("/api/logout")
def logout(request: Request, response: Response):
    app_auth.revoke_session(request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/test-ops")
def test_op(body: TestOpBody, request: Request):
    user = _require_user(request)
    created = app_auth.record_test_op(body.client_op_id, user["telegram_id"], body.note, body.client_time)
    return {"status": "saved" if created else "duplicate"}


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
