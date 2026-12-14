"""NOIR Mini App economy / admin layer (shop catalog, gifts, wheel, auction...).

Sits on top of noir_core: same DB, same profiles/inventory. All money moves
happen inside core.db(write=True) transactions. Call init_extra() once at
startup (after core.init_db()); every public function also creates its tables
if missing, so a forgotten init only loses the one-time seeds.

Admins are shared with the bot: role_of() treats ids in the bot's settings
key 'admins' (comma-separated, owners excluded) as admins, and
admin_add/admin_del update BOTH noir_x_admins and that settings key so the
bot panel and the Mini App always agree.
"""
from __future__ import annotations

import json
import math
import random
import secrets
import time
from datetime import datetime, timedelta

import noir_catalog
import noir_core as core

ApiError = core.ApiError

LANGS = ["fa", "en", "ar", "tr", "ru", "de", "fr", "es", "it", "pt",
         "hi", "zh", "ja", "ko", "ur", "ps", "ku", "az", "uz", "kk"]
RARITIES = ("common", "rare", "epic", "legendary")
WHEEL_PRIZES = [10, 25, 50, 5, 100, 15, 40, 200]
WHEEL_WEIGHTS = [25, 20, 12, 25, 5, 18, 8, 1]  # 200 is rare
MYSTERY_BOXES = {"box-mystery": (20, 200), "box-golden": (100, 500)}
REFERRAL_COINS = 50
_ORIGINAL_IDS = frozenset(core.ITEMS)  # the 9 pre-catalog items; core price wins

ACHIEVEMENTS = [
    dict(id="first_buy", name="اولین خرید", desc="اولین آیتمت رو بخر", goal=1, reward=20),
    dict(id="buy10", name="خریدار حرفه‌ای", desc="۱۰ آیتم بخر", goal=10, reward=50),
    dict(id="profile_pic", name="چهره‌ی تازه", desc="یه عکس پروفایل بخر", goal=1, reward=20),
    dict(id="collector", name="کلکسیونر", desc="از ۵ دسته‌ی مختلف آیتم داشته باش", goal=5, reward=60),
    dict(id="rich", name="پولدار", desc="۱۰۰۰ سکه داشته باش", goal=1000, reward=100),
    dict(id="streak3", name="سه روز پشت سر هم", desc="استریک ۳ روزه بگیر", goal=3, reward=30),
    dict(id="streak7", name="یک هفته‌ی کامل", desc="استریک ۷ روزه بگیر", goal=7, reward=80),
    dict(id="plays10", name="بازیکن", desc="۱۰ بازی انجام بده", goal=10, reward=30),
    dict(id="plays50", name="گیمر واقعی", desc="۵۰ بازی انجام بده", goal=50, reward=80),
    dict(id="win1", name="اولین برد", desc="یه بازی رقابتی رو ببر", goal=1, reward=30),
    dict(id="gift1", name="دست‌ودلباز", desc="یه هدیه به کسی بده", goal=1, reward=30),
    dict(id="wheel1", name="چرخ شانس", desc="یه بار چرخ شانس رو بچرخون", goal=1, reward=20),
]

_DDL = """
CREATE TABLE IF NOT EXISTS noir_prefs (
    user_id INTEGER PRIMARY KEY, lang TEXT NOT NULL DEFAULT 'fa',
    mode TEXT NOT NULL DEFAULT 'dark');
CREATE TABLE IF NOT EXISTS noir_favorites (
    user_id INTEGER NOT NULL, item_id TEXT NOT NULL, PRIMARY KEY(user_id, item_id));
CREATE TABLE IF NOT EXISTS noir_cart (
    user_id INTEGER NOT NULL, item_id TEXT NOT NULL, PRIMARY KEY(user_id, item_id));
CREATE TABLE IF NOT EXISTS noir_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, ts INTEGER NOT NULL,
    kind TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', coins INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_gift_codes (
    code TEXT PRIMARY KEY, coins INTEGER NOT NULL DEFAULT 0, item_id TEXT,
    uses_left INTEGER NOT NULL DEFAULT 1, created_by INTEGER, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_gift_redeemed (
    code TEXT NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(code, user_id));
CREATE TABLE IF NOT EXISTS noir_gift_code_items (
    code TEXT NOT NULL, item_id TEXT NOT NULL, PRIMARY KEY(code, item_id));
CREATE TABLE IF NOT EXISTS noir_limited (
    item_id TEXT PRIMARY KEY, stock INTEGER NOT NULL DEFAULT 0, ends_at INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_limited_bought (
    item_id TEXT NOT NULL, user_id INTEGER NOT NULL, ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(item_id, user_id));
CREATE TABLE IF NOT EXISTS noir_auction (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL, ends_at INTEGER NOT NULL,
    high_bid INTEGER NOT NULL DEFAULT 0, high_user INTEGER, settled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_achievements (
    user_id INTEGER NOT NULL, ach_id TEXT NOT NULL, ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, ach_id));
CREATE TABLE IF NOT EXISTS noir_referrals (
    user_id INTEGER PRIMARY KEY, ref_by INTEGER NOT NULL, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_wheel (
    user_id INTEGER NOT NULL, day TEXT NOT NULL, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS noir_x_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS noir_x_admins (
    user_id INTEGER PRIMARY KEY, added_by INTEGER, ts INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS noir_wins (
    user_id INTEGER NOT NULL, game TEXT NOT NULL, wins INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(user_id, game));
CREATE TABLE IF NOT EXISTS blocked (
    user_id INTEGER PRIMARY KEY, until_ts INTEGER NOT NULL DEFAULT 0,
    blocked_by INTEGER, blocked_at INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS noir_x_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, admin_id INTEGER NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS noir_user_activity (
    user_id INTEGER PRIMARY KEY,
    last_visit_ts INTEGER NOT NULL DEFAULT 0,
    last_action TEXT NOT NULL DEFAULT '',
    last_action_ts INTEGER NOT NULL DEFAULT 0);
"""


def _ddl(con) -> None:
    # executescript() would implicitly COMMIT the caller's transaction, so
    # run the statements one by one inside it.
    for stmt in _DDL.split(";"):
        if stmt.strip():
            con.execute(stmt)
    # older DBs: blocked predates these columns (shared with the bot)
    gcols = [r[1] for r in con.execute("PRAGMA table_info(noir_gift_codes)")]
    for col, ddl in (("xp", "xp INTEGER NOT NULL DEFAULT 0"),
                     ("max_uses", "max_uses INTEGER NOT NULL DEFAULT 0"),
                     ("expires_at", "expires_at INTEGER NOT NULL DEFAULT 0"),
                     ("active", "active INTEGER NOT NULL DEFAULT 1")):
        if col not in gcols:
            con.execute(f"ALTER TABLE noir_gift_codes ADD COLUMN {ddl}")
    con.execute("UPDATE noir_gift_codes SET max_uses=uses_left + "
                "(SELECT COUNT(*) FROM noir_gift_redeemed r WHERE r.code=noir_gift_codes.code) "
                "WHERE max_uses=0")
    cols = [r[1] for r in con.execute("PRAGMA table_info(blocked)")]
    for col, ddl in (("blocked_by", "blocked_by INTEGER"),
                     ("blocked_at", "blocked_at INTEGER NOT NULL DEFAULT 0"),
                     ("reason", "reason TEXT NOT NULL DEFAULT ''")):
        if col not in cols:
            con.execute(f"ALTER TABLE blocked ADD COLUMN {ddl}")


