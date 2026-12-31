"""Per-user access control for bridge_bot.

Owner manages users from inside the bot (/users): add by user ID (numeric on
Telegram, opaque string/GUID on Rubika/Bale), toggle per-feature permissions,
remove. IDs are stored/compared as strings so every platform works the same.
Stored in DATA_DIR/user_access.json.
"""

import json
import os
import re
import time

# (key, label, category) — category is used to group toggles in the UI.
PERM_DEFS = [
    # downloads per site
    ("dl_yt", "یوتیوب", "📥 دانلود"),
    ("dl_ig", "اینستاگرام", "📥 دانلود"),
    ("dl_tiktok", "تیک‌تاک", "📥 دانلود"),
    ("dl_other", "سایر سایت‌ها", "📥 دانلود"),
    # download extras
    ("dl_audio", "صدا MP3", "🎛 امکانات دانلود"),
    ("dl_clip", "برش ویدیو", "🎛 امکانات دانلود"),
    ("dl_subs", "زیرنویس", "🎛 امکانات دانلود"),
    ("dl_batch", "دانلود گروهی/پلی‌لیست", "🎛 امکانات دانلود"),
    ("dl_chapters", "فصل‌های ویدیو", "🎛 امکانات دانلود"),
    ("dl_compress", "فشرده‌سازی هوشمند", "🎛 امکانات دانلود"),
    ("queue", "صف و اولویت دانلود", "🎛 امکانات دانلود"),
    # AI
    ("ai_sum", "خلاصه ویدیو", "🤖 هوش مصنوعی"),
    ("ai_q", "پرسش از ویدیو", "🤖 هوش مصنوعی"),
    # voice / song finding
    ("voice", "تشخیص ویس", "🎤 تشخیص"),
    ("song_find", "پیدا کردن آهنگ از ویدیو/ریلز", "🎤 تشخیص"),
    # music module (Spotify/Apple/Deezer/SoundCloud + /music + /settings)
    ("music", "موزیک (اسپاتیفای/اپل/دیزر/ساندکلاد)", "🎵 موزیک"),
    # instagram profile dossier
    ("igpic", "پروفایل اینستا", "📸 اینستاگرام"),
    # share
    ("share", "لینک اشتراک", "🔗 اشتراک"),
    # movie
    ("movie", "فیلم‌یاب", "🎬 فیلم"),
    # personal
    ("history", "تاریخچه", "📚 شخصی"),
    ("library", "کتابخانه", "📚 شخصی"),
    ("stats", "آمار", "📚 شخصی"),
]

PERMS = {k: v for k, v, _ in PERM_DEFS}
PERM_CATS = {}
for k, v, c in PERM_DEFS:
    PERM_CATS.setdefault(c, []).append((k, v))

DL_SITE_PERMS = ("dl_yt", "dl_ig", "dl_tiktok", "dl_other")

