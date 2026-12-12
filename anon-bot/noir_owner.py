"""Parham-only owner panel (miniapp) + broadcast for all owners.

Everything here is server-enforced: every action except broadcast requires
Parham himself (PARHAM_ID); Nima/admins/users get 403. Broadcast (feature 8)
is for ALL owners. Balances clamp to [0, MAX_BALANCE] — subtraction can never
go negative, addition caps at a JS-safe maximum.
"""
from __future__ import annotations

import json
import threading
import time

import noir_core as core

ApiError = core.ApiError
MAX_BALANCE = 9_000_000_000_000_000  # 9e15, safely below JS 2^53

_DDL = """
CREATE TABLE IF NOT EXISTS noir_owner_flags (
    user_id INTEGER PRIMARY KEY,
    level_override INTEGER, streak_override INTEGER,
    crown INTEGER NOT NULL DEFAULT 0, invisible INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_shadowban (
    user_id INTEGER PRIMARY KEY, by_id INTEGER, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_x_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, admin_id INTEGER NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS noir_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, ts INTEGER NOT NULL,
    kind TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', coins INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS mirror_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, user_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '', username TEXT, action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '');
"""


def _ddl(con) -> None:
    for stmt in _DDL.split(";"):
        if stmt.strip():
            con.execute(stmt)


def init_owner() -> None:
    with core.db(write=True) as con:
        _ddl(con)


def _require_parham(con, user: dict) -> int:
    uid = int(user["id"])
    if not core.is_parham(uid):
        raise ApiError(403, "این بخش فقط مخصوص پرهامه.")
    core.ensure_profile(con, user)
    return uid


def _require_owner(con, user: dict) -> int:
    uid = int(user["id"])
    if not core.is_owner(uid):
        raise ApiError(403, "این بخش فقط برای مالک‌های رباته.")
    core.ensure_profile(con, user)
    return uid


_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def parse_amount(value) -> int:
    """Signed integer from int or string (Persian digits ok), any size."""
    if isinstance(value, bool):
        raise ApiError(400, "عدد نامعتبره.")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    s = str(value or "").strip().translate(_FA_DIGITS).replace(",", "").replace("٬", "")
    if s.startswith("+"):
        s = s[1:]
    neg = s.startswith("-")
    digits = s[1:] if neg else s
    if not digits.isdigit() or len(digits) > 40:
        raise ApiError(400, "عدد نامعتبره.")
    return -int(digits) if neg else int(digits)


def _clamp(v: int) -> int:
    return max(0, min(MAX_BALANCE, int(v)))


def _audit(con, uid, action, detail, now):
    con.execute("INSERT INTO noir_x_log(ts, admin_id, action, detail) VALUES(?,?,?,?)",
                (int(now), uid, action, str(detail)[:500]))


def _balances(con, tid: int) -> dict:
    row = con.execute(
        "SELECT p.coins, u.xp FROM noir_profiles p JOIN users u ON u.user_id=p.user_id "
        "WHERE p.user_id=?", (tid,)).fetchone()
    return {"coins": int(row["coins"]), "xp": int(row["xp"])} if row else {"coins": 0, "xp": 0}


def _ensure_target(con, tid: int, now) -> None:
    row = con.execute("SELECT name FROM users WHERE user_id=?", (tid,)).fetchone()
    if not row:
        raise ApiError(404, "این کاربر پیدا نشد. باید حداقل یک بار ربات رو استارت کرده باشه.")
    con.execute("INSERT OR IGNORE INTO noir_profiles(user_id, display_name, coins, created_at) "
                "VALUES(?,?,?,?)", (tid, core.clean_name(row["name"] or "") or "NOIR",
                                    core.START_COINS, int(now)))


def _adjust(con, tid: int, kind: str, delta: int) -> dict:
    """Add/subtract coins or xp with floor 0 and cap MAX_BALANCE."""
    before = _balances(con, tid)
    new = _clamp(before[kind] + delta)
    if kind == "coins":
        con.execute("UPDATE noir_profiles SET coins=? WHERE user_id=?", (new, tid))
    else:
        con.execute("UPDATE users SET xp=? WHERE user_id=?", (new, tid))
    after = _balances(con, tid)
    return {"before": before, "after": after, "applied": after[kind] - before[kind]}


