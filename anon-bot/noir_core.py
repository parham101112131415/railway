"""NOIR Mini App core logic.

Pure Python + sqlite3 (no web framework), so it can be tested on its own.
`noir_api.py` is a thin FastAPI layer over the functions in this file.

Everything that touches money-like state (XP, coins, scores, purchases) happens
here, on the server. The web app only *reports* what happened in a game; the
server decides whether the report is plausible and how much it is worth.

Be honest about the limits: the games run on the player's phone, so a determined
cheater can still send made-up scores. The checks below (server-side timing,
score ceilings, one-shot sessions, daily caps) make cheating pointless rather
than impossible: the most anyone can earn is the daily cap.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")

# ---------------------------------------------------------------- settings

DB_PATH = Path(os.getenv("NOIR_DB_PATH", "bot.db"))

START_COINS = 65
DAILY_XP_CAP = int(os.getenv("NOIR_DAILY_XP_CAP", "30"))      # XP from arcade per day
DAILY_COIN_CAP = int(os.getenv("NOIR_DAILY_COIN_CAP", "300"))  # coins from arcade per day
XP_BY_STARS = (0, 1, 2, 4)
COINS_BY_STARS = (2, 8, 15, 25)
NEW_BEST_BONUS = 5
SESSION_MAX_AGE = 2 * 3600
START_LIMIT_PER_MIN = 20

# Same thresholds as the bot's own LEVELS so /level in the chat and the
# Mini App always agree.
LEVELS = [
    (0, "تازه‌وارد", "Newcomer"),
    (10, "آشنا", "Familiar"),
    (30, "فعال", "Active"),
    (75, "حرفه‌ای", "Pro"),
    (150, "کهنه‌کار", "Veteran"),
    (300, "افسانه", "Legend"),
]

# Per game:
#   min_s       fastest believable play time (seconds)
#   max_rate    highest believable score per second (after the first second)
#   slack       extra points allowed on top of rate * time
#   max_score   hard ceiling
#   stars       score needed for 1, 2 and 3 stars
GAMES = {
    "mines":    dict(min_s=4,  max_rate=600, slack=400, max_score=3200, stars=(200, 600, 1200)),
    "platform": dict(min_s=5,  max_rate=120, slack=400, max_score=4000, stars=(300, 900, 1800)),
    "ttt":      dict(min_s=4,  max_rate=200, slack=100, max_score=700,  stars=(100, 250, 450)),
    "reaction": dict(min_s=4,  max_rate=400, slack=200, max_score=1300, stars=(350, 650, 850)),
    "g2048":    dict(min_s=4,  max_rate=1500, slack=500, max_score=200000, stars=(1000, 3000, 8000)),
    "snake":    dict(min_s=3,  max_rate=100, slack=100, max_score=4000, stars=(50, 150, 300)),
    "memory":   dict(min_s=7,  max_rate=300, slack=300, max_score=2200, stars=(700, 1000, 1300)),
    "runner":   dict(min_s=3,  max_rate=90,  slack=100, max_score=20000, stars=(300, 800, 1600)),
    "mole":     dict(min_s=25, max_rate=60,  slack=100, max_score=1800, stars=(150, 350, 600)),
    "connect4": dict(min_s=5,  max_rate=300, slack=100, max_score=900,  stars=(50, 200, 400)),
    "typing":   dict(min_s=4,  max_rate=300, slack=100, max_score=1500, stars=(250, 450, 700)),
}

# category -> only one item of a category can be equipped at a time
ITEMS = {
    "aura-frame":   dict(price=30, cat="frame"),
    "gold-frame":   dict(price=80, cat="frame"),
    "violet-glow":  dict(price=45, cat="glow"),
    "ember-glow":   dict(price=45, cat="glow"),
    "dark-name":    dict(price=25, cat="name"),
    "gold-name":    dict(price=60, cat="name"),
    "theme-ember":  dict(price=90, cat="theme"),
    "theme-mint":   dict(price=90, cat="theme"),
    "theme-rose":   dict(price=90, cat="theme"),
}
CATEGORIES = ("frame", "glow", "name", "theme")
AVATAR_COUNT = 6

QUESTS = [
    dict(id="play3", goal=3, coins=20, xp=2),
    dict(id="variety", goal=2, coins=15, xp=1),
    dict(id="star2", goal=1, coins=30, xp=3),
]

DEFAULT_PLAYLIST = "https://open.spotify.com/playlist/0QH1QlBZLHWPYWZgCGAng4"


class ApiError(Exception):
    def __init__(self, status: int, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra or {}


def configure(db_path: str | os.PathLike) -> None:
    global DB_PATH
    DB_PATH = Path(db_path)


# ---------------------------------------------------------------- database

@contextmanager
def db(write: bool = False):
    """One connection per request. Writers take the lock up front (BEGIN
    IMMEDIATE) so two requests can never both spend the same coins."""
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=10000")
    try:
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.execute("COMMIT")
    except BaseException:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        con.close()


def _add_column(con, table: str, column: str, ddl: str) -> None:
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=10000")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, name TEXT, username TEXT,
            joined INTEGER, last_seen INTEGER, active INTEGER DEFAULT 1,
            last_auto INTEGER DEFAULT 0, xp INTEGER NOT NULL DEFAULT 0,
            lang TEXT DEFAULT 'fa', last_vac_ts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS blocked (user_id INTEGER PRIMARY KEY, until_ts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS links (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, url TEXT);

        CREATE TABLE IF NOT EXISTS noir_profiles (
            user_id INTEGER PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT '',
            avatar_id INTEGER NOT NULL DEFAULT 0,
            coins INTEGER NOT NULL DEFAULT 65,
            created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS noir_daily_claims (
            user_id INTEGER NOT NULL, claim_day TEXT NOT NULL,
            PRIMARY KEY(user_id, claim_day));
        CREATE TABLE IF NOT EXISTS noir_inventory (
            user_id INTEGER NOT NULL, item_id TEXT NOT NULL, purchased_at INTEGER NOT NULL,
            equipped INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(user_id, item_id));
        CREATE TABLE IF NOT EXISTS noir_sessions (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, game_id TEXT NOT NULL,
            started_at INTEGER NOT NULL, finished INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS noir_sessions_user ON noir_sessions(user_id, started_at);
        CREATE TABLE IF NOT EXISTS noir_scores (
            user_id INTEGER NOT NULL, game_id TEXT NOT NULL,
            best INTEGER NOT NULL DEFAULT 0, plays INTEGER NOT NULL DEFAULT 0,
            stars_best INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(user_id, game_id));
        CREATE INDEX IF NOT EXISTS noir_scores_board ON noir_scores(game_id, best DESC);
        CREATE TABLE IF NOT EXISTS noir_admin_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, admin_id INTEGER NOT NULL,
            target_id INTEGER NOT NULL, coins INTEGER NOT NULL, xp INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS noir_owner_flags (
            user_id INTEGER PRIMARY KEY,
            level_override INTEGER, streak_override INTEGER,
            crown INTEGER NOT NULL DEFAULT 0, invisible INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS noir_shadowban (
            user_id INTEGER PRIMARY KEY, by_id INTEGER, ts INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS noir_daily (
            user_id INTEGER NOT NULL, day TEXT NOT NULL,
            plays INTEGER NOT NULL DEFAULT 0, games TEXT NOT NULL DEFAULT '',
            best_stars INTEGER NOT NULL DEFAULT 0,
            xp_earned INTEGER NOT NULL DEFAULT 0, coins_earned INTEGER NOT NULL DEFAULT 0,
            claimed TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(user_id, day));
        """)
        _add_column(con, "noir_inventory", "equipped", "equipped INTEGER NOT NULL DEFAULT 0")
        _add_column(con, "users", "xp", "xp INTEGER NOT NULL DEFAULT 0")
        _add_column(con, "blocked", "blocked_by", "blocked_by INTEGER")
        _add_column(con, "blocked", "blocked_at", "blocked_at INTEGER NOT NULL DEFAULT 0")
        _add_column(con, "blocked", "reason", "reason TEXT NOT NULL DEFAULT ''")
        _revert_nima_self_grant(con)
    finally:
        con.close()