def _gift_code_items(con, row) -> list:
    """All item ids in a gift code: new multi-item table first, falling back
    to the legacy single item_id column (old codes / rollback)."""
    ids = [r["item_id"] for r in con.execute(
        "SELECT item_id FROM noir_gift_code_items WHERE code=? ORDER BY rowid",
        (row["code"],))]
    if not ids and row["item_id"]:
        ids = [row["item_id"]]
    return ids


# ---------------------------------------------------------------- catalog

def register_catalog() -> None:
    """Merge the shop catalog into core.ITEMS (original 9 prices untouched)
    and extend core.CATEGORIES with the new categories."""
    for it in noir_catalog.CATALOG:
        if it["id"] not in core.ITEMS:
            core.ITEMS[it["id"]] = dict(price=it["price"], cat=it["cat"])
    cats = list(core.CATEGORIES)
    for it in noir_catalog.CATALOG:
        if it["cat"] not in cats:
            cats.append(it["cat"])
    core.CATEGORIES = tuple(cats)


def _setting(con, key, default=None):
    row = con.execute("SELECT value FROM noir_x_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _set_setting(con, key, value) -> None:
    con.execute("INSERT INTO noir_x_settings(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def _custom_items(con) -> list:
    try:
        items = json.loads(_setting(con, "custom_items", "[]") or "[]")
    except json.JSONDecodeError:
        return []
    return items if isinstance(items, list) else []


def _catalog(con) -> dict:
    """id -> item dict (catalog + admin custom items). Also keeps custom
    items registered in core.ITEMS so snapshot/equip see them."""
    out = {it["id"]: dict(it) for it in noir_catalog.CATALOG}
    for it in _custom_items(con):
        if isinstance(it, dict) and it.get("id"):
            out[it["id"]] = it
            core.ITEMS[it["id"]] = dict(price=it["price"], cat=it["cat"])
    return out


def _deal(con, catalog: dict, now: float):
    """Deterministic daily deal: same item all Tehran day, never a boost."""
    pct_raw = _setting(con, "deal_pct", "30")
    try:
        pct = max(0, min(90, int(pct_raw)))
    except (TypeError, ValueError):
        pct = 30
    candidates = [it for it in catalog.values() if it["cat"] != "boost"]
    if not candidates:
        return None, pct
    day = datetime.fromtimestamp(now, core.TEHRAN).date()
    return candidates[day.toordinal() % len(candidates)]["id"], pct


def _prices(con, item: dict, deal_id, deal_pct: int):
    """(effective, base). Base = admin override or catalog price (core price
    wins for the original 9). Deal item gets deal_pct off, rounded like JS."""
    override = _setting(con, f"price:{item['id']}")
    if override is not None:
        try:
            base = int(override)
        except ValueError:
            base = item["price"]
    elif item["id"] in _ORIGINAL_IDS:
        base = core.ITEMS[item["id"]]["price"]
    else:
        base = item["price"]
    if item["id"] == deal_id and item["cat"] != "boost":
        return math.floor(base * (100 - deal_pct) / 100 + 0.5), base
    return base, base


def _is_hidden(con, item_id: str) -> bool:
    return _setting(con, f"hidden:{item_id}") == "1"


# ---------------------------------------------------------------- roles

def _bot_admins(con) -> set:
    """Admins from the bot's own settings table (key 'admins', comma ids)."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
        return set()
    row = con.execute("SELECT value FROM settings WHERE key='admins'").fetchone()
    ids = set()
    for part in ((row["value"] if row else "") or "").split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids - core.owner_ids()


def _all_admins(con) -> set:
    ids = {r["user_id"] for r in con.execute("SELECT user_id FROM noir_x_admins")}
    return (ids | _bot_admins(con)) - core.owner_ids()


def role_of(con, uid: int) -> str:
    if core.is_owner(uid):
        return "owner"
    return "admin" if int(uid) in _all_admins(con) else "user"


def _require_admin(con, user: dict) -> int:
    uid = core.ensure_profile(con, user)
    if role_of(con, uid) == "user":
        raise ApiError(403, "این بخش فقط برای ادمین‌هاست.")
    return uid


# Bot-side actions that must never be reported as a mini-app action.
_BOT_ACTIONS = (
    "دستور زد", "پیام فرستاد", "دکمه‌ی منو زد", "کاربر جدید وارد ربات شد",
    "عکس فرستاد", "ویدیو فرستاد", "ویس فرستاد", "فایل صوتی فرستاد",
    "فایل فرستاد", "استیکر فرستاد", "گیف فرستاد", "ویدیومسیج فرستاد",
    "لوکیشن فرستاد", "مخاطب فرستاد", "نظرسنجی ساخت",
)


def track_activity(uid: int, action: str = "", detail: str = "",
                   visit: bool = False, now: float | None = None) -> None:
    """Record a user's last mini-app visit / last mini-app action.

    Additive table only; never raises into the request path. A visit only
    moves last_visit_ts (opening is shown from that), a real action moves
    last_action. Called by the API middleware for mini-app traffic only.
    """
    try:
        uid = int(uid or 0)
        if not uid:
            return
        ts = int(time.time() if now is None else now)
        text = (str(action or "").strip()
                + ((" — " + str(detail).strip()) if str(detail or "").strip() else ""))[:200]
        with core.db(write=True) as con:
            _ddl(con)
            con.execute(
                "INSERT INTO noir_user_activity(user_id, last_visit_ts, last_action, last_action_ts) "
                "VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "last_visit_ts=MAX(last_visit_ts, excluded.last_visit_ts), "
                "last_action=CASE WHEN excluded.last_action<>'' THEN excluded.last_action "
                "ELSE last_action END, "
                "last_action_ts=CASE WHEN excluded.last_action<>'' THEN excluded.last_action_ts "
                "ELSE last_action_ts END",
                (uid, ts if visit else 0, text if not visit else "",
                 ts if (text and not visit) else 0))
    except Exception:
        pass  # activity tracking must never break the API


def admin_users_list(user: dict, now: float | None = None) -> dict:
    """Owner+admin only: every mini-app user with join time, last visit,
    last mini-app action, coins and XP; plus the same list sorted by
    coins descending for the coins_total row.

    Last visit/action come from noir_user_activity (tracked from now on);
    for users from before that table existed, fall back to their latest
    stored mini-app event. No record at all -> nulls, shown as «—»."""
    with core.db(write=True) as con:
        _ddl(con)
        _require_admin(con, user)
        rows = con.execute(
            "SELECT p.user_id, p.display_name, p.coins, p.created_at, "
            "u.name, u.username, u.joined, COALESCE(u.xp, 0) AS xp, "
            "a.last_visit_ts, a.last_action, a.last_action_ts "
            "FROM noir_profiles p "
            "LEFT JOIN users u ON u.user_id=p.user_id "
            "LEFT JOIN noir_user_activity a ON a.user_id=p.user_id").fetchall()
        fallback = {}
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                       "AND name='mirror_events'").fetchone():
            marks = ",".join("?" * len(_BOT_ACTIONS))
            for r in con.execute(
                    "SELECT user_id, ts, action, detail FROM mirror_events "
                    f"WHERE action NOT IN ({marks}) AND action NOT LIKE '%(ناموفق)' "
                    "ORDER BY id DESC", _BOT_ACTIONS):
                fallback.setdefault(r["user_id"], r)
    users = []
    for r in rows:
        visit = int(r["last_visit_ts"] or 0) or None
        action = (r["last_action"] or "").strip()
        action_ts = int(r["last_action_ts"] or 0) or None
        fb = fallback.get(r["user_id"])
        if fb is not None:
            if visit is None:
                visit = int(fb["ts"]) or None
            if not action:
                action = fb["action"] + ((" — " + fb["detail"]) if fb["detail"] else "")
                action_ts = int(fb["ts"]) or None
        if not action and visit:
            action = "مینی‌اپ رو باز کرد"
            action_ts = visit
        users.append({
            "user_id": r["user_id"],
            "name": r["name"] or r["display_name"] or "",
            "username": r["username"] or "",
            "joined": int(r["joined"] or r["created_at"] or 0) or None,
            "last_visit": visit,
            "last_action": action,
            "last_action_ts": action_ts,
            "coins": int(r["coins"] or 0),
            "xp": int(r["xp"] or 0),
        })
    users.sort(key=lambda u: (u["joined"] or 0, u["user_id"]))
    by_coins = sorted(users, key=lambda u: (-u["coins"], u["user_id"]))
    return {"users": users, "by_coins": by_coins}


# ---------------------------------------------------------------- helpers

def _history(con, uid, kind, detail="", coins=0, now=None) -> None:
    con.execute("INSERT INTO noir_history(user_id, ts, kind, detail, coins) VALUES(?,?,?,?,?)",
                (uid, int(time.time() if now is None else now), kind, str(detail), int(coins)))


def _charge(con, uid, amount: int) -> None:
    cur = con.execute("UPDATE noir_profiles SET coins=coins-? WHERE user_id=? AND coins>=?",
                      (amount, uid, amount))
    if cur.rowcount == 0:
        raise ApiError(400, "سکه‌ات کافی نیست.")


def _grant_coins(con, uid, amount: int) -> None:
    con.execute("UPDATE noir_profiles SET coins=coins+? WHERE user_id=?", (amount, uid))


def _ensure_target_profile(con, row, now) -> int:
    tid = row["user_id"]
    con.execute("INSERT OR IGNORE INTO noir_profiles(user_id, display_name, coins, created_at) "
                "VALUES(?,?,?,?)", (tid, core.clean_name(row["name"] or "") or "NOIR",
                                    core.START_COINS, int(now)))
    return tid


def _owned(con, uid) -> set:
    return {r["item_id"] for r in con.execute(
        "SELECT item_id FROM noir_inventory WHERE user_id=?", (uid,))}


def _grant_item(con, uid, item: dict, now, equip: bool = False) -> None:
    """Insert into inventory (caller checked not owned). Equips when asked,
    or when nothing of that category is equipped yet."""
    if equip:
        same = [i for i, v in core.ITEMS.items() if v["cat"] == item["cat"]]
        if same:
            marks = ",".join("?" * len(same))
            con.execute(f"UPDATE noir_inventory SET equipped=0 WHERE user_id=? AND item_id IN ({marks})",
                        (uid, *same))
        equipped = 1
    else:
        equipped = 0 if any(core.ITEMS.get(i, {}).get("cat") == item["cat"]
                            for i in (r["item_id"] for r in con.execute(
                                "SELECT item_id FROM noir_inventory WHERE user_id=? AND equipped=1",
                                (uid,)))) else 1
    con.execute("INSERT INTO noir_inventory(user_id,item_id,purchased_at,equipped) VALUES(?,?,?,?)",
                (uid, item["id"], int(now), equipped))


def _int(value, lo=None, hi=None, msg="مقدار نامعتبره."):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError(400, msg)
    if lo is not None and value < lo:
        raise ApiError(400, msg)
    if hi is not None and value > hi:
        raise ApiError(400, msg)
    return value


# ---------------------------------------------------------------- achievements

def _ach_progress(con, uid, catalog: dict, now) -> dict:
    owned = _owned(con, uid)
    cats = {catalog[i]["cat"] for i in owned if i in catalog}
    coins = con.execute("SELECT coins FROM noir_profiles WHERE user_id=?", (uid,)).fetchone()["coins"]
    buys = con.execute("SELECT COUNT(*) AS n FROM noir_history WHERE user_id=? AND kind='buy'",
                       (uid,)).fetchone()["n"]
    plays = con.execute("SELECT COALESCE(SUM(plays),0) AS n FROM noir_scores WHERE user_id=?",
                        (uid,)).fetchone()["n"]
    wins = con.execute("SELECT COALESCE(SUM(wins),0) AS n FROM noir_wins WHERE user_id=?",
                       (uid,)).fetchone()["n"]
    gifts = con.execute("SELECT COUNT(*) AS n FROM noir_history WHERE user_id=? AND kind='gift_out'",
                        (uid,)).fetchone()["n"]
    wheels = con.execute("SELECT COUNT(*) AS n FROM noir_wheel WHERE user_id=?", (uid,)).fetchone()["n"]
    return {
        "first_buy": buys, "buy10": buys,
        "profile_pic": 1 if "profile" in cats else 0,
        "collector": len(cats), "rich": coins,
        "streak3": core.streak_info(con, uid, now)["streak"],
        "streak7": core.streak_info(con, uid, now)["streak"],
        "plays10": plays, "plays50": plays, "win1": wins,
        "gift1": gifts, "wheel1": wheels,
    }


def check_achievements(con, uid, now=None) -> list:
    """Unlock newly-earned achievements, grant reward coins once.
    Returns the ids unlocked by this call."""
    now = time.time() if now is None else now
    catalog = _catalog(con)
    progress = _ach_progress(con, uid, catalog, now)
    unlocked = {r["ach_id"] for r in con.execute(
        "SELECT ach_id FROM noir_achievements WHERE user_id=?", (uid,))}
    newly = []
    for ach in ACHIEVEMENTS:
        if ach["id"] not in unlocked and progress.get(ach["id"], 0) >= ach["goal"]:
            con.execute("INSERT OR IGNORE INTO noir_achievements(user_id, ach_id, ts) VALUES(?,?,?)",
                        (uid, ach["id"], int(now)))
            _grant_coins(con, uid, ach["reward"])
            _history(con, uid, "achievement", ach["id"], ach["reward"], now)
            newly.append(ach["id"])
    return newly


def record_win(con, uid: int, game: str) -> None:
    """Called by the rooms module when a player wins a competitive game."""
    _ddl(con)
    con.execute("INSERT INTO noir_wins(user_id, game, wins) VALUES(?,?,1) "
                "ON CONFLICT(user_id, game) DO UPDATE SET wins=wins+1", (int(uid), str(game)))


# ---------------------------------------------------------------- auction

def _auction_pool(catalog: dict) -> list:
    return [it for it in catalog.values()
            if it["rarity"] in ("legendary", "epic") and it["cat"] not in ("boost", "bundle")]


def _settle_auctions(con, catalog: dict, now: float) -> None:
    """Settle ended auctions lazily and keep one active auction running."""
    for row in con.execute("SELECT * FROM noir_auction WHERE settled=0 AND ends_at<=?",
                           (int(now),)).fetchall():
        if row["high_user"]:
            item = catalog.get(row["item_id"])
            if item and row["item_id"] not in _owned(con, row["high_user"]):
                _grant_item(con, row["high_user"], item, now)
                _history(con, row["high_user"], "auction_win", row["item_id"], 0, now)
            else:  # already owned (or item gone): refund the held bid
                _grant_coins(con, row["high_user"], row["high_bid"])
                _history(con, row["high_user"], "auction_refund", row["item_id"],
                         row["high_bid"], now)
        con.execute("UPDATE noir_auction SET settled=1 WHERE id=?", (row["id"],))
    active = con.execute("SELECT 1 FROM noir_auction WHERE settled=0 AND ends_at>?",
                         (int(now),)).fetchone()
    if not active:
        pool = _auction_pool(catalog)
        if pool:
            n = con.execute("SELECT COUNT(*) AS n FROM noir_auction").fetchone()["n"]
            item = pool[n % len(pool)]
            con.execute("INSERT INTO noir_auction(item_id, ends_at) VALUES(?,?)",
                        (item["id"], int(now) + 24 * 3600))


# ---------------------------------------------------------------- init / seed

def init_extra(now: float | None = None) -> None:
    register_catalog()
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        catalog = _catalog(con)  # merges custom items into core.ITEMS
        con.execute("INSERT OR IGNORE INTO noir_x_settings(key, value) VALUES('deal_pct','30')")
        # re-apply admin price overrides so core.buy_item agrees after restart
        for r in con.execute("SELECT key, value FROM noir_x_settings WHERE key LIKE 'price:%'"):
            iid = r["key"][len("price:"):]
            if iid in core.ITEMS:
                try:
                    core.ITEMS[iid]["price"] = int(r["value"])
                except ValueError:
                    pass
        if _setting(con, "seeded_limited") is None:
            tehran = datetime.fromtimestamp(now, core.TEHRAN)
            ends = (tehran.replace(hour=0, minute=0, second=0, microsecond=0)
                    + timedelta(days=3))  # next midnight + 2 days
            con.execute("INSERT OR IGNORE INTO noir_limited(item_id, stock, ends_at) VALUES(?,?,?)",
                        ("pf-king", 10, int(ends.timestamp())))
            _set_setting(con, "seeded_limited", "1")
        if _setting(con, "seeded_auction") is None:
            pool = [it for it in catalog.values() if it["rarity"] == "legendary"
                    and it["cat"] not in ("boost", "bundle")]
            if pool:
                con.execute("INSERT INTO noir_auction(item_id, ends_at) VALUES(?,?)",
                            (pool[0]["id"], int(now) + 24 * 3600))
            _set_setting(con, "seeded_auction", "1")
        con.execute("INSERT OR IGNORE INTO noir_gift_codes(code, coins, item_id, uses_left, created_by, ts, xp, max_uses, expires_at, active) "
                    "VALUES('NOIR100', 100, NULL, 1000, NULL, ?, 0, 1000, 0, 1)", (int(now),))


# ---------------------------------------------------------------- state

def _leaderboard(con, uid, value_sql: str) -> list:
    hidden = core.invisible_ids(con)
    rows = [r for r in con.execute(value_sql, ()).fetchall()
            if r["user_id"] not in hidden][:20]
    look = core.cosmetics(con, [r["user_id"] for r in rows])
    return [{"name": r["display_name"], "avatar_id": r["avatar_id"], "value": r["value"],
             "me": r["user_id"] == uid, "equipped": look.get(r["user_id"], {})} for r in rows]


def _blocked_list(con, now: float) -> list:
    rows = con.execute(
        "SELECT b.user_id, b.until_ts, b.blocked_by, b.blocked_at, b.reason, "
        "u.name, u.username FROM blocked b LEFT JOIN users u ON u.user_id=b.user_id "
        "WHERE b.until_ts=0 OR b.until_ts>? ORDER BY b.blocked_at DESC, b.user_id",
        (int(now),)).fetchall()
    return [{"user_id": r["user_id"], "name": r["name"] or "", "username": r["username"] or "",
             "until_ts": r["until_ts"], "blocked_by": r["blocked_by"],
             "blocked_at": r["blocked_at"], "reason": r["reason"] or ""} for r in rows]


def _state(con, uid, now: float) -> dict:
    catalog = _catalog(con)
    _settle_auctions(con, catalog, now)
    check_achievements(con, uid, now)
    role = role_of(con, uid)
    deal_id, deal_pct = _deal(con, catalog, now)

    pref = con.execute("SELECT lang, mode FROM noir_prefs WHERE user_id=?", (uid,)).fetchone()
    limited = {r["item_id"]: r for r in con.execute("SELECT * FROM noir_limited")}
    bought_limited = {r["item_id"] for r in con.execute(
        "SELECT item_id FROM noir_limited_bought WHERE user_id=?", (uid,))}

    cat_out = []
    for it in catalog.values():
        price, base = _prices(con, it, deal_id, deal_pct)
        lim = limited.get(it["id"])
        cat_out.append({
            "id": it["id"], "cat": it["cat"], "name": it["name"], "desc": it["desc"],
            "price": price, "base_price": base, "rarity": it["rarity"],
            "extra": it.get("extra"), "level": it.get("level"),
            "hidden": _is_hidden(con, it["id"]),
            "limited": ({"stock": lim["stock"], "ends_at": lim["ends_at"],
                         "bought": it["id"] in bought_limited} if lim else None),
        })

    progress = _ach_progress(con, uid, catalog, now)
    unlocked = {r["ach_id"] for r in con.execute(
        "SELECT ach_id FROM noir_achievements WHERE user_id=?", (uid,))}
    achievements = [{"id": a["id"], "name": a["name"], "desc": a["desc"], "goal": a["goal"],
                     "progress": min(progress.get(a["id"], 0), a["goal"]),
                     "unlocked": a["id"] in unlocked, "reward": a["reward"]}
                    for a in ACHIEVEMENTS]

    auc = con.execute("SELECT * FROM noir_auction WHERE settled=0 AND ends_at>? "
                      "ORDER BY ends_at ASC LIMIT 1", (int(now),)).fetchone()
    auction = None
    if auc:
        high_name = None
        if auc["high_user"]:
            r = con.execute("SELECT display_name FROM noir_profiles WHERE user_id=?",
                            (auc["high_user"],)).fetchone()
            high_name = r["display_name"] if r else None
        auction = {"item_id": auc["item_id"], "ends_at": auc["ends_at"],
                   "high_bid": auc["high_bid"], "high_name": high_name,
                   "mine": auc["high_user"] == uid}

    stats = None
    if role in ("admin", "owner"):
        r = con.execute("SELECT COUNT(*) AS users, COALESCE(SUM(coins),0) AS total "
                        "FROM noir_profiles").fetchone()
        stats = {"users": r["users"], "coins_total": r["total"]}

    return {
        "is_parham": core.is_parham(uid),
        "maintenance": core.maintenance_on(con),
        "prefs": {"lang": pref["lang"] if pref else "fa",
                  "mode": pref["mode"] if pref else "dark"},
        "role": role,
        "catalog": cat_out,
        "deal": {"item_id": deal_id, "pct": deal_pct},
        "announcement": _setting(con, "announcement", "") or "",
        "favorites": [r["item_id"] for r in con.execute(
            "SELECT item_id FROM noir_favorites WHERE user_id=?", (uid,))],
        "cart": [r["item_id"] for r in con.execute(
            "SELECT item_id FROM noir_cart WHERE user_id=?", (uid,))],
        "history": [{"ts": r["ts"], "kind": r["kind"], "detail": r["detail"], "coins": r["coins"]}
                    for r in con.execute(
                        "SELECT ts, kind, detail, coins FROM noir_history WHERE user_id=? "
                        "ORDER BY id DESC LIMIT 30", (uid,))],
        "achievements": achievements,
        "wheel": {"can_spin": not con.execute(
                      "SELECT 1 FROM noir_wheel WHERE user_id=? AND day=?",
                      (uid, core.today(now))).fetchone(),
                  "prizes": WHEEL_PRIZES},
        "auction": auction,
        "referral": {"code": str(uid),
                     "count": con.execute("SELECT COUNT(*) AS n FROM noir_referrals WHERE ref_by=?",
                                          (uid,)).fetchone()["n"]},
        "leaderboard": {
            "coins": _leaderboard(con, uid,
                "SELECT user_id, display_name, avatar_id, coins AS value FROM noir_profiles "
                "ORDER BY coins DESC, created_at ASC LIMIT 30"),
            "xp": _leaderboard(con, uid,
                "SELECT p.user_id, p.display_name, p.avatar_id, u.xp AS value FROM noir_profiles p "
                "JOIN users u ON u.user_id=p.user_id WHERE u.xp>0 "
                "ORDER BY u.xp DESC, p.created_at ASC LIMIT 30"),
            "wins": _leaderboard(con, uid,
                "SELECT p.user_id, p.display_name, p.avatar_id, SUM(w.wins) AS value "
                "FROM noir_wins w JOIN noir_profiles p ON p.user_id=w.user_id "
                "GROUP BY w.user_id ORDER BY value DESC LIMIT 30"),
        },
        "profile": core.snapshot(con, uid, now),
        "admins": sorted(_all_admins(con)) if role == "owner" else [],
        "blocked": _blocked_list(con, now) if role in ("admin", "owner") else [],
        "stats": stats,
        "gift_codes": ([{
            "code": r["code"], "coins": r["coins"], "xp": r["xp"], "item_id": r["item_id"],
            "item_ids": _gift_code_items(con, r),
            "uses_left": r["uses_left"], "max_uses": r["max_uses"] or r["uses_left"],
            "used": max(0, (r["max_uses"] or r["uses_left"]) - r["uses_left"]),
            "expires_at": r["expires_at"], "active": bool(r["active"]), "ts": r["ts"],
        } for r in con.execute("SELECT * FROM noir_gift_codes ORDER BY ts DESC, code")]
            if role in ("admin", "owner") else []),
    }


def state(user: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        return _state(con, uid, now)


# ---------------------------------------------------------------- buying

def _validate_buyable(con, uid, item: dict, now: float) -> None:
    if _is_hidden(con, item["id"]):
        raise ApiError(404, "این آیتم وجود نداره.")
    level = item.get("level")
    if level:
        row = con.execute("SELECT xp FROM users WHERE user_id=?", (uid,)).fetchone()
        if core.level_info(int(row["xp"]) if row else 0)["index"] < level:
            raise ApiError(403, f"این آیتم از لول {level} باز می‌شه.")
    lim = con.execute("SELECT * FROM noir_limited WHERE item_id=?", (item["id"],)).fetchone()
    if lim:
        if lim["ends_at"] and lim["ends_at"] <= now:
            raise ApiError(410, "مهلت این آیتم محدود تموم شده.")
        if lim["stock"] <= 0:
            raise ApiError(409, "موجودی این آیتم محدود تموم شده.")
        if con.execute("SELECT 1 FROM noir_limited_bought WHERE item_id=? AND user_id=?",
                       (item["id"], uid)).fetchone():
            raise ApiError(409, "از این آیتم محدود فقط یکی می‌تونی بخری.")


def _buy_inner(con, uid, item_id: str, now: float, catalog: dict):
    """Buy one item inside an open write transaction. Returns reward dict or None."""
    item = catalog.get(item_id)
    if not item:
        raise ApiError(404, "این آیتم وجود نداره.")
    _validate_buyable(con, uid, item, now)
    deal_id, deal_pct = _deal(con, catalog, now)
    price, _ = _prices(con, item, deal_id, deal_pct)
    owned = _owned(con, uid)
    reward = None

    if item["cat"] == "bundle":
        parts = [catalog[p] for p in (item.get("extra") or []) if p in catalog]
        missing = [p for p in parts if p["id"] not in owned]
        if not missing:
            raise ApiError(409, "همه‌ی آیتم‌های این پک رو داری.")
        _charge(con, uid, price)
        for part in missing:
            _grant_item(con, uid, part, now, equip=True)
    elif item["id"] in MYSTERY_BOXES:
        _charge(con, uid, price)
        lo, hi = MYSTERY_BOXES[item["id"]]
        won = random.randint(lo, hi)
        _grant_coins(con, uid, won)
        reward = {"coins": won}
    elif item["cat"] == "boost":
        # consumable: charged, not kept in inventory, can be bought again
        _charge(con, uid, price)
    else:
        if item_id in owned:
            raise ApiError(409, "این آیتم رو داری.")
        _charge(con, uid, price)
        _grant_item(con, uid, item, now, equip=item["cat"] == "theme")

    lim = con.execute("SELECT 1 FROM noir_limited WHERE item_id=?", (item_id,)).fetchone()
    if lim:
        cur = con.execute("UPDATE noir_limited SET stock=stock-1 WHERE item_id=? AND stock>0",
                          (item_id,))
        if cur.rowcount == 0:
            raise ApiError(409, "موجودی این آیتم محدود تموم شده.")
        con.execute("INSERT INTO noir_limited_bought(item_id, user_id, ts) VALUES(?,?,?)",
                    (item_id, uid, int(now)))

    kind = "mystery" if item["id"] in MYSTERY_BOXES else "buy"
    _history(con, uid, kind, item_id, -price + (reward["coins"] if reward else 0), now)
    return reward


def buy(user: dict, item_id: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        reward = _buy_inner(con, uid, item_id, now, _catalog(con))
        check_achievements(con, uid, now)
        out = {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now)}
        if reward:
            out["reward"] = reward
        return out


def fav(user: dict, item_id: str, on: bool, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        if item_id not in _catalog(con):
            raise ApiError(404, "این آیتم وجود نداره.")
        if on:
            con.execute("INSERT OR IGNORE INTO noir_favorites(user_id, item_id) VALUES(?,?)",
                        (uid, item_id))
        else:
            con.execute("DELETE FROM noir_favorites WHERE user_id=? AND item_id=?", (uid, item_id))
        return {"state": _state(con, uid, now)}


def cart(user: dict, item_id: str, on: bool, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        if item_id not in _catalog(con):
            raise ApiError(404, "این آیتم وجود نداره.")
        if on:
            con.execute("INSERT OR IGNORE INTO noir_cart(user_id, item_id) VALUES(?,?)",
                        (uid, item_id))
        else:
            con.execute("DELETE FROM noir_cart WHERE user_id=? AND item_id=?", (uid, item_id))
        return {"state": _state(con, uid, now)}


def checkout(user: dict, now: float | None = None) -> dict:
    """Buy the whole cart in one transaction: owned items are skipped, any
    other failure (funds, limited rules, level) aborts everything."""
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        catalog = _catalog(con)
        items = [r["item_id"] for r in con.execute(
            "SELECT item_id FROM noir_cart WHERE user_id=?", (uid,))]
        if not items:
            raise ApiError(400, "سبد خریدت خالیه.")
        owned = _owned(con, uid)
        todo = []
        for iid in items:
            item = catalog.get(iid)
            if not item:
                continue
            if item["cat"] == "bundle":
                if all(p in owned for p in (item.get("extra") or [])):
                    continue
            elif item["cat"] != "boost" and iid in owned:
                continue
            _validate_buyable(con, uid, item, now)
            todo.append(iid)
        deal_id, deal_pct = _deal(con, catalog, now)
        total = sum(_prices(con, catalog[i], deal_id, deal_pct)[0] for i in todo)
        coins = con.execute("SELECT coins FROM noir_profiles WHERE user_id=?", (uid,)).fetchone()["coins"]
        if coins < total:
            raise ApiError(400, "سکه‌ات برای کل سبد کافی نیست.")
        rewards = []
        for iid in todo:
            r = _buy_inner(con, uid, iid, now, catalog)
            if r:
                rewards.append(r["coins"])
        con.execute("DELETE FROM noir_cart WHERE user_id=?", (uid,))
        _history(con, uid, "cart", ",".join(todo), -total, now)
        check_achievements(con, uid, now)
        out = {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now),
               "bought": todo, "total": total}
        if rewards:
            out["reward"] = {"coins": sum(rewards)}
        return out


# ---------------------------------------------------------------- gifts / codes

def _grant_any_item(con, tid, item, now, catalog):
    """Grant any catalog item (bundle expands to its parts)."""
    if item["cat"] == "bundle":
        parts = [catalog[x] for x in (item.get("extra") or []) if x in catalog]
        missing = [x for x in parts if x["id"] not in _owned(con, tid)]
        if not missing:
            raise ApiError(409, "گیرنده همه‌ی آیتم‌های این پک رو داره.")
        for part in missing:
            _grant_item(con, tid, part, now, equip=part["cat"] == "theme")
        return
    if item["id"] in _owned(con, tid):
        raise ApiError(409, "گیرنده این آیتم رو داره.")
    _grant_item(con, tid, item, now, equip=item["cat"] == "theme")


def gift(user: dict, target: str, kind: str, amount=None, item_id=None,
         now: float | None = None) -> dict:
    """Normal gifting deducts from the sender. Parham's gifting is free:
    anything (unowned items, coins, XP) with no deduction — server-enforced
    by PARHAM_ID only; Nima/admins/users keep the normal rules."""
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        parham = core.is_parham(uid)
        row = core._find_target(con, target)
        if row["user_id"] == uid and not parham:
            raise ApiError(400, "به خودت نمی‌تونی هدیه بدی.")
        tid = _ensure_target_profile(con, row, now)
        if kind in ("coins", "xp"):
            if kind == "xp" and not parham:
                raise ApiError(403, "هدیه‌ی امتیاز فقط مخصوص پرهامه.")
            amount = _int(amount, 1, 9_000_000_000_000_000 if parham else 100000,
                          "مبلغ هدیه نامعتبره.")
            if kind == "coins":
                if not parham:
                    _charge(con, uid, amount)
                _grant_coins(con, tid, amount)
                _history(con, uid, "owner_gift_out" if parham else "gift_out", str(tid), 0 if parham else -amount, now)
                _history(con, tid, "gift_in", str(uid), amount, now)
            else:
                con.execute("UPDATE users SET xp=xp+? WHERE user_id=?", (amount, tid))
                _history(con, uid, "owner_gift_out" if parham else "gift_out", f"xp:{tid}", 0, now)
                _history(con, tid, "gift_in", f"xp:{uid}", 0, now)
        elif kind == "item":
            catalog = _catalog(con)
            item = catalog.get(item_id or "")
            if not item:
                raise ApiError(404, "این آیتم وجود نداره.")
            if not parham:
                if con.execute("SELECT 1 FROM noir_limited WHERE item_id=?", (item_id,)).fetchone():
                    raise ApiError(403, "آیتم محدود رو نمی‌شه هدیه داد.")
                if item_id not in _owned(con, uid):
                    raise ApiError(403, "این آیتم رو نداری که هدیه بدی.")
                if item_id in _owned(con, tid):
                    raise ApiError(409, "گیرنده این آیتم رو داره.")
                con.execute("DELETE FROM noir_inventory WHERE user_id=? AND item_id=?", (uid, item_id))
                _grant_item(con, tid, item, now, equip=item["cat"] == "theme")
            else:
                _grant_any_item(con, tid, item, now, catalog)
            _history(con, uid, "owner_gift_out" if parham else "gift_out", item_id, 0, now)
            _history(con, tid, "gift_in", item_id, 0, now)
        else:
            raise ApiError(400, "نوع هدیه نامعتبره.")
        if not parham:
            check_achievements(con, uid, now)
        return {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now),
                "free_gift": parham}

def redeem(user: dict, code: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    code = (code or "").strip().upper()
    if not code:
        raise ApiError(400, "کد رو وارد کن.")
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        row = con.execute("SELECT * FROM noir_gift_codes WHERE code=?", (code,)).fetchone()
        if not row:
            raise ApiError(404, "این کد وجود نداره.")
        if not row["active"]:
            raise ApiError(410, "این کد غیرفعال شده.")
        if row["expires_at"] and row["expires_at"] <= now:
            raise ApiError(410, "مهلت این کد تموم شده.")
        if row["uses_left"] <= 0:
            raise ApiError(410, "استفاده از این کد تموم شده.")
        if con.execute("SELECT 1 FROM noir_gift_redeemed WHERE code=? AND user_id=?",
                       (code, uid)).fetchone():
            raise ApiError(409, "این کد رو قبلاً استفاده کردی.")
        catalog = _catalog(con)
        item_ids = _gift_code_items(con, row)
        items = [catalog[i] for i in item_ids if i in catalog]
        owned = _owned(con, uid)
        if items and all(i["id"] in owned for i in items) \
                and not row["coins"] and not row["xp"]:
            raise ApiError(409, "آیتم‌های این کد رو داری.")
        con.execute("INSERT INTO noir_gift_redeemed(code, user_id) VALUES(?,?)", (code, uid))
        cur = con.execute("UPDATE noir_gift_codes SET uses_left=uses_left-1 "
                          "WHERE code=? AND uses_left>0", (code,))
        if cur.rowcount == 0:
            raise ApiError(410, "استفاده از این کد تموم شده.")
        if row["coins"]:
            _grant_coins(con, uid, row["coins"])
        if row["xp"]:
            con.execute("UPDATE users SET xp=xp+? WHERE user_id=?", (row["xp"], uid))
        granted = []
        for item in items:
            if item["id"] in _owned(con, uid):
                continue  # already owned: skip gracefully, use still consumed
            try:
                _grant_any_item(con, uid, item, now, catalog)
                granted.append(item["id"])
            except ApiError:
                if not row["coins"] and not row["xp"] and not granted \
                        and item is items[-1]:
                    raise
        _history(con, uid, "redeem", code, row["coins"] or 0, now)
        check_achievements(con, uid, now)
        return {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now),
                "reward": {"coins": row["coins"] or 0, "xp": row["xp"] or 0,
                           "item_id": item_ids[0] if item_ids else None,
                           "item_ids": item_ids, "granted_item_ids": granted}}


# ---------------------------------------------------------------- wheel / auction / referral

def wheel(user: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        try:
            con.execute("INSERT INTO noir_wheel(user_id, day) VALUES(?,?)",
                        (uid, core.today(now)))
        except Exception:
            raise ApiError(409, "چرخ امروز رو چرخوندی. فردا دوباره بیا.")
        index = random.choices(range(len(WHEEL_PRIZES)), weights=WHEEL_WEIGHTS)[0]
        prize = WHEEL_PRIZES[index]
        _grant_coins(con, uid, prize)
        _history(con, uid, "wheel", "", prize, now)
        check_achievements(con, uid, now)
        return {"prize": prize, "index": index,
                "profile": core.snapshot(con, uid, now), "state": _state(con, uid, now)}


def auction_bid(user: dict, amount, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    amount = _int(amount, 1, None, "مبلغ پیشنهاد نامعتبره.")
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        catalog = _catalog(con)
        _settle_auctions(con, catalog, now)
        auc = con.execute("SELECT * FROM noir_auction WHERE settled=0 AND ends_at>? "
                          "ORDER BY ends_at ASC LIMIT 1", (int(now),)).fetchone()
        if not auc:
            raise ApiError(410, "مزایده‌ی فعالی نیست.")
        if amount <= auc["high_bid"]:
            raise ApiError(400, "پیشنهادت باید از بالاترین پیشنهاد بیشتر باشه.")
        coins = con.execute("SELECT coins FROM noir_profiles WHERE user_id=?", (uid,)).fetchone()["coins"]
        if amount > coins:
            raise ApiError(400, "سکه‌ات برای این پیشنهاد کافی نیست.")
        _charge(con, uid, amount)
        if auc["high_user"]:
            _grant_coins(con, auc["high_user"], auc["high_bid"])
            _history(con, auc["high_user"], "auction_refund", auc["item_id"],
                     auc["high_bid"], now)
        con.execute("UPDATE noir_auction SET high_bid=?, high_user=? WHERE id=?",
                    (amount, uid, auc["id"]))
        _history(con, uid, "auction_bid", auc["item_id"], -amount, now)
        return {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now)}


def referral(user: dict, code: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    code = (code or "").strip()
    if not code.isdigit():
        raise ApiError(400, "کد معرف نامعتبره.")
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        ref_id = int(code)
        if ref_id == uid:
            raise ApiError(400, "کد خودت رو نمی‌تونی وارد کنی.")
        if con.execute("SELECT 1 FROM noir_referrals WHERE user_id=?", (uid,)).fetchone():
            raise ApiError(409, "قبلاً کد معرف ثبت کردی.")
        row = con.execute("SELECT user_id, name FROM users WHERE user_id=?", (ref_id,)).fetchone()
        if not row:
            raise ApiError(404, "این کد معرف پیدا نشد.")
        _ensure_target_profile(con, row, now)
        con.execute("INSERT INTO noir_referrals(user_id, ref_by, ts) VALUES(?,?,?)",
                    (uid, ref_id, int(now)))
        _grant_coins(con, uid, REFERRAL_COINS)
        _grant_coins(con, ref_id, REFERRAL_COINS)
        _history(con, uid, "referral", str(ref_id), REFERRAL_COINS, now)
        _history(con, ref_id, "referral", str(uid), REFERRAL_COINS, now)
        return {"profile": core.snapshot(con, uid, now), "state": _state(con, uid, now),
                "reward": {"coins": REFERRAL_COINS}}


# ---------------------------------------------------------------- prefs

def prefs(user: dict, lang: str, mode: str, now: float | None = None) -> dict:
    if lang not in LANGS:
        raise ApiError(400, "زبان نامعتبره.")
    if mode not in ("dark", "light"):
        raise ApiError(400, "حالت نمایش نامعتبره.")
    now = time.time() if now is None else now
    with core.db(write=True) as con:
        _ddl(con)
        uid = core.ensure_profile(con, user, now)
        con.execute("INSERT INTO noir_prefs(user_id, lang, mode) VALUES(?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET lang=excluded.lang, mode=excluded.mode",
                    (uid, lang, mode))
        return {"state": _state(con, uid, now)}


# ---------------------------------------------------------------- admin

def _save_bot_admins(con, ids: set) -> None:
    value = ",".join(str(x) for x in sorted(ids - core.owner_ids()))
    con.execute("INSERT INTO settings(key, value) VALUES('admins',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))


def admin(user: dict, body: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    body = body or {}
    action = body.get("action")
    with core.db(write=True) as con:
        _ddl(con)
        uid = _require_admin(con, user)
        catalog = _catalog(con)
        out = {}

        def need_item():
            item = catalog.get(body.get("item_id") or "")
            if not item:
                raise ApiError(404, "این آیتم وجود نداره.")
            return item

        if action == "set_price":
            item = need_item()
            price = _int(body.get("price"), 0, 10_000_000, "قیمت نامعتبره.")
            _set_setting(con, f"price:{item['id']}", price)
            core.ITEMS[item["id"]]["price"] = price
        elif action == "hide":
            item = need_item()
            _set_setting(con, f"hidden:{item['id']}", "1" if body.get("on") else "0")
        elif action == "deal_pct":
            pct = _int(body.get("pct"), 0, 90, "درصد تخفیف باید بین ۰ تا ۹۰ باشه.")
            _set_setting(con, "deal_pct", pct)
        elif action == "announcement":
            text = str(body.get("text") or "")[:200]
            _set_setting(con, "announcement", text)
        elif action == "gift_code":
            coins = _int(body.get("coins", 0), 0, 1_000_000_000, "مبلغ کد نامعتبره.")
            xp = _int(body.get("xp", 0), 0, 1_000_000_000, "امتیاز کد نامعتبره.")
            uses = _int(body.get("uses", 1), 1, 100_000, "تعداد استفاده نامعتبره.")
            raw_ids = body.get("item_ids")
            if raw_ids is None:
                raw_ids = [body.get("item_id")] if body.get("item_id") else []
            if not isinstance(raw_ids, list):
                raise ApiError(400, "لیست آیتم‌های کد نامعتبره.")
            item_ids = []
            for iid in raw_ids:
                iid = str(iid or "").strip()
                if iid and iid not in item_ids:
                    item_ids.append(iid)
            if len(item_ids) > 50:
                raise ApiError(400, "حداکثر ۵۰ آیتم توی یه کد می‌شه گذاشت.")
            for iid in item_ids:
                if iid not in catalog:
                    raise ApiError(404, "این آیتم وجود نداره.")
            item_id = item_ids[0] if item_ids else None
            if not coins and not xp and not item_ids:
                raise ApiError(400, "کد باید سکه، امتیاز یا آیتم داشته باشه.")
            expires_at = 0
            if body.get("expires_at"):
                expires_at = _int(body.get("expires_at"), 0, 4102444800, "تاریخ انقضا نامعتبره.")
            elif body.get("duration_hours"):
                hours = _int(body.get("duration_hours"), 1, 24 * 365, "مدت کد نامعتبره.")
                expires_at = int(now) + hours * 3600
            code = str(body.get("code") or "").strip().upper()
            if code:
                if not code.replace("-", "").replace("_", "").isalnum() or len(code) > 32:
                    raise ApiError(400, "کد نامعتبره.")
                if con.execute("SELECT 1 FROM noir_gift_codes WHERE code=?", (code,)).fetchone():
                    raise ApiError(409, "این کد قبلاً ساخته شده.")
            else:
                for _ in range(20):
                    code = "NOIR-" + "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789")
                                             for _ in range(6))
                    if not con.execute("SELECT 1 FROM noir_gift_codes WHERE code=?",
                                       (code,)).fetchone():
                        break
            con.execute("INSERT INTO noir_gift_codes(code, coins, item_id, uses_left, created_by, ts, xp, max_uses, expires_at, active) "
                        "VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (code, coins, item_id, uses, uid, int(now), xp, uses, expires_at))
            for iid in item_ids:
                con.execute("INSERT OR IGNORE INTO noir_gift_code_items(code, item_id) "
                            "VALUES(?,?)", (code, iid))
            out["code"] = code
            out["item_ids"] = item_ids
        elif action in ("gift_code_toggle", "gift_code_delete"):
            code = str(body.get("code") or "").strip().upper()
            if not con.execute("SELECT 1 FROM noir_gift_codes WHERE code=?", (code,)).fetchone():
                raise ApiError(404, "این کد وجود نداره.")
            if action == "gift_code_delete":
                con.execute("DELETE FROM noir_gift_codes WHERE code=?", (code,))
                con.execute("DELETE FROM noir_gift_redeemed WHERE code=?", (code,))
                con.execute("DELETE FROM noir_gift_code_items WHERE code=?", (code,))
            else:
                con.execute("UPDATE noir_gift_codes SET active=? WHERE code=?",
                            (1 if body.get("on") else 0, code))
            out["code"] = code
        elif action == "limited":
            item = need_item()
            stock = _int(body.get("stock"), 0, 100_000, "موجودی نامعتبره.")
            days = _int(body.get("days", 2), 1, 365, "مدت نامعتبره.")
            con.execute("INSERT INTO noir_limited(item_id, stock, ends_at) VALUES(?,?,?) "
                        "ON CONFLICT(item_id) DO UPDATE SET stock=excluded.stock, "
                        "ends_at=excluded.ends_at",
                        (item["id"], stock, int(now) + days * 86400))
        elif action == "limited_reset":
            item = need_item()
            row = con.execute("SELECT stock FROM noir_limited WHERE item_id=?",
                              (item["id"],)).fetchone()
            if not row:
                raise ApiError(404, "این آیتم محدود نیست.")
            stock = body.get("stock")
            stock = row["stock"] if stock is None else _int(stock, 0, 100_000, "موجودی نامعتبره.")
            con.execute("DELETE FROM noir_limited_bought WHERE item_id=?", (item["id"],))
            if body.get("days") is not None:
                days = _int(body["days"], 1, 365, "مدت نامعتبره.")
                con.execute("UPDATE noir_limited SET stock=?, ends_at=? WHERE item_id=?",
                            (stock, int(now) + days * 86400, item["id"]))
            else:
                con.execute("UPDATE noir_limited SET stock=? WHERE item_id=?", (stock, item["id"]))
        elif action == "custom_add":
            name = core.clean_name(str(body.get("name") or ""))
            cat = body.get("cat")
            price = _int(body.get("price"), 0, 10_000_000, "قیمت نامعتبره.")
            rarity = body.get("rarity", "common")
            if not name:
                raise ApiError(400, "اسم آیتم رو وارد کن.")
            if cat not in noir_catalog.CATEGORIES_FA:
                raise ApiError(400, "دسته‌ی آیتم نامعتبره.")
            if rarity not in RARITIES:
                raise ApiError(400, "کمیابی آیتم نامعتبره.")
            extra = body.get("extra")
            if extra is not None and not isinstance(extra, (str, list)):
                raise ApiError(400, "مقدار اضافه‌ی آیتم نامعتبره.")
            item = {"id": f"custom-{int(now)}-{secrets.token_hex(2)}", "cat": cat,
                    "name": name, "desc": str(body.get("desc") or "")[:200],
                    "price": price, "rarity": rarity, "extra": extra, "level": None}
            items = _custom_items(con) + [item]
            _set_setting(con, "custom_items", json.dumps(items, ensure_ascii=False))
            core.ITEMS[item["id"]] = dict(price=price, cat=cat)
            out["item_id"] = item["id"]
        elif action == "custom_del":
            item_id = body.get("item_id") or ""
            items = _custom_items(con)
            if item_id not in {i.get("id") for i in items}:
                raise ApiError(404, "فقط آیتم‌های سفارشی رو می‌شه حذف کرد.")
            _set_setting(con, "custom_items",
                         json.dumps([i for i in items if i.get("id") != item_id],
                                    ensure_ascii=False))
            core.ITEMS.pop(item_id, None)
            con.execute("DELETE FROM noir_x_settings WHERE key IN (?,?)",
                        (f"price:{item_id}", f"hidden:{item_id}"))
        elif action in ("admin_add", "admin_del"):
            if not core.is_owner(uid):
                raise ApiError(403, "مدیریت ادمین‌ها فقط دست مالکه.")
            target = body.get("user_id")
            if isinstance(target, str) and target.strip().isdigit():
                target = int(target.strip())
            target = _int(target, 1, None, "آیدی کاربر نامعتبره.")
            if core.is_owner(target):
                raise ApiError(400, "مالک ربات ادمین حساب نمی‌شه.")
            bot_admins = _bot_admins(con)
            if action == "admin_add":
                con.execute("INSERT OR IGNORE INTO noir_x_admins(user_id, added_by, ts) "
                            "VALUES(?,?,?)", (target, uid, int(now)))
                bot_admins.add(target)
            else:
                con.execute("DELETE FROM noir_x_admins WHERE user_id=?", (target,))
                bot_admins.discard(target)
            _save_bot_admins(con, bot_admins)
        elif action in ("block_user", "unblock_user"):
            target = body.get("user_id", body.get("target"))
            if isinstance(target, str) and target.strip().isdigit():
                target = int(target.strip())
            target = _int(target, 1, None, "آیدی کاربر نامعتبره.")
            if core.is_owner(target):
                raise ApiError(400, "مالک ربات رو نمی‌شه مسدود کرد.")
            if target == uid:
                raise ApiError(400, "خودت رو نمی‌تونی مسدود کنی.")
            if target in _all_admins(con) and not core.is_owner(uid):
                raise ApiError(403, "مسدود کردن ادمین فقط دست مالکه.")
            if action == "block_user":
                secs = body.get("seconds", 0)
                secs = 0 if secs in (None, "") else _int(secs, 0, 365 * 86400, "مدت مسدودی نامعتبره.")
                reason = str(body.get("reason") or "")[:200]
                until = int(now) + secs if secs else 0
                con.execute(
                    "INSERT INTO blocked(user_id, until_ts, blocked_by, blocked_at, reason) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                    "until_ts=excluded.until_ts, blocked_by=excluded.blocked_by, "
                    "blocked_at=excluded.blocked_at, reason=excluded.reason",
                    (target, until, uid, int(now), reason))
                out["blocked_user"] = target
            else:
                con.execute("DELETE FROM blocked WHERE user_id=?", (target,))
                out["unblocked_user"] = target
        else:
            raise ApiError(400, "عملیات نامعتبره.")

        con.execute("INSERT INTO noir_x_log(ts, admin_id, action, detail) VALUES(?,?,?,?)",
                    (int(now), uid, str(action),
                     json.dumps(body, ensure_ascii=False, default=str)[:500]))
        out["state"] = _state(con, uid, now)
        return out