def _flags_row(con, uid: int) -> dict:
    _ddl(con)
    return core.owner_flags(con, uid)


def _set_flag(con, uid: int, **kw) -> dict:
    _ddl(con)
    con.execute("INSERT OR IGNORE INTO noir_owner_flags(user_id) VALUES(?)", (uid,))
    for k, v in kw.items():
        con.execute(f"UPDATE noir_owner_flags SET {k}=? WHERE user_id=?", (v, uid))
    return core.owner_flags(con, uid)


def _shadow_list(con) -> list:
    _ddl(con)
    return [{"user_id": r["user_id"], "name": r["name"] or "",
             "username": r["username"] or "", "ts": r["ts"]}
            for r in con.execute(
                "SELECT s.user_id, s.ts, u.name, u.username FROM noir_shadowban s "
                "LEFT JOIN users u ON u.user_id=s.user_id ORDER BY s.ts DESC")]


def _mirror_events(con, limit: int = 100) -> list:
    _ddl(con)
    return [{"ts": r["ts"], "user_id": r["user_id"], "name": r["name"],
             "username": r["username"] or "", "action": r["action"],
             "detail": r["detail"]}
            for r in con.execute(
                "SELECT * FROM mirror_events ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 500)),))]


def state(user: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = _require_parham(con, user)
        flags = _flags_row(con, uid)
        snap = core.snapshot(con, uid, now)
        return {
            "profile": snap,
            "flags": flags,
            "level": snap["level"],
            "streak": snap["daily"]["streak"],
            "maintenance": core.maintenance_on(con),
            "shadowbanned": _shadow_list(con),
            "mirror_events": _mirror_events(con, 100),
            "max_balance": MAX_BALANCE,
        }


def _target_id(body: dict) -> int:
    raw = body.get("target", body.get("user_id"))
    tid = parse_amount(raw)
    if tid <= 0:
        raise ApiError(400, "آیدی کاربر نامعتبره.")
    return tid


def _delta(body: dict) -> int:
    """Signed delta: explicit amount, or mode add/sub with absolute amount."""
    amount = parse_amount(body.get("amount", 0))
    mode = str(body.get("mode") or "").lower()
    if mode in ("sub", "subtract", "minus", "-"):
        return -abs(amount)
    if mode in ("add", "plus", "+"):
        return abs(amount)
    return amount


def _profile_view(con, tid: int, now) -> dict:
    row = con.execute("SELECT * FROM users WHERE user_id=?", (tid,)).fetchone()
    if not row:
        raise ApiError(404, "این کاربر پیدا نشد.")
    _ensure_target(con, tid, now)
    prof = con.execute("SELECT * FROM noir_profiles WHERE user_id=?", (tid,)).fetchone()
    flags = core.owner_flags(con, tid)
    items = [r["item_id"] for r in con.execute(
        "SELECT item_id FROM noir_inventory WHERE user_id=? ORDER BY purchased_at", (tid,))]
    history = []
    try:
        history = [{"ts": r["ts"], "kind": r["kind"], "detail": r["detail"],
                    "coins": r["coins"]} for r in con.execute(
            "SELECT ts, kind, detail, coins FROM noir_history WHERE user_id=? "
            "ORDER BY id DESC LIMIT 30", (tid,))]
    except Exception:
        pass
    wins = {}
    try:
        wins = {r["game"]: r["wins"] for r in con.execute(
            "SELECT game, wins FROM noir_wins WHERE user_id=?", (tid,))}
    except Exception:
        pass
    plays = con.execute("SELECT COALESCE(SUM(plays),0) AS n FROM noir_scores WHERE user_id=?",
                        (tid,)).fetchone()["n"]
    blocked = con.execute("SELECT until_ts FROM blocked WHERE user_id=?", (tid,)).fetchone()
    shadow = con.execute("SELECT 1 FROM noir_shadowban WHERE user_id=?", (tid,)).fetchone()
    return {
        "user_id": tid, "name": row["name"] or "", "username": row["username"] or "",
        "display_name": prof["display_name"] if prof else "",
        "coins": int(prof["coins"]) if prof else 0, "xp": int(row["xp"] or 0),
        "level": core.level_info(int(row["xp"] or 0), flags["level_override"]),
        "streak": core.streak_info(con, tid, now)["streak"],
        "items": items, "items_count": len(items), "history": history,
        "wins": wins, "wins_total": sum(wins.values()), "plays": int(plays),
        "blocked": bool(blocked) and (not blocked["until_ts"] or blocked["until_ts"] > now),
        "shadowbanned": bool(shadow),
        "joined": row["joined"], "last_seen": row["last_seen"],
    }


def action(user: dict, body: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    body = body or {}
    act = str(body.get("action") or "")
    with core.db(write=True) as con:
        _ddl(con)
        uid = _require_parham(con, user)
        out: dict = {}

        if act in ("adjust_self", "adjust_user"):
            kind = str(body.get("kind") or "")
            if kind not in ("coins", "xp"):
                raise ApiError(400, "نوع نامعتبره (سکه یا امتیاز).")
            delta = _delta(body)
            if delta == 0:
                raise ApiError(400, "عدد صفره؛ چیزی اعمال نمی‌شه.")
            tid = uid if act == "adjust_self" else _target_id(body)
            _ensure_target(con, tid, now)
            out.update(_adjust(con, tid, kind, delta))
            out["target_id"] = tid
            out["kind"] = kind
            _audit(con, uid, act, f"{kind} {delta:+} -> {tid} = {out['after'][kind]}", now)
        elif act == "set_level":
            level = parse_amount(body.get("level"))
            if level < 1 or level > 10**12:
                raise ApiError(400, "لول باید حداقل ۱ باشه.")
            out["flags"] = _set_flag(con, uid, level_override=level)
            _audit(con, uid, act, f"level={level}", now)
        elif act == "set_streak":
            streak = parse_amount(body.get("streak"))
            if streak < 0 or streak > 10**9:
                raise ApiError(400, "استریک نامعتبره.")
            out["flags"] = _set_flag(con, uid, streak_override=streak)
            _audit(con, uid, act, f"streak={streak}", now)
        elif act == "reset_daily":
            day = core.today(now)
            con.execute("DELETE FROM noir_wheel WHERE user_id=? AND day=?", (uid, day))
            con.execute("DELETE FROM noir_daily_claims WHERE user_id=? AND claim_day=?",
                        (uid, day))
            con.execute("UPDATE noir_daily SET claimed='', xp_earned=0, coins_earned=0 "
                        "WHERE user_id=? AND day=?", (uid, day))
            out["reset"] = True
            _audit(con, uid, act, day, now)
        elif act == "crown":
            on = 1 if body.get("on") else 0
            out["flags"] = _set_flag(con, uid, crown=on)
            _audit(con, uid, act, f"on={on}", now)
        elif act == "invisible":
            on = 1 if body.get("on") else 0
            out["flags"] = _set_flag(con, uid, invisible=on)
            _audit(con, uid, act, f"on={on}", now)
        elif act == "shadowban":
            tid = _target_id(body)
            if core.is_owner(tid):
                raise ApiError(400, "مالک ربات رو نمی‌شه شدوبن کرد.")
            on = bool(body.get("on", True))
            if on:
                con.execute("INSERT OR REPLACE INTO noir_shadowban(user_id, by_id, ts) "
                            "VALUES(?,?,?)", (tid, uid, int(now)))
            else:
                con.execute("DELETE FROM noir_shadowban WHERE user_id=?", (tid,))
            out["shadowbanned"] = _shadow_list(con)
            _audit(con, uid, act, f"{tid} on={int(on)}", now)
        elif act == "maintenance":
            on = bool(body.get("on"))
            con.execute("INSERT INTO settings(key, value) VALUES('maintenance_mode',?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ("1" if on else "0",))
            out["maintenance"] = on
            _audit(con, uid, act, f"on={int(on)}", now)
        elif act == "profile_view":
            out["view"] = _profile_view(con, _target_id(body), now)
        elif act == "mirror_log":
            out["mirror_events"] = _mirror_events(con, 100)
        else:
            raise ApiError(400, "عملیات نامعتبره.")

        out["profile"] = core.snapshot(con, uid, now)
        out["flags"] = _flags_row(con, uid)
        out["maintenance"] = core.maintenance_on(con)
        return out


# ---------------------------------------------------------------- broadcast
# Feature 8: ALL owners (Parham + Nima). Background thread, rate-limited,
# progress pollable. Sender injectable for tests.

_broadcast_job: dict = {"running": False, "total": 0, "sent": 0, "failed": 0,
                        "blocked": 0, "done": False, "by": None, "ts": 0}
_broadcast_lock = threading.Lock()
_sender = None  # fn(bot_token, chat_id, text) -> bool | dict(ok, category, retry_after)
BROADCAST_WORKERS = 25  # concurrent sends; Telegram bulk limit ~30 msg/s


def broadcast_status(user: dict) -> dict:
    with core.db(write=True) as con:
        _ddl(con)
        _require_owner(con, user)
    with _broadcast_lock:
        return dict(_broadcast_job)


def _send_detailed(bot_token: str, chat_id: int, text: str) -> dict:
    """One Bot API send with error classification. Never raises."""
    import os
    import ssl
    import urllib.error
    import urllib.request
    try:
        _ca = "/run/hatch/egress-tls/ca-bundle.pem"
        _ctx = ssl.create_default_context(cafile=_ca) if os.path.exists(_ca) else None
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10, context=_ctx) as r:
            return {"ok": r.status == 200, "category": "sent" if r.status == 200 else "error"}
    except urllib.error.HTTPError as e:
        desc, retry = "", None
        try:
            body = json.loads(e.read().decode() or "{}")
            desc = str(body.get("description") or "")
            retry = (body.get("parameters") or {}).get("retry_after")
        except Exception:
            pass
        low = desc.lower()
        if e.code == 429:
            return {"ok": False, "category": "rate", "retry_after": retry}
        if e.code == 403 or any(k in low for k in
                                ("blocked", "deactivated", "chat not found", "user is deactivated")):
            return {"ok": False, "category": "blocked"}
        return {"ok": False, "category": "error"}
    except Exception:
        return {"ok": False, "category": "error"}


def _send_one(bot_token: str, tid: int, text: str) -> str:
    """Returns 'sent' | 'blocked' | 'failed'. One retry on 429."""
    send = _sender or _send_detailed
    for attempt in (0, 1):
        try:
            r = send(bot_token, tid, text)
        except Exception:
            return "failed"
        if isinstance(r, dict):
            if r.get("ok"):
                return "sent"
            cat = r.get("category") or "error"
            if cat == "rate" and attempt == 0:
                wait = r.get("retry_after")
                time.sleep(min(max(float(wait or 1), 0.2), 30))
                continue
            return "blocked" if cat == "blocked" else "failed"
        return "sent" if r else "failed"
    return "failed"


def _broadcast_run(bot_token: str, text: str, targets: list[int], delay: float = 0) -> None:
    """All recipients concurrently (pool of BROADCAST_WORKERS), not one-by-one."""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=BROADCAST_WORKERS,
                            thread_name_prefix="noir-bc") as pool:
        futures = [pool.submit(_send_one, bot_token, tid, text) for tid in targets]
        for fut in as_completed(futures):
            try:
                cat = fut.result()
            except Exception:
                cat = "failed"
            with _broadcast_lock:
                _broadcast_job[cat] += 1
    with _broadcast_lock:
        _broadcast_job.update(running=False, done=True)


def broadcast(user: dict, text: str, bot_token: str,
              now: float | None = None, delay: float = 0) -> dict:
    now = time.time() if now is None else now
    text = str(text or "").strip()
    if not text:
        raise ApiError(400, "متن پیام همگانی خالیه.")
    if len(text) > 4000:
        raise ApiError(400, "متن پیام همگانی خیلی طولانیه (حداکثر ۴۰۰۰ حرف).")
    with core.db(write=True) as con:
        _ddl(con)
        uid = _require_owner(con, user)
        targets = [r[0] for r in con.execute(
            "SELECT user_id FROM users WHERE user_id != ? ORDER BY user_id", (uid,))]
        _audit(con, uid, "broadcast", f"to {len(targets)} users: {text[:200]}", now)
    with _broadcast_lock:
        if _broadcast_job["running"]:
            raise ApiError(409, "یه پیام همگانی در حال ارساله؛ صبر کن تموم بشه.")
        _broadcast_job.update(running=True, total=len(targets), sent=0, failed=0, blocked=0,
                              done=False, by=uid, ts=int(now))
    threading.Thread(target=_broadcast_run, args=(bot_token, text, targets, delay),
                     daemon=True, name="noir-broadcast").start()
    return {"started": True, "total": len(targets)}