def _revert_nima_self_grant(con) -> None:
    """One-time revert (Parham's order 2026-12-12): Nima admin-granted
    himself 1000 coins + 10000 XP at 17:47 Tehran; take exactly that back,
    floored at 0. Settings-flag guarded inside one transaction, so it runs
    exactly once and never again on redeploy/restart."""
    con.execute("BEGIN IMMEDIATE")
    try:
        if con.execute("SELECT 1 FROM settings WHERE key='revert_nima_self_grant_20261212'").fetchone():
            con.execute("COMMIT")
            return
        applied_coins = applied_xp = 0
        row = con.execute(
            "SELECT COALESCE(p.coins, 0) AS coins, u.xp FROM users u "
            "LEFT JOIN noir_profiles p ON p.user_id=u.user_id WHERE u.user_id=8779230094").fetchone()
        if row:
            applied_coins = -min(1000, max(0, row["coins"]))
            applied_xp = -min(10000, max(0, row["xp"]))
            if applied_coins:
                con.execute("UPDATE noir_profiles SET coins=coins+? WHERE user_id=8779230094",
                            (applied_coins,))
            if applied_xp:
                con.execute("UPDATE users SET xp=xp+? WHERE user_id=8779230094", (applied_xp,))
            con.execute("INSERT INTO noir_admin_log(ts, admin_id, target_id, coins, xp) "
                        "VALUES(?,?,?,?,?)",
                        (int(time.time()), parham_id(), 8779230094, applied_coins, applied_xp))
        con.execute("INSERT INTO settings(key, value) VALUES('revert_nima_self_grant_20261212', ?)",
                    (f"coins={applied_coins},xp={applied_xp}",))
        con.execute("COMMIT")
    except BaseException:
        try:
            con.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def blocked_now(uid: int, now: float | None = None) -> bool:
    """True if uid is currently blocked (shared `blocked` table with the bot).
    Owners can never be blocked, even if a stray row exists. Expired timed
    blocks do not count."""
    uid = int(uid)
    if is_owner(uid):
        return False
    now = time.time() if now is None else now
    with db() as con:
        if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='blocked'").fetchone():
            return False
        row = con.execute("SELECT until_ts FROM blocked WHERE user_id=?", (uid,)).fetchone()
    return bool(row) and (not row["until_ts"] or row["until_ts"] > now)


