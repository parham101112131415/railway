"""Owner-only auxiliary mini-app + VM polling bridge (neutral module name).

Deliberately invisible: no links/buttons/menus anywhere in NOIR, shell is
served only under an unguessable env-configured slug (SELFBOT_ROUTE_SLUG),
assets are NOT under web/ (the public /static mount), and every failure
mode that could reveal existence returns the same generic 404 shape as an
unknown route. Unconfigured (SELFBOT_ROUTE_SLUG or SELFBOT_BRIDGE_SECRET
unset) = feature fully off, all routes 404.

Auth: the VM signs a short-lived owner token with SELFBOT_BRIDGE_SECRET
(X-Self-Auth header: base64url(json{uid,exp}).base64url(hmac-sha256));
verified constant-time, expiry-checked, gated to Parham only
(core.is_parham). Telegram initData verified against SELF_BOT_TOKEN also
works when that env var happens to be set, but it is NOT required.
Bridge (VM polling) uses a shared-secret header with a
constant-time compare. Request bodies / initData / secrets are never
logged; noir_api excludes these paths from the owner-mirror middleware.

Storage is additive tables in the NOIR DB (x2_*); old code runs unchanged
on a migrated DB (rollback-safe).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path

from fastapi import Header, Request
from fastapi.responses import FileResponse, JSONResponse

import noir_core as core

BASE_DIR = Path(__file__).resolve().parent
SHELL_PATH = BASE_DIR / "x2_shell.html"

# Generic 404: byte-identical shape to FastAPI's unknown-route response.
NOT_FOUND = {"detail": "Not Found"}
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{24,64}$")

# Command surfaces (spec/surface-map.json: bot 177 / in_chat 98 / both 30)
# and dangerous set (spec/commands.json). Only bot/both may be queued;
# in_chat dispatch is local to the VM and never travels through here.
IN_CHAT_COMMANDS = frozenset(('آمار چت', 'آنپین', 'اخراج', 'اخراج همه', 'ادمین ها', 'ادمین کردن', 'باز کردن', 'باز کردن گروه', 'برکناری ادمین', 'بن', 'به استیکر', 'به کانال', 'بکاپ چت', 'تبدیل عکس', 'تبدیل فایل', 'تبدیل موزیک', 'تبدیل ویدیو', 'تبدیل ویس', 'تبدیل گیف', 'تبریک تولد', 'تبلیغ افزودن', 'تبلیغ تاپیک', 'تبلیغ تنظیم', 'تبلیغ جدید', 'تخریب', 'ترجمه خودکار', 'ترک گروه', 'تنظیم عکس', 'تنظیم لقب', 'تگ همه', 'جستجو کلمه', 'حالت متن اینجا', 'حذف بن', 'حذف خودکار اینجا', 'حذف لقب', 'حذف ورود خروج اینجا', 'حذف پیام های کاربر', 'خوشامد اینجا', 'دعوت', 'ذخیره', 'ذخیره محتوا', 'رفع محدود', 'ریاکشن اینجا', 'زمانبندی', 'سلف غیرفعال', 'سلف فعال', 'سکوت', 'سین اینجا', 'شمارش معکوس', 'شماره من', 'عنوان گروه', 'فونت متن', 'فیلتر حذف', 'فیلتر لیست', 'فیلتر کلمه', 'فیک اینجا', 'قرعه کشی', 'قفل', 'قفل ها', 'قفل گروه', 'قلب', 'لغو سکوت', 'لیست بن', 'لیست سکوت', 'لینک', 'لینک گروه', 'ماشین تحریر', 'متن ایتالیک', 'متن بولد', 'متن خط خورده', 'متن زیرخط', 'متن مونو', 'متن نقل قول', 'متن ویس', 'متن پنهان', 'متن کشیده', 'محدود', 'منشن متن', 'منشی رسانه', 'نظرسنجی', 'وضعیت اینجا', 'ویدیو مسیج', 'پاک', 'پاکسازی', 'پاکسازی دیلیت اکانت', 'پاکسازی ربات', 'پاکسازی رسانه', 'پاکسازی لیست بن', 'پاکسازی لیست سکوت', 'پاکسازی لیست فیلتر', 'پاکسازی چت', 'پوکر', 'پیام روزانه', 'پین', 'پین دوباره', 'پیوی تبلیغ تنظیم', 'کپی', 'گیف فایل'))
QUEUEABLE_COMMANDS = frozenset(('آمار اکانت', 'آنبلاک', 'آنلاین دائم', 'آیدی', 'اتریوم', 'اذان', 'ارسال دوباره', 'استار', 'اسلات', 'اسم چرخشی', 'اسم چرخشی افزودن', 'اسم چرخشی حذف', 'اطلاعات', 'اطلاعات آیپی', 'اطلاعات گروه', 'اعداد', 'افزودن مخاطب', 'امضا', 'امضا متن', 'انس', 'انقضا', 'بازنشانی سلف', 'بازی این یا اون', 'بررسی شبا', 'بررسی کارت', 'بررسی کد ملی', 'بسکتبال', 'بلاک', 'به حروف', 'بولینگ', 'بیتکوین', 'بیس 64', 'بیو چرخشی', 'بیو چرخشی افزودن', 'بیو چرخشی حذف', 'تاس', 'تبدیل اعداد', 'تبدیل تاریخ', 'تبدیل کیبورد', 'تبلیغ', 'تبلیغ آمار', 'تبلیغ الان', 'تبلیغ ترتیب', 'تبلیغ تکرار', 'تبلیغ حالت', 'تبلیغ حذف', 'تبلیغ ساعت', 'تبلیغ فاصله', 'تبلیغ لیست', 'تبلیغ نمایش', 'تبلیغ همه گروه\u200cها', 'تبلیغ پاکسازی', 'تبلیغ پیام حذف', 'تبلیغ پیام\u200cها', 'تبلیغ پیشرفته', 'تتر', 'ترجمه', 'ترک خودکار', 'ترک همه گروه ها', 'تقویم', 'تنظیم اسم', 'تنظیم بیو', 'تنظیم فامیل', 'تنظیم یوزرنیم', 'تنظیمات', 'تون', 'جستجو عکس', 'جستجو موزیک', 'جستجو ویدیو', 'جستجو ویکی', 'جستجو گیف', 'حالت فیک', 'حالت متن', 'حذف عضویت اجباری', 'حریم', 'حساب', 'خروجی مخاطبین', 'دارت', 'درهم', 'دلار', 'ذخیره یک\u200cبارمصرف', 'راهنما', 'ربع سکه', 'ردیاب افزودن', 'ردیاب حذف', 'ردیاب لیست', 'رمز ساز', 'ری استارت سلف', 'ریاکشن خودکار', 'زبان ها', 'ساخت کانال', 'ساخت گروه', 'ساعت', 'ساعت اسم', 'ساعت بیو', 'ساعت بیو متن', 'ساعت جهانی', 'ساعت فاصله', 'سلف', 'سن', 'سنگ کاغذ قیچی', 'سکه', 'سکه امامی', 'سکه بهار', 'سین خودکار پیوی', 'سین خودکار کانال', 'سین خودکار گروه', 'سین منشن', 'سین همه', 'شانس', 'شانس اسلات', 'شمارش', 'صرافی', 'ضد حذف', 'ضد حذف رسانه', 'ضد فحش', 'ضد فحش افزودن', 'ضد فحش تعداد', 'ضد فحش حالت', 'ضد فحش حذف', 'ضد فحش لیست', 'ضد فحش متن', 'ضد ویرایش', 'ضرب المثل', 'طلا', 'عدد', 'عشق سنج', 'عضویت اجباری', 'فال', 'فوتبال', 'فونت ساعت', 'فونت\u200cها', 'قطع نشست', 'قفل پیوی', 'قفل پیوی متن', 'قفل پیوی هشدار', 'قیمت', 'لاگ', 'لغو معاف', 'لیر', 'لیست عضویت اجباری', 'لیست معاف', 'لیست کارها', 'لینک کوتاه', 'ماشین تحریر خودکار', 'ماشین تحریر سرعت', 'معاف', 'معکوس', 'منبع قیمت', 'منشن\u200cها', 'منشی', 'منشی حالت', 'منشی رسانه حذف', 'منشی زمان', 'منشی غیبت', 'منشی متن', 'منشی متن غیبت', 'منشی هوشمند', 'منشی هوشمند متن', 'موجودی تون', 'مورس', 'نشست\u200cها', 'نیم سکه', 'هش', 'هش چکر', 'هوا', 'هک', 'وضعیت', 'پاسخ افزودن', 'پاسخ حذف', 'پاسخ خودکار', 'پاسخ لیست', 'پاکسازی لیست', 'پاکسازی لیست تبلیغ', 'پاکسازی لیست ردیاب', 'پاکسازی لیست ضد فحش', 'پاکسازی لیست عضویت اجباری', 'پاکسازی لیست معاف', 'پاکسازی لیست پاسخ', 'پاکسازی لیست پیام روزانه', 'پاکسازی پاسخ', 'پنل', 'پنل تبلیغ', 'پوند', 'پوکر همه', 'پیام روزانه حذف', 'پیام روزانه لیست', 'پینگ', 'پیوی تبلیغ ارسال', 'پیوی تبلیغ توقف', 'چک هش', 'کار افزودن', 'کار انجام', 'کار حذف', 'کارت', 'کارت ثبت', 'کارت حذف', 'کانال من', 'کیوآر', 'گردش ولت', 'گوی جادو', 'یادآوری', 'یادداشت', 'یادداشت حذف', 'یادداشت ذخیره', 'یادداشت\u200cها', 'یورو'))
DANGEROUS_COMMANDS = frozenset(('اخراج همه', 'تگ همه', 'ذخیره محتوا', 'ذخیره یک\u200cبارمصرف'))
COMMAND_TYPES = ("run_command", "restart", "assistant_open", "disconnect")

PRICE_SOURCES = ("نوبیتکس", "اکسیر", "tgju", "priceto.day", "کوین‌گکو",
                 "کوکوین", "OKX", "کوین‌بیس", "بایننس")
TEXT_MODES = ("عادی", "بولد", "ایتالیک", "زیرخط", "خط‌خورده", "کد",
              "اسپویلر", "نقل‌قول", "هشتگ", "منشن")

# Settings shape (spec/API-CONTRACT.md). dangerous_unlocked is server-set
# only: present in state, rejected in patches.
DEFAULT_SETTINGS = {
    "master": False,
    "clock_name": False,
    "clock_bio": False,
    "clock_font": "ساده",
    "clock_interval_min": 1,
    "bio_template": "📅 {date} | ⏰ {time}",
    "resend_instead_edit": True,
    "english_digits": False,
    "text_mode": "عادی",
    "anti_delete": False,
    "anti_delete_media": False,
    "anti_edit": False,
    "secretary": False,
    "secretary_absence_only": False,
    "secretary_smart": False,
    "auto_reply": False,
    "poker": False,
    "mention_seen": False,
    "signature": False,
    "auto_leave_group": False,
    "pv_lock": False,
    "mention_report": False,
    "anti_profanity": False,
    "price_sources": list(PRICE_SOURCES),
    "dangerous_unlocked": False,
}
_BOOL_KEYS = frozenset(k for k, v in DEFAULT_SETTINGS.items()
                       if isinstance(v, bool)) - {"dangerous_unlocked"}
_STR_KEYS = {"clock_font": 64, "bio_template": 200}


# ------------------------------------------------------------------ config
def _slug() -> str:
    slug = os.getenv("SELFBOT_ROUTE_SLUG", "").strip()
    return slug if _SLUG_RE.match(slug) else ""


def _slug_ok(given: str) -> bool:
    slug = _slug()
    return bool(slug) and hmac.compare_digest(given or "", slug)


def _not_found() -> JSONResponse:
    return JSONResponse(NOT_FOUND, status_code=404)


# ------------------------------------------------------------------ storage
def ensure_tables(con) -> None:
    for _ddl in ("""
    CREATE TABLE IF NOT EXISTS x2_settings (
        key TEXT PRIMARY KEY, value_json TEXT NOT NULL,
        version INTEGER NOT NULL, updated_at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS x2_meta (
        key TEXT PRIMARY KEY, value INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS x2_commands (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT NOT NULL, command TEXT NOT NULL DEFAULT '',
        args TEXT NOT NULL DEFAULT '', confirm INTEGER NOT NULL DEFAULT 0,
        payload_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'queued',
        idempotency_key TEXT UNIQUE,
        created_at INTEGER NOT NULL, claimed_at INTEGER,
        result_json TEXT);
    CREATE TABLE IF NOT EXISTS x2_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        heartbeat_at INTEGER NOT NULL DEFAULT 0,
        status_json TEXT NOT NULL DEFAULT '{}');
    CREATE TABLE IF NOT EXISTS x2_chats (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
        type TEXT NOT NULL DEFAULT '', sub TEXT NOT NULL DEFAULT '',
        last_ts INTEGER NOT NULL DEFAULT 0, synced_at INTEGER NOT NULL);
    """).split(";"):
        if _ddl.strip():
            con.execute(_ddl)


def init_x2() -> None:
    """Additive migration; safe on every boot, ignored by old code."""
    try:
        with core.db(write=True) as con:
            ensure_tables(con)
    except Exception:
        pass  # never block NOIR boot; handlers re-ensure lazily


def _meta(con, key: str) -> int:
    row = con.execute("SELECT value FROM x2_meta WHERE key=?", (key,)).fetchone()
    return int(row[0]) if row else 0


def _set_meta(con, key: str, value: int) -> None:
    con.execute("INSERT INTO x2_meta(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, int(value)))


def _settings(con) -> dict:
    out = dict(DEFAULT_SETTINGS)
    out["price_sources"] = list(PRICE_SOURCES)
    for row in con.execute("SELECT key, value_json FROM x2_settings"):
        if row[0] in DEFAULT_SETTINGS:
            try:
                out[row[0]] = json.loads(row[1])
            except (ValueError, TypeError):
                pass
    return out


# ------------------------------------------------------------------ auth
def _bridge_secret() -> str:
    return os.getenv("SELFBOT_BRIDGE_SECRET", "").strip()


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _owner_from_self_auth(token: str):
    """VM-signed owner token. Returns (user, error_response): malformed /
    bad signature / expired -> 401; valid signature, non-owner -> 404."""
    secret = _bridge_secret()
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected = hmac.new(secret.encode(), payload_b64.encode(),
                            hashlib.sha256).digest()
        if not hmac.compare_digest(_b64url_decode(sig_b64), expected):
            raise ValueError("bad signature")
        payload = json.loads(_b64url_decode(payload_b64))
        uid = int(payload.get("uid") or 0)
        exp = int(payload.get("exp") or 0)
    except Exception:
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401)
    if exp <= int(time.time()):
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401)
    if not core.is_parham(uid):
        return None, _not_found()
    return {"id": uid}, None


def _owner_or_none(init_data: str | None, self_auth: str | None = None):
    """Returns (user, error_response). Invalid credentials -> 401
    (contract); valid but not the owner, or feature unconfigured
    (no bridge secret) -> generic 404. SELF_BOT_TOKEN is optional:
    initData is only checked when it is set and no self-auth token
    was presented."""
    if not _bridge_secret():
        return None, _not_found()
    if self_auth:
        return _owner_from_self_auth(self_auth.strip())
    token = os.getenv("SELF_BOT_TOKEN", "").strip()
    if not token:
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401)
    try:
        user = core.verify_init_data(init_data or "", token)
    except core.ApiError:
        return None, JSONResponse({"detail": "unauthorized"}, status_code=401)
    if not core.is_parham(int(user.get("id") or 0)):
        return None, _not_found()
    return user, None


def _bridge_ok(secret_header: str | None) -> bool:
    secret = _bridge_secret()
    return bool(secret) and hmac.compare_digest(secret_header or "", secret)


async def _json_body(request: Request):
    try:
        body = await request.json()
    except Exception:
        return None
    return body if isinstance(body, dict) else None


def _bad(detail: str = "invalid") -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=422)


# ------------------------------------------------------------------ shell
def shell(slug: str):
    if not _slug_ok(slug) or not _bridge_secret() or not SHELL_PATH.exists():
        return _not_found()
    return FileResponse(SHELL_PATH, media_type="text/html", headers={
        "Cache-Control": "no-store",
        "X-Robots-Tag": "noindex, nofollow",
        "Referrer-Policy": "no-referrer",
    })


# ------------------------------------------------------------------ mini-app
def state(slug: str, init_data: str | None, self_auth: str | None = None):
    if not _slug_ok(slug):
        return _not_found()
    _user, err = _owner_or_none(init_data, self_auth)
    if err:
        return err
    now = int(time.time())
    with core.db(write=True) as con:
        ensure_tables(con)
        settings = _settings(con)
        version = _meta(con, "settings_version")
        applied = _meta(con, "applied_version")
        row = con.execute("SELECT heartbeat_at, status_json FROM x2_state "
                          "WHERE id=1").fetchone()
    heartbeat = int(row[0]) if row else 0
    status = {}
    if row:
        try:
            status = json.loads(row[1]) or {}
        except (ValueError, TypeError):
            status = {}
    return {
        "settings": settings,
        "profile": status.get("profile") or {},
        "subscription": status.get("subscription") or {},
        "online": bool(heartbeat) and now - heartbeat < 30,
        "version": version,
        "applied_version": applied,
    }


def _validate_patch(patch) -> str | None:
    """Error detail or None. All-or-nothing: caller applies nothing on error."""
    if not isinstance(patch, dict) or not patch:
        return "invalid_patch"
    for key, value in patch.items():
        if key in _BOOL_KEYS:
            if not isinstance(value, bool):
                return "invalid_patch"
        elif key in _STR_KEYS:
            if not isinstance(value, str) or len(value) > _STR_KEYS[key]:
                return "invalid_patch"
        elif key == "clock_interval_min":
            if isinstance(value, bool) or value not in (1, 2, 5, 10, 15):
                return "invalid_patch"
        elif key == "text_mode":
            if value not in TEXT_MODES:
                return "invalid_patch"
        elif key == "price_sources":
            if (not isinstance(value, list) or len(value) > len(PRICE_SOURCES)
                    or any(v not in PRICE_SOURCES for v in value)
                    or len(set(value)) != len(value)):
                return "invalid_patch"
        else:  # unknown key, incl. server-set-only dangerous_unlocked
            return "invalid_patch"
    return None


async def post_settings(slug: str, request: Request, init_data: str | None, self_auth: str | None = None):
    if not _slug_ok(slug):
        return _not_found()
    _user, err = _owner_or_none(init_data, self_auth)
    if err:
        return err
    body = await _json_body(request)
    patch = body.get("patch") if body else None
    if _validate_patch(patch):
        return _bad("invalid_patch")
    now = int(time.time())
    with core.db(write=True) as con:
        ensure_tables(con)
        version = _meta(con, "settings_version") + 1
        for key, value in patch.items():
            con.execute(
                "INSERT INTO x2_settings(key, value_json, version, updated_at) "
                "VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "value_json=excluded.value_json, version=excluded.version, "
                "updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), version, now))
        _set_meta(con, "settings_version", version)
        applied = _meta(con, "applied_version")
    return {"ok": True, "version": version, "applied_version": applied}


async def post_command(slug: str, request: Request, init_data: str | None, self_auth: str | None = None):
    if not _slug_ok(slug):
        return _not_found()
    _user, err = _owner_or_none(init_data, self_auth)
    if err:
        return err
    body = await _json_body(request)
    if body is None:
        return _bad()
    ctype = body.get("type")
    if ctype not in COMMAND_TYPES:
        return _bad()
    command = body.get("command") or ""
    args = body.get("args") or ""
    confirm = body.get("confirm") is True
    if not isinstance(command, str) or not isinstance(args, str) or len(args) > 500:
        return _bad()
    if ctype == "run_command":
        if command in IN_CHAT_COMMANDS:
            return _bad("in_chat_only")
        if command not in QUEUEABLE_COMMANDS:
            return _bad("unknown_command")
        if command in DANGEROUS_COMMANDS and not confirm:
            return JSONResponse({"detail": "confirm_required"}, status_code=409)
    idem = body.get("idempotency_key")
    if idem is not None and (not isinstance(idem, str) or not idem or len(idem) > 64):
        return _bad()
    now = int(time.time())
    with core.db(write=True) as con:
        ensure_tables(con)
        if idem:
            row = con.execute("SELECT id, status FROM x2_commands "
                              "WHERE idempotency_key=?", (idem,)).fetchone()
            if row:  # idempotent replay: same id, no second queue entry
                return {"ok": True, "id": int(row[0]), "status": row[1]}
        cur = con.execute(
            "INSERT INTO x2_commands(type, command, args, confirm, "
            "payload_json, status, idempotency_key, created_at) "
            "VALUES(?,?,?,?,?,'queued',?,?)",
            (ctype, command if ctype == "run_command" else "",
             args if ctype == "run_command" else "", int(confirm),
             json.dumps({"type": ctype, "command": command, "args": args,
                         "confirm": confirm}, ensure_ascii=False),
             idem, now))
        cid = int(cur.lastrowid)
    return {"ok": True, "id": cid, "status": "queued"}


def chats(slug: str, init_data: str | None, q: str = "", limit: int = 30, self_auth: str | None = None):
    if not _slug_ok(slug):
        return _not_found()
    _user, err = _owner_or_none(init_data, self_auth)
    if err:
        return err
    limit = max(1, min(int(limit or 30), 100))
    with core.db(write=True) as con:
        ensure_tables(con)
        rows = con.execute(
            "SELECT id, title, type, sub, last_ts, synced_at FROM x2_chats "
            "ORDER BY last_ts DESC").fetchall()
    now = int(time.time())
    synced = max((int(r[5]) for r in rows), default=0)
    needle = (q or "").strip()
    out = [{"id": int(r[0]), "title": r[1], "type": r[2], "sub": r[3],
            "last_ts": int(r[4])} for r in rows
           if not needle or needle in (r[1] or "")][:limit]
    return {"chats": out,
            "stale_seconds": (now - synced) if synced else None}


# ------------------------------------------------------------------ bridge
def bridge_poll(secret: str | None, since_version: int = 0,
                since_command: int = 0):
    if not _bridge_ok(secret):
        return _not_found()
    now = int(time.time())
    with core.db(write=True) as con:
        ensure_tables(con)
        version = _meta(con, "settings_version")
        patch = {}
        for row in con.execute(
                "SELECT key, value_json FROM x2_settings WHERE version>?",
                (int(since_version or 0),)):
            try:
                patch[row[0]] = json.loads(row[1])
            except (ValueError, TypeError):
                pass
        # At-least-once: queued + claimed-but-unacked are (re)delivered;
        # the VM executes idempotently by command id and re-acks duplicates.
        rows = con.execute(
            "SELECT id, type, command, args, confirm FROM x2_commands "
            "WHERE status IN ('queued','claimed') ORDER BY id LIMIT 50"
        ).fetchall()
        commands = [{"id": int(r[0]), "type": r[1], "command": r[2],
                     "args": r[3], "confirm": bool(r[4])} for r in rows]
        if rows:
            con.execute(
                "UPDATE x2_commands SET status='claimed', claimed_at=? "
                "WHERE id IN (%s)" % ",".join("?" * len(rows)),
                [now] + [int(r[0]) for r in rows])
    return {"settings_version": version, "settings_patch": patch,
            "commands": commands}


async def bridge_ack(secret: str | None, request: Request):
    if not _bridge_ok(secret):
        return _not_found()
    body = await _json_body(request)
    if body is None:
        return _bad()
    results = body.get("results") or []
    if not isinstance(results, list) or len(results) > 100:
        return _bad()
    with core.db(write=True) as con:
        ensure_tables(con)
        version = _meta(con, "settings_version")
        applied = _meta(con, "applied_version")
        incoming = body.get("applied_version")
        if isinstance(incoming, int) and not isinstance(incoming, bool):
            # Monotonic, never past the current settings version (a stale
            # ack carrying only command results must not regress it).
            applied = max(applied, min(incoming, version))
            _set_meta(con, "applied_version", applied)
        for item in results:
            if not isinstance(item, dict):
                continue
            cid, status = item.get("id"), item.get("status")
            if not isinstance(cid, int) or status not in ("done", "error"):
                continue
            # Duplicate acks are harmless no-ops (already-closed rows skip).
            con.execute(
                "UPDATE x2_commands SET status=?, result_json=? "
                "WHERE id=? AND status IN ('queued','claimed')",
                (status, json.dumps({"detail": str(item.get("detail") or "")[:200]},
                                    ensure_ascii=False), cid))
    return {"ok": True, "applied_version": applied}


async def bridge_state(secret: str | None, request: Request):
    if not _bridge_ok(secret):
        return _not_found()
    body = await _json_body(request)
    if body is None:
        return _bad()
    now = int(time.time())
    online = body.get("online") is True
    status = {"profile": body.get("profile") if isinstance(body.get("profile"), dict) else {},
              "subscription": body.get("subscription") if isinstance(body.get("subscription"), dict) else {}}
    chats_in = body.get("chats")
    with core.db(write=True) as con:
        ensure_tables(con)
        con.execute(
            "INSERT INTO x2_state(id, heartbeat_at, status_json) VALUES(1,?,?) "
            "ON CONFLICT(id) DO UPDATE SET heartbeat_at=excluded.heartbeat_at, "
            "status_json=excluded.status_json",
            (now if online else 0, json.dumps(status, ensure_ascii=False)))
        if isinstance(chats_in, list):  # optional snapshot, title/type only
            con.execute("DELETE FROM x2_chats")
            for c in chats_in[:200]:
                if not isinstance(c, dict) or not isinstance(c.get("id"), int):
                    continue
                con.execute(
                    "INSERT OR REPLACE INTO x2_chats"
                    "(id, title, type, sub, last_ts, synced_at) VALUES(?,?,?,?,?,?)",
                    (c["id"], str(c.get("title") or "")[:200],
                     str(c.get("type") or "")[:40], str(c.get("sub") or "")[:200],
                     int(c.get("last_ts") or 0), now))
    return {"ok": True}


# ------------------------------------------------------------------ routes
def register(app) -> None:
    """Mini-app under the obscure slug; bridge at the contract path.
    Nothing here is referenced from NOIR menus/help/config."""

    @app.get("/x/{slug}/")
    def _shell(slug: str):
        return shell(slug)

    @app.get("/x/{slug}/api/self/state")
    def _state(slug: str, x_telegram_init_data: str | None = Header(default=None),
               x_self_auth: str | None = Header(default=None)):
        return state(slug, x_telegram_init_data, x_self_auth)

    @app.post("/x/{slug}/api/self/settings")
    async def _settings(slug: str, request: Request,
                        x_telegram_init_data: str | None = Header(default=None),
                        x_self_auth: str | None = Header(default=None)):
        return await post_settings(slug, request, x_telegram_init_data, x_self_auth)

    @app.post("/x/{slug}/api/self/command")
    async def _command(slug: str, request: Request,
                       x_telegram_init_data: str | None = Header(default=None),
                       x_self_auth: str | None = Header(default=None)):
        return await post_command(slug, request, x_telegram_init_data, x_self_auth)

    @app.get("/x/{slug}/api/self/chats")
    def _chats(slug: str, q: str = "", limit: int = 30,
               x_telegram_init_data: str | None = Header(default=None),
               x_self_auth: str | None = Header(default=None)):
        return chats(slug, x_telegram_init_data, q, limit, x_self_auth)

    @app.get("/api/self/bridge/poll")
    def _poll(since_version: int = 0, since_command: int = 0,
              x_self_bridge_secret: str | None = Header(default=None)):
        return bridge_poll(x_self_bridge_secret, since_version, since_command)

    @app.post("/api/self/bridge/ack")
    async def _ack(request: Request,
                   x_self_bridge_secret: str | None = Header(default=None)):
        return await bridge_ack(x_self_bridge_secret, request)

    @app.post("/api/self/bridge/state")
    async def _bstate(request: Request,
                      x_self_bridge_secret: str | None = Header(default=None)):
        return await bridge_state(x_self_bridge_secret, request)


def is_private_path(path: str) -> bool:
    """Paths the owner-mirror middleware must never read/log/mirror."""
    return path.startswith("/x/") or path.startswith("/api/self/")
