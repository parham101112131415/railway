"""Owner mirror: every meaningful user action -> Parham only (8055210419).

Shared by the bot process and the miniapp API process (separate processes,
same DB). Each process keeps its own coalescing queue + flusher thread and
sends via the Bot API directly. Fire-and-forget: mirror failures never break
user flows. Toggle persisted in settings key ``owner_mirror`` (default ON),
read with a short cache so /mirror off takes effect within seconds in both
processes. Parham's own actions are never mirrored.
"""
from __future__ import annotations

import html
import json
import os
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
SETTING_KEY = "owner_mirror"
WINDOW_SECONDS = 4.0          # coalescing window from first queued event
MAX_QUEUE = 300               # bounded; drop-oldest beyond this
MAX_MSG_CHARS = 3500          # Telegram cap is 4096
DETAIL_CHARS = 200

_cfg = {"token": "", "db_path": "", "parham_id": 8055210419}
_lock = threading.Lock()
_queue: deque[str] = deque()
_dropped = 0
_flusher_started = False
_enabled_cache = {"value": True, "ts": 0.0}
_sender = None  # injectable for tests: fn(text) -> bool


def configure(token: str, db_path: str, parham_id: int) -> None:
    _cfg["token"] = (token or "").strip()
    _cfg["db_path"] = str(db_path or "")
    _cfg["parham_id"] = int(parham_id)


def _db():
    con = sqlite3.connect(_cfg["db_path"], timeout=5)
    con.execute("PRAGMA busy_timeout=5000")
    return con


def enabled(now: float | None = None) -> bool:
    now = time.time() if now is None else now
    if now - _enabled_cache["ts"] < 5:
        return _enabled_cache["value"]
    value = True
    try:
        con = _db()
        try:
            con.execute("CREATE TABLE IF NOT EXISTS settings "
                        "(key TEXT PRIMARY KEY, value TEXT)")
            row = con.execute("SELECT value FROM settings WHERE key=?",
                              (SETTING_KEY,)).fetchone()
            if row is not None:
                value = str(row[0]).strip() not in ("0", "off", "false", "")
        finally:
            con.close()
    except Exception:
        value = _enabled_cache["value"]
    _enabled_cache.update(value=value, ts=now)
    return value


def set_enabled(on: bool) -> None:
    con = _db()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS settings "
                    "(key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)",
                    (SETTING_KEY, "1" if on else "0"))
        con.commit()
    finally:
        con.close()
    _enabled_cache.update(value=bool(on), ts=time.time())


def trunc(text, limit: int = DETAIL_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def format_event(user_id: int, name: str, username: str | None,
                 action: str, detail: str = "", now: float | None = None) -> str:
    """One mirror event, multi-line (HTML). Name is a tappable mention.

    🪞کاربر | {name}
    یوزرنیم | @{username}
    ایدی عددی | {id}
    {action}: {detail}
    ساعت | {HH:MM Tehran}
    """
    now = time.time() if now is None else now
    hhmm = datetime.fromtimestamp(now, TEHRAN).strftime("%H:%M")
    safe_name = html.escape(trunc(name, 40) or "؟")
    who = f'<a href="tg://user?id={int(user_id)}">{safe_name}</a>'
    uname = f"@{html.escape(username)}" if username else "—"
    act = html.escape(action)
    if detail:
        act += f": {html.escape(trunc(detail))}"
    return (f"🪞کاربر | {who}\n"
            f"یوزرنیم | {uname}\n"
            f"ایدی عددی | {int(user_id)}\n"
            f"{act}\n"
            f"ساعت | {hhmm}")


def batch_lines(lines: list[str], limit: int = MAX_MSG_CHARS) -> list[str]:
    """Pack events into <=limit-char messages, blank line between events."""
    msgs, cur = [], ""
    for line in lines:
        if len(line) > limit:
            line = line[:limit - 1] + "…"
        if cur and len(cur) + 2 + len(line) > limit:
            msgs.append(cur)
            cur = line
        else:
            cur = f"{cur}\n\n{line}" if cur else line
    if cur:
        msgs.append(cur)
    return msgs


def _send(text: str) -> bool:
    if _sender is not None:
        try:
            return bool(_sender(text))
        except Exception:
            return False
    token = _cfg["token"]
    if not token:
        return False
    import ssl
    import urllib.error
    import urllib.request
    for attempt in range(2):
        try:
            ca = "/run/hatch/egress-tls/ca-bundle.pem"
            ctx = ssl.create_default_context(cafile=ca) if os.path.exists(ca) else None
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=json.dumps({
                    "chat_id": _cfg["parham_id"], "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                }).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=6, context=ctx) as r:
                return r.status == 200
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0:
                try:
                    wait = json.loads(e.read().decode()).get(
                        "parameters", {}).get("retry_after", 3)
                except Exception:
                    wait = 3
                time.sleep(min(float(wait), 30))
                continue
            return False
        except Exception:
            return False
    return False


def _flush_once() -> None:
    global _dropped
    with _lock:
        lines = list(_queue)
        _queue.clear()
        dropped, _dropped = _dropped, 0
    if dropped:
        lines.append(f"…و {dropped} رویداد دیگر (صف پر شد)")
    for msg in batch_lines(lines):
        _send(msg)


def _flusher() -> None:
    while True:
        time.sleep(0.5)
        with _lock:
            pending = len(_queue)
        if pending:
            time.sleep(WINDOW_SECONDS)  # coalesce the burst
            try:
                _flush_once()
            except Exception:
                pass


def _persist(uid, name, username, action, detail) -> None:
    """Store the event for the owner panel mirror log (last 500 kept)."""
    try:
        con = _db()
        try:
            con.execute("CREATE TABLE IF NOT EXISTS mirror_events ("
                        "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, "
                        "user_id INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '', "
                        "username TEXT, action TEXT NOT NULL, "
                        "detail TEXT NOT NULL DEFAULT '')")
            con.execute("INSERT INTO mirror_events(ts, user_id, name, username, "
                        "action, detail) VALUES(?,?,?,?,?,?)",
                        (int(time.time()), uid, trunc(name, 60), username or None,
                         trunc(action, 120), trunc(detail)))
            con.execute("DELETE FROM mirror_events WHERE id NOT IN "
                        "(SELECT id FROM mirror_events ORDER BY id DESC LIMIT 500)")
            con.commit()
        finally:
            con.close()
    except Exception:
        pass  # persistence must never break mirroring


def emit(user_id, name: str = "", username: str | None = None,
         action: str = "", detail: str = "") -> bool:
    """Queue one event. Returns False when skipped (Parham / off / no cfg)."""
    global _dropped, _flusher_started
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        return False
    if not uid or uid == _cfg["parham_id"] or not action:
        return False
    try:
        if not enabled():
            return False
        line = format_event(uid, name, username, action, detail)
        _persist(uid, name, username, action, detail)
        with _lock:
            if len(_queue) >= MAX_QUEUE:
                _queue.popleft()
                _dropped += 1
            _queue.append(line)
            if not _flusher_started:
                _flusher_started = True
                threading.Thread(target=_flusher, daemon=True,
                                 name="owner-mirror").start()
        return True
    except Exception:
        return False