def parham_id() -> int:
    try:
        return int(os.getenv("PARHAM_ID", "8055210419") or 8055210419)
    except ValueError:
        return 8055210419


def is_parham(uid) -> bool:
    return int(uid) == parham_id()


def owner_flags(con, uid: int) -> dict:
    """Parham-only panel flags (level/streak override, crown, invisibility)."""
    try:
        row = con.execute("SELECT * FROM noir_owner_flags WHERE user_id=?",
                          (int(uid),)).fetchone()
    except Exception:
        row = None
    if not row:
        return {"level_override": None, "streak_override": None,
                "crown": 0, "invisible": 0}
    return {"level_override": row["level_override"],
            "streak_override": row["streak_override"],
            "crown": int(row["crown"] or 0), "invisible": int(row["invisible"] or 0)}


def invisible_ids(con) -> set:
    try:
        return {r[0] for r in con.execute(
            "SELECT user_id FROM noir_owner_flags WHERE invisible=1")}
    except Exception:
        return set()


def maintenance_on(con=None) -> bool:
    """Maintenance mode: miniapp closed for everyone except Parham."""
    own = con is None
    if own:
        con = sqlite3.connect(DB_PATH, timeout=5)
    try:
        row = con.execute("SELECT value FROM settings WHERE key='maintenance_mode'").fetchone()
        return bool(row) and str(row[0]).strip() in ("1", "on", "true")
    except Exception:
        return False
    finally:
        if own:
            con.close()


# ---------------------------------------------------------------- telegram auth

def verify_init_data(init_data: str, bot_token: str, now: float | None = None,
                     max_age: int = 3600) -> dict:
    """Check Telegram's signature on Mini App launch data and return the user."""
    now = time.time() if now is None else now
    if not init_data or len(init_data) > 8192:
        raise ApiError(401, "اطلاعات ورود تلگرام پیدا نشد. مینی‌اپ رو از داخل ربات باز کن.")
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop("hash", None)
    if not received:
        raise ApiError(401, "اطلاعات ورود نامعتبره.")
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise ApiError(401, "امضای تلگرام تأیید نشد.")
    try:
        auth_date = int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user", "{}"))
    except (ValueError, json.JSONDecodeError):
        raise ApiError(401, "اطلاعات کاربر نامعتبره.")
    if not auth_date or now - auth_date > max_age or auth_date > now + 60:
        raise ApiError(401, "نشست منقضی شده. مینی‌اپ رو ببند و دوباره باز کن.")
    if not isinstance(user, dict) or not isinstance(user.get("id"), int) or user.get("is_bot"):
        raise ApiError(401, "کاربر پیدا نشد.")
    return user


# ---------------------------------------------------------------- helpers

def today(now: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if now is None else now, TEHRAN).date().isoformat()


def clean_name(raw: str) -> str:
    name = re.sub(r"[\u0000-\u001f\u007f​-‏‪-‮⁦-⁩]", "", raw or "")
    name = re.sub(r"\s+", " ", name).strip()
    return name[:20]


def level_info(xp: int, override: int | None = None) -> dict:
    idx = 0
    for i, (floor, _, _) in enumerate(LEVELS):
        if xp >= floor:
            idx = i
    floor, fa, en = LEVELS[idx]
    nxt = LEVELS[idx + 1][0] if idx + 1 < len(LEVELS) else None
    progress = 1.0 if nxt is None else (xp - floor) / (nxt - floor)
    out = {"index": idx + 1, "count": len(LEVELS), "title": fa, "title_en": en,
           "floor": floor, "next": nxt, "progress": round(progress, 4)}
    if override is not None:
        ov = max(1, int(override))
        out["index"] = ov
        if ov > len(LEVELS):
            out["title"] = "افسانه‌ی ابدی"
            out["title_en"] = "Eternal Legend"
            out["progress"] = 1.0
            out["next"] = None
        elif ov >= 1:
            out["title"], out["title_en"] = LEVELS[ov - 1][1], LEVELS[ov - 1][2]
    return out


def stars_for(game_id: str, score: int) -> int:
    t = GAMES[game_id]["stars"]
    return sum(1 for need in t if score >= need)


def is_blocked(con, uid: int) -> bool:
    if is_owner(uid):
        return False
    row = con.execute("SELECT until_ts FROM blocked WHERE user_id=?", (uid,)).fetchone()
    if not row:
        return False
    return not row["until_ts"] or row["until_ts"] > time.time()