# callback head -> required perm.
# "dl_any" = any download-site perm; "owner" = owner only.
_CB_PERM = {
    # generic download flow (after URL authorized)
    "q": "dl_any", "qgo": "dl_any", "open": "dl_any",
    "ig_video_menu": "dl_any", "audio_toggle": "dl_any",
    "pref": "dl_any",  # بله/خیرِ «قبلاً برای این لینک انتخاب کرده بودی؟»
    "dup": "dl_any",  # dup:share refined to "share" in cb_perm()
    "cancel": "dl_any", "menu": "dl_any",  # لغو — در button() از گیت دسترسی رد می‌شه
    # song finding from a video/reel (result picks included)
    "findsong": "song_find", "igms": "song_find", "ig_audio": "song_find",
    "ig_fullaudio": "song_find",  # دکمه‌ی «🔍 کامل‌ترین نسخه‌ی این صدا» زیر ریلز
    "ytfind": "song_find",  # دکمه‌ی «🎵 پیدا کردن آهنگ» توی منوی یوتیوب
    "music_search": "song_find",
    "songstart": "song_find",  # دکمه‌ی «⏮ از اول بگیر» — شروع واقعی تشخیص آهنگ
    "ms": ("music", "song_find"),  # انتخاب از لیست: جستجوی متنی یا پیدا کردن آهنگ
    "vf_find": "voice",  # دکمه‌ی قدیمی روی فایل صوتی/ویدیویی ارسالی
    # music module (spotify_music.py callbacks)
    "mq": "music", "mqam": "music", "set": "music", "psim": "music",
    "mcancel": "music", "mclose": "music",  # لغو/بستن — از گیت رد می‌شن
    # دکمه‌های زیر آهنگِ فرستاده‌شده: از مسیر موزیک یا از دانلود (ریلز) میان
    "lyr": ("music", "dl_any"), "tr": ("music", "dl_any"),
    "lrc": ("music", "dl_any"), "sim": ("music", "dl_any"),
    "lyrics": ("music", "dl_any"),
    "nc": ("music", "dl_audio"), "sl": ("music", "dl_audio"),
    "rq": ("music", "dl_audio"),  # تند/کند/کیفیت دیگه = فایل صوتی تازه
    "bq": "dl_audio", "hq": "dl_audio",
    "qt": "dl_any",  # refined below for audio/subs/compress
    "clip": "dl_clip",
    "sub": "dl_subs", "sublang": "dl_subs", "subx": "dl_subs",
    "batch_mode": "dl_batch", "batch_all": "dl_batch", "batch_skip": "dl_batch",
    "bulk": "dl_batch", "pl": "dl_batch",  # پلی‌لیست = دانلود گروهی
    "ch": "dl_chapters", "show_chapters": "dl_chapters",
    "cmp": "dl_compress",
    "qmv": "queue", "prio": "queue", "queue": "queue",
    # AI
    "sum": "ai_sum", "sumq": "ai_sum",  # sumq:custom refined to ai_q below
    # share
    "sharepick": "share", "shareuses": "share", "shareexp": "share",
    # movie (ig_movie/mv_retry + movie_bot card callbacks)
    "ig_movie": "movie", "mv_retry": "movie",
    "similar": "movie", "actors": "movie", "actor": "movie",
    "director": "movie", "posterhd": "movie", "trailer": "movie",
    "movie": "movie", "seasons": "movie", "season": "movie", "ep": "movie",
    "new_search": "movie", "history": "movie",  # کارت فیلم (شخصی = hist)
    # personal
    "hist": "history",
    "lib": "library", "libsrch": "library",
    # owner-only by design
    "ua": "owner", "genretry": "owner",
}

_YT_RE = re.compile(r"(?:youtube\.com|youtu\.be)/", re.I)
_IG_RE = re.compile(r"(?:instagram\.com|instagr\.am)/", re.I)
_TT_RE = re.compile(r"(?:^|//|\.)tiktok\.com/", re.I)


def url_perm(url):
    """Which download perm a URL needs."""
    u = url or ""
    if _YT_RE.search(u):
        return "dl_yt"
    if _IG_RE.search(u):
        return "dl_ig"
    if _TT_RE.search(u):
        return "dl_tiktok"
    return "dl_other"


OWNER_IDS = set()  # set by bridge_bot from cfg.OWNER_ID
_DATA_DIR = None
_STORE = None


def _data_dir():
    global _DATA_DIR
    if _DATA_DIR is None:
        d = os.environ.get("DATA_DIR")
        if not d:
            # همون پوشه‌ی پایدار خود ربات (downloads/bot_data) — /tmp با ری‌استارت می‌پره
            try:
                import bridge_config as _cfg
                base = getattr(_cfg, "DOWNLOAD_DIR", "") or ""
                d = os.path.join(base, "bot_data") if base else "/tmp/bridge_data"
            except Exception:
                d = "/tmp/bridge_data"
        _DATA_DIR = d
    return _DATA_DIR


def _path():
    d = _data_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return os.path.join(d, "user_access.json")


def _load():
    global _STORE
    if _STORE is not None:
        return _STORE
    _STORE = {"users": {}}
    try:
        p = _path()
        if os.path.isfile(p):
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("users"), dict):
                _STORE = data
    except Exception:
        pass
    return _STORE