def ensure_profile(con, user: dict, now: float | None = None) -> int:
    uid = int(user["id"])
    if is_blocked(con, uid):
        raise ApiError(403, "دسترسی شما به ربات محدود شده.")
    now = int(time.time() if now is None else now)
    name = clean_name(user.get("first_name") or "") or "NOIR"
    con.execute("INSERT OR IGNORE INTO noir_profiles(user_id, display_name, coins, created_at) VALUES(?,?,?,?)",
                (uid, name, START_COINS, now))
    # Make sure the bot also knows this person; never overwrite what the bot already stores.
    con.execute("INSERT OR IGNORE INTO users(user_id, name, username, joined, last_seen, active, xp) "
                "VALUES(?,?,?,?,?,1,0)", (uid, name, user.get("username") or "", now, now))
    return uid


def _daily_row(con, uid: int, day: str):
    con.execute("INSERT OR IGNORE INTO noir_daily(user_id, day) VALUES(?,?)", (uid, day))
    return con.execute("SELECT * FROM noir_daily WHERE user_id=? AND day=?", (uid, day)).fetchone()


def streak_info(con, uid: int, now: float | None = None) -> dict:
    day = today(now)
    rows = [r[0] for r in con.execute(
        "SELECT claim_day FROM noir_daily_claims WHERE user_id=? ORDER BY claim_day DESC LIMIT 60", (uid,))]
    have = set(rows)
    claimed_today = day in have
    cursor = datetime.fromisoformat(day).date()
    if not claimed_today:
        cursor -= timedelta(days=1)
    streak = 0
    while cursor.isoformat() in have:
        streak += 1
        cursor -= timedelta(days=1)
    ov = owner_flags(con, uid)["streak_override"]
    if ov is not None:
        streak = max(0, int(ov))
    nxt_streak = streak if claimed_today else streak + 1
    return {"streak": streak, "claimed_today": claimed_today,
            "next_coins": 20 + min(max(nxt_streak - 1, 0), 6) * 5}


def quest_state(row) -> list:
    games = [g for g in (row["games"] or "").split(",") if g]
    claimed = set(x for x in (row["claimed"] or "").split(",") if x)
    progress = {"play3": row["plays"], "variety": len(games), "star2": 1 if row["best_stars"] >= 2 else 0}
    out = []
    for q in QUESTS:
        p = min(progress[q["id"]], q["goal"])
        out.append({"id": q["id"], "progress": p, "goal": q["goal"], "coins": q["coins"], "xp": q["xp"],
                    "done": p >= q["goal"], "claimed": q["id"] in claimed})
    return out


def cosmetics(con, ids) -> dict:
    ids = list(set(ids))
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out: dict = {i: {} for i in ids}
    for r in con.execute(f"SELECT user_id, item_id FROM noir_inventory WHERE equipped=1 AND user_id IN ({marks})", ids):
        item = ITEMS.get(r["item_id"])
        if item:
            out[r["user_id"]][item["cat"]] = r["item_id"]
    try:
        for r in con.execute(
                f"SELECT user_id FROM noir_owner_flags WHERE crown=1 AND user_id IN ({marks})", ids):
            out[r["user_id"]]["crown"] = 1
    except Exception:
        pass
    return out


def snapshot(con, uid: int, now: float | None = None) -> dict:
    day = today(now)
    p = con.execute("SELECT * FROM noir_profiles WHERE user_id=?", (uid,)).fetchone()
    u = con.execute("SELECT xp FROM users WHERE user_id=?", (uid,)).fetchone()
    xp = int(u["xp"]) if u else 0
    inv = con.execute("SELECT item_id, equipped FROM noir_inventory WHERE user_id=?", (uid,)).fetchall()
    drow = _daily_row(con, uid, day)
    st = streak_info(con, uid, now)
    plays = con.execute("SELECT COALESCE(SUM(plays),0) AS n FROM noir_scores WHERE user_id=?", (uid,)).fetchone()["n"]
    best = {r["game_id"]: {"best": r["best"], "stars": r["stars_best"], "plays": r["plays"]}
            for r in con.execute("SELECT game_id, best, plays, stars_best FROM noir_scores WHERE user_id=?", (uid,))}
    flags = owner_flags(con, uid)
    return {
        "user_id": uid,
        "is_owner": is_owner(uid),
        "is_parham": is_parham(uid),
        "display_name": p["display_name"],
        "avatar_id": p["avatar_id"],
        "coins": p["coins"],
        "xp": xp,
        "level": level_info(xp, flags["level_override"]),
        "owned": [r["item_id"] for r in inv if r["item_id"] in ITEMS],
        "equipped": cosmetics(con, [uid]).get(uid, {}),
        "daily": st,
        "quests": quest_state(drow),
        "caps": {"xp_left": max(0, DAILY_XP_CAP - drow["xp_earned"]),
                 "coins_left": max(0, DAILY_COIN_CAP - drow["coins_earned"])},
        "plays": plays,
        "best": best,
    }


# ---------------------------------------------------------------- public config

def public_config() -> dict:
    return {
        "games": {g: {"stars": list(c["stars"])} for g, c in GAMES.items()},
        "items": {i: {"price": v["price"], "cat": v["cat"]} for i, v in ITEMS.items()},
        "quests": QUESTS,
        "avatars": AVATAR_COUNT,
        "levels": [{"floor": f, "title": fa, "title_en": en} for f, fa, en in LEVELS],
        "caps": {"xp": DAILY_XP_CAP, "coins": DAILY_COIN_CAP},
    }


# ---------------------------------------------------------------- actions

def me(user: dict, now: float | None = None) -> dict:
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        return snapshot(con, uid, now)


def update_profile(user: dict, display_name: str, avatar_id: int, now: float | None = None) -> dict:
    name = clean_name(display_name)
    if not name:
        raise ApiError(400, "اسم نمایشی نمی‌تونه خالی باشه.")
    if not 0 <= avatar_id < AVATAR_COUNT:
        raise ApiError(400, "آواتار نامعتبره.")
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        con.execute("UPDATE noir_profiles SET display_name=?, avatar_id=? WHERE user_id=?", (name, avatar_id, uid))
        return snapshot(con, uid, now)


def claim_daily(user: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    day = today(now)
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        before = streak_info(con, uid, now)
        if before["claimed_today"]:
            raise ApiError(409, "جایزه امروز رو قبلاً گرفتی. فردا برگرد.")
        coins = before["next_coins"]
        con.execute("INSERT INTO noir_daily_claims(user_id, claim_day) VALUES(?,?)", (uid, day))
        con.execute("UPDATE noir_profiles SET coins=coins+? WHERE user_id=?", (coins, uid))
        con.execute("UPDATE users SET xp=xp+1 WHERE user_id=?", (uid,))
        _daily_row(con, uid, day)
        con.execute("UPDATE noir_daily SET xp_earned=xp_earned+1 WHERE user_id=? AND day=?", (uid, day))
        snap = snapshot(con, uid, now)
        snap["reward"] = {"coins": coins, "xp": 1}
        return snap


def claim_quest(user: dict, quest_id: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    day = today(now)
    q = next((x for x in QUESTS if x["id"] == quest_id), None)
    if not q:
        raise ApiError(404, "این ماموریت وجود نداره.")
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        row = _daily_row(con, uid, day)
        state = next(s for s in quest_state(row) if s["id"] == quest_id)
        if state["claimed"]:
            raise ApiError(409, "جایزه این ماموریت رو گرفتی.")
        if not state["done"]:
            raise ApiError(400, "این ماموریت هنوز تموم نشده.")
        claimed = [x for x in (row["claimed"] or "").split(",") if x] + [quest_id]
        con.execute("UPDATE noir_daily SET claimed=? WHERE user_id=? AND day=?", (",".join(claimed), uid, day))
        con.execute("UPDATE noir_profiles SET coins=coins+? WHERE user_id=?", (q["coins"], uid))
        con.execute("UPDATE users SET xp=xp+? WHERE user_id=?", (q["xp"], uid))
        con.execute("UPDATE noir_daily SET xp_earned=xp_earned+? WHERE user_id=? AND day=?",
                    (q["xp"], uid, day))
        snap = snapshot(con, uid, now)
        snap["reward"] = {"coins": q["coins"], "xp": q["xp"]}
        return snap


def buy_item(user: dict, item_id: str, now: float | None = None) -> dict:
    item = ITEMS.get(item_id)
    if not item:
        raise ApiError(404, "این آیتم وجود نداره.")
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        if con.execute("SELECT 1 FROM noir_inventory WHERE user_id=? AND item_id=?", (uid, item_id)).fetchone():
            raise ApiError(409, "این آیتم رو داری.")
        cur = con.execute("UPDATE noir_profiles SET coins=coins-? WHERE user_id=? AND coins>=?",
                          (item["price"], uid, item["price"]))
        if cur.rowcount == 0:
            raise ApiError(400, "سکه‌ات کافی نیست.")
        # first item of a category is equipped right away
        has_equipped = [r for r in con.execute(
            "SELECT item_id FROM noir_inventory WHERE user_id=? AND equipped=1", (uid,))
            if ITEMS.get(r["item_id"], {}).get("cat") == item["cat"]]
        if item["cat"] == "theme":
            same = [i for i, v in ITEMS.items() if v["cat"] == "theme"]
            marks = ",".join("?" * len(same))
            con.execute(f"UPDATE noir_inventory SET equipped=0 WHERE user_id=? AND item_id IN ({marks})", (uid, *same))
        con.execute("INSERT INTO noir_inventory(user_id,item_id,purchased_at,equipped) VALUES(?,?,?,?)",
                    (uid, item_id, int(time.time() if now is None else now), 1 if item["cat"] == "theme" or not has_equipped else 0))
        return snapshot(con, uid, now)


def equip_item(user: dict, item_id: str, on: bool, now: float | None = None) -> dict:
    item = ITEMS.get(item_id)
    if not item:
        raise ApiError(404, "این آیتم وجود نداره.")
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        if not con.execute("SELECT 1 FROM noir_inventory WHERE user_id=? AND item_id=?", (uid, item_id)).fetchone():
            raise ApiError(403, "این آیتم رو نخریدی.")
        if on:
            same_cat = [i for i, v in ITEMS.items() if v["cat"] == item["cat"]]
            marks = ",".join("?" * len(same_cat))
            con.execute(f"UPDATE noir_inventory SET equipped=0 WHERE user_id=? AND item_id IN ({marks})",
                        (uid, *same_cat))
        con.execute("UPDATE noir_inventory SET equipped=? WHERE user_id=? AND item_id=?",
                    (1 if on else 0, uid, item_id))
        return snapshot(con, uid, now)


def start_game(user: dict, game_id: str, now: float | None = None) -> dict:
    if game_id not in GAMES:
        raise ApiError(404, "این بازی وجود نداره.")
    now = int(time.time() if now is None else now)
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        con.execute("DELETE FROM noir_sessions WHERE started_at < ?", (now - 86400,))
        recent = con.execute("SELECT COUNT(*) AS n FROM noir_sessions WHERE user_id=? AND started_at>=?",
                             (uid, now - 60)).fetchone()["n"]
        if recent >= START_LIMIT_PER_MIN:
            raise ApiError(429, "خیلی سریع بازی شروع می‌کنی. چند ثانیه صبر کن.")
        sid = secrets.token_urlsafe(16)
        con.execute("INSERT INTO noir_sessions(id,user_id,game_id,started_at) VALUES(?,?,?,?)",
                    (sid, uid, game_id, now))
        return {"session_id": sid}


def finish_game(user: dict, session_id: str, score, detail: dict | None = None,
                now: float | None = None) -> dict:
    now = time.time() if now is None else now
    day = today(now)
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
        raise ApiError(400, "امتیاز نامعتبره.")
    score = int(max(0, score))
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        s = con.execute("SELECT * FROM noir_sessions WHERE id=? AND user_id=?", (session_id, uid)).fetchone()
        if not s:
            raise ApiError(404, "این بازی ثبت نشده بود.")
        cur = con.execute("UPDATE noir_sessions SET finished=1 WHERE id=? AND finished=0", (session_id,))
        if cur.rowcount == 0:
            raise ApiError(409, "نتیجه این بازی قبلاً ثبت شده.")
        game_id = s["game_id"]
        cfg = GAMES[game_id]
        elapsed = max(0.0, now - s["started_at"])
        if elapsed > SESSION_MAX_AGE:
            raise ApiError(410, "این بازی خیلی وقت پیش شروع شده بود.")

        reason = None
        if score > cfg["max_score"]:
            reason = "score_too_high"
        elif elapsed < cfg["min_s"]:
            reason = "too_fast"
        elif score > cfg["max_rate"] * elapsed + cfg["slack"]:
            reason = "score_rate"
        # A legitimate instant loss (hit a mine, hit the wall) is not cheating:
        # keep it, but pay nothing for a result that earns no star.
        no_pay = reason in ("too_fast", "score_rate") and stars_for(game_id, score) == 0
        if no_pay:
            reason = None

        drow = _daily_row(con, uid, day)
        prev = con.execute("SELECT best, plays FROM noir_scores WHERE user_id=? AND game_id=?",
                           (uid, game_id)).fetchone()
        prev_best = prev["best"] if prev else 0

        result = {"accepted": reason is None, "reason": reason, "game_id": game_id, "score": score,
                  "stars": 0, "xp": 0, "coins": 0, "new_best": False, "best": prev_best,
                  "capped": False, "rank": None}

        if reason is None:
            stars = stars_for(game_id, score)
            new_best = score > prev_best
            if no_pay:
                # Instant loss: no payout, but the play still counts
                # (plays, daily plays/games, quest progress).
                con.execute("""INSERT INTO noir_scores(user_id,game_id,best,plays,stars_best,updated_at)
                               VALUES(?,?,?,?,?,?)
                               ON CONFLICT(user_id,game_id) DO UPDATE SET plays=plays+1""",
                            (uid, game_id, 0, 1, 0, int(now)))
                games = [g for g in (drow["games"] or "").split(",") if g]
                if game_id not in games:
                    games.append(game_id)
                con.execute("UPDATE noir_daily SET plays=plays+1, games=? WHERE user_id=? AND day=?",
                            (",".join(games), uid, day))
                result.update(stars=0, best=prev_best)
                result["profile"] = snapshot(con, uid, now)
                return result
            xp = min(XP_BY_STARS[stars], max(0, DAILY_XP_CAP - drow["xp_earned"]))
            coins = COINS_BY_STARS[stars] + (NEW_BEST_BONUS if new_best and prev_best > 0 and stars >= 1 else 0)
            coins = min(coins, max(0, DAILY_COIN_CAP - drow["coins_earned"]))
            result["capped"] = (xp < XP_BY_STARS[stars]) or (coins < COINS_BY_STARS[stars])
            result.update(stars=stars, xp=xp, coins=coins, new_best=new_best, best=max(prev_best, score))

            con.execute("""INSERT INTO noir_scores(user_id,game_id,best,plays,stars_best,updated_at)
                           VALUES(?,?,?,?,?,?)
                           ON CONFLICT(user_id,game_id) DO UPDATE SET
                             best=MAX(best, excluded.best), plays=plays+1,
                             stars_best=MAX(stars_best, excluded.stars_best),
                             updated_at=CASE WHEN excluded.best > best THEN excluded.updated_at ELSE updated_at END""",
                        (uid, game_id, score, 1, stars, int(now)))
            games = [g for g in (drow["games"] or "").split(",") if g]
            if game_id not in games:
                games.append(game_id)
            con.execute("""UPDATE noir_daily SET plays=plays+1, games=?, best_stars=MAX(best_stars,?),
                           xp_earned=xp_earned+?, coins_earned=coins_earned+? WHERE user_id=? AND day=?""",
                        (",".join(games), stars, xp, coins, uid, day))
            if xp:
                con.execute("UPDATE users SET xp=xp+? WHERE user_id=?", (xp, uid))
            if coins:
                con.execute("UPDATE noir_profiles SET coins=coins+? WHERE user_id=?", (coins, uid))
            result["rank"] = 1 + con.execute(
                "SELECT COUNT(*) AS n FROM noir_scores WHERE game_id=? AND best>?",
                (game_id, result["best"])).fetchone()["n"]

        result["profile"] = snapshot(con, uid, now)
        return result


def leaderboard(user: dict, board: str, limit: int = 20, now: float | None = None) -> dict:
    """board is a game id or "xp". Only people who opened the Mini App are listed."""
    if board != "xp" and board not in GAMES:
        raise ApiError(404, "این جدول وجود نداره.")
    limit = max(1, min(limit, 50))
    with db(write=True) as con:
        uid = ensure_profile(con, user, now)
        if board == "xp":
            rows = con.execute("""SELECT p.user_id, p.display_name, p.avatar_id, u.xp AS value
                                  FROM noir_profiles p JOIN users u ON u.user_id=p.user_id
                                  WHERE u.xp>0 ORDER BY u.xp DESC, p.created_at ASC LIMIT ?""", (limit + 10,)).fetchall()
            mine = con.execute("SELECT xp AS v FROM users WHERE user_id=?", (uid,)).fetchone()
            my_value = mine["v"] if mine else 0
            my_rank = (1 + con.execute("""SELECT COUNT(*) AS n FROM noir_profiles p JOIN users u ON u.user_id=p.user_id
                                         WHERE u.xp>?""", (my_value,)).fetchone()["n"]) if my_value else None
        else:
            rows = con.execute("""SELECT s.user_id, p.display_name, p.avatar_id, s.best AS value
                                  FROM noir_scores s JOIN noir_profiles p ON p.user_id=s.user_id
                                  WHERE s.game_id=? AND s.best>0 ORDER BY s.best DESC, s.updated_at ASC LIMIT ?""",
                               (board, limit + 10)).fetchall()
            mine = con.execute("SELECT best AS v FROM noir_scores WHERE user_id=? AND game_id=?",
                               (uid, board)).fetchone()
            my_value = mine["v"] if mine else 0
            my_rank = (1 + con.execute("SELECT COUNT(*) AS n FROM noir_scores WHERE game_id=? AND best>?",
                                       (board, my_value)).fetchone()["n"]) if my_value else None
        hidden = invisible_ids(con)
        rows = [r for r in rows if r["user_id"] not in hidden][:limit]
        if uid in hidden:
            my_rank = None
        look = cosmetics(con, [r["user_id"] for r in rows])
        entries = [{"rank": i + 1, "name": r["display_name"], "avatar_id": r["avatar_id"], "value": r["value"],
                    "me": r["user_id"] == uid, "equipped": look.get(r["user_id"], {})}
                   for i, r in enumerate(rows)]
        return {"board": board, "entries": entries, "me": {"rank": my_rank, "value": my_value}}


def hub(user: dict) -> dict:
    """Links the bot owner already manages from /panel, /set and /addlink."""
    with db(write=True) as con:
        ensure_profile(con, user)

        def setting(key: str) -> str:
            row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return (row["value"] if row else "") or ""

        links = [{"title": r["title"], "url": r["url"]}
                 for r in con.execute("SELECT title, url FROM links ORDER BY id LIMIT 30")
                 if str(r["url"]).startswith("https://")]
        return {"playlist": setting("playlist") or DEFAULT_PLAYLIST,
                "channel": setting("channel"), "links": links}


# ---------------------------------------------------------------- owner panel

MAX_GRANT_COINS = 1_000_000
MAX_GRANT_XP = 10_000


def owner_ids() -> set:
    """Both parham and nima are owners. OWNER_IDS (comma-separated) is the
    source of truth; OWNER_ID and PARHAM_ID are legacy fallbacks merged in.
    Panel-added admins live in the bot DB and are never owners here."""
    ids = set()
    for raw in (os.getenv("OWNER_IDS", ""), os.getenv("OWNER_ID", ""),
                os.getenv("PARHAM_ID", "")):
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                ids.add(int(part))
    return ids


def is_owner(uid: int) -> bool:
    return int(uid) in owner_ids()


def _require_owner(con, user: dict) -> int:
    uid = int(user["id"])
    if not is_owner(uid):
        raise ApiError(403, "این بخش فقط برای مالک ربات است.")
    ensure_profile(con, user)
    return uid


def _require_parham(con, user: dict) -> int:
    """Coin/XP granting is Parham-only (his standing order) — the other
    owner and panel admins get 403, same as regular users."""
    uid = int(user["id"])
    if not is_parham(uid):
        raise ApiError(403, "سکه و امتیاز دادن فقط مخصوص پرهامه.")
    ensure_profile(con, user)
    return uid


def _find_target(con, target: str):
    t = (target or "").strip().lstrip("@")
    if not t:
        raise ApiError(400, "کاربر مقصد رو مشخص کن.")
    if t.isdigit():
        row = con.execute("SELECT user_id, name, username FROM users WHERE user_id=?", (int(t),)).fetchone()
    else:
        row = con.execute("SELECT user_id, name, username FROM users WHERE LOWER(username)=LOWER(?)", (t,)).fetchone()
    if not row:
        raise ApiError(404, "این کاربر پیدا نشد. باید حداقل یک بار ربات رو استارت کرده باشه.")
    return row


def admin_users(user: dict, q: str = "", limit: int = 20) -> list:
    limit = max(1, min(limit, 50))
    q = (q or "").strip().lstrip("@")
    with db(write=True) as con:
        _require_owner(con, user)
        base = """SELECT u.user_id, u.name, u.username, u.xp, COALESCE(p.coins, 0) AS coins, COALESCE(p.display_name, '') AS display_name
                  FROM users u LEFT JOIN noir_profiles p ON p.user_id=u.user_id"""
        if q:
            esc = q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{esc}%"
            rows = con.execute(base + """ WHERE CAST(u.user_id AS TEXT)=? OR LOWER(u.username) LIKE ? ESCAPE '\\' OR LOWER(u.name) LIKE ? ESCAPE '\\'
                                          OR LOWER(p.display_name) LIKE ? ESCAPE '\\' ORDER BY u.last_seen DESC LIMIT ?""",
                               (q, like, like, like, limit)).fetchall()
        else:
            rows = con.execute(base + " ORDER BY u.last_seen DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["user_id"], "name": r["display_name"] or r["name"] or str(r["user_id"]),
                 "username": r["username"] or "", "xp": r["xp"], "coins": r["coins"]} for r in rows]


def admin_grant(user: dict, target: str, coins: int, xp: int, now: float | None = None) -> dict:
    """Give (or take, with negative numbers) coins and XP. Balances never go below zero."""
    for v in (coins, xp):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ApiError(400, "مقدار سکه و XP باید عدد صحیح باشه.")
    if coins == 0 and xp == 0:
        raise ApiError(400, "حداقل یکی از سکه یا XP رو پر کن.")
    if abs(coins) > MAX_GRANT_COINS or abs(xp) > MAX_GRANT_XP:
        raise ApiError(400, f"حداکثر {MAX_GRANT_COINS:,} سکه و {MAX_GRANT_XP:,} XP در هر بار.")
    now = int(time.time() if now is None else now)
    with db(write=True) as con:
        admin_id = _require_parham(con, user)
        row = _find_target(con, target)
        tid = row["user_id"]
        con.execute("INSERT OR IGNORE INTO noir_profiles(user_id, display_name, coins, created_at) VALUES(?,?,?,?)",
                    (tid, clean_name(row["name"] or "") or "NOIR", START_COINS, now))
        before = con.execute("SELECT p.coins, u.xp FROM noir_profiles p JOIN users u ON u.user_id=p.user_id WHERE p.user_id=?",
                             (tid,)).fetchone()
        new_coins = max(0, before["coins"] + coins)
        new_xp = max(0, before["xp"] + xp)
        con.execute("UPDATE noir_profiles SET coins=? WHERE user_id=?", (new_coins, tid))
        con.execute("UPDATE users SET xp=? WHERE user_id=?", (new_xp, tid))
        con.execute("INSERT INTO noir_admin_log(ts, admin_id, target_id, coins, xp) VALUES(?,?,?,?,?)",
                    (now, admin_id, tid, new_coins - before["coins"], new_xp - before["xp"]))
        return {"target": {"id": tid, "name": row["name"] or str(tid), "username": row["username"] or "",
                           "coins": new_coins, "xp": new_xp},
                "applied": {"coins": new_coins - before["coins"], "xp": new_xp - before["xp"]},
                "profile": snapshot(con, admin_id, now)}


def admin_log(user: dict, limit: int = 15) -> list:
    with db(write=True) as con:
        _require_owner(con, user)
        rows = con.execute("""SELECT l.ts, l.target_id, l.coins, l.xp, COALESCE(u.name, '') AS name
                              FROM noir_admin_log l LEFT JOIN users u ON u.user_id=l.target_id
                              ORDER BY l.id DESC LIMIT ?""", (max(1, min(limit, 50)),)).fetchall()
        return [{"ts": r["ts"], "target_id": r["target_id"], "name": r["name"], "coins": r["coins"], "xp": r["xp"]} for r in rows]


def send_telegram(bot_token: str, chat_id: int, text: str) -> bool:
    """Best-effort message from the bot. Never raises: a blocked bot must not break a grant."""
    import ssl
    import urllib.request
    try:
        _ca = "/run/hatch/egress-tls/ca-bundle.pem"
        _ctx = ssl.create_default_context(cafile=_ca) if os.path.exists(_ca) else None
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=6, context=_ctx) as r:
            return r.status == 200
    except Exception:
        return False