def _save():
    try:
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump(_STORE, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _key(uid):
    """Normalize any platform user id to its storage key (str), or None.

    Telegram ids arrive as int, Rubika/Bale ids as opaque strings/GUIDs;
    both must hit the same key space. Numeric strings keep their exact
    digits (no int round-trip needed — "123" stays "123")."""
    if uid is None:
        return None
    k = str(uid).strip()
    return k or None


def is_owner(uid):
    k = _key(uid)
    if k is None:
        return False
    return k in {_key(o) for o in OWNER_IDS}


def is_managed(uid):
    k = _key(uid)
    return k is not None and k in _load()["users"]


def get_perms(uid):
    if is_owner(uid):
        return set(PERMS)
    k = _key(uid)
    if k is not None:
        u = _load()["users"].get(k)
        if u:
            return set(u.get("perms", ())) & set(PERMS)
    return set()


def has_perm(uid, perm):
    """perm: a perm key, "dl_any", or a tuple/list of alternatives (any-of)."""
    if isinstance(perm, (tuple, list, set)):
        return any(has_perm(uid, p) for p in perm)
    if perm == "dl_any":
        return has_any_dl(uid)
    if perm == "owner":
        return is_owner(uid)
    return perm in get_perms(uid)


def has_any_dl(uid):
    return bool(get_perms(uid) & set(DL_SITE_PERMS))


def list_users():
    return _load()["users"]


def add_user(uid, perms=(), name=""):
    uid = _key(uid)
    if uid is None:
        return
    users = _load()["users"]
    users[uid] = {
        "perms": sorted(set(perms) & set(PERMS)),
        "name": name or "",
        "added": time.strftime("%Y-%m-%d"),
    }
    _save()


def remove_user(uid):
    users = _load()["users"]
    k = _key(uid)
    if k is not None and k in users:
        del users[k]
        _save()


def set_perms(uid, perms):
    uid = _key(uid)
    users = _load()["users"]
    if uid in users:
        users[uid]["perms"] = sorted(set(perms) & set(PERMS))
        _save()


def toggle_perm(uid, perm):
    uid = _key(uid)
    users = _load()["users"]
    if uid in users and perm in PERMS:
        p = set(users[uid].get("perms", ()))
        if perm in p:
            p.discard(perm)
        else:
            p.add(perm)
        users[uid]["perms"] = sorted(p)
        _save()
        return sorted(p)
    return None


def cb_perm(data):
    """Required perm for a callback. 'owner' = owner-only, 'dl_any' = any dl site."""
    data = data or ""
    # qt:audio -> dl_audio, qt:subs_* -> dl_subs, qt:compress -> dl_compress
    if data.startswith("qt:"):
        arg = data[3:].split(":", 1)[0]
        if arg == "audio":
            return "dl_audio"
        if arg.startswith("subs"):
            return "dl_subs"
        if arg == "compress":
            return "dl_compress"
        return "dl_any"
    # ساخت لینک از فایل تکراری موجود = همون دسترسی اشتراک
    if data.startswith("dup:share"):
        return "share"
    # sumq:custom -> asking a question needs ai_q
    if data.startswith("sumq:"):
        if data.split(":", 1)[1].split(":", 1)[0] == "custom":
            return "ai_q"
        return "ai_sum"
    head = data.split(":", 1)[0]
    if head.startswith("ig_") and head not in _CB_PERM:
        return "dl_any"
    return _CB_PERM.get(head, "owner")


def perms_label(perms):
    if not perms:
        return "—"
    return "، ".join(PERMS.get(p, p) for p in sorted(perms))


# legacy -> new perm expansion (one-time migration)
_LEGACY_MAP = {
    "dl": ["dl_yt", "dl_ig", "dl_tiktok", "dl_other",
           "dl_audio", "dl_clip", "dl_subs", "dl_batch"],
    "ig": ["dl_ig"],
    "voice": ["voice"],
    "ai": ["ai_sum", "ai_q"],
    "share": ["share"],
    "movie": ["movie"],
}


def _expand(perms):
    out = set()
    for p in perms or ():
        if p in _LEGACY_MAP:
            out.update(_LEGACY_MAP[p])
        elif p in PERMS:
            out.add(p)
    return sorted(out)


def migrate_limited(limited_ids):
    """One-time: import legacy LIMITED_USERS as dl_ig users."""
    users = _load()["users"]
    changed = False
    for uid in limited_ids or ():
        key = _key(uid)
        if key is None:
            continue
        if key not in users and not is_owner(uid):
            users[key] = {"perms": ["dl_ig"], "name": "",
                          "added": time.strftime("%Y-%m-%d"), "migrated": True}
            changed = True
    # expand any legacy perm sets already stored
    for key, info in users.items():
        old = info.get("perms", ())
        new = _expand(old)
        if sorted(old) != new:
            info["perms"] = new
            changed = True
    if changed:
        _save()
