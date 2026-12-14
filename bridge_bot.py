"""
ربات بریج دانلودر - پل بین تلگرام و همان downloader.py که در ترمینال اجرا میشه.
همه منطق دانلود دقیقا همان downloader.py است؛ فقط رابط کاربری اینلاین کیبورد تلگرامه.
"""
import os
import re
import glob
import json
import time
import asyncio
import secrets
import threading
import traceback
import subprocess
import shutil
import socket
import tempfile

import bridge_config as cfg
import yt_dlp

# HOST FIX (Mahsa VM): this host's egress proxy forges TLS certs for media CDN
# hosts (self-signed chain), so yt-dlp downloads die with CERTIFICATE_VERIFY_FAILED.
# When BOT_NO_CHECK_CERT=1, force nocheckcertificate on every YoutubeDL instance
# in this process (media downloads only; the Telegram API client is separate).
if os.environ.get("BOT_NO_CHECK_CERT") == "1":
    _orig_ydl_init = yt_dlp.YoutubeDL.__init__

    def _ydl_init_hostfix(self, params=None, *args, **kwargs):
        params = dict(params or {})
        params.setdefault("nocheckcertificate", True)
        return _orig_ydl_init(self, params, *args, **kwargs)

    yt_dlp.YoutubeDL.__init__ = _ydl_init_hostfix

# HOST FIX (Mahsa VM): the ACRCloud session is built without trust_env, so on
# this host it connects directly and dies (intercepted egress, WRONG_VERSION_NUMBER).
# Default trust_env=True for every aiohttp session when BOT_KEEP_PROXY=1.
if os.environ.get("BOT_KEEP_PROXY") == "1":
    import aiohttp as _aiohttp

    _orig_session_init = _aiohttp.ClientSession.__init__

    def _session_init_hostfix(self, *args, **kwargs):
        kwargs.setdefault("trust_env", True)
        return _orig_session_init(self, *args, **kwargs)

    _aiohttp.ClientSession.__init__ = _session_init_hostfix

# downloader.py را لود ميكنيم (همان فايل ترمينالي)
import importlib.util
spec = importlib.util.spec_from_file_location("dl", cfg.DOWNLOADER_PATH)
dl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dl)

# ─── فیلم‌یاب: پایپ‌لاین کامل پروژه‌ی movie_bot (Gemini + TMDb/OMDb) ───
import sys
from pathlib import Path

MOVIE_BOT_DIR = os.environ.get("MOVIE_BOT_DIR", "/opt/bridge_bot/movie_bot")
try:
    if MOVIE_BOT_DIR not in sys.path:
        sys.path.insert(0, MOVIE_BOT_DIR)
    from services.downloader import download_instagram_reel as mv_download_reel
    from services.frame_extractor import extract_frames as mv_extract_frames
    from services.gemini import (
        identify_from_frames as mv_identify_from_frames,
        QuotaExceededError as MvQuotaExceededError,
        _rest_generate as mv_gemini_generate,
        _extract_json as mv_gemini_extract_json,
    )
    from services.movie_api import build_movie_info as mv_build_movie_info
    from bot.callbacks import (
        send_movie_card as mv_send_movie_card,
        handle_callback as mv_handle_callback,
    )
    from database.sqlite import init_db as mv_init_db
    from config import IMAGES_DIR as MV_IMAGES_DIR
    mv_init_db()
    MOVIE_OK = True
    print("[movie] ماژول فیلم‌یاب لود شد", flush=True)
    # پرامپت‌های متنیِ خلاصه/پاسخ (رونوشت کامل ویدیو) خیلی بلندترن از پرامپت
    # تشخیص فیلم و ممکنه بیشتر از ۶۰ ثانیه‌ی پیش‌فرض طول بکشن؛ تایم‌اوت مشترک
    # درخواست Gemini رو (بدون تغییر مدل/منطق انتخابش) بالاتر می‌بریم.
    try:
        _mv_gemini_mod = sys.modules.get("services.gemini")
        if _mv_gemini_mod is not None:
            _mv_gemini_mod.GEMINI_TIMEOUT = max(getattr(_mv_gemini_mod, "GEMINI_TIMEOUT", 60), 240)
    except Exception:
        pass
except Exception as _mv_err:
    print(f"[movie] لود ماژول فیلم‌یاب ناموفق: {type(_mv_err).__name__}: {_mv_err}", flush=True)
    MOVIE_OK = False

    class MvQuotaExceededError(Exception):
        pass

MOVIE_CB_PREFIXES = (
    "similar", "actors", "actor", "director",
    "posterhd", "trailer", "movie", "seasons", "season", "ep",
    "new_search", "history",
)

from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
    TEHRAN_TZ = ZoneInfo("Asia/Tehran")
except Exception:
    TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup, Update, InputFile,
    InputMediaDocument, InputMediaPhoto, ReplyKeyboardMarkup, KeyboardButton,
)
from telegram.constants import ParseMode
try:
    from telegram_split import send_file_smart, cleanup_path, split_file
    SPLIT_OK = True
except Exception:
    SPLIT_OK = False
    async def send_file_smart(bot, chat_id, path, caption=None, is_audio=False, chunk_size=None):
        with open(path, "rb") as f:
            return await bot.send_document(chat_id, document=f, caption=caption or "", read_timeout=900, write_timeout=900)
    def cleanup_path(path, also_parts=True):
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass

from telegram.ext import (
    Application, ApplicationHandlerStop, CommandHandler, MessageHandler,
    CallbackQueryHandler, InlineQueryHandler, TypeHandler, filters, ContextTypes,
)

URL_RE = dl.URL_RE

# ---- merged music module (spotify-song-bot) ----
# Public music features: Spotify/Apple/Deezer/SoundCloud links, /music search,
# quality select, lyrics/translate/LRC, nightcore/slowed, similar songs, inline.
import spotify_music as _music
_music.OWNER_IDS = set(getattr(cfg, "OWNER_ID", ()) or ())

# ---- instagram profile picture fetcher ----
try:
    import ig_profile as _igp
    IGP_OK = True
except Exception:
    _igp = None
    IGP_OK = False

# ---- per-user access control (managed in-bot via /users) ----
import user_access as ua
ua.OWNER_IDS = set(getattr(cfg, "OWNER_ID", ()) or ())
ua.migrate_limited(getattr(cfg, "LIMITED_USERS", ()) or ())

# کلید YouTube Data API v3 — اختیاریه (فقط برای غنی‌سازی خلاصه‌ی AI با توضیحات/فصل‌های
# رسمی ویدیو استفاده می‌شه، نه برای گرفتن رونوشت). اگه نبود، خلاصه‌ی AI فقط از روی
# زیرنویس/رونوشت کار می‌کنه. توی bridge_config.py اضافه کن:
#   YOUTUBE_DATA_API_KEY = "..."
YOUTUBE_DATA_API_KEY = getattr(cfg, "YOUTUBE_DATA_API_KEY", None) or os.environ.get("YOUTUBE_DATA_API_KEY")


# سرعت آپلود واقعی ایران معمولاً خیلی کمتر از خواندن دیسک است.
# نوار را با زمان + سرعت یادگرفته‌شده تخمین می‌زنیم (نه با .read فایل).


def _upload_speed_path():
    return os.path.join(_data_dir(), "upload_speed.json")


def get_assumed_upload_bps():
    """بایت بر ثانیه — پیش‌فرض ~20 KB/s، بعد از هر آپلود واقعی آپدیت می‌شه."""
    try:
        with open(_upload_speed_path(), encoding="utf-8") as f:
            data = json.load(f)
        bps = float(data.get("bps", 0))
        if 5 * 1024 <= bps <= 500 * 1024:
            return bps
    except Exception:
        pass
    return 20 * 1024


def save_measured_upload_bps(bps):
    try:
        bps = float(bps)
        if bps < 1024:
            return
        old = get_assumed_upload_bps()
        blended = max(5 * 1024, min(500 * 1024, 0.8 * bps + 0.2 * old))
        with open(_upload_speed_path(), "w", encoding="utf-8") as f:
            json.dump({"bps": blended, "last": bps, "ts": time.time()}, f)
    except Exception as e:
        print(f"[upload-speed] save failed: {e}", flush=True)


def _fmt_speed(bps):
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps:.0f} B/s"


def _fmt_eta(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} ثانیه"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m}:{s:02d}"
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}"


class _UploadProgressFile:
    """فقط سازگاری با InputFile — پیشرفت واقعی زمان‌محور است، نه از روی read دیسک."""
    def __init__(self, f, total, on_progress=None):
        self._f = f
        self._total = total
        self._sent = 0
        self._on_progress = on_progress

    def read(self, n=-1):
        chunk = self._f.read(n)
        self._sent += len(chunk)
        if self._on_progress:
            try:
                self._on_progress(self._sent)
            except Exception:
                pass
        return chunk

    def __getattr__(self, name):
        return getattr(self._f, name)

# وضعيت مكالمه هر كاربر: {chat_id: {"step":..., "inf":..., "job":...}}
SESS = {}
_PENDING_HQ = {}  # انتخاب کیفیت آهنگ: key -> Future که هندلر دکمه کاملش می‌کنه
# ايونت‌هاي لغو دانلود: {cancel_id: asyncio.Event}
CANCEL_EVENTS = {}
# نسل لغو هر چت: صف‌ها/بچ‌ها بین جاب‌ها چک می‌کنن تا لغو، جاب‌های بعدی رو هم بکشه
_CANCEL_GEN = {}
# چتِ منتظر انتخاب کیفیت آهنگ: key -> chat_id (برای لغو با دکمه‌ی کیبورد)
_PENDING_HQ_CHAT = {}
# توقف موقت صف دانلود
QUEUE_PAUSED = False
_QUEUE_PAUSED_CHATS = set()  # توقف صف به تفکیک چت (str chat_id)
QUEUE_PAUSE_EVENT = None  # asyncio.Event set when resume

# کش متن آهنگ: از قبل (وقتی آهنگ پیدا/فرستاده می‌شه) گرفته می‌شه تا دکمه‌ی
# «📝 متن آهنگ» فوری جواب بده، نه اینکه موقع زدن دکمه بره جستجو کنه.
LYRICS_CACHE = {}
_LYRICS_CACHE_ORDER = []
LYRICS_CACHE_MAX = 200

# جلوگیری از اجرای دوباره‌ی همون جاب (لوپ دانلود/آپلودِ همون لینک)
_LYRICS_BUSY = set()   # lyrics_id های در حال گرفتن متن
_SONG_BUSY = {}        # (chat_id, url) -> True : فلوی «تشخیص آهنگ» در حال اجراست

# کش «🎵 پیدا کردن آهنگ» زیر ویدیوهای کاربر محدود: {token: {"url":..., "inf":...}}
FINDSONG_CACHE = {}
FINDSONG_CACHE_MAX = 500
# کش نتایج تشخیص آهنگ (بهینه‌سازی سرعت): {canon_url: (result_tuple, timestamp)}
# result_tuple = (query, artist, title, source, confident)
_SONG_RESULT_CACHE = {}
_SONG_RESULT_CACHE_TTL = 3600  # 1 ساعت
_SONG_RESULT_CACHE_MAX = 300
# صدای منبعِ تشخیص برای وریفای قبل از ارسال (verify-before-send):
# {url: snippet_path} — موقع دانلود کاندیدا، صداش با این مقایسه می‌شه
# تا میکس/آهنگ هم‌اسمِ اشتباه به‌جای آهنگ واقعی فرستاده نشه.
_SONG_VERIFY_SRC = {}
# کش صدای ازپیش‌استخراج‌شده ریلزها: {canon_url: audio_path}
# وقتی ویدیوی ریلز دانلود میشه، صداش هم در پس‌زمینه جدا میشه تا موقع
# زدن دکمه «پیدا کردن آهنگ» دیگه دانلودی لازم نباشه
_REEL_AUDIO_PRELOAD = {}
_REEL_AUDIO_PRELOAD_MAX = 50
# کال‌بک‌هایی که کاربر محدود اجازه داره بزنه (فقط مسیر پیدا کردن آهنگ)
LIMITED_SONG_CB = ("findsong", "igms", "lyrics")


def _is_limited(uid):
    try:
        return uid is not None and int(uid) in set(getattr(cfg, "LIMITED_USERS", ()) or ())
    except Exception:
        return False
_MOVIE_BUSY = {}       # (chat_id, url) -> True : فلوی «شناسایی فیلم» در حال اجراست


def _strip_lyrics(text):
    """تیکهی تایمکد [mm:ss] رو از متن synced برمیداره."""
    text = str(text).strip()
    if "[" in text and "]" in text:
        lines = []
        for line in text.splitlines():
            line = re.sub(r"\[\d+:\d+[.\d]*\]", "", line).strip()
            if line:
                lines.append(line)
        text = "\n".join(lines)
    return text


def _lyr_norm(s):
    import unicodedata as _ud
    s = _ud.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not _ud.combining(c))
    s = re.sub(r"[^a-z0-9\u0600-\u06FF ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _lyr_sim(a, b):
    import difflib as _df
    a, b = _lyr_norm(a), _lyr_norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    _ta, _tb = set(a.split()), set(b.split())
    _j = len(_ta & _tb) / max(1, len(_ta | _tb))
    return max(_j, _df.SequenceMatcher(None, a, b).ratio())


def _cross_engine_agree(title, artist, *others):
    """آیا یکی از نتایج موتورهای دیگه دقیقاً همون آهنگ رو می‌گه؟
    قانون پرهام: موتور تنها (مثلاً فقط شزام) دیگه «مطمئن» حساب نمی‌شه؛
    اطمینان فقط با تأیید یه موتور دوم روی همون ترک به دست میاد.
    عنوان: _lyr_sim ≥ 0.6؛ خواننده: اگه هر دو طرف دارن، _lyr_sim ≥ 0.4."""
    for o in others:
        if not o:
            continue
        ot = (o.get("title") or "").strip()
        if not ot:
            continue
        if _lyr_sim(title, ot) < 0.6:
            continue
        oa = (o.get("artist") or "").strip()
        if not artist or not oa or _lyr_sim(artist, oa) >= 0.4:
            return True
    return False


async def _fetch_lrclib(params):
    """یه جستجوی lrclib با پارامترهای دلخواه (get یا search) — متن برمیگردونه یا None."""
    import aiohttp
    import urllib.parse as _up
    try:
        url = f"https://lrclib.net/api/{params['mode']}?{params['qs']}"
        async with aiohttp.ClientSession(trust_env=True) as sess:
            async with sess.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if params["mode"] == "get":
                        lyrics = (data or {}).get("plainLyrics") or (data or {}).get("syncedLyrics")
                        if lyrics and str(lyrics).strip():
                            # راستی‌آزمایی: برای اسم کثیف، LRCLIB گاهی رکورد اشتباه می‌ده
                            _wt = params.get("want_title") or ""
                            if _wt and isinstance(data, dict):
                                _ts = _lyr_sim(_wt, data.get("trackName") or data.get("name") or "")
                                _wa = params.get("want_artist") or ""
                                _as = _lyr_sim(_wa, data.get("artistName") or "") if _wa else 0.7
                                if _ts < 0.5 or (_wa and _as < 0.3):
                                    return None
                            return _strip_lyrics(lyrics)
                    elif isinstance(data, list) and data:
                        # امتیازدهی روی همه‌ی نتایج — قبلاً کورکورانه اولی برداشته
                        # می‌شد و گاهی متنِ آهنگِ هم‌نامِ یه خواننده‌ی دیگه می‌اومد.
                        _wt = params.get("want_title") or ""
                        _wa = params.get("want_artist") or ""
                        _cands = []
                        for _it in data:
                            if _it.get("instrumental"):
                                continue
                            _lyr = _it.get("plainLyrics") or _it.get("syncedLyrics")
                            if _lyr and str(_lyr).strip():
                                _cands.append(_it)
                        if _cands:
                            if _wt:
                                def _lscore(_it):
                                    _ts = _lyr_sim(_wt, _it.get("trackName") or _it.get("name") or "")
                                    _as = _lyr_sim(_wa, _it.get("artistName") or "") if _wa else 0.7
                                    return (0.62 * _ts + 0.38 * _as, _ts)
                                _cands.sort(key=lambda _it: _lscore(_it)[0], reverse=True)
                                _bsc, _bts = _lscore(_cands[0])
                                if _bts >= 0.5 and _bsc >= 0.58:
                                    _lyr = _cands[0].get("plainLyrics") or _cands[0].get("syncedLyrics")
                                    return _strip_lyrics(_lyr)
                                return None
                            _lyr = _cands[0].get("plainLyrics") or _cands[0].get("syncedLyrics")
                            return _strip_lyrics(_lyr)
    except Exception as e:
        print(f"[lyrics] lrclib {params.get('mode')}: {e}", flush=True)
    return None


_IR_LYRICS_SITES = ("systemmusic.ir", "melonmusic.ir", "krakenmusic.ir", "opxmusic.ir", "imimusic.ir",
                    "songsara.net", "musicdel.ir", "gisomusic.com", "irtext.ir", "lachini.com", "lyricstranslate.com",
                    "tarafdari.com", "rozmusic.com", "ahaang.com", "irjavan.com", "playmusic.ir",
                    "navahang.com", "upmusics.com", "upsong.ir", "teh-music.com", "bartarmusics.ir",
                    "raz-music.ir", "mifa-music.ir", "musics-fa.com", "mokhtalefmusic.com")
_IR_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/126.0.0.0 Safari/537.36")


def _ir_clean(body):
    body = re.sub(r"(?is)<script.*?</script>", " ", body)
    body = re.sub(r"(?is)<style.*?</style>", " ", body)
    body = re.sub(r"(?is)<!--.*?-->", " ", body)
    body = re.sub(r"(?is)<noscript.*?</noscript>", " ", body)
    return body


_IR_UI = re.compile(
    r"دانلود|دانلد|کیفیت|پخش آنلاین|پخش آهنگ|ام پی|مگابایت|128|320|تگ\b|برچسب|نظرات|دیدگاه|"
    r"اشتراک|کپی|کلیک|بیشتر|ادامه مطلب|ورود|ثبت نام|جستجو|دسته\b|تماس|متن آهنگ|کپشن|"
    r"دانلود آهنگ|ترانه سرا|خواننده|مدت زمان|بازدید|تیم ها|بازیکن|اخبار|درباره|ورزش|"
    r"کد خبر|خبرنگار|انتشار|گزارش", re.I)


def _ir_looks_like_verse(line):
    """خطِ بندِ متن باید تقریباً همه فارسی باشه، بدون عدد و بدون اسم ناوبری."""
    if re.search(r"[0-9\u06F0-\u06F9]", line):
        return False
    fa = len(re.findall(r"[\u0600-\u06FF]", line))
    tot = len(re.sub(r"\s", "", line))
    if tot == 0 or fa / tot < 0.55:
        return False
    rm = line.replace(" ", "")
    return len(rm) <= 90


def _ir_block_from(lines, start):
    # هدرِ صفحه (عنوان آهنگ) معمولاً همون خطِ شروع رو داره → از «دیده‌شده‌ها» حذفش کن
    # که بلاک زودتر از موقع نشکنه
    start_norm = re.sub(r"[^\u0600-\u06FF]+", "", lines[start]) if lines else ""
    seen_before = set(
        re.sub(r"[^\u0600-\u06FF]+", "", ln)
        for ln in lines[:start] if ln and re.sub(r"[^\u0600-\u06FF]+", "", ln) != start_norm
    )
    out, blank = [], 0
    for ln in lines[start:]:
        norm = re.sub(r"[^\u0600-\u06FF]+", "", ln)
        if _IR_UI.search(ln) or not norm or re.search(r"[0-9\u06F0-\u06F9]", ln):
            blank += 1
            if blank >= 2:
                break
            continue
        blank = 0
        if norm and norm in seen_before:  # بند آهنگِ دیگه/قبلی دوباره اومد = پایان این متن
            break
        out.append(ln)
        # سقف واقعاً بالا فقط برای جلوگیری از گرفتن کل صفحه (نه محدود کردن آهنگ‌های
        # بلند — خیلی از ترانه‌های فارسی راحت از ۳۴ خط (سقف قبلی) بیشترن).
        if len(out) >= 200:
            break
    return "\n".join(out)


def _ir_page_title_keys(body):
    """وقتی کوئری لاتینه (مثل «Ze yade man nemiravad» از یوتیوب) و کلیدِ
    فارسی نداریم، اسم فارسی آهنگ رو از <title>/h1 خودِ صفحه می‌خونیم
    («دانلود آهنگ ز یاد من نمیرود... از فرهاد») و از اون کلید می‌سازیم —
    وگرنه صفحه‌های درست پیدا می‌شن ولی هیچ خطی با کلید لاتین مچ نمی‌شه
    (درس ۲۰۲۶-۱۲-۰۸: ۶ کاندیدای درست، ۰ استخراج)."""
    import html as _html
    for pat in (r"^Title:\s*([^\n]+)", r"<title>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>"):
        m = re.search(pat, body, re.S | re.I | re.M)
        if not m:
            continue
        raw = re.sub(r"<[^>]+>", " ", _html.unescape(m.group(1)))
        raw = re.sub(r"\s+", " ", raw).strip().replace("‌", "")
        mm = re.search(r"آهنگ\s+(.+?)\s+از\s+[\u0600-\u06FF]+", raw)
        song = mm.group(1).strip() if mm else " ".join(re.findall(r"[\u0600-\u06FF]+", raw))
        words = [w for w in song.split() if re.search(r"[\u0600-\u06FF]", w)]
        words = [w for w in words if w not in ("دانلود", "آهنگ", "متن", "ترانه", "پخش", "آنلاین",
                                               "موزیک", "جدید", "ایرانی", "خارجی", "ویدئو", "از")]
        if len(words) >= 2:
            return [" ".join(words[:2]), " ".join(words[-2:])]
        if words:
            return [" ".join(words)]
    return []


def _ir_extract(body, key):
    """از صفحهی سایت موزیک ایرانی، بندِ متن آهنگ رو جدا می‌کنه.

    همه‌ی جاهایی که key اومده رو امتحان می‌کنه (عنوان صفحه رو رد می‌کنه چون خطِ
    شروع باید شبیه مصرع باشه) و اولین بلوک معتبر (۲۰۰+ کاراکتر) رو برمی‌گردونه.
    """
    import html as _html
    txt = re.sub(r"<br\s*/?>", "\n", _ir_clean(body), flags=re.I)
    txt = re.sub(r"</(p|div|h\d|li|span)>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    lines = [ln.strip() for ln in _html.unescape(txt).splitlines() if ln.strip()]
    _key_n = key.replace("‌", "")
    for i, ln in enumerate(lines):
        if _key_n not in ln.replace("‌", "") or _IR_UI.search(ln):
            continue
        if not _ir_looks_like_verse(ln):
            continue
        text = _ir_block_from(lines, i)
        if len(text) >= 200:
            return text
    return None


def _ir_extract_longest(body, must_have=()):
    """فالبک استخراج: وقتی کلیدِ مصرعی جواب نداد، بلاکِ بعد از تیتر «متن آهنگ» رو
    برمی‌گردونه — به شرطی که همه‌ی رشته‌های must_have (اسم آهنگ/خواننده) توی
    متنِ تمیزشده‌ی صفحه باشن. بخش نظرات قبل از استخراج بریده می‌شه تا کامنت‌ها
    به‌جای متن آهنگ نیان."""
    import html as _html
    txt = re.sub(r"<br\s*/?>", "\n", _ir_clean(body), flags=re.I)
    txt = re.sub(r"</(p|div|h\d|li|span)>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    lines = [ln.strip() for ln in _html.unescape(txt).splitlines() if ln.strip()]
    joined = "\n".join(lines)
    _joined_n = joined.replace("‌", "")
    for mh in must_have:
        if mh and mh.replace("‌", "") not in _joined_n:
            return None
    anchor = None
    for i, ln in enumerate(lines):
        if "متن آهنگ" in ln:
            anchor = i
            break
    if anchor is None:
        return None
    # نظرات همیشه بعد از متن آهنگن — از اونجا به بعد رو ببر
    for i in range(anchor + 1, len(lines)):
        if "دیدگاه" in lines[i] or "نظرات" in lines[i]:
            lines = lines[:i]
            break
    start = None
    for j in range(anchor + 1, len(lines)):
        if _ir_looks_like_verse(lines[j]) and not _IR_UI.search(lines[j]):
            start = j
            break
    if start is None:
        return None
    text = _ir_block_from(lines, start)
    if text and len(text) >= 200:
        return text
    return None


async def _fetch_ir_site_lyrics(artist, title, query=None, keys_override=None):
    """جایگزین MusicXMatch: متن کامل آهنگ از سایت‌های موزیک ایرانی (رایگان، بدون کلید).

    خیلی از آهنگ‌های فارسی توی جستجوی خود سایت‌ها نیستن ولی صفحه‌شون توی DDG ایندکس
    شده؛ پس اول DDG html، بعد صفحه رو می‌گیره و بند متن رو جدا می‌کنه. سرورهای این
    سایت‌ها داخلی‌ان، پس از IP ایران و وی‌پی‌ان هر دو باز می‌شن.
    """
    if not title:
        return None
    words = [w for w in title.strip().split() if re.search(r"[\u0600-\u06FF]", w)]
    # چند کلید برای پیدا کردن شروع بند: ۲ کلمهی اول فارسی، بعد ۲ کلمهی آخر
    # («هایده افسانه هستی» → اول «هایده افسانه»، بعد «افسانه هستی» = اسم واقعی آهنگ)
    if len(words) >= 3:
        # «هایده افسانه هستی» → اول «هایده افسانه»، بعد «افسانه هستی» (اسم واقعی آهنگ)
        keys = [" ".join(words[:2]), " ".join(words[-2:])]
    elif len(words) >= 2:
        keys = [" ".join(words[:2])]
    else:
        keys = [title.strip()]
    if keys_override:
        keys = list(keys_override)
    q = query or f"{title.strip()} {artist or ''} متن آهنگ".strip()
    fa_words = [w for w in title.strip().split() if re.search(r"[؀-ۿ]", w)]
    must_have = []
    if len(fa_words) >= 2:
        must_have.append(" ".join(fa_words[-2:]))
    elif fa_words:
        must_have.append(fa_words[0])
    fa_artist = " ".join(w for w in (artist or "").split() if re.search(r"[؀-ۿ]", w)).strip()
    if fa_artist:
        must_have.append(fa_artist)
    # چند شکل کوئری برای DDG: سایت‌ها عنوان رو بدون نیم‌فاصله (ZWNJ)
    # ایندکس می‌کنن و «متن آهنگ» آخر کوئری رتبه‌ی سایت‌های متن‌دار رو
    # پایین میاره — هر سه شکل رو می‌گردیم و کاندیداها رو جمع می‌کنیم
    # (درس ۲۰۲۶-۱۲-۰۷: «ز یاد من نمی‌رود» فقط با شکلِ بی‌نیم‌فاصله
    # روی upmusics/upsong پیدا شد؛ با کوئری اصلی فقط طرفداری اومد که
    # از IP خارجی تایم‌اوت می‌ده).
    _t_noz = (title or "").replace("‌", "").strip()
    queries = [q]
    for _v in (f"{_t_noz} {artist or ''} متن آهنگ".strip(),
               f"{_t_noz} {artist or ''}".strip(),
               f"{artist or ''} {_t_noz}".strip()):
        if _v and _v not in queries:
            queries.append(_v)
    return await _fetch_ir_site_lyrics_proxied(queries, keys, must_have)


async def _fetch_ir_site_lyrics_proxied(queries, keys, must_have=()):
    """اول مستقیم، اگه نشد یه دور از تونل DL_PROXY. (تست لوکال ۲۰۲۶-۱۲-۰۸:
    پروکسیِ این سرور DDG رو تایم‌اوت می‌ده، پس پروکسی هرگز مسیر اول نیست —
    فقط شانس دومه.)"""
    out = await asyncio.to_thread(_ir_site_sync, queries, keys, must_have, False)
    if out:
        return out
    if os.environ.get("DL_PROXY", "").strip():
        print("[lyrics] ir-site direct failed → retry via DL_PROXY", flush=True)
        out = await asyncio.to_thread(_ir_site_sync, queries, keys, must_have, True)
    return out


def _ir_jina_fetch(s, url, timeout=30):
    """صفحه رو از r.jina.ai می‌گیره (متنِ مارک‌داون) — وقتی از Railway
    مستقیم به سایت ایرانی نمی‌رسه (تایم‌اوت ۲۰ثانیه‌ای، ۲۰۲۶-۱۲-۰۸:
    ۴ از ۵ کاندیدا از Railway تایم‌اوت خوردن ولی همون صفحه‌ها از
    سرور Jina در چند ثانیه میان). فقط fallbackه؛ اگه نشد None."""
    for _try in (1, 2):
        try:
            rp = s.get("https://r.jina.ai/" + url, timeout=timeout)
            if rp.status_code == 200 and len(rp.text) > 500:
                return rp.text
            if rp.status_code == 429 and _try == 1:
                import json as _js, time as _tm
                try:
                    _ra = float(_js.loads(rp.text).get("retryAfter") or 5)
                except Exception:
                    _ra = 5
                print(f"[lyrics] ir-site jina rate-limited, retry in {_ra}s", flush=True)
                _tm.sleep(min(_ra, 10))
                continue
            print(f"[lyrics] ir-site jina {url[:50]}: status {rp.status_code}", flush=True)
        except Exception as e:
            print(f"[lyrics] ir-site jina {url[:50]}: {e}", flush=True)
        return None
    return None


def _ir_try_body(body, keys, must_have, queries, from_jina=False):
    """استخراج متن از متنِ یک صفحه (مستقیم یا Jina). کوئری لاتین →
    کلید فارسی از <title> خودِ صفحه (فقط اگه صفحه واقعاً درباره‌ی
    همین آهنگه: برای صفحه‌ی مستقیم یه کلمه‌ی لاتینِ عنوان توی متنش
    هست؛ برای Jina خودِ URL که از DDG اومده گواهِ ربطه، چون مارک‌داون
    متا‌دیتای لاتین رو نداره)."""
    if not body:
        return None
    _pkeys = []
    if not any(re.search(r"[\u0600-\u06FF]", k) for k in keys):
        _lat = [w for w in re.split(r"\s+", (queries[0] if queries else "")) if w.isascii() and len(w) >= 4]
        if from_jina or any(w.lower() in body.lower() for w in _lat):
            _pkeys = _ir_page_title_keys(body)
    _keys = _pkeys or keys
    _must = must_have or ([_pkeys[-1]] if _pkeys else [])
    if _must:
        try:
            out = _ir_extract_longest(body, _must)
        except Exception as e:
            print(f"[lyrics] ir-site longest: {e}", flush=True)
            out = None
        if out:
            return out
    for k in _keys:
        try:
            out = _ir_extract(body, k)
        except Exception as e:
            print(f"[lyrics] ir-site extract({k}): {e}", flush=True)
            continue
        if out:
            return out
    return None


def _ir_site_sync(queries, keys, must_have=(), use_proxy=False):
    """جستجو+دریافتِ هم‌زمان (تو thread) — curl_cffi چون DDG فینگرپرینت aiohttp رو چلنج می‌کنه.
    مسیر اول همیشه مستقیمه (روی ریلوی DDG مستقیم جواب می‌ده)؛ اگه چیزی پیدا نشد
    و DL_PROXY ست باشه، یه دور هم از تونل (آی‌پی تمیز پنل) امتحان می‌شه —
    چون صفحه‌های سایت‌های ایرانی از آی‌پی دیتاسنتر ریلوی تایم‌اوت می‌دن
    (درس ۲۰۲۶-۱۲-۰۸: آهنگ و طرفداری هر دو curl 28 خوردن)."""
    if isinstance(queries, str):
        queries = [queries]
    try:
        import curl_cffi.requests as _cr
        _px = os.environ.get("DL_PROXY", "").strip() if use_proxy else ""
        _proxies = {"http": _px, "https": _px} if _px else None
        s = _cr.Session(impersonate="chrome", proxies=_proxies)
        s.headers.update({"User-Agent": _IR_UA, "Referer": "https://duckduckgo.com/",
                          "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"})
        if _px:
            print(f"[lyrics] ir-site via DL_PROXY", flush=True)
    except Exception as e:
        print(f"[lyrics] ir-site curl_cffi: {e}", flush=True)
        return None
    import urllib.parse as _up
    candidates = []
    for q in (queries or []):
        try:
            resp = s.get("https://html.duckduckgo.com/html/?q=" + _up.quote(q) + "&kl=ir-fa", timeout=15)
            body = resp.text
            for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', body, re.S):
                href = m.group(1)
                mu = re.search(r"uddg=([^&]+)", href)
                if mu:
                    href = _up.unquote(mu.group(1))
                dom = re.search(r"https?://([^/]+)", href)
                if dom and any(sd in dom.group(1).lower() for sd in _IR_LYRICS_SITES):
                    if href not in candidates:
                        candidates.append(href)
        except Exception as e:
            print(f"[lyrics] ir-site search: {e}", flush=True)
            continue
        # زود قطع نکن: هر شکل کوئری رتبه‌بندی متفاوتی می‌ده و سایتِ
        # درست ممکنه فقط توی شکلِ دوم/سوم ظاهر شه (۲۰۲۶-۱۲-۰۷: آپ‌موزیک
        # فقط از کوئری دوم اومد؛ با قطعِ زودهنگام اصلاً دیده نمی‌شد).
        if len(candidates) >= 8:
            break
    print(f"[lyrics] ir-site candidates: {len(candidates)}", flush=True)
    page = None
    if not candidates:
        # فالبک: جستجوی خود سایت‌ها (آهنگ‌هایی که توی ایندکس داخلیشون هست)
        try:
            for dom in _IR_LYRICS_SITES:
                u = f"https://{dom}/?s={_up.quote(keys[0])}"
                r2 = s.get(u, timeout=12)
                if r2.status_code == 200 and keys[0] in r2.text:
                    candidates.append(u)
                    break
        except Exception:
            pass
    # ترتیب ترجیح: اول سایت‌های متن‌محور/سریع، بعد بقیه (مثل tarafdari که از IP خارجی فیلتره)
    prefer = ("lachini.com", "systemmusic.ir", "songsara.net", "musicdel.ir", "gisomusic.com", "irtext.ir",
              "upmusics.com", "upsong.ir", "teh-music.com", "bartarmusics.ir", "raz-music.ir",
              "rozmusic.com", "ahaang.com", "irjavan.com", "playmusic.ir",
              "lyricstranslate.com", "krakenmusic.ir", "melonmusic.ir", "opxmusic.ir", "imimusic.ir",
              "navahang.com", "mifa-music.ir", "musics-fa.com", "mokhtalefmusic.com", "tarafdari.com")
    try:
        candidates.sort(key=lambda u: next((i for i, d in enumerate(prefer) if d in u), 99))
    except Exception:
        pass
    # دانلود کاندیداها موازی (هر کدوم ۴۵ ثانیه) — ترتیبی یعنی ۵×۲۰=۱۰۰ثانیه
    # انتظار بیهوده؛ موازی یعنی بدترین حالت ~۴۵ثانیه. بعد برای هر کاندیدا:
    # اول استخراج از صفحه‌ی مستقیم، اگه نشد Jina.
    from concurrent.futures import ThreadPoolExecutor as _TPE

    def _get(u):
        try:
            r = s.get(u, timeout=45)
            return (u, r.status_code, r.text if r.status_code == 200 else "")
        except Exception as e:
            print(f"[lyrics] ir-site {u[:70]}: {e}", flush=True)
            return (u, 0, "")

    _pages = {}
    try:
        with _TPE(max_workers=5) as _ex:
            for _u, _st, _tx in _ex.map(_get, candidates[:5]):
                _pages[_u] = (_st, _tx)
    except Exception as e:
        print(f"[lyrics] ir-site parallel: {e}", flush=True)
    for url in candidates[:5]:
        _st, _body = _pages.get(url, (0, ""))
        if _st and _st != 200:
            print(f"[lyrics] ir-site {url[:70]}: status {_st}", flush=True)
        out = _ir_try_body(_body, keys, must_have, queries) if _body else None
        if out:
            return out
        _jt = _ir_jina_fetch(s, url)
        if _jt:
            out = _ir_try_body(_jt, keys, must_have, queries, from_jina=True)
            if out:
                return out
        print(f"[lyrics] ir-site {url[:70]}: no lyrics extracted", flush=True)
    print(f"[lyrics] ir-site: no lyrics found ({len(candidates)} candidates tried)", flush=True)
    return None


def _genius_extract(page_html):
    """متن آهنگ رو از کانتینرهای متنِ صفحه‌ی genius.com جدا می‌کنه."""
    import html as _html
    blocks = re.findall(r'data-lyrics-container="true"[^>]*>(.*?)</div>', page_html, re.S)
    if not blocks:
        return None
    out = []
    for b in blocks:
        b = re.sub(r"<br\s*/?>", "\n", b)
        b = re.sub(r"<[^>]+>", "", b)
        out.append(_html.unescape(b).strip())
    text = "\n".join(x for x in out if x).strip()
    lines = text.splitlines()
    while lines and ("Contributor" in lines[0] or lines[0].strip().endswith("Lyrics") or not lines[0].strip()):
        lines.pop(0)
    text = "\n".join(lines).strip()
    return text or None


def _genius_sync(queries, must_contain=None, use_proxy=False):
    """اول با API جستجوی خود genius.com صفحه‌ی آهنگ رو پیدا می‌کنه (دقیق و بدون کلید)؛
    اگه جواب نداد، فالبک DDG. متن از کانتینرهای متنِ صفحه جدا می‌شه (تو thread).
    use_proxy=True: از تونل DL_PROXY (آی‌پی تمیز) — وقتی مستقیم 403 می‌ده."""
    try:
        import curl_cffi.requests as _cr
        _px = os.environ.get("DL_PROXY", "").strip() if use_proxy else ""
        _proxies = {"http": _px, "https": _px} if _px else None
        s = _cr.Session(impersonate="chrome", proxies=_proxies)
        s.headers.update({"User-Agent": _IR_UA, "Referer": "https://duckduckgo.com/",
                          "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"})
        if _px:
            print(f"[lyrics] genius via DL_PROXY", flush=True)
    except Exception as e:
        print(f"[lyrics] genius curl_cffi: {e}", flush=True)
        return None
    import urllib.parse as _up

    def _try_page(u):
        try:
            rp = s.get(u, timeout=15)
        except Exception as e:
            print(f"[lyrics] genius page {u[:60]}: {e}", flush=True)
            return None
        if rp.status_code != 200:
            print(f"[lyrics] genius page status {rp.status_code}: {u[:60]}", flush=True)
            return None
        out = _genius_extract(rp.text)
        if out and len(out) >= 80 and (not must_contain or must_contain in out):
            return out
        return None

    # مسیر اصلی: API جستجوی Genius — زیر فشارِ پشت‌سرهم گاهی خالی برمی‌گرده،
    # پس یه دور کامل رو بعد از ۲ ثانیه دوباره امتحان می‌کنیم.
    import time as _time
    for _attempt in range(2):
        if _attempt:
            _time.sleep(2)
        for q in queries[:4]:
            try:
                resp = s.get("https://genius.com/api/search/multi?per_page=5&q=" + _up.quote(q), timeout=8)
                if resp.status_code != 200:
                    continue
                sections = (resp.json().get("response") or {}).get("sections") or []
            except Exception as e:
                print(f"[lyrics] genius api: {e}", flush=True)
                continue
            for sec in sections:
                if sec.get("type") != "song":
                    continue
                for hit in (sec.get("hits") or [])[:3]:
                    u = ((hit or {}).get("result") or {}).get("url")
                    if u:
                        out = _try_page(u)
                        if out:
                            return out
    # فالبک: DDG با site:genius.com
    for q in queries:
        try:
            resp = s.get("https://html.duckduckgo.com/html/?q=" + _up.quote(f"site:genius.com {q}"), timeout=12)
        except Exception as e:
            print(f"[lyrics] genius ddg: {e}", flush=True)
            continue
        urls = []
        for href in re.findall(r'class="result__a"[^>]*href="([^"]+)"', resp.text):
            mu = re.search(r"uddg=([^&]+)", href)
            u = _up.unquote(mu.group(1)) if mu else href
            if "genius.com/" in u and "/artists/" not in u and "lyrics" in u.lower() and u not in urls:
                urls.append(u)
        for u in urls[:2]:
            out = _try_page(u)
            if out:
                return out
    return None


async def _fetch_genius_lyrics(artist, title, extra_queries=None, must_contain=None):
    queries = []
    for q in (extra_queries or []):
        if q and q not in queries:
            queries.append(q)
    base = f"{artist or ''} {title or ''}".strip()
    if base and base not in queries:
        queries.append(base)
    if title and title not in queries:
        queries.append(title)
    if not queries:
        return None
    out = await asyncio.to_thread(_genius_sync, queries, must_contain, False)
    if out:
        return out
    if os.environ.get("DL_PROXY", "").strip():
        print("[lyrics] genius direct failed → retry via DL_PROXY", flush=True)
        out = await asyncio.to_thread(_genius_sync, queries, must_contain, True)
    return out


async def fetch_lyrics(artist, title, raw_title=None):
    """
    متن کامل آهنگ — رایگان، بدون کلید.
    اول lyrics.ovh، بعد lrclib.net (معمولاً متن کامل‌تر).
    """
    if not title:
        return None
    artist = (artist or "").strip()
    title = title.strip()
    import aiohttp
    import urllib.parse as _up

    # عنوان/خوانندهٔ جایگزین برای آهنگ‌های فارسی (لاتین ↔ فارسی)
    title_variants = [title]
    fa_only = " ".join(re.findall(r"[\u0600-\u06FF]+", title)).strip()
    if fa_only and fa_only not in title_variants:
        title_variants.append(fa_only)
    # نسخه‌ی تمیز عنوان (بدون پرانتز/براکت و feat.) — برای دیتابیس‌هایی مثل
    # LRCLIB که با عنوانِ خامِ یوتیوب مچ نمی‌شن
    _cleaned_t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title)
    _cleaned_t = re.sub(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", "", _cleaned_t, flags=re.I)
    _cleaned_t = re.sub(r"\s+", " ", _cleaned_t).strip(" -–—|")
    if _cleaned_t and _cleaned_t not in title_variants:
        title_variants.insert(0, _cleaned_t)
    # حذف نام خواننده از داخل title اگر قاطی شده
    for a_try in filter(None, [artist, globals().get("_ARTIST_ALIASES", {}).get((artist or "").lower())]):
        if a_try and a_try in title:
            cleaned = title.replace(a_try, "").strip(" -–—|")
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            if cleaned and cleaned not in title_variants:
                title_variants.insert(0, cleaned)

    artist_variants = []
    if artist:
        artist_variants.append(artist)
        alias = None
        try:
            alias = _ARTIST_ALIASES.get(artist.lower())
        except Exception:
            alias = None
        if alias and alias not in artist_variants:
            artist_variants.append(alias)
        # لاتین ← اگر فقط فارسی داریم
        inv = {v: k for k, v in list((_ARTIST_ALIASES or {}).items()) if v == artist}
        for lat in inv:
            if lat not in artist_variants:
                artist_variants.append(lat.title() if lat.islower() else lat)
    if not artist_variants:
        artist_variants = [""]

    # 1) lyrics.ovh — چند ترکیب
    for a in artist_variants[:3]:
        for t in title_variants[:3]:
            try:
                url = f"https://api.lyrics.ovh/v1/{_up.quote(a or 'unknown')}/{_up.quote(t)}"
                async with aiohttp.ClientSession(trust_env=True) as sess:
                    async with sess.get(url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            lyrics = (data or {}).get("lyrics")
                            if lyrics and lyrics.strip():
                                return lyrics.strip()
            except Exception as e:
                print(f"[lyrics] lyrics.ovh: {e}", flush=True)

    # 2) lrclib.net — plain lyrics کامل (get مستقیم) با چند ترکیب
    for a in artist_variants[:3]:
        for t in title_variants[:3]:
            hit = await _fetch_lrclib({
                "mode": "get",
                "qs": _up.urlencode({"artist_name": a or "Unknown", "track_name": t}),
                "want_title": t,
                "want_artist": a,
            })
            if hit:
                return hit

    # 2b) جستجوی LRCLIB با چند شکل مختلف.
    lr_queries = []
    for a in artist_variants[:3]:
        for t in title_variants[:3]:
            for q in (f"{a} {t}".strip(), f"{t} {a}".strip(), t):
                q = re.sub(r"\s+", " ", q).strip()
                if q and q not in lr_queries:
                    lr_queries.append(q)
    for t in title_variants[:3]:
        simple_title = re.sub(r"[-–—|]", " ", t)
        simple_title = re.sub(r"\s+", " ", simple_title).strip()
        if simple_title and simple_title not in lr_queries:
            lr_queries.append(simple_title)

    for q in lr_queries[:8]:
        hit = await _fetch_lrclib({
            "mode": "search",
            "qs": _up.urlencode({"q": q}),
            "want_title": _cleaned_t or title,
            "want_artist": artist,
        })
        if hit:
            print(f"[lyrics] lrclib match for query: {q}", flush=True)
            return hit

    # 3) سایت‌های موزیک ایرانی — متن کامل آهنگ‌های فارسی
    for a in artist_variants[:3]:
        for t in title_variants[:3]:
            hit = await _fetch_ir_site_lyrics(a, t)
            if hit:
                return hit

    # 3b) عنوانِ آلوده به برچسب («اجرای ترانه سوگند» از تشخیص ACR) و سرنخِ مصرع اول
    # که توی عنوان خام یوتیوب توی پرانتز میاد («...(هرگز به تیغشان نمیرد...)»).
    # با خودِ مصرع اول جستجو می‌کنیم تا آهنگِ هم‌نامِ اشتباه نیاد (مثلاً «سوگند» ویگن).
    _hint = ""
    _hint_key = ""
    _core = ""
    if raw_title:
        _paren = re.search(r"[（(]([^）)]*[؀-ۿ][^）)]*)[）)]", str(raw_title))
        if _paren:
            _hint = " ".join(re.findall(r"[؀-ۿ]+", _paren.group(1)))
            _hint = re.sub(r"\s+", " ", _hint).strip()
        _core = re.sub(r"[（(][^）)]*[）)]", " ", title)
        _core = re.sub(r"^\s*(اجرای|اجرا|اجراي)\s+", " ", _core)
        _core = re.sub(r"(?:^|\s)(ترانه|آهنگ)(?=\s|$)", " ", _core)
        _core = re.sub(r"\s+", " ", _core).strip(" -–—|")
        _hint_key = " ".join(_hint.split()[:3]) if _hint else ""
        if _hint_key:
            for _q_try, _t_try in (
                (f"{_core} {_hint} متن آهنگ".strip(), _core or _hint),
                (f"{_hint} متن آهنگ", _hint),
            ):
                _hit = await _fetch_ir_site_lyrics("", _t_try, query=_q_try, keys_override=[_hint_key])
                if _hit and _hint_key in _hit:
                    print(f"[lyrics] ir-site hint match: {_hint_key}", flush=True)
                    return _hit
        elif _core and _core != title:
            _hit = await _fetch_ir_site_lyrics("", _core)
            if _hit:
                return _hit

    # 3c) Genius — مخصوصاً وقتی متادیتا از ACR اومده و سایت‌های ایرانی یا ندارن
    # یا از این IP بلاکن (lyricstranslate 403 می‌داد). اگه سرنخِ مصرع اول هست،
    # متنِ برگشتی حتماً باید شاملش باشه تا آهنگ هم‌نامِ اشتباه ارسال نشه.
    _g_extra = []
    if _core:
        _g_extra += [f"{artist} {_core}".strip(), _core]
    if _hint:
        _g_extra.append(_hint)
    _g = await _fetch_genius_lyrics(artist, title, extra_queries=_g_extra or None,
                                     must_contain=_hint_key or None)
    if _g and (not _hint_key or _hint_key in _g):
        print(f"[lyrics] genius match for: {artist} - {title}", flush=True)
        return _g

    # 2c) بعضی کانالها وسط عنوان یه برچسب لاتین میذارن («Soghati | هایده - سوغاتی»).
    # وقتی عنوان فارسی / آرتیست فارسی جواب نداد، اون بخش لاتین رو هم به‌عنوان track امتحان کن —
    # lrclib برای عنوان لاتین معمولاً ایندکس بهتری داره.
    if raw_title:
        import re as _re
        latin = _re.search(r"[A-Za-z][A-Za-z0-9 .?!'-]{2,}", str(raw_title))
        if latin:
            lat_track = latin.group(0).strip()
            if lat_track and lat_track.lower() != title.lower():
                hit = await _fetch_lrclib({
                    "mode": "get",
                    "qs": _up.urlencode({"artist_name": artist or "Unknown", "track_name": lat_track}),
                    "want_title": lat_track,
                    "want_artist": artist,
                })
                if hit:
                    return hit

    return None


async def send_full_lyrics(ctx, chat_id, lyrics_text, artist=None, title=None):
    """کل متن آهنگ رو می‌فرسته؛ اگه بلند بود چند پیام پشت‌سرهم."""
    if not lyrics_text or not str(lyrics_text).strip():
        await ctx.bot.send_message(chat_id, "❌ متن آهنگ پیدا نشد.")
        return
    text = str(lyrics_text).strip()
    header = "📝 متن آهنگ"
    if title:
        header += f" — {title}"
    if artist:
        header += f" ({artist})"
    header += ":\n\n"

    # محدودیت تلگرام ~4096؛ با حاشیه امن ۳۵۰۰
    max_chunk = 3500
    if len(header) + len(text) <= 4000:
        await ctx.bot.send_message(chat_id, header + text)
        return

    # چند پیام — کل متن بدون قطع شدن
    chunks = []
    remaining = text
    while remaining:
        if len(remaining) <= max_chunk:
            chunks.append(remaining)
            break
        # ترجیحاً از آخر خط بشکن
        cut = remaining.rfind("\n", 0, max_chunk)
        if cut < max_chunk // 2:
            cut = max_chunk
        chunks.append(remaining[:cut])
        remaining = remaining[cut:].lstrip("\n")

    total = len(chunks)
    for i, chunk in enumerate(chunks):
        if i == 0:
            prefix = f"{header}(قسمت {i+1}/{total})\n"
        else:
            prefix = f"📝 ادامه متن آهنگ ({i+1}/{total}):\n\n"
        await ctx.bot.send_message(chat_id, prefix + chunk)
        if i < total - 1:
            await asyncio.sleep(0.3)


def _cache_lyrics(lyrics_text, label):
    """متن آهنگ رو تو کش می‌ذاره و یه آیدی کوتاه برای دکمه برمی‌گردونه."""
    lyrics_id = f"ly{len(_LYRICS_CACHE_ORDER)}_{abs(hash(label)) % 100000}"
    LYRICS_CACHE[lyrics_id] = lyrics_text
    _LYRICS_CACHE_ORDER.append(lyrics_id)
    while len(_LYRICS_CACHE_ORDER) > LYRICS_CACHE_MAX:
        old_id = _LYRICS_CACHE_ORDER.pop(0)
        LYRICS_CACHE.pop(old_id, None)
    return lyrics_id


def _cache_lyrics_ref(artist, title, lyrics_text=None, raw=None):
    """
    همیشه یه آیدی برای دکمه‌ی متن آهنگ می‌سازه.
    اگه متن از قبل باشه ذخیره می‌شه؛ وگرنه موقع زدن دکمه گرفته می‌شه.
    """
    label = f"{artist or ''}-{title or ''}-{time.time()}"
    lyrics_id = f"ly{len(_LYRICS_CACHE_ORDER)}_{abs(hash(label)) % 100000}"
    if lyrics_text:
        LYRICS_CACHE[lyrics_id] = lyrics_text
    else:
        LYRICS_CACHE[lyrics_id] = {
            "pending": True,
            "artist": (artist or "").strip(),
            "title": (title or "").strip(),
            "raw": (raw or "").strip(),
        }
    _LYRICS_CACHE_ORDER.append(lyrics_id)
    while len(_LYRICS_CACHE_ORDER) > LYRICS_CACHE_MAX:
        old_id = _LYRICS_CACHE_ORDER.pop(0)
        LYRICS_CACHE.pop(old_id, None)
    return lyrics_id

def _data_dir():
    """پوشه داده پایدار روی VPS."""
    # اولویت با DATA_DIR محیطیه (روی ریلوی = والیوم /data که با ریدیپلوی
    # نمی‌پره) — همون قراردادی که user_access.py هم ازش استفاده می‌کنه.
    env_dir = os.environ.get("DATA_DIR")
    if env_dir:
        try:
            os.makedirs(env_dir, exist_ok=True)
            return env_dir
        except Exception:
            pass
    base = getattr(dl, "DOWNLOAD_DIR", None) or getattr(cfg, "DOWNLOAD_DIR", None)
    if not base or not isinstance(base, str):
        base = os.environ.get("DOWNLOAD_DIR", "/opt/bridge_bot/downloads")
    path = os.path.join(base, "bot_data")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        path = getattr(dl, "SCRIPT_DIR", os.path.dirname(os.path.abspath(__file__)))
        try:
            os.makedirs(path, exist_ok=True)
        except Exception:
            pass
    return path


DATA_DIR = _data_dir()
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
HISTORY_MAX = 40
NUM_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

# انتخاب‌های قبلی برای هر لینک (کیفیت/آهنگ/...)
LINK_PREFS_FILE = os.path.join(DATA_DIR, "link_prefs.json")
LINK_PREFS_MAX = 200


def _canon_url(url):
    """لینک بدون پارامتر اضافی برای کلید ذخیره."""
    if not url:
        return ""
    u = url.strip()
    u = re.sub(r"[?&](si|feature|pp|t|list|index)=[^&]*", "", u)
    u = u.rstrip("?&")
    return u


def load_link_prefs():
    try:
        with open(LINK_PREFS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_link_pref(url, job):
    """انتخاب کاربر برای این لینک رو ذخیره می‌کنه."""
    key = _canon_url(url) or media_id_from_url(url, job.get("inf") if isinstance(job, dict) else None)
    if not key:
        return
    try:
        prefs = load_link_prefs()
        snap = {
            "url": url,
            "is_audio": bool(job.get("is_audio")),
            "fmt": job.get("fmt"),
            "ig_extract_song": bool(job.get("ig_extract_song")),
            "ig_full_audio": bool(job.get("ig_full_audio")),
            "ig_kind": job.get("ig_kind"),
            "send_to_telegram": bool(job.get("send_to_telegram", False)),
            "caption": job.get("caption"),
            "tag_artist": job.get("tag_artist"),
            "tag_title": job.get("tag_title"),
            "label": _pref_label(job),
            "ts": time.time(),
        }
        prefs[key] = snap
        # نگه داشتن آخرین‌ها
        if len(prefs) > LINK_PREFS_MAX:
            items = sorted(prefs.items(), key=lambda x: x[1].get("ts", 0), reverse=True)
            prefs = dict(items[:LINK_PREFS_MAX])
        with open(LINK_PREFS_FILE, "w", encoding="utf-8") as f:
            json.dump(prefs, f, ensure_ascii=False, indent=0)
    except Exception as e:
        print(f"[prefs] save failed: {e}", flush=True)


def get_link_pref(url):
    key = _canon_url(url)
    if not key:
        return None
    prefs = load_link_prefs()
    return prefs.get(key)


def _pref_label(job):
    if job.get("ig_extract_song"):
        return "🎵 استخراج آهنگ"
    if job.get("ig_full_audio"):
        return "🔍 کامل‌ترین نسخه‌ی صدا"
    if job.get("is_audio"):
        return "🎵 فقط صدا (MP3)"
    fmt = job.get("fmt")
    if not fmt or fmt == "best":
        return "⭐ بهترین کیفیت ویدیو"
    return f"🎬 کیفیت {fmt}"


async def tg_call(fn, *args, **kwargs):
    """
    هر تماس تلگرام را تا وصل شدن دوباره تلاش می‌کند (TimedOut/NetworkError).
    """
    from telegram.error import BadRequest, NetworkError, TimedOut
    n = 0
    while True:
        try:
            return await fn(*args, **kwargs)
        except BadRequest as e:
            # BadRequest زیرکلاس NetworkError است — باید قبل از شاخهٔ تکرار
            # گرفته شود، وگرنه خطای قطعی (مثل «Failed to get http url content»)
            # تا ابد تکرار می‌شود و فالبک هیچ‌وقت اجرا نمی‌شود.
            # سقف سختِ خود تلگرام (۴۰۹۶) — متن را تکه‌تکه می‌فرستیم تا هیچ‌چیز حذف نشود
            if "too long" in str(e).lower() and args and isinstance(args[0], str):
                txt = args[0]
                rest = list(args[1:])
                head, tail = txt[:4000], txt[4000:]
                out = await fn(head, *rest, **{k: v for k, v in kwargs.items()
                                               if k != "reply_markup"})
                chat_id = getattr(getattr(out, "chat", None), "id", None)
                sender = getattr(getattr(out, "get_bot", lambda: None)(), "send_message", None)
                while tail and sender and chat_id:
                    chunk, tail = tail[:4000], tail[4000:]
                    kw = dict(kwargs) if not tail else {k: v for k, v in kwargs.items()
                                                        if k != "reply_markup"}
                    out = await sender(chat_id, chunk, **kw)
                return out
            raise
        except (TimedOut, NetworkError) as e:
            n += 1
            wait = min(30, 2 + n)
            print(f"[tg-retry] #{n} {type(e).__name__}: {e} → {wait}s", flush=True)
            await asyncio.sleep(wait)
        except Exception:
            raise

# لینک اشتراک: t.me/<BOT_USERNAME>?start=s_XXXX
# فقط حروف/عدد/زیرخط — حداکثر ۶۴ کاراکتر (محدودیت تلگرام)
BOT_USERNAME = getattr(cfg, "BOT_USERNAME", "parham_youtube_downloader_bot").lstrip("@")
SHARE_FILE = os.path.join(DATA_DIR, "shares.json")
IG_CATALOG_FILE = os.path.join(DATA_DIR, "ig_catalog.json")
IG_CATALOG_MAX = 80

# آمار دانلودها برای گزارش هفتگی (feature 8)
STATS_FILE = os.path.join(DATA_DIR, "stats.json")


def _load_json_list(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_json_list(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:
        print(f"[stats] ذخیره‌ی {path} ناموفق: {e}", flush=True)


def _detect_source(url):
    if not url:
        return "نامشخص"
    u = url.lower()
    if "instagram.com" in u:
        return "اینستاگرام"
    if "youtube.com" in u or "youtu.be" in u:
        return "یوتیوب"
    if "tiktok.com" in u:
        return "تیک‌تاک"
    if "twitter.com" in u or "x.com" in u:
        return "توییتر/X"
    if "pinterest.com" in u:
        return "پینترست"
    if "facebook.com" in u:
        return "فیسبوک"
    return "سایر"


def log_download_stat(chat_id, url, kind, size_bytes):
    """هر دانلود موفق رو برای گزارش هفتگی ثبت می‌کنه."""
    entries = _load_json_list(STATS_FILE)
    entries.append({
        "ts": _now_tehran().isoformat(),
        "chat_id": chat_id,
        "url": url,
        "source": _detect_source(url),
        "kind": kind,  # "audio" یا "video"
        "size_bytes": size_bytes or 0,
    })
    # فقط ۹۰ روز اخیر رو نگه دار که فایل بی‌نهایت بزرگ نشه
    cutoff = _now_tehran() - timedelta(days=90)
    cleaned = []
    for e in entries:
        try:
            if datetime.fromisoformat(e["ts"]) >= cutoff:
                cleaned.append(e)
        except Exception:
            continue
    _save_json_list(STATS_FILE, cleaned)


def build_stats_report(chat_id, days=7):
    """گزارش متنی آمار دانلود چند روز اخیر برای این چت رو می‌سازه."""
    entries = [e for e in _load_json_list(STATS_FILE) if e.get("chat_id") == chat_id]
    cutoff = _now_tehran() - timedelta(days=days)
    recent = []
    for e in entries:
        try:
            if datetime.fromisoformat(e["ts"]) >= cutoff:
                recent.append(e)
        except Exception:
            continue

    if not recent:
        return f"📊 تو {days} روز اخیر هیچ دانلودی ثبت نشده."

    total_count = len(recent)
    total_bytes = sum(e.get("size_bytes", 0) for e in recent)
    total_mb = total_bytes / 1048576
    total_gb = total_bytes / 1073741824

    by_source = {}
    by_day = {}
    audio_count = 0
    video_count = 0
    for e in recent:
        src = e.get("source", "نامشخص")
        by_source[src] = by_source.get(src, 0) + 1
        try:
            day = datetime.fromisoformat(e["ts"]).strftime("%Y-%m-%d")
        except Exception:
            day = "؟"
        by_day[day] = by_day.get(day, 0) + 1
        if e.get("kind") == "audio":
            audio_count += 1
        else:
            video_count += 1

    top_source = max(by_source.items(), key=lambda kv: kv[1]) if by_source else ("-", 0)
    top_day = max(by_day.items(), key=lambda kv: kv[1]) if by_day else ("-", 0)

    size_str = f"{total_gb:.2f} گیگابایت" if total_gb >= 1 else f"{total_mb:.1f} مگابایت"

    lines = [
        f"📊 *آمار {days} روز اخیر*\n",
        f"📥 تعداد کل دانلود: {total_count}",
        f"💾 حجم کل: {size_str}",
        f"🎵 آهنگ: {audio_count} | 🎬 ویدیو: {video_count}",
        f"🏆 بیشترین منبع: {top_source[0]} ({top_source[1]} تا)",
        f"📅 پرکارترین روز: {top_day[0]} ({top_day[1]} تا)\n",
        "🔻 تفکیک بر اساس منبع:",
    ]
    for src, cnt in sorted(by_source.items(), key=lambda kv: -kv[1]):
        lines.append(f"  • {src}: {cnt}")

    return "\n".join(lines)

MAIN_REPLY_KB = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🔗 ساخت لینک"), KeyboardButton("📜 تاریخچه")],
        [KeyboardButton("📚 کتابخانه"), KeyboardButton("📊 آمار")],
        [KeyboardButton("❌ لغو")],
    ],
    resize_keyboard=True,
)


def media_id_from_url(url, inf=None):
    """شناسه یکتای ویدیو برای تشخیص تکراری."""
    if not url and inf:
        url = inf.get("webpage_url") or inf.get("original_url") or ""
    u = (url or "").strip()
    if inf:
        vid = inf.get("id")
        if vid and (inf.get("extractor") or "").lower().startswith("youtube"):
            return f"yt:{vid}"
        if vid and "instagram" in (inf.get("extractor") or "").lower():
            return f"ig:{vid}"
        if vid:
            return f"{inf.get('extractor', 'x')}:{vid}"
    m = re.search(r"(?:youtu\.be/|v=|shorts/)([\w-]{6,})", u)
    if m:
        return f"yt:{m.group(1)}"
    m = re.search(r"instagram\.com/(?:reel|p|tv)/([\w-]+)", u)
    if m:
        return f"ig:{m.group(1)}"
    return f"url:{u[:120]}"


def find_duplicates(media_id, url=None):
    """از تاریخچه + کاتالوگ اینستا فایل‌های تکراری موجود رو پیدا می‌کنه."""
    found = []
    for e in load_history():
        mid = e.get("media_id") or media_id_from_url(e.get("url") or "")
        if mid == media_id or (url and e.get("url") == url):
            p = e.get("path")
            if p and os.path.exists(p):
                found.append({"source": "history", "path": p, "title": e.get("title"), "ts": e.get("ts")})
            elif e.get("file_id"):
                found.append({"source": "history", "file_id": e.get("file_id"), "title": e.get("title"), "ts": e.get("ts")})
    for e in load_ig_catalog():
        mid = e.get("media_id") or media_id_from_url(e.get("url") or "")
        if mid == media_id or (url and e.get("url") == url):
            p = e.get("path")
            if p and os.path.exists(p):
                found.append({"source": "catalog", "path": p, "title": e.get("title"), "ts": e.get("saved_at")})
    return found


def build_dup_kb(media_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📂 باز کردن فایل موجود", callback_data=f"dup:open:{media_id}")],
        [InlineKeyboardButton("🔗 ساخت لینک شیر از موجود", callback_data=f"dup:share:{media_id}")],
        [InlineKeyboardButton("⬇️ دوباره دانلود کن", callback_data=f"dup:redownload:{media_id}")],
        [InlineKeyboardButton("❌ بیخیال", callback_data="dup:cancel")],
    ])


def get_chapters(inf):
    """لیست فصل‌های یوتیوب: [{title, start, end}]"""
    ch = inf.get("chapters") or []
    out = []
    dur = inf.get("duration") or 0
    for i, c in enumerate(ch):
        start = float(c.get("start_time") or 0)
        end = c.get("end_time")
        if end is None:
            if i + 1 < len(ch):
                end = float(ch[i + 1].get("start_time") or start)
            else:
                end = float(dur) if dur else start + 60
        out.append({
            "title": (c.get("title") or f"فصل {i+1}")[:60],
            "start": start,
            "end": float(end),
        })
    return out


def build_chapters_kb(chapters, selected=None):
    selected = selected or set()
    kb = []
    for i, c in enumerate(chapters[:30]):
        mark = "✅ " if i in selected else "⬜ "
        m0, s0 = divmod(int(c["start"]), 60)
        m1, s1 = divmod(int(c["end"]), 60)
        label = f"{mark}{c['title']} ({m0}:{s0:02d}-{m1}:{s1:02d})"
        kb.append([InlineKeyboardButton(label[:64], callback_data=f"ch:{i}")])
    kb.append([
        InlineKeyboardButton("✅ همه فصل‌ها", callback_data="ch:all"),
        InlineKeyboardButton("⬜ هیچکدام", callback_data="ch:none"),
    ])
    n = len(selected)
    kb.append([InlineKeyboardButton(
        f"ادامه با {n} فصل" if n else "⏭ بدون فصل (کل ویدیو / تایم دستی)",
        callback_data="ch:go",
    )])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")])
    return kb


def build_subs_kb(inf):
    """منوی زیرنویس — اولویت با فارسی."""
    auto = set((inf.get("automatic_captions") or {}).keys())
    man = set((inf.get("subtitles") or {}).keys())
    has_fa = any(x.startswith("fa") for x in auto | man)
    has_en = any(x.startswith("en") for x in auto | man)
    fa_note = "✅ موجود" if has_fa else ("از انگلیسی ترجمه" if has_en else "امتحان می‌کنیم")
    kb = [
        [InlineKeyboardButton(f"🇮🇷 زیرنویس فارسی نرم ({fa_note})", callback_data="subx:fa_soft")],
        [InlineKeyboardButton(f"🔥 زیرنویس فارسی چسبیده روی تصویر ({fa_note})", callback_data="subx:fa_burn")],
        [InlineKeyboardButton("بدون زیرنویس", callback_data="subx:no")],
        [InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")],
    ]
    if has_en and not has_fa:
        kb.insert(2, [InlineKeyboardButton(
            "🌐 انگلیسی → فارسی (ترجمه رایگان) + چسبیده",
            callback_data="subx:smart_fa_tr",
        )])
    return InlineKeyboardMarkup(kb)


def _google_translate_fa(text, max_chunk=450):
    """ترجمه رایگان EN→FA بدون API key (endpoint عمومی گوگل)."""
    import urllib.request
    import urllib.parse
    if not text or not text.strip():
        return text
    parts = []
    buf = []
    n = 0
    for w in text.split():
        if n + len(w) + 1 > max_chunk and buf:
            parts.append(" ".join(buf))
            buf, n = [w], len(w)
        else:
            buf.append(w)
            n += len(w) + 1
    if buf:
        parts.append(" ".join(buf))
    out = []
    for p in parts:
        try:
            q = urllib.parse.urlencode({
                "client": "gtx", "sl": "en", "tl": "fa", "dt": "t", "q": p,
            })
            url = "https://translate.googleapis.com/translate_a/single?" + q
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            chunk = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])
            out.append(chunk or p)
        except Exception:
            out.append(p)
        time.sleep(0.15)
    return " ".join(out)


def _groq_translate_sync(texts):
    """ترجمه‌ی دسته‌ای EN→FA با Groq (gpt-oss-120b) — روون، طبیعی و محاوره‌ای.
    برمی‌گردونه: لیست هم‌تعداد ورودی، یا None اگه ترجمه نشد.
    مقاوم: بچی که تعدادش ناهماهنگ برگرده یا خطا بده، نصف می‌شه و دوباره تلاش
    می‌شه تا سطح تک‌خط؛ روی 429 دقیقاً به اندازه‌ی «try again in» مکث می‌کنه،
    و بین بچ‌ها آهسته می‌ره تا سقف 8000 توکن‌در دقیقه‌ی کلید رایگان پر نشه."""
    key = getattr(cfg, "GROQ_API_KEY", None) or os.environ.get("GROQ_API_KEY") \
        or os.environ.get("MOVIE_GROQ_API_KEY")
    if not key or not texts:
        return None
    import requests
    import time as _time

    def _wait_from_err(msg):
        m = re.search(r"try again in ([\d.]+)s", msg or "")
        try:
            return float(m.group(1)) + 3 if m else 20.0
        except Exception:
            return 20.0

    def _ask(batch):
        numbered = "\n".join(f"{j + 1}. {t}" for j, t in enumerate(batch))
        prompt = (
            "این خط‌های زیرنویس انگلیسی رو به فارسیِ روون، طبیعی و محاوره‌ای ترجمه کن؛ "
            "جوری که یه آدم واقعاً حرف می‌زنه، نه ترجمه‌ی کتابی و ماشینی. "
            "اصطلاحات فنی رو درست و جاافتاده بگو. فقط و فقط یه آرایه‌ی JSON از رشته‌ها برگردون، "
            "دقیقاً به همون تعداد و همون ترتیب، بدون هیچ توضیح اضافه:\n\n" + numbered
        )
        try:
            r = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                json={"model": "openai/gpt-oss-120b",
                      "messages": [{"role": "user", "content": prompt}],
                      "temperature": 0.3},
                headers={"Authorization": f"Bearer {key}"},
                timeout=120,
            )
        except Exception as e:
            print(f"[sub-tr] خطای Groq: {type(e).__name__}: {e}", flush=True)
            return None
        try:
            data = r.json()
        except Exception:
            print(f"[sub-tr] Groq status={r.status_code} پاسخ نامعتبر", flush=True)
            return None
        if "choices" not in data:
            _err = (data.get("error") or {}).get("message") or str(data)[:200]
            print(f"[sub-tr] Groq status={r.status_code} err={_err}", flush=True)
            if r.status_code == 429:
                _time.sleep(_wait_from_err(_err))
            return None
        content = data["choices"][0]["message"]["content"].strip()
        content = re.sub(r"^```(json)?|```$", "", content, flags=re.MULTILINE).strip()
        m = re.search(r"\[.*\]", content, flags=re.DOTALL)
        if m:
            content = m.group(0)
        try:
            arr = json.loads(content)
        except Exception:
            print("[sub-tr] JSON نامعتبر از Groq", flush=True)
            return None
        if isinstance(arr, list) and len(arr) == len(batch):
            return [str(x).strip() for x in arr]
        print(f"[sub-tr] تعداد نامنطبق: {len(arr) if isinstance(arr, list) else '?'} به‌جای {len(batch)}", flush=True)
        return None

    def _one(text):
        for _ in range(3):
            try:
                r = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    json={"model": "openai/gpt-oss-120b",
                          "messages": [{"role": "user", "content":
                                        "این خط زیرنویس انگلیسی رو به فارسیِ روون و محاوره‌ای ترجمه کن. فقط خود ترجمه رو بنویس، بدون هیچ توضیح اضافه:\n" + text}],
                          "temperature": 0.3},
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=120,
                )
                data = r.json()
                if "choices" in data:
                    out = data["choices"][0]["message"]["content"].strip()
                    if out:
                        return out
                _err = (data.get("error") or {}).get("message") or ""
                if r.status_code == 429:
                    _time.sleep(_wait_from_err(_err))
                    continue
                return None
            except Exception as e:
                print(f"[sub-tr] خطای تک‌خط: {type(e).__name__}", flush=True)
                return None
        return None

    def _do(batch):
        for _ in range(4):
            got = _ask(batch)
            if got is not None:
                return got
        if len(batch) == 1:
            one = _one(batch[0])
            return [one] if one else None
        mid = len(batch) // 2
        left = _do(batch[:mid])
        if left is None:
            return None
        right = _do(batch[mid:])
        if right is None:
            return None
        return left + right

    out = []
    batch_size = 15
    for i in range(0, len(texts), batch_size):
        got = _do(texts[i:i + batch_size])
        if got is None:
            return None
        out.extend(got)
        _time.sleep(6)
    return out


def translate_sub_file_to_fa(path):
    """فایل srt/vtt انگلیسی را با ترجمه‌ی روون (Groq) به srt فارسی تبدیل می‌کند.
    اگه ترجمه نشد None برمی‌گردونه — دیگه فایل انگلیسی به اسم فارسی قالب نمی‌شه."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            raw = f.read()
    except Exception:
        return None
    # پارس کیوها: (تایم‌کد تمیز، متن)
    cues = []
    blocks = re.split(r"\n\s*\n", raw.replace("\r\n", "\n"))
    tc_re = re.compile(
        r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[.,]\d{3})")
    for b in blocks:
        blines = [ln for ln in b.split("\n") if ln.strip()]
        ti = next((k for k, ln in enumerate(blines) if "-->" in ln), None)
        if ti is None:
            continue
        m = tc_re.search(blines[ti])
        if m:
            tcode = f"{m.group(1).replace('.', ',')} --> {m.group(2).replace('.', ',')}"
        else:
            tcode = blines[ti].strip().replace(".", ",")
        text = " ".join(
            re.sub(r"<[^>]+>", "", ln).strip()
            for ln in blines[ti + 1:] if ln.strip())
        if text:
            cues.append((tcode, text))
    if not cues:
        return None
    fa_texts = _groq_translate_sync([t for _, t in cues])
    if not fa_texts or len(fa_texts) != len(cues):
        return None
    out_path = os.path.splitext(path)[0] + ".fa.srt"
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            for idx, ((tcode, _en), fa) in enumerate(zip(cues, fa_texts), 1):
                f.write(f"{idx}\n{tcode}\n{fa}\n\n")
        return out_path if os.path.getsize(out_path) > 20 else None
    except Exception as e:
        print(f"[sub-tr] {e}", flush=True)
        return None


async def burn_subtitle_ffmpeg(video_path, srt_path, out_path=None):
    """زیرنویس رو با ffmpeg روی ویدیو حک می‌کنه."""
    if not video_path or not srt_path or not os.path.exists(video_path) or not os.path.exists(srt_path):
        return None
    out_path = out_path or (os.path.splitext(video_path)[0] + "_sub.mp4")
    # escape path for subtitles filter
    srt_esc = srt_path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    cmd = [
        "ffmpeg", "-y", "-i", video_path,
        "-vf", f"subtitles='{srt_esc}'",
        "-c:a", "copy", out_path,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=600)
        if proc.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            return out_path
    except Exception as e:
        print(f"[burn-sub] {e}", flush=True)
    return None


def extract_caption_text(inf, prefer_langs=("fa", "en")):
    """متن زیرنویس خودکار از info yt-dlp (اگه از قبل extract شده باشه)."""
    for bag_name in ("subtitles", "automatic_captions"):
        bag = inf.get(bag_name) or {}
        for lang in prefer_langs:
            for key, entries in bag.items():
                if not key.startswith(lang):
                    continue
                if not entries:
                    continue
                # معمولاً فقط url دارن نه خود متن — برمی‌گردونیم lang برای دانلود بعدی
                return key
    return None


def _captions_to_text(raw, ext):
    """متن ساده از محتوای زیرنویس (vtt/srv/ttml/json3) استخراج می‌کنه."""
    ext = (ext or "vtt").lower()
    try:
        if ext == "json3":
            data = json.loads(raw)
            parts = []
            for ev in data.get("events") or []:
                for seg in ev.get("segs") or []:
                    t = seg.get("utf8")
                    if t:
                        parts.append(t)
            text = "".join(parts)
        else:
            # vtt / srv1 / srv2 / srv3 / ttml — پاک‌سازی ساده و مقاوم تگ‌ها/تایم‌کدها
            lines = []
            for line in raw.splitlines():
                if "-->" in line or line.strip().isdigit() or line.startswith("WEBVTT"):
                    continue
                line = re.sub(r"<[^>]+>", "", line).strip()
                if line:
                    lines.append(line)
            text = " ".join(lines)
        return re.sub(r"\s+", " ", text).strip()
    except Exception:
        return ""


async def _fetch_transcript_text(url, inf):
    """
    متن کامل زیرنویس/کپشن خودکار ویدیو رو برمی‌گردونه (بدون خلاصه‌سازی).

    به‌جای این‌که از دانلودر داخلی زیرنویس yt-dlp استفاده کنیم (که با چند
    زبان/فرمت پشت‌سرهم درخواست می‌زنه و رو یوتیوب زود ۴۲۹ می‌گیره)، فقط
    metadata رو می‌گیریم (بدون دانلود واقعی فایل) و خودمون یک درخواست HTTP
    ساده برای بهترین زیرنویس موجود می‌زنیم — با retry/backoff رو ۴۲۹.
    خروجی: (text, title, err)
    """
    try:
        cookiefile = dl.INSTA_COOKIES if dl.is_instagram_url(url) else dl.COOKIES
        opts = dl.ydl_base(cookiefile=cookiefile)
        opts.update({
            "skip_download": True,
            "quiet": True,
            "ignoreerrors": True,
        })

        def _run():
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=False)

        info = None
        last_err = None
        for attempt in range(3):
            try:
                info = await asyncio.to_thread(_run)
                if info:
                    break
            except Exception as e:
                last_err = e
                msg = str(e)
                if "429" in msg or "Too Many Requests" in msg:
                    await asyncio.sleep(6 * (attempt + 1))
                    continue
                break
        if not info:
            return None, "", (str(last_err) if last_err else "اطلاعات ویدیو گرفته نشد.")

        title = info.get("title") or (inf or {}).get("title") or ""

        track_url, track_ext = None, "vtt"
        for bag_name in ("subtitles", "automatic_captions"):
            bag = info.get(bag_name) or {}
            for lang in ("fa", "fa-IR", "en", "en-US", "en-orig"):
                found = False
                for key, entries in bag.items():
                    if not key.startswith(lang) or not entries:
                        continue
                    chosen = next((e for e in entries if e.get("ext") == "vtt"), entries[0])
                    track_url, track_ext = chosen.get("url"), chosen.get("ext", "vtt")
                    found = True
                    break
                if found:
                    break
            if track_url:
                break

        if not track_url:
            return None, title, "زیرنویس/رونوشت برای این ویدیو پیدا نشد."

        import aiohttp
        raw = None
        for attempt in range(3):
            try:
                async with aiohttp.ClientSession(trust_env=True) as sess:
                    async with sess.get(track_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        if resp.status == 429:
                            await asyncio.sleep(6 * (attempt + 1))
                            continue
                        if resp.status != 200:
                            return None, title, f"دانلود زیرنویس ناموفق (HTTP {resp.status})."
                        raw = await resp.text()
                        break
            except Exception as e:
                last_err = e
                await asyncio.sleep(3 * (attempt + 1))
        if not raw:
            return None, title, (str(last_err) if last_err else "زیرنویس مکرر ۴۲۹ داد؛ چند دقیقه دیگه امتحان کن.")

        text = _captions_to_text(raw, track_ext)
        if not text:
            return None, title, "زیرنویس/رونوشت برای این ویدیو پیدا نشد."
        return text, title, None
    except Exception as e:
        return None, "", str(e)


def _simple_summary_from_text(text):
    """خلاصه‌ی ساده (بدون AI): اول + وسط + آخر متن."""
    if not text:
        return None
    words = text.split()
    if len(words) <= 80:
        summary = text
    else:
        head = " ".join(words[:40])
        mid = " ".join(words[len(words) // 2 - 20:len(words) // 2 + 20])
        tail = " ".join(words[-40:])
        summary = f"{head}\n…\n{mid}\n…\n{tail}"
    return summary[:1500]


async def summarize_from_subs(url, inf):
    """
    خلاصه‌ی ساده (بدون AI) — اول + وسط + آخر متن زیرنویس. فقط به‌عنوان
    fallback وقتی خلاصه‌ی هوشمند (AI) در دسترس نیست استفاده می‌شه.
    """
    text, _title, err = await _fetch_transcript_text(url, inf)
    if err or not text:
        return None, err
    return _simple_summary_from_text(text), None




YOUTUBE_ID_RE = re.compile(
    r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)


def youtube_video_id(url):
    m = YOUTUBE_ID_RE.search(url or "")
    return m.group(1) if m else None


async def fetch_youtube_description_and_chapters(video_id):
    """
    توضیحات ویدیو + فصل‌هایی که خود سازنده تو توضیحات نوشته (اگه باشه) رو از
    YouTube Data API v3 می‌گیره — برای غنی‌کردن پرامپت خلاصه‌ی AI.
    اگه کلید تنظیم نشده باشه یا خطا بخوره، (None, []) برمی‌گردونه (بی‌خطر).
    """
    if not YOUTUBE_DATA_API_KEY or not video_id:
        return None, []
    import aiohttp
    try:
        params = {"part": "snippet", "id": video_id, "key": YOUTUBE_DATA_API_KEY}
        async with aiohttp.ClientSession(trust_env=True) as sess:
            async with sess.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params=params, timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                if resp.status != 200:
                    return None, []
                data = await resp.json()
        items = data.get("items") or []
        if not items:
            return None, []
        desc = (items[0].get("snippet") or {}).get("description") or ""
        chapters = []
        chap_re = re.compile(r"^\s*(\d{1,2}(?::\d{2}){1,2})\s*[-–—:]?\s*(.+)$")
        for line in desc.splitlines():
            m = chap_re.match(line)
            if m:
                chapters.append((m.group(1), m.group(2).strip()))
        return desc[:3000], chapters[:40]
    except Exception as e:
        print(f"[yt-data-api] {e}", flush=True)
        return None, []


def _prepare_transcript_for_ai(text, max_chars=200000):
    """
    برای رونوشت‌های خیلی طولانی، به‌جای بریدن خامِ فقط از اول (که باعث می‌شه
    پایان ویدیو -مثلاً کی برنده شد، امتیاز نهایی هرکس- از دست بره)، هم از اول
    هم از آخر رونوشت نگه می‌داریم. مدل‌های Gemini flash کانتکست خیلی بزرگ
    (حدود ۱ میلیون توکن) رو راحت پشتیبانی می‌کنن، پس max_chars بالا نگه‌داشته
    شده تا عملاً برای اکثر ویدیوها اصلاً بریده نشه و کل جزئیات (مثل امتیازهای
    وسط بازی) تو پرامپت بمونه؛ فقط برای رونوشت‌های واقعاً غول‌آسا یه سقف می‌ذاریم.
    """
    if not text or len(text) <= max_chars:
        return text or ""
    head_len = int(max_chars * 0.6)
    tail_len = max_chars - head_len
    return (
        text[:head_len]
        + "\n...[بخش میانی رونوشت به‌خاطر طولانی بودن حذف شد]...\n"
        + text[-tail_len:]
    )


_AI_SUMMARY_PROMPT = """
تو داری دقیقا همون کاری رو انجام میدی که قابلیت هوش مصنوعی خود یوتیوب («خلاصه‌ی ویدیو
با AI» / پنل Ask) انجام میده: از روی رونوشت واقعی ویدیو (نه از روی عنوان) یک خلاصه
دقیق و مفید بساز و چند سوال پیشنهادی مثل همون سوال‌های کوچیکی که یوتیوب زیر خلاصه
نشون میده تولید کن.

عنوان ویدیو: {title}
{extra}

رونوشت ویدیو (ممکنه بریده‌شده باشه):
\"\"\"{transcript}\"\"\"

فقط یک شیء JSON برگردون، بدون هیچ متن اضافه دور آن، دقیقا با این ساختار:
{{
  "summary": "خلاصه‌ی روان و کوتاه ویدیو در ۲ تا ۴ جمله، به فارسی",
  "key_points": ["نکته‌ی کلیدی ۱", "نکته‌ی کلیدی ۲", "..."],
  "questions": ["سوال پیشنهادی کوتاه ۱", "سوال پیشنهادی کوتاه ۲", "سوال پیشنهادی کوتاه ۳"]
}}

قواعد:
- key_points حداکثر ۶ مورد، هرکدوم یک جمله‌ی کوتاه.
- questions دقیقا ۳ سوال کوتاه و طبیعی که یک بیننده ممکنه بعد از دیدن خلاصه بپرسه
  (مثل «نتیجه‌گیری نهایی چیه؟»، «فرق X و Y چیه؟» بر اساس محتوای واقعی ویدیو).
- همه‌چیز به فارسی روان باشه، مگر اسم‌های خاص/فنی.
"""

_AI_ANSWER_PROMPT = """
تو داری مثل پنل «Ask» هوش مصنوعی خود یوتیوب، بر اساس رونوشت واقعی این ویدیو به
سوال کاربر جواب می‌دی. فقط از اطلاعاتی که تو رونوشت هست استفاده کن؛ اگه جواب تو
رونوشت نبود، صادقانه بگو که تو محتوای ویدیو به این موضوع اشاره نشده.

عنوان ویدیو: {title}

رونوشت ویدیو (ممکنه بریده‌شده باشه):
\"\"\"{transcript}\"\"\"

سوال کاربر: {question}

فقط یک شیء JSON برگردون، بدون هیچ متن اضافه دور آن، دقیقا با این ساختار:
{{"answer": "جواب کامل به فارسی روان (حداکثر ۶-۷ جمله)، بدون تکرار خود سوال"}}
"""


async def ai_summarize_video(url, inf):
    """
    خلاصه‌ی هوشمند (AI) از روی رونوشت واقعی ویدیو — دقیقا همون کاری که خلاصه‌ی
    AI خود یوتیوب انجام می‌ده. از همون پایپ‌لاین Gemini (+fallback خودکار Groq)ی
    که تو movie_bot هست استفاده می‌کنه، بدون اینکه مدل رو دستی انتخاب کنیم.
    خروجی: (result_dict یا None, transcript یا None, err یا None)
    result_dict = {"summary": str, "key_points": [...], "questions": [...]}
    """
    if not MOVIE_OK:
        return None, None, "ماژول هوش مصنوعی (movie_bot) لود نشده — نمی‌شه خلاصه‌ی AI ساخت."

    text, title, err = await _fetch_transcript_text(url, inf)
    if err or not text:
        return None, None, err or "رونوشت پیدا نشد."

    extra = ""
    vid = youtube_video_id(url)
    if vid:
        desc, chapters = await fetch_youtube_description_and_chapters(vid)
        if chapters:
            chs_txt = "\n".join(f"{t} — {label}" for t, label in chapters)
            extra += f"\nفصل‌های اعلام‌شده توسط سازنده (از توضیحات ویدیو):\n{chs_txt}\n"
        elif desc:
            extra += f"\nتوضیحات ویدیو:\n{desc[:800]}\n"

    prompt = _AI_SUMMARY_PROMPT.format(
        title=title or "نامشخص",
        extra=extra,
        transcript=_prepare_transcript_for_ai(text),
    )
    try:
        try:
            raw = await asyncio.to_thread(mv_gemini_generate, prompt, [])
        except MvQuotaExceededError:
            raise
        except Exception as e1:
            if "timed out" not in str(e1).lower() and "timeout" not in str(e1).lower():
                raise
            print(f"[ai-summary] تایم‌اوت، یک بار دیگه امتحان می‌کنیم: {e1}", flush=True)
            raw = await asyncio.to_thread(mv_gemini_generate, prompt, [])
        data = mv_gemini_extract_json(raw) or {}
        summary = str(data.get("summary") or "").strip()
        key_points = [str(x).strip() for x in (data.get("key_points") or []) if str(x).strip()][:6]
        questions = [str(x).strip() for x in (data.get("questions") or []) if str(x).strip()][:3]
        if not summary:
            return None, text, "پاسخ هوش مصنوعی خالی بود."
        return {"summary": summary, "key_points": key_points, "questions": questions, "title": title}, text, None
    except MvQuotaExceededError as e:
        return None, text, f"سهمیه‌ی رایگان هوش مصنوعی تمام شده: {e}"
    except Exception as e:
        return None, text, str(e)


async def ai_answer_question(question, transcript, title):
    if not MOVIE_OK:
        return None, "ماژول هوش مصنوعی (movie_bot) لود نشده."
    prompt = _AI_ANSWER_PROMPT.format(
        title=title or "نامشخص", transcript=_prepare_transcript_for_ai(transcript), question=question,
    )
    try:
        try:
            raw = await asyncio.to_thread(mv_gemini_generate, prompt, [])
        except MvQuotaExceededError:
            raise
        except Exception as e1:
            if "timed out" not in str(e1).lower() and "timeout" not in str(e1).lower():
                raise
            print(f"[ai-answer] تایم‌اوت، یک بار دیگه امتحان می‌کنیم: {e1}", flush=True)
            raw = await asyncio.to_thread(mv_gemini_generate, prompt, [])
        # سرویس Gemini همیشه با responseMimeType=json جواب می‌ده، پس همیشه سعی
        # کن اول JSON رو پارس کنی؛ اگه به هر دلیلی متن ساده بود، همون رو بگیر.
        data = mv_gemini_extract_json(raw)
        if isinstance(data, dict):
            answer = str(
                data.get("answer") or data.get("response") or data.get("summary")
                or data.get("text") or data.get("output") or ""
            ).strip()
        else:
            answer = str(raw or "").strip()
        return answer or None, None
    except MvQuotaExceededError as e:
        return None, f"سهمیه‌ی رایگان هوش مصنوعی تمام شده: {e}"
    except Exception as e:
        return None, str(e)


def _now_tehran():
    return datetime.now(TEHRAN_TZ)


def _tehran_str(dt=None):
    if dt is None:
        dt = _now_tehran()
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc).astimezone(TEHRAN_TZ)
    else:
        dt = dt.astimezone(TEHRAN_TZ)
    return dt.strftime("%Y-%m-%d %H:%M")


def load_ig_catalog():
    try:
        if os.path.exists(IG_CATALOG_FILE):
            with open(IG_CATALOG_FILE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def _ig_catalog_persist_file(path):
    """فایل کاتالوگ رو روی والیوم (DATA_DIR/ig_files) کپی می‌کنه تا با
    ریدیپلوی/بازسازی کانتینر پاک نشه. ریشه‌ی باگ ۲۰۲۶-۱۲-۰۷: کاتالوگ
    روی والیوم بود ولی فایل‌ها توی DOWNLOAD_DIR کانتینر می‌موندن؛ هر
    ریدیپلوی فایل‌ها رو می‌برد و «ساخت لینک» همیشه 📭 خالی نشون می‌داد،
    درحالی‌که ایندکس پر بود. خروجی: مسیر پایدار (یا همون مسیر قبلی)."""
    try:
        if not path or not os.path.isfile(path):
            return path
        data_root = os.path.abspath(DATA_DIR)
        if os.path.abspath(path).startswith(data_root + os.sep):
            return path
        dest_dir = os.path.join(DATA_DIR, "ig_files")
        os.makedirs(dest_dir, exist_ok=True)
        base = os.path.basename(path)
        dest = os.path.join(dest_dir, base)
        if os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(path):
            return dest
        if os.path.exists(dest):
            stem, ext = os.path.splitext(base)
            dest = os.path.join(
                dest_dir, f"{stem}_{int(os.path.getsize(path))}{ext}")
            if os.path.exists(dest) and os.path.getsize(dest) == os.path.getsize(path):
                return dest
        shutil.copy2(path, dest)
        print(f"[ig_catalog] فایل روی والیوم کپی شد: {dest}", flush=True)
        return dest
    except Exception as e:
        print(f"[ig_catalog] persist failed: {type(e).__name__}", flush=True)
        return path


def save_ig_catalog_entry(entry):
    """entry: path, title, kind (song|reel), url"""
    try:
        cat = load_ig_catalog()
        entry = dict(entry)
        if entry.get("path"):
            entry["path"] = _ig_catalog_persist_file(entry["path"])
        entry["saved_at"] = _now_tehran().isoformat()
        entry["id"] = entry.get("id") or f"ig{int(_now_tehran().timestamp())}{len(cat)}"
        cat.insert(0, entry)
        cat = cat[:IG_CATALOG_MAX]
        with open(IG_CATALOG_FILE, "w", encoding="utf-8") as f:
            json.dump(cat, f, ensure_ascii=False, indent=2)
        return entry
    except Exception as e:
        print(f"[ig_catalog] save failed: {e}", flush=True)
        return entry


def update_ig_catalog_file_id(path, file_id):
    """شناسه فایل تلگرام را کنار فایل محلی ذخیره می‌کند تا لینک‌های بعدی دوباره آپلود نکنند."""
    if not path or not file_id:
        return False
    try:
        cat = load_ig_catalog()
        changed = False
        for e in cat:
            if e.get("path") == path:
                if e.get("file_id") != file_id:
                    e["file_id"] = file_id
                    changed = True
        if changed:
            with open(IG_CATALOG_FILE, "w", encoding="utf-8") as f:
                json.dump(cat, f, ensure_ascii=False, indent=2)
        return changed
    except Exception as e:
        print(f"[ig_catalog] file_id save failed: {e}", flush=True)
        return False


def get_ig_catalog_file_id(path):
    if not path:
        return None
    try:
        for e in load_ig_catalog():
            if e.get("path") == path and e.get("file_id"):
                return e.get("file_id")
    except Exception:
        pass
    return None


def load_shares():
    try:
        if os.path.exists(SHARE_FILE):
            with open(SHARE_FILE, encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_shares(shares):
    try:
        with open(SHARE_FILE, "w", encoding="utf-8") as f:
            json.dump(shares, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[shares] save failed: {e}", flush=True)


def make_share_id():
    """شناسه معتبر برای start payload تلگرام: s_ + 10 کاراکتر [a-z0-9]"""
    import secrets
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    body = "".join(secrets.choice(alphabet) for _ in range(10))
    return f"s_{body}"


_PLATFORM_BASES = {
    "telegram": "https://t.me",
    "rubika": "https://rubika.ir",
    "bale": "https://ble.ir",
}


def build_share_link(share_id):
    # فرمت رسمی — بدون فاصله و کاراکتر اضافی؛ پایه بر اساس پلتفرم (env PLATFORM)
    # و با SHARE_LINK_BASE قابل اوررایده (با یا بدون جای‌نگهدار {username}/{share_id})
    base = (os.environ.get("SHARE_LINK_BASE") or "").strip()
    if base:
        if "{" in base:
            return base.format(username=BOT_USERNAME, share_id=share_id,
                               payload=share_id)
        return f"{base.rstrip('/')}/{BOT_USERNAME}?start={share_id}"
    platform = (os.environ.get("PLATFORM") or "telegram").strip().lower()
    root = _PLATFORM_BASES.get(platform, "https://t.me")
    return f"{root}/{BOT_USERNAME}?start={share_id}"


def create_share(path, title, kind, max_uses, expire_hours, password=None, file_id=None):
    """
    سهم جدید بساز و لینک معتبر برگردون.
    password: اگه باشه گیرنده باید رمز بزنه (فقط ریلز/آهنگ اینستا).
    """
    _fid = file_id or get_ig_catalog_file_id(path)
    if (not path or not os.path.exists(path)) and not _fid:
        return None, "فایل روی گوشی پیدا نشد"
    shares = load_shares()
    for _ in range(20):
        sid = make_share_id()
        if sid not in shares:
            break
    else:
        return None, "نتونستم شناسه یکتا بسازم"
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=float(expire_hours))).isoformat()
    shares[sid] = {
        "path": path,
        "title": (title or "فایل")[:100],
        "kind": kind or "file",
        "max_uses": int(max_uses),
        "used": 0,
        "expires_at": expires_at,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "password": (str(password).strip() if password else None) or None,
        # اگر فایل قبلاً توسط همین ربات به تلگرام ارسال شده، از file_id استفاده کن
        # تا گیرنده دوباره آپلودش نکند.
        "file_id": file_id or get_ig_catalog_file_id(path),
    }
    save_shares(shares)
    return build_share_link(sid), None


def get_valid_share(share_id, password=None):
    """بررسی وجود، انقضا، سقف دانلود، رمز. برمی‌گردونه (share_dict, error_code, error_msg)."""
    if not share_id or not re.match(r"^s_[a-z0-9]{6,20}$", share_id):
        return None, "invalid", "لینک نامعتبره"
    shares = load_shares()
    rec = shares.get(share_id)
    if not rec:
        return None, "invalid", "این لینک پیدا نشد یا قبلاً حذف شده"
    try:
        exp = datetime.fromisoformat(rec["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > exp:
            return None, "expired", "⏰ زمان استفاده از این لینک تموم شده."
    except Exception:
        return None, "invalid", "تاریخ انقضای لینک خراب است"
    if int(rec.get("used", 0)) >= int(rec.get("max_uses", 1)):
        return None, "limit", "🚫 ظرفیت استفاده از این لینک تموم شده."
    path = rec.get("path")
    if (not path or not os.path.exists(path)) and not rec.get("file_id"):
        return None, "missing", "فایل روی گوشی صاحب ربات دیگه نیست"
    need_pw = rec.get("password")
    if need_pw:
        if password is None:
            return rec, "need_password", "🔐 این لینک رمز داره. رمز رو بفرست."
        if str(password).strip() != str(need_pw).strip():
            return rec, "bad_password", "❌ رمز اشتباهه. دوباره بفرست."
    return rec, None, None


# کاتالوگ آهنگ‌های پیدا‌شده (جدا از ویدیو)
SONGS_FILE = os.path.join(DATA_DIR if "DATA_DIR" in dir() else ".", "found_songs.json")


def load_found_songs():
    try:
        p = os.path.join(_data_dir(), "found_songs.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def save_found_song(entry):
    try:
        p = os.path.join(_data_dir(), "found_songs.json")
        songs = load_found_songs()
        songs.insert(0, {
            **entry,
            "ts": time.time(),
        })
        songs = songs[:100]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(songs, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[songs] save failed: {e}", flush=True)


async def run_job_queue(update, ctx, jobs):
    """
    چند جاب پشت‌سرهم با نوار پیشرفت که ETA کل صف رو از سرعت واقعی دانلود نشون می‌ده.
    """
    if not jobs:
        return
    chat_id = update.effective_chat.id
    _gen0 = _CANCEL_GEN.get(str(chat_id), 0)
    n = len(jobs)
    if n == 1:
        await run_single_job(update, ctx, jobs[0])
        return
    for i, job in enumerate(jobs):
        while (QUEUE_PAUSED or str(chat_id) in _QUEUE_PAUSED_CHATS) \
                and _CANCEL_GEN.get(str(chat_id), 0) == _gen0:
            await asyncio.sleep(2)
        if _CANCEL_GEN.get(str(chat_id), 0) != _gen0:
            return  # لغو شد — بقیه‌ی صف نمی‌رن
        rem = sum(_job_size_bytes(j) for j in jobs[i + 1 :])
        # اگه حجم معلوم نیست، حداقل با تعداد باقی‌مانده حساب می‌کنیم
        qinfo = {
            "idx": i + 1,
            "total": n,
            "remaining_bytes": rem,
            "remaining_jobs": n - i - 1,
        }
        await run_single_job(update, ctx, job, queue_info=qinfo)


def consume_share(share_id):
    shares = load_shares()
    rec = shares.get(share_id)
    if not rec:
        return
    rec["used"] = int(rec.get("used", 0)) + 1
    shares[share_id] = rec
    save_shares(shares)


def owner_only(func):
    async def w(update, ctx, *a, **k):
        uid = update.effective_user.id
        if not ua.is_owner(uid):
            await update.message.reply_text("⛔ فقط مالک دسترسی داره.")
            return
        return await func(update, ctx, *a, **k)
    return w


def load_history():
    try:
        if os.path.exists(HISTORY_FILE):
            with open(HISTORY_FILE, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return []


def save_history_entry(entry):
    try:
        hist = load_history()
        hist.insert(0, entry)
        hist = hist[:HISTORY_MAX]
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[history] save failed: {e}", flush=True)


def parse_time_to_sec(s):
    """'1:30' یا '90' یا '1:02:03' → ثانیه. None اگر نامعتبر."""
    s = (s or "").strip()
    if not s:
        return None
    if re.match(r"^\d+$", s):
        return int(s)
    parts = s.split(":")
    try:
        parts = [int(p) for p in parts]
    except ValueError:
        return None
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


def parse_clip_range(text):
    """'5:00-12:30' یا '5:00 12:30' → (start_sec, end_sec) یا None."""
    text = (text or "").strip().replace("–", "-").replace("—", "-")
    m = re.match(r"^(.+?)\s*[- ]\s*(.+)$", text)
    if not m:
        return None
    a, b = parse_time_to_sec(m.group(1)), parse_time_to_sec(m.group(2))
    if a is None or b is None or b <= a:
        return None
    return (a, b)


def _quality_menu_items(inf):
    formats = inf.get("formats", []) or []
    seen = set()
    menu = []
    order = sorted(
        {f.get("height") for f in formats if f.get("vcodec") != "none" and f.get("height")},
        reverse=True,
    )
    # برای هر رزولوشن، پُربیت‌ریت‌ترین انکود انتخاب می‌شه (نه اولینِ لیست) —
    # یوتیوب برای یه کیفیت چند انکود با حجم/کیفیت متفاوت می‌ده و بات‌های
    # دانلودر بزرگ دقیقاً همین چاق‌ترین رو برمی‌دارن. (مقایسه با
    # @instadowbot به درخواست پرهام، ۲۰۲۶-۱۱-۲۸)
    def _score(f):
        t = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0)) or 0
        if not t:
            fsz = f.get("filesize") or f.get("filesize_approx") or 0
            d = inf.get("duration") or 0
            t = (fsz * 8 / d / 1000) if fsz and d else 0
        return (t, f.get("fps") or 0)

    # فرمت مستقیم (http/https با URL) به HLS ترجیح داده می‌شه: حجمش با
    # HEAD دقیق درمیاد و دانلودش هم مستقیمه. فرمت‌های visionos همشون
    # m3u8ان و بالاترین tbr رو هم دارن، پس بدون این ترجیح همهٔ ردیف‌های
    # منو HLS می‌شدن و حجم‌ها برای همیشه تقریبی (~) می‌موندن — و هیچ
    # head_sizeای هم صدا زده نمی‌شد (لاگ زندهٔ ۲۰۲۶-۱۱-۳۰).
    def _is_direct(f):
        return (f.get("protocol") or "https") in ("http", "https") and bool(f.get("url"))

    picked = []  # (res, format, cands)
    for res in order:
        if res in seen:
            continue
        cands = [f for f in formats
                 if f.get("vcodec") != "none" and f.get("height") == res]
        if not cands:
            continue
        seen.add(res)
        picked.append((res, max(cands, key=lambda f: (_is_direct(f), _score(f))), cands))

    # بهترین صدای جدا — همونی که موقع دانلود با ویدیو مرج می‌شه و حجمش
    # باید جزو حجم نهایی حساب بشه.
    audio_cands = [f for f in formats
                   if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max(audio_cands, key=lambda a: a.get("tbr") or 0) if audio_cands else None

    # حجم دقیق (درخواست پرهام ۲۰۲۶-۱۱-۳۰: «حجم درست بگه، نه تقریبی»):
    # اول filesize قطعی خودِ فرمت؛ اگه نبود، هدر Content-Length لینک
    # مستقیم با یه درخواست HEAD سبک. همهٔ HEADها موازی‌ان که منو معطل
    # نشه. فقط وقتی هیچ‌کدوم نشد می‌ریم سراغ تخمین (با علامت ~).
    def _direct(f):
        return (f.get("protocol") or "https") in ("http", "https") and bool(f.get("url"))

    need_head = {}
    for res, f, cands in picked:
        if not f.get("filesize") and _direct(f):
            need_head[f["url"]] = None
        if f.get("acodec") in (None, "none") and best_audio is not None:
            if not best_audio.get("filesize") and _direct(best_audio):
                need_head[best_audio["url"]] = None
    if need_head:
        try:
            from concurrent.futures import ThreadPoolExecutor
            urls = list(need_head)
            with ThreadPoolExecutor(max_workers=8) as ex:
                for u, sz in zip(urls, ex.map(dl.head_size, urls)):
                    need_head[u] = sz
        except Exception:
            pass

    def _exact(f):
        if f is None:
            return None
        if f.get("filesize"):
            return f["filesize"]
        if _direct(f):
            return need_head.get(f["url"])
        return None

    for res, f, cands in picked:
        fs = _exact(f)
        est = False
        if fs is not None and f.get("acodec") in (None, "none"):
            # ویدیوی بی‌صدا + صدای جدا = حجم نهایی مجموع هر دوتاست؛ اگه
            # حجم صدا معلوم نشه، عدد ناقص رو به اسم قطعی نشون نمی‌دیم.
            asz = _exact(best_audio)
            if asz is not None:
                fs = fs + asz
            else:
                fs = None
        if not fs:
            # تخمینِ آخر: filesize_approx خود یوتیوب هم تقریبیه (~ می‌خوره)
            if f.get("filesize_approx"):
                fs, est = f["filesize_approx"], True
            dur = inf.get("duration") or 0
            tbr = f.get("tbr") or ((f.get("vbr") or 0) + (f.get("abr") or 0)) or None
            if not fs and (not tbr or not dur):
                for g in cands:
                    gfs = g.get("filesize") or g.get("filesize_approx")
                    if gfs:
                        fs, est = gfs, True
                        break
                    if not tbr:
                        tbr = g.get("tbr") or None
            if not fs and tbr and dur:
                fs = tbr * 125 * dur
                if f.get("acodec") == "none":
                    fs += 128 * 125 * dur  # صدای جدا که موقع دانلود مرج می‌شه
                est = True
        size_str = dl.human_size(fs) if fs and hasattr(dl, "human_size") else ""
        if size_str and est:
            size_str = "~" + size_str
        menu.append((res, f.get("ext"), f.get("format_id"), size_str))
    return menu


def _reel_menu_title(url):
    """عنوان منوی ریلز/تیک‌تاک."""
    if dl.is_tiktok_url(url or ""):
        return "🎵 تیک‌تاک — انتخاب کن:"
    return "🎵 اینستاگرام — انتخاب کن:"


def build_ig_action_kb(batch=False, movie=True):
    """منوی اینستا/تیک‌تاک — تک‌لینک و چندلینک یکسان.
    movie=False برای تیک‌تاک: شناسایی فیلم فقط با دانلودر اینستاگرام کار می‌کنه."""
    kb = [[InlineKeyboardButton("🎵 استخراج آهنگ", callback_data="ig_audio")]]
    if movie:
        kb.append([InlineKeyboardButton("🎬 شناسایی فیلم", callback_data="ig_movie")])
    kb.append([InlineKeyboardButton("🔍 کامل‌ترین نسخه‌ی این صدا", callback_data="ig_fullaudio")])
    kb += [
        [InlineKeyboardButton("⬇️ دانلود ویدیو", callback_data="q:best")],
        [InlineKeyboardButton("⭐ انتخاب کیفیت", callback_data="ig_video_menu")],
    ]
    if batch:
        kb.append([InlineKeyboardButton(
            "🎯 یک کیفیت برای همه لینک‌ها", callback_data="bulk:menu"
        )])
        kb.append([InlineKeyboardButton("⏭️ رد کردن", callback_data="batch_skip")])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")])
    return kb


def build_quality_kb(inf, is_audio, selected=None, batch=False):
    """
    منوی کیفیت چندانتخابی — تک‌لینک و چندلینک یکسان.
    selected = set of keys مثل {'best', 'audio', '137', ...}
    """
    selected = selected or set()
    menu = _quality_menu_items(inf)
    kb = []
    for res, ext, fid, size_str in menu:
        mark = "✅ " if fid in selected else ""
        label = f"{mark}{res}p [{ext}]"
        if size_str:
            label += f" - {size_str}"
        kb.append([InlineKeyboardButton(label, callback_data=f"qt:{fid}")])
    best_mark = "✅ " if "best" in selected else ""
    kb.append([InlineKeyboardButton(f"{best_mark}⭐ بهترین کیفیت", callback_data="qt:best")])
    if not is_audio:
        audio_mark = "✅ " if "audio" in selected else ""
        kb.append([InlineKeyboardButton(f"{audio_mark}🎵 فقط صدا (MP3)", callback_data="qt:audio")])
        kb.append([InlineKeyboardButton("🔍 جستجوی موزیک", callback_data="music_search")])
        kb.append([InlineKeyboardButton("🎵 پیدا کردن آهنگ", callback_data="ytfind")])
        soft_mark = "✅ " if "subs_soft" in selected else ""
        burn_mark = "✅ " if "subs_fa" in selected else ""
        kb.append([InlineKeyboardButton(
            f"{soft_mark}📄 زیرنویس فارسی فایل جدا (.srt)", callback_data="qt:subs_soft"
        )])
        kb.append([InlineKeyboardButton(
            f"{burn_mark}🔥 زیرنویس چسبیده روی تصویر", callback_data="qt:subs_fa"
        )])
        chs = get_chapters(inf)
        if chs:
            kb.append([InlineKeyboardButton(f"📑 فصل‌های ویدیو ({len(chs)} تا)", callback_data="show_chapters")])
        kb.append([InlineKeyboardButton("🤖 خلاصه با هوش مصنوعی (AI)", callback_data="sum:video")])
        cmp_mark = "✅ " if "compress" in selected else ""
        kb.append([InlineKeyboardButton(
            f"{cmp_mark}🗜 فشرده‌سازی هوشمند بعد از دانلود", callback_data="qt:compress"
        )])
    n = len(selected)
    go_label = f"ادامه ✅ ({n} انتخاب)" if n else "ادامه ✅ (حداقل یکی انتخاب کن)"
    kb.append([InlineKeyboardButton(go_label, callback_data="qgo")])
    if batch:
        kb.append([InlineKeyboardButton("⏭️ رد کردن", callback_data="batch_skip")])
        kb.append([
            InlineKeyboardButton("⏸ توقف صف", callback_data="queue:pause"),
            InlineKeyboardButton("▶️ ادامه صف", callback_data="queue:resume"),
        ])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")])
    return kb, menu


def _build_playlist_kb(items, selected):
    """دکمه‌های انتخاب از پلی‌لیست با تیک."""
    kb = []
    for i, it in enumerate(items[:50]):
        mark = "✅ " if i in selected else "⬜ "
        t = (it.get("title") or "بدون عنوان")[:40]
        dur = it.get("duration")
        dur_str = ""
        if dur:
            m, sec = divmod(int(dur), 60)
            dur_str = f" ({m}:{sec:02d})"
        kb.append([InlineKeyboardButton(f"{mark}{t}{dur_str}", callback_data=f"pl:{i}")])
    kb.append([
        InlineKeyboardButton("✅ همه", callback_data="pl:all"),
        InlineKeyboardButton("⬜ هیچکدام", callback_data="pl:none"),
    ])
    n = len(selected)
    kb.append([InlineKeyboardButton(f"ادامه ✅ ({n} ویدیو)", callback_data="pl:go")])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")])
    return kb


def _build_priority_kb(jobs, order):
    """
    order = لیست ایندکس‌ها به ترتیب اولویت انتخاب‌شده.
    هر دکمه = یک جاب؛ با زدن، می‌ره تهِ order و عدد می‌گیره.
    """
    kb = []
    for i, job in enumerate(jobs):
        title = ((job.get("inf") or {}).get("title") or job.get("url") or "?")[:35]
        if i in order:
            pos = order.index(i)
            emoji = NUM_EMOJI[pos] if pos < len(NUM_EMOJI) else f"{pos+1}."
            label = f"{emoji} {title}"
        else:
            label = f"⬜ {title}"
        kb.append([InlineKeyboardButton(label, callback_data=f"prio:{i}")])
    n = len(order)
    if n >= len(jobs) and jobs:
        kb.append([InlineKeyboardButton("🚀 شروع دانلود با این ترتیب", callback_data="prio:start")])
    else:
        kb.append([InlineKeyboardButton(f"باقی‌مانده: {len(jobs)-n} — بزن تا اولویت بدی", callback_data="prio:noop")])
    kb.append([InlineKeyboardButton("🔄 ریست ترتیب", callback_data="prio:reset")])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")])
    return kb


def build_meta_text(inf, with_desc=True, desc_max=None):
    title = inf.get("title", "بدون عنوان")
    uploader = inf.get("channel") or inf.get("uploader") or "ناشناس"
    cid = inf.get("channel_id") or inf.get("uploader_id") or ""
    dur = inf.get("duration")
    views = inf.get("view_count")
    likes = inf.get("like_count")
    comments = inf.get("comment_count")
    desc = inf.get("description") or ""
    upload = inf.get("upload_date")
    if upload and len(upload) == 8:
        upload = f"{upload[0:4]}-{upload[4:6]}-{upload[6:8]}"
    lines = [f"📹 {title}"]
    lines.append(f"👤 {uploader}" + (f" @{cid}" if cid else ""))
    if views is not None:
        vc = f"👁 {views:,}"
        if likes is not None:
            vc += f" | 👍 {likes:,}"
        if comments is not None:
            vc += f" | 💬 {comments:,}"
        lines.append(vc)
    if upload:
        lines.append(f"📅 {upload}")
    if dur:
        m, s = divmod(int(dur), 60)
        lines.append(f"⏱ {m}:{s:02d}")
    # کپشن کامل و بی‌برش — اگر از حد تلگرام رد شد، tg_call خودش تکه‌تکه می‌فرستد
    if with_desc and desc.strip():
        d = desc.strip()
        if desc_max and len(d) > desc_max:
            d = d[:desc_max].rstrip() + " …"
        lines.append(f"💬 کپشن:\n{d}")
    return "\n".join(lines)


_GENERIC_SOUND_RE = re.compile(
    r"original\s*(sound|audio)|orijinal\s*ses|son\s*original|sonido\s*original|"
    r"suono\s*originale|som\s*original|originalton|оригинальн\w*\s*(звук|аудио)|"
    r"صدای?\s*اصلی|الصوت\s*الأصلي|原声|オリジナル",
    re.I,
)


def _norm_name(s):
    """اسم/آیدی رو برای مقایسه نرمال می‌کنه (حروف کوچک، بدون فاصله و علامت)."""
    return re.sub(r"[\W_]+", "", str(s or "").lower())


def _is_tiktok_inf(inf):
    ext = (inf.get("extractor_key") or inf.get("extractor") or "").lower()
    if "tiktok" in ext:
        return True
    return "tiktok.com" in (inf.get("webpage_url") or inf.get("original_url") or "").lower()


def _tiktok_music_lookup_sync(url):
    """
    اسم آهنگ/خواننده‌ای که خودِ تیک‌تاک برای این ویدیو ثبت کرده رو از JSON داخل صفحه
    می‌خونه (همون چیزی که بقیه‌ی رباتا نشون می‌دن). yt-dlp همیشه این فیلد رو
    برنمی‌گردونه، برای همین مستقیم می‌خونیمش.
    برمی‌گردونه dict با کلیدهای title / artist / original / account_ids یا None.
    """
    try:
        import curl_cffi.requests as _cr
    except Exception as e:
        print(f"[tiktok-page] curl_cffi نیست: {e}", flush=True)
        return None
    try:
        s = _cr.Session(impersonate="chrome")
        r = s.get(
            url, timeout=25, allow_redirects=True,
            headers={"Accept-Language": "en-US,en;q=0.9"},
        )
        html = r.text or ""
    except Exception as e:
        print(f"[tiktok-page] دریافت صفحه ناموفق: {type(e).__name__}: {e}", flush=True)
        return None

    data = None
    m = re.search(
        r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S
    )
    if m:
        try:
            data = json.loads(m.group(1))
        except Exception:
            data = None
    item = {}
    if isinstance(data, dict):
        scope = data.get("__DEFAULT_SCOPE__") or {}
        vd = scope.get("webapp.video-detail") or {}
        item = ((vd.get("itemInfo") or {}).get("itemStruct")) or {}
    if not item:
        # فرمت قدیمی‌تر صفحه
        m2 = re.search(r'<script[^>]+id="SIGI_STATE"[^>]*>(.*?)</script>', html, re.S)
        if m2:
            try:
                sigi = json.loads(m2.group(1))
                mods = sigi.get("ItemModule") or {}
                if mods:
                    item = next(iter(mods.values())) or {}
            except Exception:
                item = {}
    music = (item or {}).get("music") or {}
    print(
        f"[tiktok-page] status={getattr(r, 'status_code', '?')} html={len(html)}B "
        f"json={'yes' if data else 'no'} music_title={music.get('title')!r} "
        f"music_author={music.get('authorName')!r} original={music.get('original')!r}",
        flush=True,
    )
    title = (music.get("title") or "").strip()
    if not title:
        return None
    author = item.get("author") or {}
    if not isinstance(author, dict):
        author = {"uniqueId": str(author)}
    return {
        "title": title,
        "artist": (music.get("authorName") or "").strip(),
        "original": bool(music.get("original")),
        "account_ids": [
            x for x in (author.get("uniqueId"), author.get("nickname")) if x
        ],
    }


def extract_song_query(inf):
    """
    فقط وقتی متادیتای واقعیِ آهنگ موجود باشه یه عبارت جستجو برمی‌گردونه.
    هیچ‌وقت از روی عنوان/کپشن ویدیوی اینستاگرام حدس نمی‌زنه، چون کپشن معمولاً
    هیچ ربطی به اسم آهنگ نداره (اونجا اسم آهنگ نمی‌نویسن). اگه چیزی پیدا نشه None می‌ده.
    """
    track = (inf.get("track") or "").strip()
    artist = (inf.get("artist") or inf.get("album_artist") or "").strip()
    if not artist:
        _arts = inf.get("artists")
        if isinstance(_arts, (list, tuple)):
            artist = ", ".join(str(a).strip() for a in _arts if a).strip()

    if _is_tiktok_inf(inf):
        print(
            f"[tiktok-meta] track={track!r} artist={artist!r} "
            f"uploader={inf.get('uploader')!r} uploader_id={inf.get('uploader_id')!r}",
            flush=True,
        )
        # تیک‌تاک: برای «original sound» متادیتا اسم خودِ اکانت آپلودکننده‌ست، نه آهنگ.
        # پس اگه track/artist مثل اسم اکانت یا «صدای اصلی» بود دورش می‌ندازیم و
        # می‌ره سراغ تشخیص از روی صدا (AudD / شزام / ACRCloud) — مثل اینستا.
        accounts = set()
        for k in ("uploader", "uploader_id", "channel", "creator", "channel_id"):
            v = _norm_name(inf.get(k))
            if v:
                accounts.add(v)

        def _looks_like_account(val):
            n = _norm_name(val)
            if not n:
                return False
            for a in accounts:
                if n == a or (len(a) >= 4 and a in n) or (len(n) >= 4 and n in a):
                    return True
            return False

        if track and (_GENERIC_SOUND_RE.search(track) or _looks_like_account(track)):
            track = ""
        if artist and _looks_like_account(artist):
            artist = ""
        if track and artist:
            return f"{artist} {track}"
        if track:
            return track
        # کپشن تیک‌تاک هیچ‌وقت اسم آهنگ نیست → حدس نزن، از روی صدا تشخیص بده
        return None

    if track and artist:
        return f"{artist} {track}"
    if track:
        return track

    def _reject_if_hashtags(candidate):
        # هشتگ‌ها (#تگ #تگ...) هیچ‌وقت اسم آهنگ نیستن، حتی اگه بعد یه نماد
        # نُت موسیقی اومده باشن (خیلی از ریلزها کپشنشون فقط هشتگه)
        c = (candidate or "").strip()
        if not c:
            return None
        tokens = c.split()
        hashtag_tokens = sum(1 for tk in tokens if tk.startswith("#"))
        if "#" in c and (hashtag_tokens >= 1 or c.count("#") >= 2):
            return None
        return c

    desc = inf.get("description") or ""
    m = re.search(r"(?:Song|Track|Music|Audio|Listen to|Playing|Now playing)[\s:：\-—]+([^\n]{2,80})", desc, re.I)
    if m:
        candidate = _reject_if_hashtags(m.group(1))
        if candidate:
            return candidate
    m = re.search(r"[♫♪]\s*([^\n]{2,80})", desc)
    if m:
        candidate = _reject_if_hashtags(m.group(1))
        if candidate:
            return candidate
    return None


def _resolve_actual_audio_path(path, since_ts=None):
    """
    dl.download() بعضی وقتا مسیر/اسمی برمی‌گردونه که با فایل واقعی رو دیسک
    یکی نیست (بدون پوشه، پسوند فرق‌کرده، بعد از تبدیل صدا [id] از اسم حذف
    شده، و امثالش). به‌جای حدس زدن هر الگوی احتمالی اسم، اگه هیچ‌کدوم از
    راه‌های ساده جواب نداد، آخرین فایلی که تازه تو DOWNLOAD_DIR ساخته شده
    رو برمی‌داریم - این روش به شکل خاص اسم فایل وابسته نیست.
    """
    dl_dir = getattr(cfg, "DOWNLOAD_DIR", "")

    if path:
        p = path if os.path.isabs(path) else os.path.join(dl_dir, path) if dl_dir else path
        if os.path.exists(p):
            return p
        base = os.path.splitext(p)[0]
        for ext in (".mp3", ".m4a", ".opus", ".ogg", ".aac", ".wav", ".flac", ".webm", ".mp4"):
            cand = base + ext
            if os.path.exists(cand):
                return cand
        matches = glob.glob(base + ".*")
        if matches:
            print(f"[resolve] با glob روی اسم پایه پیدا شد: {matches[0]}", flush=True)
            return matches[0]

    # فال‌بک نهایی: جدیدترین فایلی که تازه (بعد از شروع این دانلود) تو
    # DOWNLOAD_DIR ساخته/تغییر کرده - صرف‌نظر از اینکه اسمش چیه
    if since_ts and dl_dir and os.path.isdir(dl_dir):
        best, best_mtime = None, since_ts
        for name in os.listdir(dl_dir):
            full = os.path.join(dl_dir, name)
            if not os.path.isfile(full):
                continue
            try:
                mtime = os.path.getmtime(full)
            except Exception:
                continue
            if mtime >= best_mtime:
                best_mtime, best = mtime, full
        if best:
            print(f"[resolve] با جدیدترین فایل پوشه‌ی دانلود پیدا شد: {best}", flush=True)
            return best

    print(f"[resolve] هیچ فایلی پیدا نشد (raw_path={path!r})", flush=True)
    return None


async def _shazamapi_recognize(audio_path):
    """تشخیص Shazam با پکیج pure-Python `ShazamAPI`.

    این مسیر عمداً از shazamio استفاده نمی‌کند چون shazamio روی بعضی Termuxها
    به Rust/PyO3 وابسته می‌شود. ShazamAPI قدیمی‌تر است ولی wheel خالص Python دارد.
    بهینه‌سازی سرعت: پنجره‌ها موازی اجرا می‌شن (نه پشت سر هم) + تطبیقی
    (اول ۲ پنجره، اگه پیدا نشد بقیه + حالت‌های سرعت).
    """
    if not audio_path or not os.path.exists(audio_path):
        return None

    try:
        from ShazamAPI import Shazam
    except Exception as e:
        print(
            f"[shazam-api] پکیج ShazamAPI نصب نیست/لود نشد: {e} | "
            f"نصب: pip install ShazamAPI pydub requests",
            flush=True,
        )
        return None

    # duration
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        duration = float((out or b"0").decode(errors="ignore").strip() or 0)
    except Exception:
        duration = 0.0

    if duration <= 0:
        all_starts = [0.0]
    else:
        # ۶ ثانیه برای هر fingerprint (بهینه‌سازی: کوچک‌تر = آپلود سریع‌تر)
        max_start = max(0.0, duration - 6.0)
        all_starts = sorted(set([
            0.0,
            max_start * 0.33,
            max_start * 0.66,
            max_start,
        ]))

    # تطبیقی: فاز ۱ = اول و وسط؛ فاز ۲ = بقیه (فقط اگه فاز ۱ پیدا نکرد)
    if len(all_starts) <= 2:
        phase1 = all_starts
        phase2 = []
    else:
        mid_idx = len(all_starts) // 2
        phase1 = [all_starts[0], all_starts[mid_idx]]
        phase2 = [s for s in all_starts if s not in phase1]

    clips = []

    def parse_response(resp):
        if not isinstance(resp, dict):
            return None
        # ساختار رایج ShazamAPI: matches[0].track
        matches = resp.get("matches") or []
        candidates = []
        for m in matches:
            if not isinstance(m, dict):
                continue
            t = m.get("track") or m
            if isinstance(t, dict):
                candidates.append(t)
        if isinstance(resp.get("track"), dict):
            candidates.append(resp["track"])

        for t in candidates:
            title = str(t.get("title") or "").strip()
            artist = str(t.get("subtitle") or t.get("artist") or "").strip()
            if title and artist:
                return {"title": title, "artist": artist, "score": 1.0,
                        "isrc": (t.get("isrc") or "").strip() or None,
                        "hub": t.get("hub") or {},
                        "providers": t.get("providers") or []}
        return None

    def _recognize_sync(clip_path):
        # ShazamAPI has two incompatible public APIs in the wild:
        # 0.0.2 uses Shazam(songData).recognizeSong(), while newer
        # forks use Shazam().recognize_song(path). Support both.
        gen = None
        try:
            sh = Shazam()
            method = getattr(sh, "recognize_song", None)
            if callable(method):
                gen = method(clip_path)
        except TypeError:
            gen = None
        except Exception:
            gen = None
        if gen is None:
            with open(clip_path, "rb") as fh:
                song_data = fh.read()
            sh = Shazam(song_data)
            method = getattr(sh, "recognizeSong", None)
            if not callable(method):
                raise RuntimeError(
                    "نسخه ShazamAPI نه recognize_song دارد نه recognizeSong"
                )
            gen = method()
        for item in gen:
            if isinstance(item, tuple) and len(item) == 2:
                _offset, response = item
            else:
                response = item
            result = parse_response(response)
            if result:
                return result
        return None

    async def _try_window(start, tag, speed_ratio=None):
        """یه پنجره رو برش بزن و تشخیص بده. برمی‌گردونه result یا None."""
        suffix = f"{tag}" + (f"_sp{str(speed_ratio).replace('.', '_')}" if speed_ratio else "")
        clip = f"{audio_path}.shazamapi_{suffix}.mp3"
        clips.append(clip)
        try:
            if speed_ratio:
                af = f"asetrate=16000*{speed_ratio},aresample=16000"
                cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", audio_path,
                       "-t", "6", "-vn", "-ac", "1",
                       "-af", af, "-codec:a", "libmp3lame", "-b:a", "128k", clip]
            else:
                cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", audio_path,
                       "-t", "6", "-vn", "-ac", "1", "-ar", "16000",
                       "-codec:a", "libmp3lame", "-b:a", "128k", clip]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await proc.wait()
            if not os.path.exists(clip) or os.path.getsize(clip) < 1000:
                return None
            result = await asyncio.to_thread(_recognize_sync, clip)
            if result:
                label = f"speed={speed_ratio}" if speed_ratio else f"window start={start:.1f}s"
                print(f"[shazam-api] {label} → {result['artist']} - {result['title']}", flush=True)
            return result
        except Exception as e:
            print(f"[shazam-api] {tag} خطا: {type(e).__name__}", flush=True)
            return None

    async def _run_phase(items):
        """items: لیست (start, tag, speed_ratio). موازی اجرا کن، اولینی که پیدا شد برگردون."""
        if not items:
            return None
        results = await asyncio.gather(
            *[_try_window(s, t, r) for s, t, r in items],
            return_exceptions=True)
        for r in results:
            if r and not isinstance(r, Exception):
                return r
        return None

    try:
        # فاز ۱: ۲ پنجره موازی
        result = await _run_phase([(s, f"p1_{i}", None) for i, s in enumerate(phase1)])
        if result:
            return result
        print("[shazam-api] فاز ۱ پیدا نکرد → فاز ۲", flush=True)

        # فاز ۲: بقیه پنجره‌ها + حالت‌های سرعت، همه موازی
        # ریلزهای فانک/ریمیکس/سریع‌شده معمولاً pitch و tempo‌شون یکنواخت
        # عوض شده، پس با asetrate دو نسبت رایج رو امتحان می‌کنیم
        mid_start = phase1[len(phase1) // 2] if phase1 else 0.0
        phase2_items = [(s, f"p2_{i}", None) for i, s in enumerate(phase2)]
        phase2_items.append((mid_start, "p2_sp125", 1.25))
        phase2_items.append((mid_start, "p2_sp08", 0.8))
        result = await _run_phase(phase2_items)
        if result:
            return result
    finally:
        for clip in clips:
            try:
                if os.path.exists(clip):
                    os.remove(clip)
            except Exception:
                pass

    print("[shazam-api] نتیجه‌ای پیدا نشد", flush=True)
    return None


async def _acr_recognize(audio_path):
    """ACRCloud V1 audio recognition with correct HMAC-SHA1/Base64 signing.

    Important: ACRCloud V1 expects Base64(HMAC-SHA1(...)), NOT the hex digest.
    We also include sample_bytes and try several short windows because Reels
    often contain the useful music only in the middle/end of the clip.
    """
    host = str(getattr(cfg, "ACR_HOST", "") or "").strip()
    key = str(getattr(cfg, "ACR_ACCESS_KEY", "") or "").strip()
    secret = str(getattr(cfg, "ACR_ACCESS_SECRET", "") or "").strip()
    if not (host and key and secret):
        print("[acr] تنظیمات ACRCloud ست نشده، رد شد", flush=True)
        return None
    if not audio_path or not os.path.exists(audio_path):
        return None

    try:
        import hmac, hashlib, base64, unicodedata
        import aiohttp
    except Exception as e:
        print(f"[acr] Import خطا: {e}", flush=True)
        return None

    # Users sometimes paste https://host or a trailing slash from the ACR panel.
    host = re.sub(r"^https?://", "", host, flags=re.I).strip().rstrip("/")
    endpoint = "/v1/identify"
    url = f"https://{host}{endpoint}"

    # Get duration once. ACRCloud recommends short samples and only recognizes
    # the first ~12 seconds of an uploaded sample.
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        duration = float((out or b"0").decode(errors="ignore").strip() or 0)
    except Exception:
        duration = 0.0

    # Three 10-second windows: beginning, middle and end. This is much more
    # reliable for Reels than sending only the first 15 seconds.
    if duration > 0:
        starts = [0.0]
        if duration > 14:
            starts.append(max(0.0, duration / 2.0 - 5.0))
        if duration > 22:
            starts.append(max(0.0, duration - 10.0))
    else:
        starts = [0.0, 10.0, 20.0]

    async def make_clip(start, idx):
        clip = f"{audio_path}.acr_{idx}.mp3"
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-ss", f"{max(0.0, start):.2f}",
                "-t", "10", "-i", audio_path,
                "-vn", "-ac", "1", "-ar", "22050", "-b:a", "48k", clip,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.communicate()
            if os.path.exists(clip) and os.path.getsize(clip) > 1000:
                return clip
        except Exception as e:
            print(f"[acr] برش پنجره {idx} ناموفق: {e}", flush=True)
        return None

    async def recognize_clip(clip, idx):
        try:
            with open(clip, "rb") as fh:
                audio_data = fh.read()
        except Exception as e:
            print(f"[acr] خواندن کلیپ {idx} ناموفق: {e}", flush=True)
            return None

        # ACRCloud V1 signature contract:
        # POST + /v1/identify + access_key + data_type + signature_version + timestamp
        # then Base64 of the raw HMAC-SHA1 digest.
        timestamp = str(int(time.time()))
        data_type = "audio"
        sig_version = "1"
        string_to_sign = "\n".join([
            "POST", endpoint, key, data_type, sig_version, timestamp
        ])
        digest = hmac.new(
            secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        signature = base64.b64encode(digest).decode("ascii")

        data = {
            "access_key": key,
            "sample_bytes": str(len(audio_data)),
            "timestamp": timestamp,
            "signature": signature,
            "data_type": data_type,
            "signature_version": sig_version,
        }

        print(
            f"[acr] window={idx} start={starts[idx]:.1f}s size={len(audio_data)} bytes",
            flush=True,
        )

        try:
            form = aiohttp.FormData()
            for k, v in data.items():
                form.add_field(k, v)
            form.add_field(
                "sample", audio_data,
                filename=f"reel_{idx}.mp3",
                content_type="audio/mpeg",
            )
            conn = aiohttp.TCPConnector(family=socket.AF_INET)
            timeout = aiohttp.ClientTimeout(total=75)
            async with aiohttp.ClientSession(connector=conn) as session:
                async with session.post(
                    url, data=form, timeout=timeout,
                    headers={"User-Agent": "bridge_bot/1.0"},
                ) as r:
                    raw = await r.read()
                    if r.status != 200:
                        print(f"[acr] HTTP {r.status}: {raw[:180]!r}", flush=True)
                        return None
        except Exception as e:
            print(f"[acr] خطای درخواست window={idx}: {type(e).__name__}: {e}", flush=True)
            return None

        try:
            js = json.loads(raw)
            status = js.get("status") or {}
            code = status.get("code")
            if code != 0:
                print(f"[acr] window={idx} کد {code}: {status.get('msg')}", flush=True)
                return None
            music = ((js.get("metadata") or {}).get("music") or [])
            if not music:
                print(f"[acr] window={idx}: آهنگی پیدا نشد", flush=True)
                return None

            # Pick the highest-confidence result instead of blindly taking [0].
            def confidence(item):
                sc = item.get("score")
                if isinstance(sc, dict):
                    sc = sc.get("confidence")
                try:
                    return float(sc or 0)
                except Exception:
                    return 0.0

            m = max(music, key=confidence)
            title = (m.get("title") or "").strip()
            artists = m.get("artists") or []
            artist = ((artists[0].get("name") if artists else "") or "").strip()
            score = confidence(m)
            if not title:
                return None
            print(f"[acr] window={idx} → {artist} - {title} (score={score:.1f})", flush=True)
            return {"title": title, "artist": artist, "score": score, "window": idx,
                    "external_ids": m.get("external_ids") or {},
                    "external_metadata": m.get("external_metadata") or {}}
        except Exception as e:
            print(f"[acr] پارس جواب ناموفق window={idx}: {e} | raw={raw[:200]!r}", flush=True)
            return None

    results = []
    clips = []
    try:
        # پنجره‌ها موازی اجرا می‌شن (قبلاً پشت سر هم بودن). شرط اجماع
        # پایین دست نخورده: هنوز همه‌ی پنجره‌ها چک می‌شن و حداقل ۲ پنجره
        # باید روی یک آهنگ توافق کنن — تک‌نتیجه‌ی ACR (حتی با امتیاز ۱۰۰)
        # به‌تنهایی قبول نیست، چون قبلاً false-positive دیده شده.
        _made = await asyncio.gather(
            *[make_clip(start, idx) for idx, start in enumerate(starts)],
            return_exceptions=True)
        _rec_jobs = []
        for idx, clip in enumerate(_made):
            if not clip or isinstance(clip, Exception):
                continue
            clips.append(clip)
            _rec_jobs.append(recognize_clip(clip, idx))
        for res in await asyncio.gather(*_rec_jobs, return_exceptions=True):
            if res and not isinstance(res, Exception):
                results.append(res)
    finally:
        for clip in clips:
            try:
                if os.path.exists(clip):
                    os.remove(clip)
            except Exception:
                pass

    if not results:
        return None

    # Prefer the highest confidence, but if two windows agree on the same
    # normalized track, boost it slightly and use that consensus.
    def norm(v):
        v = unicodedata.normalize("NFKC", str(v or "").lower())
        v = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", v)
        v = re.sub(r"[^\w\u0600-\u06ff]+", " ", v, flags=re.UNICODE)
        return re.sub(r"\s+", " ", v).strip()

    grouped = {}
    for r in results:
        k = (norm(r.get("artist")), norm(r.get("title")))
        grouped.setdefault(k, []).append(r)
    best_group = max(
        grouped.values(),
        key=lambda rs: (
            len(rs),
            max(float(x.get("score") or 0) for x in rs),
        ),
    )

    # IMPORTANT: never trust a single ACRCloud hit for an Instagram Reel.
    # We already observed a false 100/100 result. Require the same track in
    # at least two independent windows. A false positive is worse than
    # returning "not found".
    if len(best_group) < 2:
        only = max(best_group, key=lambda x: float(x.get("score") or 0))
        print(
            f"[acr] تک‌نتیجه رد شد (جلوگیری از false-positive): "
            f"{only.get('artist')} - {only.get('title')} "
            f"(score={float(only.get('score') or 0):.1f})",
            flush=True,
        )
        return None

    best = max(
        best_group,
        key=lambda x: float(x.get("score") or 0),
    ).copy()
    best["score"] = min(100.0, float(best.get("score") or 0) + 10.0)
    print(
        f"[acr] consensus {len(best_group)} windows: "
        f"{best.get('artist')} - {best.get('title')} "
        f"(score={float(best.get('score') or 0):.1f})",
        flush=True,
    )
    return best


def _acr_cover_identify(audio_path):
    """موتور کاور/ملودی ACR File Scanning (acr_fs.py) — سینک؛ از
    asyncio.to_thread صدا می‌شه. None یعنی توکن نیست / مچی نبود / خطا."""
    try:
        import acr_fs
    except Exception as e:
        print(f"[song-id] acr_fs ایمپورت نشد: {type(e).__name__}", flush=True)
        return None
    try:
        return acr_fs.identify_file(audio_path)
    except Exception as e:
        print(f"[song-id] acr_fs خطا: {type(e).__name__}", flush=True)
        return None


async def _audd_recognize(audio_path, token):
    """تشخیص مقاوم‌تر آهنگ از چند پنجره‌ی هم‌پوشان با AudD."""
    import aiohttp
    import unicodedata
    from collections import Counter

    if not audio_path or not os.path.exists(audio_path):
        return None

    # طول فایل را می‌گیریم تا برای ریلزهای کوتاه، offset نامعتبر نسازیم.
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        duration = float((out or b"0").decode(errors="ignore").strip() or 0)
    except Exception:
        duration = 0.0

    if duration > 0:
        points = sorted(set([0.0, duration*0.30, duration*0.60, duration*0.75]))[:4]
    else:
        points = [0.0, 6.0, 12.0, 18.0]

    def norm(s):
        s = unicodedata.normalize("NFKC", str(s or "").strip().lower())
        s = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", s)
        s = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", s)
        return re.sub(r"\s+", " ", s).strip()

    def key(r):
        return f"{norm(r.get('artist'))}|{norm(r.get('title'))}"

    hits = []

    async def one_window(start, dur, _retry=True):
        clip = f"{audio_path}_audd_{int(start*10)}.mp3"
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", audio_path,
                "-t", f"{dur:.2f}", "-vn", "-ac", "2", "-ar", "44100",
                "-codec:a", "libmp3lame", "-b:a", "160k", clip,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            if not os.path.exists(clip) or os.path.getsize(clip) <= 1000:
                return None
            form = aiohttp.FormData()
            form.add_field("api_token", token)
            form.add_field("return", "apple_music,spotify")
            with open(clip, "rb") as f:
                form.add_field("file", f, filename="reel_audio.mp3", content_type="audio/mpeg")
                async with aiohttp.ClientSession(trust_env=True) as sess:
                    async with sess.post("https://api.audd.io/", data=form,
                                         timeout=aiohttp.ClientTimeout(total=45)) as resp:
                        raw = await resp.text()
            try:
                data = json.loads(raw)
            except Exception:
                data = {}
            result = (data or {}).get("result")
            if isinstance(result, dict) and (result.get("title") or "").strip():
                # قانون پرهام (۲۰۲۶-۱۲-۰۳): نمره‌ی واقعی بالا → قبول فوری؛
                # نمره پایین یا نبودِ نمره → سخت‌گیری (اجماع چند پنجره).
                # AudD معمولاً اصلاً فیلد score نمی‌فرسته؛ قبلاً نبودِ score
                # به‌صورت ۱٫۰ جعل می‌شد و هر تک‌مچ کاذبی (مثل Busy Body روی
                # ریلز Subtronics) «مطمئن» قبول می‌شد. از حالا نمره صادقانه
                # نگه داشته می‌شه: نبودِ score یعنی score=0 و _score_real=False
                # و قبول فقط با نمره‌ی واقعی ≥۰٫۷ یا اجماع ≥۲ پنجره ممکنه.
                _raw_score = result.get("score")
                try:
                    result["score"] = float(_raw_score) if _raw_score is not None else 0.0
                except Exception:
                    result["score"] = 0.0
                result["_score_real"] = _raw_score is not None
                result["_win_start"] = float(start)
                result["_win_end"] = float(start) + float(dur)
                _sc_disp = f"{result['score']:.2f}" if _raw_score is not None else "n/a"
                print(f"[audd] window ss={start:.1f}s → {result.get('artist')} - {result.get('title')} (score={_sc_disp})", flush=True)
                return result
            if isinstance(data, dict) and data.get("error"):
                print(f"[audd] window ss={start:.1f}s error: {data.get('error')}", flush=True)
        except (aiohttp.ClientConnectionError, aiohttp.ServerDisconnectedError, asyncio.TimeoutError) as e:
            # خطای شبکه‌ای موقتی — یک بار دیگر امتحان کن قبل از ول کردن.
            print(f"[audd] window {start:.1f}s: خطای موقت شبکه ({e}) — تلاش دوباره...", flush=True)
            if _retry:
                await asyncio.sleep(1.5)
                return await one_window(start, dur, _retry=False)
        except Exception as e:
            print(f"[audd] window {start:.1f}s: {e}", flush=True)
        finally:
            try:
                if os.path.exists(clip): os.remove(clip)
            except Exception:
                pass
        return None

    # قبلاً 3 پنجره‌ی 20+ ثانیه‌ای و شرط 2/3 داشتیم؛ یک ریلز می‌تواند فقط
    # در یک پنجره‌ی تمیز match شود. اینجا 4 پنجره‌ی کوتاه‌تر و هم‌پوشان داریم.
    # پنجره‌ها موازی اجرا می‌شن (قبلاً پشت سر هم بودن و هرکدوم چند ثانیه
    # می‌سوزوندن)؛ رأی‌گیری و منطق اطمینان پایین دقیقاً مثل قبله.
    _win_args = []
    for start in points:
        if duration > 0 and start >= duration:
            continue
        dur = min(15.0, max(3.0, duration-start) if duration > 0 else 15.0)
        _win_args.append((start, dur))
    for r in await asyncio.gather(
            *[one_window(s, d) for s, d in _win_args],
            return_exceptions=True):
        if r and not isinstance(r, Exception):
            hits.append(r)

    if not hits:
        print("[audd] هیچ پنجره‌ای match نشد", flush=True)
        return None

    counts = Counter(key(h) for h in hits)
    ranked = counts.most_common()

    def _independent_votes(hit_list):
        """تعداد مشاهده‌های مستقل: بیشترین زیرمجموعه‌ی پنجره‌های
        ناهم‌پوشان (حرصی بر اساس زمان پایان). روی ریلز کوتاه همه‌ی
        پنجره‌ها روی هم می‌افتند و اجماع ۴/۴ در واقع فقط یک مشاهده
        است — ۲۰۲۶-۱۲-۰۵، ریلز DghxImgsJw2 (۱۲ ثانیه): هر ۴ پنجره‌ی
        AudD آهنگ اشتباه «واسه دل بلا شدی» را برگرداند درحالی‌که صدا
        «تو نگاه کن» بود؛ Shazam درست می‌گفت ولی مسابقه با اجماع
        کاذبِ AudD همان اول تمام شد."""
        spans = sorted(
            (float(h.get("_win_start", 0.0)), float(h.get("_win_end", 0.0)))
            for h in hit_list)
        n = 0
        last_end = -1e18
        for s, e in spans:
            if s >= last_end - 1e-9:
                n += 1
                last_end = e
        return n

    # 2+ پنجره‌ی یکسان = اجماع، و اجماع خودش مسیر سخت‌گیرانه‌ی قبول است.
    # تنها استثنا: اگه AudD نمره‌ی واقعی فرستاده و همه‌ی نمره‌های واقعیِ اون
    # آهنگ زیر ۰٫۷ بودن، یعنی خود سرویس هم مطمئن نیست → رد.
    AUDD_MIN_SCORE = 0.7
    if ranked and ranked[0][1] >= 2:
        best = ranked[0][0]
        best_hits = [h for h in hits if key(h) == best]
        real_scores = [h.get("score", 0.0) for h in best_hits if h.get("_score_real")]
        if real_scores and max(real_scores) < AUDD_MIN_SCORE:
            print(f"[audd] رد شد (score واقعی پایین {max(real_scores):.2f} < {AUDD_MIN_SCORE}): {best_hits[0].get('artist')} - {best_hits[0].get('title')}", flush=True)
            return None
        eff = _independent_votes(best_hits)
        for h in best_hits:
            if key(h) == best:
                h["votes"] = eff
                print(f"[audd] confirmed {ranked[0][1]}/{len(hits)} → {h.get('artist')} - {h.get('title')} (مشاهده‌ی مستقل: {eff})", flush=True)
                return h

    # تک‌مچ فقط وقتی قبول است که نمره‌ی واقعی و بالا داشته باشد (قانون
    # پرهام: نمره بالا → قبول درجا). تک‌مچِ بی‌نمره دقیقاً همان false-positive
    # کلاسیک است (Busy Body روی ریلز Subtronics، ۲۰۲۶-۱۲-۰۳) → رد می‌شود تا
    # بقیه‌ی موتورها نظر بدهند و اگر هیچ‌کدام تأیید نکردند، کار به حدس کور
    # نرسد.
    if len(hits) == 1:
        h = hits[0]
        if h.get("_score_real") and h.get("score", 0.0) >= AUDD_MIN_SCORE:
            h["votes"] = 1
            print(f"[audd] single match با نمره‌ی واقعی بالا ({h.get('score', 0.0):.2f}) → {h.get('artist')} - {h.get('title')}", flush=True)
            return h
        print(f"[audd] single match بدون نمره‌ی واقعی بالا رد شد (جلوگیری از false-positive): {h.get('artist')} - {h.get('title')}", flush=True)
        return None

    # اگر نتایج متناقض بودند، قبل از رأی‌گیری ساده یک نکته‌ی مهم را چک می‌کنیم:
    # در ریلز/ادیت‌ها ممکن است چند ثانیه‌ی اول صدای دیگری، دیالوگ یا موزیکِ روی
    # تصویر باشد و آهنگ اصلی فقط در انتهای کلیپ شنیده شود. در این حالت «۳ از ۴»
    # می‌تواند با رأی‌گیری ساده عملاً آهنگ اشتباه را برنده کند.
    # بنابراین دو پنجره‌ی مستقل از انتهای صدا می‌گیریم؛ اگر هر دو یک آهنگ را تأیید
    # کردند، آن نتیجه از رأی‌های پراکنده‌ی ابتدای ریلز معتبرتر است.
    if len(ranked) > 1 and duration > 0:
        tail_starts = []
        for offset in (8.0, 4.0):
            st = max(0.0, duration - offset)
            if not any(abs(st-x) < 0.5 for x in tail_starts):
                tail_starts.append(st)
        tail_hits = []
        for st in tail_starts:
            tail = await one_window(st, min(8.0, max(3.0, duration-st)))
            if tail:
                tail_hits.append(tail)
                print(f"[audd] tail verify ss={st:.1f}s → {tail.get('artist')} - {tail.get('title')}", flush=True)
        tail_counts = Counter(key(h) for h in tail_hits)
        if tail_counts:
            tail_best_key, tail_n = tail_counts.most_common(1)[0]
            if tail_n >= 2:
                chosen = next(h for h in reversed(tail_hits) if key(h) == tail_best_key)
                print(f"[audd] tail confirmed {tail_n}/{len(tail_hits)} → {chosen.get('artist')} - {chosen.get('title')}", flush=True)
                if chosen.get("_score_real") and chosen.get("score", 0.0) < AUDD_MIN_SCORE:
                    print(f"[audd] tail confirmed ولی score واقعی پایین ({chosen.get('score', 0.0):.2f}) → رد شد", flush=True)
                    return None
                chosen["votes"] = tail_n
                return chosen
            # اگر فقط یک پنجره‌ی انتهایی جواب داد ولی همان نتیجه یکی از کاندیدهای
            # قبلی هم هست، آن را به‌عنوان تأیید مستقل در نظر می‌گیریم.
            if len(tail_hits) == 1 and key(tail_hits[0]) in counts:
                chosen = tail_hits[0]
                chosen["votes"] = 2
                print(f"[audd] tail tie-break → {chosen.get('artist')} - {chosen.get('title')}", flush=True)
                return chosen

        # تأیید مرکزی را فقط بعد از بررسی انتهای کلیپ انجام بده.
        center_start = max(0.0, (duration * 0.5 - 6.0))
        verify_dur = min(15.0, max(3.0, duration-center_start))
        verify = await one_window(center_start, verify_dur)
        if verify and key(verify) in counts:
            print(f"[audd] center verification → {verify.get('artist')} - {verify.get('title')}", flush=True)
            _vh = next(h for h in hits if key(h) == key(verify))
            _vh["votes"] = 2
            return _vh

    print(f"[audd] ambiguous: {len(hits)} hits / {len(counts)} different results → lyrics fallback", flush=True)
    return None


async def _transcribe_audio_for_lyrics(audio_path):
    """
    رونویسی صدا برای گرفتن متن شعر — فارسی یا هر زبان دیگه (خارجی/فانک هم می‌تونه باشه،
    پس زبان رو اجبار نمی‌کنیم، Whisper خودش auto-detect می‌کنه).
    اولویت: Groq Whisper با temperature=0 (کمتر حدس/هذیان‌گویی می‌کنه؛ مشکل قبلی که
    «گمشد» رو «گمشو» می‌شنید بیشتر به‌خاطر یه پنجرهٔ کوتاه/بی‌کیفیت بود، نه زبان)
    → وگرنه Google Web Speech رایگان (چند پنجرهٔ زمانی، نه فقط ۰ تا ۲۰ ثانیهٔ
    اول که اغلب موزیک بی‌کلامه).
    """
    # 1) Groq Whisper — کل فایل، بدون اجبار به زبان خاص (چون ممکنه آهنگ خارجی/فانک
    # هم باشه، نه فقط فارسی) — auto-detect خودش زبان رو تشخیص می‌ده. برای دقت
    # از temperature=0 استفاده می‌کنیم که کمتر حدس/هذیان‌گویی کنه.
    if getattr(cfg, "GROQ_API_KEY", None):
        try:
            segs = await _groq_transcribe(audio_path)
            if segs:
                text = " ".join((s.get("text") or "").strip() for s in segs if s.get("text"))
                if text and len(text.strip()) > 8:
                    print(f"[lyrics-fb] Groq transcript: {text[:120]}", flush=True)
                    return text.strip()
        except Exception as e:
            print(f"[lyrics-fb] Groq: {e}", flush=True)

    # 2) Google free via speech_recognition — چند پنجره (خیلی از ریلزها ۵-۸ ثانیهٔ
    # اول رو موزیک بی‌کلام/اینترو دارن، نه شعر)
    try:
        import speech_recognition as sr
        r = sr.Recognizer()
        best_text = None
        for start in ("0", "8", "20"):
            wav_path = audio_path + f"_sr_{start}.wav"
            try:
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-ss", start, "-i", audio_path, "-t", "18",
                    "-ar", "16000", "-ac", "1", wav_path,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
                if not (os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000):
                    continue

                def _recog(path=wav_path):
                    with sr.AudioFile(path) as source:
                        audio = r.record(source)
                    # اول فارسی، بعد انگلیسی
                    for lang in ("fa-IR", "en-US"):
                        try:
                            return r.recognize_google(audio, language=lang)
                        except Exception:
                            continue
                    return None

                text = await asyncio.to_thread(_recog)
                if text and len(text.strip()) > 8:
                    print(f"[lyrics-fb] Google STT (ss={start}): {text[:120]}", flush=True)
                    # اولین پنجره‌ای که متن معنادار داد کافیه؛ اگه بعداً طولانی‌تر
                    # پیدا شد جایگزینش می‌کنیم
                    if not best_text or len(text) > len(best_text):
                        best_text = text.strip()
                    if len(best_text) > 20:
                        break
            except Exception as e:
                print(f"[lyrics-fb] STT window {start}: {e}", flush=True)
            finally:
                try:
                    if os.path.exists(wav_path):
                        os.remove(wav_path)
                except Exception:
                    pass
        if best_text:
            return best_text
    except ImportError:
        print("[lyrics-fb] speech_recognition نصب نیست — pip install SpeechRecognition", flush=True)
    except Exception as e:
        print(f"[lyrics-fb] STT ناموفق: {e}", flush=True)
    return None


def _lyrics_phrase_for_search(transcript):
    """از رونوشت، یه عبارت قابل جستجو برای پیدا کردن آهنگ می‌سازه."""
    if not transcript:
        return None
    # پاکسازی
    t = re.sub(r"\s+", " ", transcript).strip()
    # حذف کلمات خیلی کوتاه تکراری
    words = [w for w in re.split(r"[^\w\u0600-\u06FF]+", t) if len(w) > 1]
    if len(words) < 3:
        return t[:80] if len(t) >= 8 else None
    # ۳ تا ۱۰ کلمهٔ میانی معمولاً شعر مشخص‌تری می‌ده
    if len(words) <= 12:
        phrase = " ".join(words)
    else:
        mid = len(words) // 3
        phrase = " ".join(words[mid:mid + 10])
    return phrase.strip() or None


def _song_cache_get(url):
    """برگردوندن نتیجه کش‌شده تشخیص آهنگ (اگه معتبر باشه)."""
    try:
        key = _canon_url(url) or url
        rec = _SONG_RESULT_CACHE.get(key)
        if not rec:
            return None
        result, ts = rec
        if time.time() - ts > _SONG_RESULT_CACHE_TTL:
            _SONG_RESULT_CACHE.pop(key, None)
            return None
        return result
    except Exception:
        return None


def _song_cache_set(url, result):
    """ذخیره نتیجه تشخیص آهنگ در کش."""
    try:
        if result is None:
            return
        key = _canon_url(url) or url
        if len(_SONG_RESULT_CACHE) >= _SONG_RESULT_CACHE_MAX:
            # حذف قدیمی‌ترین‌ها
            oldest = sorted(_SONG_RESULT_CACHE.items(), key=lambda kv: kv[1][1])[:50]
            for k, _ in oldest:
                _SONG_RESULT_CACHE.pop(k, None)
        _SONG_RESULT_CACHE[key] = (result, time.time())
    except Exception:
        pass


def _instagram_embed_song_name(url):
    """مسیر سریع: اسم آهنگ رو از خود صفحه اینستا بخون (بدون دانلود صدا).

    فقط وقتی جواب میده که ریلز از موزیک کتابخونه اینستا استفاده کرده باشه.
    برای Original audio برمی‌گردونه None (باید از روی صدا تشخیص داده بشه).
    برمی‌گردونه (query, artist, title) یا None.
    """
    try:
        if "instagram.com" not in (url or ""):
            return None
        embed_url = url.split("?")[0].rstrip("/") + "/embed/"
        # از تونل (DL_PROXY) برو — درخواست مستقیم از آی‌پی دیتاسنتر رو
        # اینستا ریست می‌کنه (درس ۲۰۲۶-۱۲-۰۳: embed با HTTPError می‌مرد).
        import curl_cffi.requests as _cr
        _px = os.environ.get("DL_PROXY", "").strip()
        _s = _cr.Session(impersonate="chrome")
        _hdr = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
        }
        # اول مستقیم (تونل ریلوی مرده‌ست — مدرک ۲۰۲۶-۱۲-۰۳)، اگه نشد با پروکسی
        raw = None
        _last_exc = None
        _tries = [None]
        if _px:
            _tries.append({"http": _px, "https": _px})
        for _proxies in _tries:
            try:
                _resp = _s.get(embed_url, headers=_hdr, proxies=_proxies, timeout=15)
                raw = _resp.text
                break
            except Exception as _e:
                _last_exc = _e
        if raw is None:
            raise _last_exc if _last_exc else RuntimeError("embed fetch failed")
        m = re.search(
            r'music_attribution_info\\?":\{\\?"artist_name\\?":\\?"([^"\\]+)\\?",\\?"song_name\\?":\\?"([^"\\]+)\\?",\\?"uses_original_audio\\?":(true|false)',
            raw)
        if not m:
            return None
        artist, song, original = m.group(1), m.group(2), m.group(3)
        if original == "true" or song.lower() in ("original audio", ""):
            return None
        artist, song = artist.strip(), song.strip()
        if not song:
            return None
        query = f"{artist} {song}".strip() if artist else song
        print(f"[song-id] اینستا مستقیم داد: {query}", flush=True)
        return query, artist or None, song
    except Exception as e:
        print(f"[song-id] embed اینستا ناموفق: {type(e).__name__}", flush=True)
        return None


def _reel_audio_preload_get(url):
    """اگه صدای ریلز از قبل استخراج شده، مسیرش رو بده."""
    try:
        key = _canon_url(url) or url
        path = _REEL_AUDIO_PRELOAD.get(key)
        if path and os.path.exists(path):
            return path
        _REEL_AUDIO_PRELOAD.pop(key, None)
    except Exception:
        pass
    return None


async def _reel_audio_preload(url, video_path):
    """پس‌زمینه: صدای ویدیوی ریلز رو جدا کن و کش کن.

    وقتی کاربر لینک ریلز میده و ویدیو دانلود میشه، این تابع در پس‌زمینه
    صدا رو استخراج می‌کنه تا موقع زدن «پیدا کردن آهنگ» آماده باشه.
    کاملاً best-effort هست — خطا نباید فلوی اصلی رو بشکنه.
    """
    try:
        if not video_path or not os.path.exists(video_path):
            return
        if not dl.is_instagram_url(url):
            return
        key = _canon_url(url) or url
        if key in _REEL_AUDIO_PRELOAD:
            return
        # استخراج صدا (۶۰ ثانیه اول کافیه برای تشخیص)
        out = f"{video_path}.preload.mp3"
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", video_path, "-t", "60",
            "-vn", "-ac", "1", "-ar", "16000",
            "-codec:a", "libmp3lame", "-b:a", "96k", out,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await proc.wait()
        if os.path.exists(out) and os.path.getsize(out) > 1000:
            if len(_REEL_AUDIO_PRELOAD) >= _REEL_AUDIO_PRELOAD_MAX:
                # حذف قدیمی‌ترین
                _REEL_AUDIO_PRELOAD.pop(next(iter(_REEL_AUDIO_PRELOAD)), None)
            _REEL_AUDIO_PRELOAD[key] = out
            print(f"[song-id] صدای ریلز پیش‌استخراج شد: {key[:50]}", flush=True)
        elif os.path.exists(out):
            os.remove(out)
    except Exception as e:
        print(f"[song-id] پیش‌استخراج صدا ناموفق: {type(e).__name__}", flush=True)



_FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
                           "01234567890123456789")

# راهنمایی ثانیه‌ی شروع تشخیص آهنگ، به‌ازای هر چت: {"url","start","ts"}
_SONG_START_HINTS = {}
_LINK_DEDUPE = {}


def _parse_song_start_hint(text):
    """از متن پیامِ همراه لینک، (url, seconds) شروع تشخیص رو درمیاره یا None.

    فرمت‌ها: «لینک 20» | «لینک 0:20» | «از ۲۰» | «ثانیه ۲۰» | «۲۰ ثانیه» | «@20»
    """
    try:
        if not text:
            return None
        m = re.search(r"https?://[^\s]+", text)
        if not m:
            return None
        url = m.group(0).rstrip(").,،»\"'")
        rest = (text[:m.start()] + " " + text[m.end():]).translate(_FA_DIGITS)
        start = None
        mm = re.search(r"(\d{1,3}):(\d{1,2})", rest)
        if mm:
            start = int(mm.group(1)) * 60 + int(mm.group(2))
        else:
            mm = (re.search(r"(?:از|ثانیه|شروع|start)\s*(\d{1,4})", rest, flags=re.I)
                  or re.search(r"(\d{1,4})\s*ثانیه", rest)
                  or re.search(r"@\s*(\d{1,4})", rest))
            if mm:
                start = int(mm.group(1))
            elif re.fullmatch(r"\s*\d{1,4}\s*", rest or ""):
                start = int(rest.strip())
        if start is None or not (0 < start < 3600):
            return None
        return url, float(start)
    except Exception:
        return None


def _take_song_start_hint(chat_id, url):
    """هینت ذخیره‌شده برای همین لینک رو برمی‌گردونه و پاکش می‌کنه (یا None)."""
    try:
        h = _SONG_START_HINTS.get(chat_id)
        if not h:
            return None
        if time.time() - h.get("ts", 0) > 1800:
            _SONG_START_HINTS.pop(chat_id, None)
            return None
        if _canon_url(h.get("url") or "") != _canon_url(url or ""):
            return None
        _SONG_START_HINTS.pop(chat_id, None)
        return float(h.get("start") or 0) or None
    except Exception:
        return None


def _peek_song_start_hint(chat_id, url):
    """مثل _take ولی پاک نمی‌کنه — فقط میگه برای این لینک هینت معتبر هست یا نه."""
    try:
        h = _SONG_START_HINTS.get(chat_id)
        if not h:
            return None
        if time.time() - h.get("ts", 0) > 1800:
            return None
        if _canon_url(h.get("url") or "") != _canon_url(url or ""):
            return None
        return float(h.get("start") or 0) or None
    except Exception:
        return None


def _parse_time_token(text):
    """فقط یه زمان از متن درمیاره: «20» | «0:20» | «از ۲۰» | «ثانیه ۲۰» | «۲۰ ثانیه» | «@20» → ثانیه یا None."""
    try:
        if not text:
            return None
        rest = str(text).translate(_FA_DIGITS)
        mm = re.search(r"(\d{1,3}):(\d{1,2})", rest)
        if mm:
            v = int(mm.group(1)) * 60 + int(mm.group(2))
        else:
            mm = (re.search(r"(?:از|ثانیه|شروع|start)\s*(\d{1,4})", rest, flags=re.I)
                  or re.search(r"(\d{1,4})\s*ثانیه", rest)
                  or re.search(r"@\s*(\d{1,4})", rest))
            if mm:
                v = int(mm.group(1))
            elif re.fullmatch(r"\s*\d{1,4}\s*", rest or ""):
                v = int(rest.strip())
            else:
                return None
        return float(v) if 0 < v < 3600 else None
    except Exception:
        return None


# ── وریفای صوتی قبل از ارسال (verify-before-send) ─────────────────────
# آستانه‌ی ارسال: روی جفت‌های معلوم کالیبره شده (کرومای FFT خالص numpy،
# بدون librosa): جفت درست 0.993، جفت‌های غلط 0.766 تا 0.808 → وسط = 0.90.
_VERIFY_SIM_THRESHOLD = 0.90
_CHROMA_PC_MAP = None


def _pcm22k(path):
    """دیکود فایل صوتی به PCM مونو 22050Hz float32 با ffmpeg."""
    import subprocess as _sp
    import numpy as _np
    p = _sp.run(
        ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "22050",
         "-f", "f32le", "-"],
        stdout=_sp.PIPE, stderr=_sp.DEVNULL, timeout=300)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("ffmpeg decode failed")
    return _np.frombuffer(p.stdout, dtype=_np.float32)


def _fft_chroma(y, sr=22050, n_fft=4096, hop=2048):
    """کرومای ۱۲-bin از طیف FFT (به‌جای CQT لیبروسا): هر bin فرکانسی به
    نزدیک‌ترین pitch class نگاشت می‌شه؛ هر فریم L2-نرمالایز."""
    global _CHROMA_PC_MAP
    import numpy as _np
    if y.size < n_fft:
        y = _np.pad(y, (0, n_fft - y.size))
    win = _np.hanning(n_fft).astype(_np.float32)
    n_frames = 1 + (y.size - n_fft) // hop
    if _CHROMA_PC_MAP is None:
        freqs = _np.fft.rfftfreq(n_fft, 1.0 / sr)
        m = _np.zeros((12, n_fft // 2 + 1), dtype=_np.float32)
        for b in range(1, n_fft // 2 + 1):
            f = freqs[b]
            if f <= 0:
                continue
            pc = int(round(69 + 12 * _np.log2(f / 440.0))) % 12
            m[pc, b] = 1.0
        _CHROMA_PC_MAP = m
    chroma = _np.empty((12, n_frames), dtype=_np.float32)
    block = 2048
    for start in range(0, n_frames, block):
        nf = min(block, n_frames - start)
        idx = (_np.arange(n_fft)[:, None]
               + hop * (start + _np.arange(nf))[None, :])
        frames = y[idx] * win[:, None]
        mag = _np.abs(_np.fft.rfft(frames, axis=0)).astype(_np.float32)
        chroma[:, start:start + nf] = _CHROMA_PC_MAP @ mag
    n = _np.linalg.norm(chroma, axis=0, keepdims=True)
    return chroma / _np.maximum(n, 1e-9)


def _chroma_best_sim(snippet_path, candidate_path) -> float:
    """بهترین شباهت کرومای اسنیپت (صدای منبع) روی کل فایل کاندیدا، با
    پنجره‌ی لغزان — میانگین کسینوس فریم‌ها در بهترین آفست.
    روی هر خطایی ‎-1.0 برمی‌گردونه (یعنی «قابل‌مقایسه نیست» = نفرست)."""
    try:
        import numpy as _np
        s = _fft_chroma(_pcm22k(snippet_path))
        c = _fft_chroma(_pcm22k(candidate_path))
        ns, nc = s.shape[1], c.shape[1]
        if ns == 0 or nc == 0 or nc < ns:
            return -1.0
        total = _np.zeros(nc - ns + 1, dtype=_np.float64)
        for pc in range(12):
            total += _np.correlate(c[pc].astype(_np.float64),
                                   s[pc].astype(_np.float64), mode="valid")
        return float(total.max() / ns)
    except Exception:
        return -1.0


async def _identify_from_audio_file(audio_path, vkey, on_status=None, cache_key=None):
    """هسته‌ی تشخیص آهنگ روی یک فایل صوتی آماده — همون موتوری که ریلز و
    یوتیوب استفاده می‌کنن: استشِ صدای وریفای (با کلید vkey)، هر سه موتور
    AudD/Shazam/ACRCloud موازی با قانون اجماع پرهام، بعد کاور ملودی ACR و
    در آخر رونویسی شعر. برمی‌گردونه (query, artist, title, source, confident).
    فایل audio_path رو پاک نمی‌کنه — پاک‌کردنش با صدا‌زننده‌ست."""
    # کپی از صدای منبع برای وریفای قبل از ارسال: فایل اصلی ته تابع پاک
    # می‌شه، این کپی جدا می‌مونه تا موقع دانلود کاندیدا صداش باهاش مقایسه
    # بشه (میکس هم‌اسم به‌جای آهنگ واقعی نره). سقف ۵۰ تا، قدیمی‌ترین حذف.
    try:
        _old_same = _SONG_VERIFY_SRC.pop(vkey, None)
        if _old_same and os.path.exists(_old_same):
            try:
                os.remove(_old_same)
            except Exception:
                pass
        while len(_SONG_VERIFY_SRC) >= 50:
            _ev_url, _ev_path = next(iter(_SONG_VERIFY_SRC.items()))
            _SONG_VERIFY_SRC.pop(_ev_url, None)
            try:
                if _ev_path and os.path.exists(_ev_path):
                    os.remove(_ev_path)
            except Exception:
                pass
        _vfd, _vsrc_path = tempfile.mkstemp(prefix="vsrc_", suffix=".mp3")
        os.close(_vfd)
        shutil.copyfile(audio_path, _vsrc_path)
        _SONG_VERIFY_SRC[vkey] = _vsrc_path
    except Exception as e:
        print(f"[song-id] ذخیره‌ی صدای وریفای ناموفق: {type(e).__name__}", flush=True)

    try:
        # بهینه‌سازی ۳+۴: هر سه موتور تشخیص (AudD / Shazam / ACRCloud) رو
        # موازی اجرا می‌کنیم به‌جای پشت سر هم، هر کدوم با تایم‌اوت تهاجمی.
        # اولویت نتیجه: AudD مطمئن > Shazam > ACRCloud (مثل منطق قبلی).
        token = getattr(cfg, "AUDD_API_TOKEN", None)

        async def _audd_wrapped():
            if not token:
                print("[song-id] AUDD_API_TOKEN ست نشده، رد شد", flush=True)
                return None
            try:
                return await asyncio.wait_for(
                    _audd_recognize(audio_path, token), timeout=25)
            except asyncio.TimeoutError:
                print("[song-id] AudD تایم‌اوت شد", flush=True)
                return None
            except Exception as e:
                print(f"[song-id] AudD خطا: {type(e).__name__}", flush=True)
                return None

        async def _shazam_wrapped():
            try:
                return await asyncio.wait_for(
                    _shazamapi_recognize(audio_path), timeout=30)
            except asyncio.TimeoutError:
                print("[song-id] Shazam تایم‌اوت شد", flush=True)
                return None
            except Exception as e:
                print(f"[song-id] Shazam خطا: {type(e).__name__}", flush=True)
                return None

        async def _acr_wrapped():
            try:
                return await asyncio.wait_for(
                    _acr_recognize(audio_path), timeout=30)
            except asyncio.TimeoutError:
                print("[song-id] ACRCloud تایم‌اوت شد", flush=True)
                return None
            except Exception as e:
                print(f"[song-id] ACRCloud خطا: {type(e).__name__}", flush=True)
                return None

        # خروج زودهنگام: هر سه موتور موازی اجرا می‌شن، ولی به‌محض اینکه
        # نتیجه طبق همون اولویت پایین قابل‌تصمیم شد، منتظر بقیه نمی‌مونیم
        # (مثلاً AudD مطمئن اومد → شزام/ACR چند ثانیه الکی نگه‌مون نمی‌دارن).
        # ترتیب اولویت و شرط‌های اطمینان دقیقاً مثل قبله.
        _eng_tasks = {
            "audd": asyncio.ensure_future(_audd_wrapped()),
            "shazam": asyncio.ensure_future(_shazam_wrapped()),
            "acr": asyncio.ensure_future(_acr_wrapped()),
        }
        _eng_res = {}

        def _eng_decidable():
            if "audd" not in _eng_res:
                return False
            _a = _eng_res["audd"]
            # قانون پرهام: نمره‌ی واقعی بالا → تصمیم فوری؛ وگرنه فقط اجماع
            # (≥۲ پنجره) حق تصمیم فوری دارد. تک‌مچِ بی‌نمره دیگر اینجا رد
            # نمی‌شود چون _audd_recognize خودش آن را برنمی‌گرداند.
            if _a and (_a.get("title") or "").strip() and (
                    int(_a.get("votes") or 0) >= 2
                    or (bool(_a.get("_score_real"))
                        and float(_a.get("score") or 0) >= 0.7)):
                return True
            if "shazam" not in _eng_res:
                return False
            if _eng_res["shazam"]:
                return True
            return "acr" in _eng_res

        _pending = set(_eng_tasks.values())
        while _pending and not _eng_decidable():
            _done, _pending = await asyncio.wait(
                _pending, return_when=asyncio.FIRST_COMPLETED)
            for _t in _done:
                for _name, _task in _eng_tasks.items():
                    if _task is _t:
                        try:
                            _eng_res[_name] = _t.result()
                        except Exception:
                            _eng_res[_name] = None
        for _task in _eng_tasks.values():
            if not _task.done():
                _task.cancel()
        audd_res = _eng_res.get("audd")
        shazam_res = _eng_res.get("shazam")
        acr_res = _eng_res.get("acr")

        # اولویت ۱: AudD با اطمینان بالا
        if audd_res:
            title = (audd_res.get("title") or "").strip()
            artist = (audd_res.get("artist") or "").strip()
            audd_score = audd_res.get("score", 0.0)
            if title:
                query = f"{artist} {title}".strip() if artist else title
                low = (title + " " + artist).lower()
                if any(w in low for w in ("remix", "mix", "edit", "bootleg", "funk", "sped up", "slowed")):
                    query = f"{query} official audio"
                confident = bool(
                    (audd_res.get("_score_real") and audd_score >= 0.7)
                    or int(audd_res.get("votes") or 0) >= 2)
                print(f"[song-id] AudD confident={confident} (score={audd_score:.2f}, real={bool(audd_res.get('_score_real'))}, votes={int(audd_res.get('votes') or 0)})", flush=True)
                if confident:
                    _remember_engine_links(artist, title, audd_res, shazam_res, acr_res)
                    result = (query, artist, title, "audd", True)
                    if cache_key:
                        _song_cache_set(cache_key, result)
                    return result
                print("[song-id] AudD ضعیف بود → ادامه با بقیه", flush=True)

        # اولویت ۲: شزام
        # (فالبک رایگان، دیتابیس فارسی کامل‌تر از AudD)
        if shazam_res:
            title = (shazam_res.get("title") or "").strip()
            artist = (shazam_res.get("artist") or "").strip()
            if title:
                query = f"{artist} {title}".strip() if artist else title
                # قانون پرهام: شزامِ تنها دیگه «مطمئن» نیست — confident فقط
                # وقتی AudD یا ACRCloud هم دقیقاً همین آهنگ رو گفته باشن.
                confident = _cross_engine_agree(title, artist, audd_res, acr_res)
                if confident:
                    print(f"[song-id] Shazam confident (تأیید موتور دوم) → {artist} - {title}", flush=True)
                else:
                    print("[song-id] Shazam تنها بود، موتور دوم تایید نکرد → confident=False", flush=True)
                _remember_engine_links(artist, title, audd_res, shazam_res, acr_res)
                result = (query, artist, title, "shazam", confident)
                if cache_key:
                    _song_cache_set(cache_key, result)
                return result

        # اولویت ۳: ACRCloud
        if acr_res:
            title = (acr_res.get("title") or "").strip()
            artist = (acr_res.get("artist") or "").strip()
            if title:
                query = f"{artist} {title}".strip() if artist else title
                # قانون پرهام: ACRCloud تنها هم «مطمئن» نیست — confident فقط
                # با تأیید AudD یا شزام روی همون آهنگ.
                confident = _cross_engine_agree(title, artist, audd_res, shazam_res)
                if confident:
                    print(f"[song-id] ACRCloud confident (تأیید موتور دوم) → {artist} - {title}", flush=True)
                else:
                    print("[song-id] ACRCloud تنها بود، موتور دوم تایید نکرد → confident=False", flush=True)
                _remember_engine_links(artist, title, audd_res, shazam_res, acr_res)
                result = (query, artist, title, "acrcloud", confident)
                if cache_key:
                    _song_cache_set(cache_key, result)
                return result

        # اولویت ۴: ACR File Scanning — موتور کاور/ملودی (engine 3).
        # اثرانگشت روی نسخه‌های پردازش‌شده‌ی ریلز (اسلو، اسپیدآپ، فانک،
        # ریمیکس) نمی‌خوره چون شکل موج عوض شده؛ ملودی همان آهنگه.
        # فقط وقتی هر سه موتور بالا fail شدن اجرا می‌شه.
        # قانون پرهام: نمره‌ی واقعی بالا (≥۷۰) → قبول فوری؛ ۴۰ تا ۷۰ →
        # کاندیدا (کاربر خودش انتخاب می‌کنه)؛ زیر ۴۰ → رد.
        if on_status:
            try:
                await on_status("🎵 اثرانگشت نخورد؛ دارم از روی ملودی پیداش می‌کنم...")
            except Exception:
                pass
        try:
            cover_res = await asyncio.wait_for(
                asyncio.to_thread(_acr_cover_identify, audio_path), timeout=125)
        except asyncio.TimeoutError:
            print("[song-id] ACR cover تایم‌اوت شد", flush=True)
            cover_res = None
        except Exception as e:
            print(f"[song-id] ACR cover خطا: {type(e).__name__}", flush=True)
            cover_res = None
        if cover_res:
            title = (cover_res.get("title") or "").strip()
            artist = (cover_res.get("artist") or "").strip()
            if title:
                query = f"{artist} {title}".strip() if artist else title
                _cscore = float(cover_res.get("score") or 0)
                confident = _cscore >= 70
                print(f"[song-id] ACR cover → {artist} - {title} "
                      f"(score={_cscore:.0f}, confident={confident})", flush=True)
                if _cscore >= 40:
                    result = (query, artist, title, "acr_cover", confident)
                    if cache_key:
                        _song_cache_set(cache_key, result)
                    return result
                print("[song-id] ACR cover نمره‌ی خیلی پایین → رد شد", flush=True)

        # مرحله ۲: رونویسی متن/شعر (STT) و جستجو از روی اون.
        # چون STT (مخصوصاً فارسی) ممکنه خروجی کثیف بده، اینجا هرگز quiet
        # auto_pick=True نمی‌کنیم — confident=False برمی‌گردونیم تا لایه‌ی
        # بالادست (search_and_send_music_options) به‌جای دانلود کورکورانه،
        # لیست کاندیدا نشون بده و خود کاربر آهنگ درست رو تایید/انتخاب کنه.
        # بهینه‌سازی: برای صداهای خیلی کوتاه (<۲۰ ثانیه) STT رو رد می‌کنیم
        # چون کنده و به‌ندرت برای موزیک جواب میده.
        print("[song-id] AudD و Shazam و ACRCloud هر سه fail شدند → رونویسی متن/شعر", flush=True)
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
            _dur = float((out or b"0").decode(errors="ignore").strip() or 0)
        except Exception:
            _dur = 0.0
        _min_stt = 8
        if _dur > 0 and _dur < _min_stt:
            print(f"[song-id] صدا کوتاهه ({_dur:.0f}s) → STT رد شد", flush=True)
            return None, None, None, None, False
        if on_status:
            try:
                await on_status("📝 صدا رو نشناختم؛ دارم از روی شعر/متنش جستجو می‌کنم...")
            except Exception:
                pass
        try:
            transcript = await asyncio.wait_for(
                _transcribe_audio_for_lyrics(audio_path), timeout=90)
        except asyncio.TimeoutError:
            print("[song-id] STT تایم‌اوت شد", flush=True)
            return None, None, None, None, False
        phrase = _lyrics_phrase_for_search(transcript)
        if phrase:
            print(f"[song-id] عبارت جستجو از روی رونویسی: {phrase[:120]}", flush=True)
            return phrase, None, None, "lyrics", False

        print("[song-id] رونویسی هم چیزی نداد → از کاربر متن آهنگ می‌خوایم", flush=True)
        return None, None, None, None, False
    finally:
        pass


async def identify_song_from_url(url, on_status=None, start_at=0.0):
    """
    صدای ویدیو رو فقط یک‌بار دانلود می‌کنه (نه دوبار مثل قبل) و به ترتیب امتحان
    می‌کنه: ۱) اثرانگشت صدا با AudD / Shazam / ACRCloud (موازی، با خروج
    زودهنگام) ۲) موتور کاور/ملودی ACR File Scanning (فقط وقتی هر سه fail شدن)
    ۳) رونویسی متن/شعر و جستجو از روی اون.
    on_status: تابع async اختیاری برای آپدیت پیام «در حال تشخیص...» بین مراحل.
    برمی‌گردونه (query, artist, title, source, confident) — source یکی از
    "audd"/"shazam"/"acrcloud"/"acr_cover"/"instagram"/"lyrics"/"download_error"/None
    و confident یعنی تشخیص رو با اطمینان بالا می‌دونیم
    (فقط وقتی AudD با score بالا تایید شده). وقتی confident=False هست،
    صدا‌زننده به‌جای دانلود مستقیم باید لیست کاندیدا نشون بده تا کاربر خودش
    انتخاب کنه (جلوگیری از دانلود آهنگ غلط مثل «Call My Name»).
    """
    if not url:
        return None, None, None, None, False
    try:
        start_at = max(0.0, float(start_at or 0))
    except Exception:
        start_at = 0.0
    print(f"[song-id] شروع تشخیص برای: {url}", flush=True)

    # بهینه‌سازی ۱: کش نتایج — اگه این لینک قبلاً تشخیص داده شده، فوری برگردون
    if not start_at:
        cached = _song_cache_get(url)
        if cached:
            print(f"[song-id] از کش اومد: {cached[0]}", flush=True)
            return cached

    # بهینه‌سازی ۲: مسیر سریع اینستا — اسم آهنگ از خود صفحه (بدون دانلود صدا)
    # فقط برای ریلزهایی که از موزیک کتابخونه اینستا استفاده کردن جواب میده
    emb = None
    if not start_at:
        try:
            emb = await asyncio.to_thread(_instagram_embed_song_name, url)
        except Exception:
            emb = None
    if emb:
        query, artist, title = emb
        result = (query, artist, title, "instagram", True)
        _song_cache_set(url, result)
        return result

    try:
        # بهینه‌سازی ۶: اول چک کن صدا از قبل پیش‌استخراج شده یا نه
        audio_path = _reel_audio_preload_get(url)
        if audio_path:
            print(f"[song-id] صدا از پیش‌استخراج آماده بود (بدون دانلود)", flush=True)
            t0 = time.time() - 2
            raw_path = audio_path
        else:
            t0 = time.time() - 2
            raw_path = await asyncio.to_thread(dl.download, url, None, True, None, None)
    except Exception as e:
        print(f"[song-id] دانلود صدا ناموفق: {e}", flush=True)
        return None, None, None, "download_error", False
    if not audio_path:
        audio_path = _resolve_actual_audio_path(raw_path, since_ts=t0)
    if not audio_path:
        print(f"[song-id] دانلود صدا برای تشخیص چیزی نداد (raw_path={raw_path!r})", flush=True)
        return None, None, None, "download_error", False
    print(f"[song-id] صدا دانلود شد: {audio_path}", flush=True)
    if start_at > 0:
        # کاربر ثانیه‌ی شروع داده — فقط از همون‌جا به بعد (۳۰ ثانیه) تشخیص بده
        _clip = f"{audio_path}.from{int(start_at)}.mp3"
        try:
            _proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-ss", f"{start_at:.2f}", "-t", "30",
                "-i", audio_path, "-vn", "-ac", "2", "-ar", "44100",
                "-b:a", "128k", _clip,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(_proc.communicate(), timeout=60)
            if os.path.exists(_clip) and os.path.getsize(_clip) > 2000:
                print(f"[song-id] برش از ثانیه‌ی {start_at:.0f}: {_clip}", flush=True)
                audio_path = _clip
            else:
                print("[song-id] برش ناموفق → کل صدا", flush=True)
        except Exception as e:
            print(f"[song-id] برش خطا: {type(e).__name__} → کل صدا", flush=True)

    try:
        return await _identify_from_audio_file(
            audio_path, url, on_status=on_status,
            cache_key=None if start_at else url)
    finally:
        try:
            if audio_path and os.path.exists(audio_path):
                os.remove(audio_path)
        except Exception:
            pass

    return None, None, None, None, False


# ─── لینک واقعی اسپاتیفای (دستور پرهام ۲۰۲۶-۱۲-۱۲) ─────────────────────────
# دیگه لینک جستجو (open.spotify.com/search/...) فرستاده نمی‌شه؛ فقط لینک
# واقعی خودِ ترک. منبع اول: خودِ موتورهای تشخیص — AudD با return=spotify
# لینک واقعی رو برمی‌گردونه، ACRCloud تو external_ids/external_metadata
# آیدی ترک رو داره، Shazam هم گاهی uri اسپاتیفای تو hub داره. اینا موقع
# تشخیص تو کش زیر نگه داشته می‌شن تا موقع ارسال آهنگ همون لینک بره.
# اگه موتورها لینک ندادن (شزام/ACR تنها، انتخاب دستی از لیست، ...) فالبک:
# ISRC → MusicBrainz url-rels، جستجوی MusicBrainz با اسم+خواننده، Deezer
# برای ISRC، iTunes برای اسم لاتینِ کاننیکال. هر کاندیدا قبل از ارسال با
# oEmbed اسپاتیفای (عنوان+خواننده) وریفای می‌شه — ترک اشتباه هرگز نمی‌ره؛
# پیدا نشد = هیچ پیامی برای اسپاتیفای نمی‌ره.
_SPOTIFY_LINK_CACHE = {}
_SPOTIFY_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")


def _norm_song_part(s):
    s = str(s or "").strip().lower()
    s = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", s)
    s = re.sub(r"[^\w\u0600-\u06ff]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def _song_cache_key(artist, title):
    return f"{_norm_song_part(artist)}|{_norm_song_part(title)}"


def _spotify_url_from_any(value):
    """از هر شکل رایج (URL کامل، spotify:track:ID، آیدی خام، دیکشنری
    AudD/ACR) لینک تمیز ترک رو دربیار؛ نبود → None."""
    if not value:
        return None
    if isinstance(value, dict):
        for k in ("external_urls", "url", "href", "uri", "id", "track"):
            u = _spotify_url_from_any(value.get(k))
            if u:
                return u
        return None
    s = str(value).strip()
    m = re.search(r"open\.spotify\.com/(?:intl-[a-z]{2}/)?track/([A-Za-z0-9]{22})", s)
    if m:
        return f"https://open.spotify.com/track/{m.group(1)}"
    m = re.search(r"spotify:track:([A-Za-z0-9]{22})", s)
    if m:
        return f"https://open.spotify.com/track/{m.group(1)}"
    if _SPOTIFY_ID_RE.match(s):
        return f"https://open.spotify.com/track/{s}"
    return None


def _extract_engine_links(res):
    """(spotify_url, isrc, apple_url) از نتیجه‌ی خام هر موتور تشخیص."""
    if not isinstance(res, dict):
        return None, None, None
    url = _spotify_url_from_any(res.get("spotify_url"))
    isrc = (res.get("isrc") or "").strip() or None
    apple = (res.get("apple_url") or "").strip() or None
    # AudD: result.spotify / result.apple_music
    if not url:
        url = _spotify_url_from_any(res.get("spotify"))
    am = res.get("apple_music")
    if isinstance(am, dict):
        if not apple:
            apple = (am.get("url") or "").strip() or None
        if not isrc:
            isrc = (am.get("isrc") or "").strip() or None
    # ACRCloud: external_ids / external_metadata
    for container in (res.get("external_ids"), res.get("external_metadata")):
        if not isinstance(container, dict):
            continue
        if not url:
            url = _spotify_url_from_any(container.get("spotify"))
        if not isrc:
            isrc = (container.get("isrc") or "").strip() or None
    # Shazam: track.hub.actions / providers با uri اسپاتیفای
    hub = res.get("hub") if isinstance(res.get("hub"), dict) else {}
    for act in (hub.get("actions") or []):
        if not url and isinstance(act, dict):
            url = _spotify_url_from_any(act.get("uri"))
    for prov in (res.get("providers") or []):
        if not url and isinstance(prov, dict):
            for act in (prov.get("actions") or []):
                if isinstance(act, dict):
                    url = _spotify_url_from_any(act.get("uri"))
                    if url:
                        break
    return url, isrc, apple


def _remember_spotify_link(artist, title, url=None, isrc=None, apple_url=None):
    if not (title or "").strip():
        return
    key = _song_cache_key(artist, title)
    ent = _SPOTIFY_LINK_CACHE.get(key) or {}
    if url:
        ent["url"] = url
    if isrc:
        ent["isrc"] = isrc
    if apple_url:
        ent["apple_url"] = apple_url
    ent["artist"] = artist or ent.get("artist")
    ent["title"] = title or ent.get("title")
    ent["ts"] = time.time()
    ent.pop("neg_ts", None)
    _SPOTIFY_LINK_CACHE[key] = ent
    # کلید کوئری هم («خواننده عنوان») برای کال‌سایت‌هایی که فقط کوئری دارن
    qkey = _norm_song_part(f"{artist or ''} {title or ''}")
    if qkey:
        _SPOTIFY_LINK_CACHE[qkey] = ent
    while len(_SPOTIFY_LINK_CACHE) > 300:
        _SPOTIFY_LINK_CACHE.pop(next(iter(_SPOTIFY_LINK_CACHE)), None)


def _remember_engine_links(winner_artist, winner_title, *engine_results):
    """لینک/ISRC موتورها رو فقط وقتی نگه دار که با آهنگ برنده یکی باشن
    (موتور بازنده ممکنه آهنگ اشتباه گفته باشه — لینکش نباید بره)."""
    wt = _norm_song_part(winner_title)
    wa = _norm_song_part(winner_artist)
    for res in engine_results:
        if not isinstance(res, dict):
            continue
        rt = _norm_song_part(res.get("title"))
        ra = _norm_song_part(res.get("artist"))
        if not rt or rt != wt:
            continue
        if wa and ra and ra != wa and _ARTIST_ALIASES.get(ra, ra) != _ARTIST_ALIASES.get(wa, wa):
            continue
        url, isrc, apple = _extract_engine_links(res)
        if url or isrc or apple:
            _remember_spotify_link(winner_artist, winner_title,
                                   url=url, isrc=isrc, apple_url=apple)


def _spotify_oembed(track_id):
    """(title, author) از oEmbed عمومی اسپاتیفای — برای وریفای کاندیدا."""
    try:
        raw = _music.http_get(
            f"https://open.spotify.com/oembed?url=https://open.spotify.com/track/{track_id}",
            timeout=15)
        d = json.loads(raw.decode("utf-8", "ignore"))
        return (d.get("title") or "").strip(), (d.get("author_name") or "").strip()
    except Exception:
        return None, None


def _artist_matches(want, got):
    w, g = _norm_song_part(want), _norm_song_part(got)
    if not w or not g:
        return True
    if w == g or w in g or g in w:
        return True
    if _ARTIST_ALIASES.get(w, w) == _ARTIST_ALIASES.get(g, g):
        return True
    # ترانس‌لیتره‌ی فارسی↔لاتین (هایده ↔ hayedeh و مشابه)
    try:
        tw = _norm_song_part(_music._translit(want or ""))
        tg = _norm_song_part(_music._translit(got or ""))
        if tw and tg and (tw == tg or tw in tg or tg in tw):
            return True
    except Exception:
        pass
    return False


def _verify_spotify_candidate(track_id, artist, title):
    """کاندیدا فقط وقتی قبول است که oEmbed اسپاتیفای عنوانش با آهنگ ما
    بخونه و خواننده‌ش هم ناسازگار نباشه."""
    if not track_id or not _SPOTIFY_ID_RE.match(track_id):
        return None
    o_title, o_artist = _spotify_oembed(track_id)
    if not o_title:
        return None
    nt, ot = _norm_song_part(title), _norm_song_part(o_title)
    if nt and ot and nt != ot and nt not in ot and ot not in nt:
        # عنوان فارسی در برابر عنوان لاتین کاتالوگ (عزیزترین ↔ Aziztarin)
        try:
            lt = _norm_song_part(_music._translit_fa_title(title or ""))
        except Exception:
            lt = ""
        if not lt or (lt != ot and lt not in ot and ot not in lt):
            return None
    if not _artist_matches(artist, o_artist):
        return None
    return f"https://open.spotify.com/track/{track_id}"


def _mb_get_json(url):
    import urllib.request
    headers = {"User-Agent": "ParhamSongBot/1.0 (music metadata lookup)",
               "Accept": "application/json"}
    for att in range(4):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            code = getattr(e, "code", None)
            if code in (429, 503) and att < 3:
                time.sleep(2.0 * (att + 1))
                continue
            return None
    return None


def _mb_spotify_ids_from_rels(rec):
    ids = []
    for rel in (rec or {}).get("relations") or []:
        res = ((rel.get("url") or {}).get("resource") or "")
        m = re.search(r"open\.spotify\.com/track/([A-Za-z0-9]{22})", res)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def _mb_lookup_spotify(artist, title, isrc=None):
    """MusicBrainz: اول با ISRC، بعد جستجوی recording با اسم+خواننده
    (امتیاز ≥۸۵ و تطابق نرمال‌شده) → url-rels اسپاتیفای."""
    import urllib.parse
    cand_ids = []
    if isrc:
        d = _mb_get_json(
            f"https://musicbrainz.org/ws/2/isrc/{urllib.parse.quote(isrc)}"
            "?fmt=json&inc=url-rels")
        for rec in (d or {}).get("recordings") or []:
            cand_ids += _mb_spotify_ids_from_rels(rec)
    if not cand_ids and title:
        variants = [(title, artist)]
        try:
            lt = _music._translit_fa_title(title)
            if lt and lt != title:
                variants.append((lt, artist))
            ta = _music._translit(artist or "")
            if ta and ta != (artist or ""):
                variants.append((title, ta))
                if lt and lt != title:
                    variants.append((lt, ta))
        except Exception:
            pass
        seen = set()
        for tt, aa in variants:
            if (tt, aa) in seen:
                continue
            seen.add((tt, aa))
            q = f'recording:"{str(tt).replace(chr(34), "")}"'
            if aa:
                q += f' AND artist:"{str(aa).replace(chr(34), "")}"'
            d = _mb_get_json(
                "https://musicbrainz.org/ws/2/recording/?query="
                + urllib.parse.quote(q) + "&fmt=json&limit=5")
            recs = []
            for rec in (d or {}).get("recordings") or []:
                if (rec.get("score") or 0) < 85:
                    continue
                rt = _norm_song_part(rec.get("title"))
                nt = _norm_song_part(tt)
                if not rt or (rt != nt and rt not in nt and nt not in rt):
                    continue
                ra = ""
                for ac in rec.get("artist-credit") or []:
                    if isinstance(ac, dict) and (ac.get("artist") or {}).get("name"):
                        ra = ac["artist"]["name"]
                        break
                if aa and ra and not _artist_matches(aa, ra):
                    continue
                recs.append(rec)
            for rec in recs[:3]:
                time.sleep(1.1)  # قانون نرخ MusicBrainz
                full = _mb_get_json(
                    f"https://musicbrainz.org/ws/2/recording/{rec.get('id')}"
                    "?fmt=json&inc=url-rels")
                cand_ids += _mb_spotify_ids_from_rels(full or {})
                if cand_ids:
                    break
            if cand_ids:
                break
    for tid in cand_ids:
        url = _verify_spotify_candidate(tid, artist, title)
        if url:
            return url
    return None


def _deezer_isrc(artist, title):
    """ISRC از Deezer (روی بعضی خروجی‌ها 403 می‌ده — بی‌صدا رد می‌شه)."""
    import urllib.parse
    try:
        q = urllib.parse.quote(f"{artist or ''} {title or ''}".strip())
        d = json.loads(_music.http_get(
            f"https://api.deezer.com/search?q={q}&limit=5", timeout=15
        ).decode("utf-8", "ignore"))
        for c in d.get("data") or []:
            if _norm_song_part(c.get("title")) != _norm_song_part(title):
                continue
            if not _artist_matches(artist, (c.get("artist") or {}).get("name")):
                continue
            if c.get("isrc"):
                return c["isrc"]
            if c.get("id"):
                tr = json.loads(_music.http_get(
                    f"https://api.deezer.com/track/{c['id']}", timeout=15
                ).decode("utf-8", "ignore"))
                if tr.get("isrc"):
                    return tr["isrc"]
    except Exception:
        pass
    return None


def _itunes_canonical(artist, title):
    """(artist, title) کاننیکال از iTunes — عنوان لاتین کاتالوگ برای
    آهنگ‌های فارسی (هایده عزیزترین → Aziztarin) تا جستجوی MB بخوره."""
    import urllib.parse
    try:
        term = urllib.parse.quote(f"{artist or ''} {title or ''}".strip())
        d = json.loads(_music.http_get(
            f"https://itunes.apple.com/search?term={term}&entity=song&limit=10",
            timeout=15).decode("utf-8", "ignore"))
        results = d.get("results") or []
        for exact in (True, False):
            for c in results:
                ct, ca = c.get("trackName") or "", c.get("artistName") or ""
                if not ct:
                    continue
                nt, nct = _norm_song_part(title), _norm_song_part(ct)
                # دقیق = عنوان خام برابر (نرمال‌سازی پرانتز «(Remix)» رو
                # حذف می‌کنه و ریمیکس رو اشتباهی دقیق نشون می‌ده)
                title_ok = (str(title).strip().lower() == ct.strip().lower()) if exact else \
                    bool(nt and nct and (nt in nct or nct in nt))
                if title_ok and _artist_matches(artist, ca):
                    return ca, ct
    except Exception:
        pass
    return None, None


def _spotify_fallback_lookup(artist, title, isrc=None):
    """فالبک سینک (تو ترد اجرا می‌شه): جستجوی رسمی اسپاتیفای (توکن ناشناس
    embed، اول ISRC) → MB با ISRC/جستجو → Deezer ISRC → iTunes کاننیکال
    → MB دوباره. هیچ‌کدوم نشد → None (پیام نمی‌ره)."""
    try:
        # باید پیدا کنه (۲۰۲۶-۱۲-۱۲): خودِ اسپاتیفای رو بگرد، نه فقط
        # MusicBrainz — آلبوم فدایی «Rend» تو MB هیچ رکوردی نداشت.
        url = _music.spotify_search_url(title, artist, isrc=isrc)
        if url:
            tid = url.rsplit("/", 1)[-1]
            # جستجو خودش سخت‌گیرانه‌ست (عنوان+خواننده/ISRC)؛ oEmbed فقط
            # چک دومه — اگه oEmbed جواب نداد لینک پیدا‌شده رو دور نریز.
            if not _spotify_oembed(tid)[0] or \
                    _verify_spotify_candidate(tid, artist, title):
                return url
        if isrc:
            url = _mb_lookup_spotify(artist, title, isrc=isrc)
            if url:
                return url
        else:
            isrc = _deezer_isrc(artist, title)
            if isrc:
                url = _mb_lookup_spotify(artist, title, isrc=isrc)
                if url:
                    return url
        url = _mb_lookup_spotify(artist, title)
        if url:
            return url
        ca, ct = _itunes_canonical(artist, title)
        if ct and (ct != title or (ca and ca != artist)):
            url = _mb_lookup_spotify(ca or artist, ct, isrc=isrc)
            if url:
                # وریفای نهایی با اسم اصلی خودمون هم باید بخونه
                tid = url.rsplit("/", 1)[-1]
                if _verify_spotify_candidate(tid, artist, ct):
                    return url
    except Exception as e:
        print(f"[spotify-link] فالبک خطا: {type(e).__name__}", flush=True)
    return None


async def resolve_spotify_track_url(query, artist=None, title=None):
    """لینک واقعی ترک اسپاتیفای یا None. اول کشِ موتورهای تشخیص، بعد
    فالبک جستجو. هرگز لینک /search/ برنمی‌گردونه."""
    if not title and query:
        try:
            artist, title = _candidate_artist_title(query, artist)
        except Exception:
            title = query
    if not (title or "").strip():
        return None
    ent = _SPOTIFY_LINK_CACHE.get(_song_cache_key(artist, title)) or \
        _SPOTIFY_LINK_CACHE.get(_norm_song_part(query or ""))
    if ent and ent.get("url"):
        return ent["url"]
    if ent and ent.get("neg_ts") and time.time() - ent["neg_ts"] < 600:
        return None
    isrc = (ent or {}).get("isrc")
    try:
        url = await asyncio.wait_for(
            asyncio.to_thread(_spotify_fallback_lookup, artist, title, isrc),
            timeout=45)
    except Exception:
        url = None
    if url:
        _remember_spotify_link(artist, title, url=url, isrc=isrc)
        return url
    ent = ent or {"artist": artist, "title": title}
    ent["neg_ts"] = time.time()
    _SPOTIFY_LINK_CACHE[_song_cache_key(artist, title)] = ent
    return None


async def send_spotify_link_if_available(chat_id, ctx, query, artist=None, title=None):
    """فقط لینک واقعی ترک؛ پیدا نشد = سکوت (دستور پرهام ۲۰۲۶-۱۲-۱۲)."""
    try:
        link = await resolve_spotify_track_url(query, artist=artist, title=title)
    except Exception as e:
        print(f"[spotify-link] خطا: {type(e).__name__}", flush=True)
        return
    if not link:
        return
    await ctx.bot.send_message(chat_id, f"🟢 اسپاتیفای:\n{link}")


def _clean_song_title(raw):
    """نویزِ روی عنوان یوتیوب رو تمیز می‌کنه مثلاً «Soghati | هایده - سوغاتی»
    می‌شه «هایده - سوغاتی». بعضی کانال‌ها یه برچسب قبل از «|» اضافه می‌کنن؛ اون
    بخش رو می‌اندازیم تا حدس «خواننده - آهنگ» و جستجوی متن آهنگ درست کار کنه."""
    if not raw:
        return raw
    s = str(raw).strip()
    if "|" in s:
        # بخش بعد از آخرین «|» معمولاً اسم واقعی آهنگه؛ برچسب قبلش رو دور بریز
        s = s.rsplit("|", 1)[-1].strip()
    # نرمال‌سازی فارسی: کشیدگی ـ و هٔ/ة خراب → ه (یه سری کانال عنوان رو خراب می‌ذارن)
    s = s.replace("\u0640", " ")        # ـ tatweel → فاصله (جداکننده)
    s = s.replace("\u0654", "")         # هٔ → ه (همزه بالای ه)
    s = s.replace("\u0629", "\u0647")   # ة → ه
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _candidate_artist_title(raw, artist=None):
    """حدس «خواننده - آهنگ» از عنوان یوتیوبِ یه کاندیدا — برای وقتی که
    artist/title از تشخیص نداریم و فقط عنوان یوتیوبه.
    شکل «آهنگ | خواننده» رو هم می‌فهمه («ز یاد من نمیرود... | فرهاد»):
    اگه بخش بعد از | جداکننده‌ی « - » نداره و کوتاهه، خودِ خواننده‌ست و
    بخش قبلش اسم آهنگه — نه برعکس (درس ۲۰۲۶-۱۲-۰۸: _clean_song_title
    بخش بعد از | رو اسم آهنگ فرض می‌کرد و «فرهاد» تنها می‌موند)."""
    s = (raw or "").strip()
    if "|" in s:
        left, right = s.rsplit("|", 1)
        left, right = left.strip(), right.strip()
        if (right and left and not any(sep in right for sep in (" - ", "–", "—", "-"))
                and len(right.split()) <= 3 and len(left) > len(right)):
            return _normalize_song_meta(right, left, s)
    t_clean = _clean_song_title(s)
    return _guess_artist_title(t_clean, artist)


def _guess_artist_title(clean, artist):
    """حدس «خواننده - آهنگ» از عنوان تمیز. جداکننده‌ها: " - "، – ، — ، و حتی -
    بدون فاصله (مثل «Hayedeh-Afsaneh Hasty»). اسم کانال رو هیچ‌وقت آرتیست نمی‌کنه."""
    for sep in (" - ", "–", "—", "-"):
        if sep in clean:
            parts = clean.split(sep, 1)
            a, t = parts[0].strip(), parts[1].strip()
            if a and t:
                return a, t  # آرتیستِ خودِ عنوان — نه اسم کانال
    return artist, clean


_ARTIST_ALIASES = {
    "viguen": "ویگن",
    "vigen": "ویگن",
    "viggen": "ویگن",
    "ویگن": "ویگن",
    "hayedeh": "هایده",
    "haideh": "هایده",
    "هایده": "هایده",
    "googoosh": "گوگوش",
    "gogoosh": "گوگوش",
    "گوگوش": "گوگوش",
    "ebi": "ابی",
    "ابی": "ابی",
    "dariush": "داریوش",
    "daryoush": "داریوش",
    "داریوش": "داریوش",
    "farhad": "فرهاد",
    "فرهاد": "فرهاد",
}


def _normalize_song_meta(artist, title, yt_title=None):
    """تمیزکاری artist/title برای تگ ID3 و جستجوی متن آهنگ.

    عنوان‌های یوتیوب ایرانی اغلب مخلوط لاتین+فارسی‌اند
    (مثل «Bekhatere Tou ویگن بخاطره تو»). بخش فارسی برای lyrics و تگ
    اولویت دارد؛ نام خواننده هم با alias نرمال می‌شود.
    """
    artist = (artist or "").strip()
    title = (title or "").strip()
    yt_title = (yt_title or "").strip()

    # اگر title هنوز مخلوط است، بخش فارسی را جدا کن
    def _fa_part(s):
        words = re.findall(r"[\u0600-\u06FF]+", s or "")
        return " ".join(words).strip()

    def _latin_part(s):
        # کلمات لاتین بدون اسم خوانندهٔ تکراری
        words = re.findall(r"[A-Za-z][A-Za-z0-9']*", s or "")
        return " ".join(words).strip()

    fa_title = _fa_part(title)
    # گاهی خواننده هم داخل title فارسی آمده («ویگن بخاطره تو»)
    if fa_title:
        # اگر artist لاتین است و همان اسم داخل fa هست، artist را فارسی کن و از title حذف کن
        for lat, fa in _ARTIST_ALIASES.items():
            if fa and fa in fa_title.split():
                if not artist or artist.lower() in _ARTIST_ALIASES:
                    artist = fa
                # عنوان بدون نام خواننده
                fa_title = " ".join(w for w in fa_title.split() if w != fa).strip() or fa_title
                break
        if fa_title and (fa_title != title or re.search(r"[A-Za-z]", title or "")):
            title = fa_title

    # اگر title خالی ماند از yt_title فارسی بگیر
    if not title and yt_title:
        fa = _fa_part(yt_title)
        if fa:
            title = fa
        else:
            title = yt_title

    # نرمال‌سازی artist
    if artist:
        key = artist.lower().strip()
        if key in _ARTIST_ALIASES:
            artist = _ARTIST_ALIASES[key]
    elif yt_title:
        # حدس خواننده از روی عنوان یوتیوب
        low = yt_title.lower()
        for lat, fa in _ARTIST_ALIASES.items():
            if lat in low or fa in yt_title:
                artist = fa
                break

    return artist, title


async def make_song_download_job(chosen, artist=None, title=None, prefetch_lyrics=True):
    """
    جاب دانلود آهنگ + دکمه‌ی همیشگی «متن آهنگ».
    کپشن ویدیوی اینستا اینجا استفاده نمی‌شود.
    """
    chosen_url = chosen.get("url") or chosen.get("webpage_url") or chosen.get("id")
    if chosen_url and "http" not in str(chosen_url):
        chosen_url = f"https://www.youtube.com/watch?v={chosen_url}"
    t = (chosen.get("title") or title or "آهنگ").strip()
    uploader = (chosen.get("uploader") or chosen.get("channel") or artist or "").strip()
    lyrics_artist = (artist or "").strip()
    lyrics_title = (title or "").strip()
    t_clean = _clean_song_title(t)
    if not lyrics_title:
        lyrics_artist, lyrics_title = _candidate_artist_title(t, lyrics_artist)
        # بدون جداکننده، اسم کانال رو آرتیست نکن — عنوانِ تمیز خودش می‌مونه

    # عنوان‌های مخلوط لاتین+فارسی (مثل «Bekhatere Tou ویگن بخاطره تو») را
    # برای تگ و جستجوی متن تمیز کن: بخش فارسی اولویت دارد.
    lyrics_artist, lyrics_title = _normalize_song_meta(lyrics_artist, lyrics_title, t_clean)

    # prefetch_lyrics=False یعنی متن رو اینجا نگیر تا دانلود منتظر جستجوی
    # متن نمونه؛ دکمه‌ی «متن آهنگ» موقع زدن خودش می‌گیره (ورودی pending).
    lyrics_text = None
    if prefetch_lyrics:
        lyrics_text = await fetch_lyrics(lyrics_artist, lyrics_title, raw_title=t)
        # اگر با عنوان تمیز پیدا نشد، بخش فارسیِ خامِ عنوان یوتیوب را هم امتحان کن
        if not lyrics_text:
            fa_raw = " ".join(re.findall(r"[\u0600-\u06FF]+", t_clean or t or ""))
            if fa_raw and fa_raw != lyrics_title:
                lyrics_text = await fetch_lyrics(lyrics_artist, fa_raw, raw_title=t)
                if lyrics_text and not lyrics_title:
                    lyrics_title = fa_raw
    lyrics_id = _cache_lyrics_ref(lyrics_artist, lyrics_title, lyrics_text, raw=t)
    extra_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 متن آهنگ", callback_data=f"lyrics:{lyrics_id}")]
    ])
    thumb = None
    try:
        thumb = chosen.get("thumbnail") or (chosen.get("thumbnails") or [{}])[-1].get("url")
    except Exception:
        pass
    display_title = lyrics_title or t_clean or t or "آهنگ"
    display_artist = lyrics_artist or ""
    return {
        "url": chosen_url,
        "fmt": None,
        "inf": chosen,
        "is_audio": True,
        "send_to_telegram": True,
        "ig_kind": "song",
        "extra_markup": extra_markup,
        "tag_artist": display_artist,
        "tag_title": display_title,
        "tag_cover_url": thumb,
        "caption": f"🎵 {display_artist + ' — ' if display_artist else ''}{display_title}".strip(),
    }


async def extract_video_frame(video_path, out_path, timestamp="00:00:01"):
    """یه فریم از ویدیو با ffmpeg می‌گیره و مسیرش رو برمی‌گردونه (یا None)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-ss", timestamp, "-i", video_path, "-frames:v", "1", "-q:v", "2", out_path,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            return out_path
        return None
    except Exception as e:
        print(f"[frame] استخراج فریم ناموفق: {e}", flush=True)
        return None


async def upload_to_catbox(path):
    """آپلود یه عکس به catbox.moe (رایگان، بدون توکن) برای گرفتن یه لینک عمومی."""
    try:
        import aiohttp
        form = aiohttp.FormData()
        form.add_field("reqtype", "fileupload")
        with open(path, "rb") as f:
            form.add_field("fileToUpload", f, filename=os.path.basename(path))
            async with aiohttp.ClientSession(trust_env=True) as sess:
                async with sess.post(
                    "https://catbox.moe/user/api.php",
                    data=form,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                    timeout=aiohttp.ClientTimeout(total=45),
                ) as resp:
                    status = resp.status
                    text = (await resp.text()).strip()
        if text.startswith("http"):
            return text
        print(f"[catbox] آپلود ناموفق (status={status}): {text!r}", flush=True)
        return None
    except Exception as e:
        print(f"[catbox] خطا: {type(e).__name__}: {e!r}", flush=True)
        return None


async def _lyrics_to_song_guess(text):
    """
    از روی یه تکه شعر (حتی ناقص/جابه‌جا/با کلمات کمی فرق‌دار با متن اصلی)،
    با Gemini (همون سرویسی که برای فیلم‌یاب استفاده می‌شه) حدس می‌زنه واقعاً
    کدوم آهنگه — درک معنایی مدل زبانی خیلی مقاوم‌تر از جستجوی کلمه‌به‌کلمهٔ
    یوتیوبه برای متن ناقص/پارافریز.
    خروجی: (queries: list[str], confident: bool) — queries چند تا حدس
    «خواننده عنوان» برای جستجوی یوتیوب. اگه Gemini در دسترس نبود یا شکست
    خورد، لیست خالی برمی‌گرده تا caller خودش fallback بزنه.
    """
    text = (text or "").strip()
    if not (MOVIE_OK and text and "mv_gemini_generate" in globals()):
        print(
            f"[lyrics-guess] رد شد — MOVIE_OK={MOVIE_OK}, "
            f"has_gemini={'mv_gemini_generate' in globals()}, has_text={bool(text)}",
            flush=True,
        )
        return [], False
    prompt = (
        "این یه تکه شعر/ترانه‌ست که کاربر از حافظه (شاید ناقص، جابه‌جا یا با چند "
        "کلمه فرق با متن اصلی) تایپ کرده. باید دقیقاً بفهمی این آهنگِ *واقعیِ کدومه* "
        "و خواننده‌ش کیه.\n\n"
        "قوانین مهم (رعایت نکردنشون یعنی جواب غلط):\n"
        "۱. فقط بر اساس چیزی که مطمئنی جواب بده؛ بین خواننده‌های کلاسیک ایرانی "
        "(مثلاً ویگن، فرهاد مهراد، داریوش، ابی، هایده، گوگوش، عارف و امثالشون) "
        "به‌خاطر سبک/فضای مشابه اشتباه نگیر — هر کدوم ترانه‌های مشخص خودشونو دارن.\n"
        "۲. قبل از جواب دادن، تو ذهنت مرور کن این مصرع‌ها دقیقاً مال کدوم ترانه و "
        "کدوم خواننده‌ست؛ اگه مطمئن نیستی کدوم خواننده می‌خونتش، عنوان رو بدون "
        "خواننده (artist خالی) برگردون تا بعداً جستجوی عمومی بشه، نه یه خوانندهٔ حدسی.\n"
        "۳. اگه اصلاً این شعر رو نمی‌شناسی، آرایه‌ی guesses رو خالی بذار — حدس "
        "الکی نزن.\n\n"
        "فقط یک شیء JSON با این ساختار برگردون، بدون هیچ توضیح اضافه:\n"
        '{"guesses": [{"artist": "...", "title": "..."}, ...]}\n'
        "حداکثر ۳ حدس، از مطمئن‌ترین به کم‌مطمئن‌ترین.\n\n"
        f"متن کاربر:\n{text}"
    )
    try:
        raw = await asyncio.to_thread(mv_gemini_generate, prompt, [])
        parsed = mv_gemini_extract_json(raw) or {}
        guesses = parsed.get("guesses") or []
        queries = []
        for g in guesses:
            artist = (g.get("artist") or "").strip()
            title = (g.get("title") or "").strip()
            if title:
                q = f"{artist} {title}".strip()
                if q not in queries:
                    queries.append(q)
        print(f"[lyrics-guess] Gemini حدس زد: {queries}", flush=True)
        return queries, bool(queries)
    except Exception as e:
        print(f"[lyrics-guess] خطا: {type(e).__name__}: {e}", flush=True)
        return [], False


def _clean_lyrics_query(text):
    """پاک‌سازی علامت‌های نگارشی فارسی/عمومی که جستجوی یوتیوب رو نویزی می‌کنن."""
    text = re.sub(r"[؛،٫!؟?.…«»\"'‌]+", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()



async def _job_from_music_pick(chat_id, ctx, chosen):
    """از انتخاب کاربر در لیست نتایج موزیک، جاب کامل با تگ/کاور/متن بساز.

    برخلاف مسیر قبلی که فقط make_song_download_job(chosen) می‌زد و پروفایل
    (عنوان/خواننده/کاور) خالی می‌ماند، اینجا:
    ۱) حدس ذخیره‌شده از متن کاربر (سشن)
    ۲) parse عنوان یوتیوب
    ۳) نرمال‌سازی فارسی
    را ترکیب می‌کنیم و کاور را هم مثل auto_pick می‌فرستیم.
    """
    t = (chosen.get("title") or "").strip()
    t_clean = _clean_song_title(t)
    artist, title = _guess_artist_title(t_clean, "")
    sess = SESS.get(chat_id) or {}
    if sess.get("_song_guess_artist"):
        artist = sess["_song_guess_artist"]
    if sess.get("_song_guess_title"):
        title = sess["_song_guess_title"]
    artist, title = _normalize_song_meta(artist, title, t_clean)

    thumb = None
    try:
        thumb = chosen.get("thumbnail") or (chosen.get("thumbnails") or [{}])[-1].get("url")
    except Exception:
        pass

    # کاور جدا — مثل مسیر تشخیص خودکار با صدا
    if thumb:
        try:
            cap = f"🎵 {(artist + ' — ') if artist else ''}{title or t_clean or t}"
            await ctx.bot.send_photo(chat_id, photo=thumb, caption=cap)
        except Exception as e:
            print(f"[music-pick] ارسال کاور ناموفق: {e}", flush=True)

    job = await make_song_download_job(chosen, artist=artist or None, title=title or None)
    if thumb:
        job["tag_cover_url"] = thumb
    return job

async def search_song_from_lyrics_text(chat_id, ctx, text, cb_prefix, result_key):
    """
    جستجوی قوی آهنگ از روی یه تکه شعر که کاربر (احتمالاً ناقص/تقریبی) فرستاده.
    ترتیب تلاش:
    ۱) حدس معنایی با مدل زبانی (Gemini) — به‌جای جستجوی کلمه‌به‌کلمه، خودِ آهنگ
       رو از روی معنای متن حدس می‌زنه؛ برای شعر جابه‌جا/ناقص خیلی مقاوم‌تره.
       اگه چند حدس داد، نتایج یوتیوب همه‌شون رو با هم جمع می‌کنه.
    ۲) اگه مدل در دسترس نبود/هیچی نداد، جستجوی مستقیمِ خودِ متن (پاک‌سازی‌شده
       از علامت‌های نگارشی + «آهنگ» به انتها اضافه می‌شه تا نتیجه‌ها موزیک باشن نه شعرخونی).
    در هر دو حالت یه لیست انتخابی نشون داده می‌شه (نه دانلود خودکار) چون این یه حدسه.
    حدس artist/title برای تگ ID3 و متن آهنگ در سشن نگه داشته می‌شود.
    """
    cleaned = _clean_lyrics_query(text)
    queries, confident = await _lyrics_to_song_guess(text)
    if not queries:
        # مدل در دسترس نبود یا حدسی نداشت — مستقیم خود متن رو با بایاس «آهنگ» بزن.
        queries = [f"{cleaned} آهنگ"]

    # بهترین حدس artist/title را برای وقتی کاربر از لیست انتخاب می‌کند ذخیره کن
    # تا تگ و متن آهنگ مثل مسیر تشخیص صوتی درست پر شوند.
    sess = SESS.setdefault(chat_id, {})
    sess.pop("_song_guess_artist", None)
    sess.pop("_song_guess_title", None)
    first = (queries[0] or "").strip()
    if first:
        # queries معمولاً «خواننده عنوان» هستند
        parts = first.split(None, 1)
        if len(parts) == 2:
            a, t = parts[0].strip(), parts[1].strip()
            # اگر بخش اول اسم شناخته‌شدهٔ خواننده است
            if a.lower() in _ARTIST_ALIASES or a in _ARTIST_ALIASES.values() or len(a) <= 20:
                sess["_song_guess_artist"] = _ARTIST_ALIASES.get(a.lower(), a)
                sess["_song_guess_title"] = t
            else:
                sess["_song_guess_title"] = first
        else:
            sess["_song_guess_title"] = first
        print(
            f"[lyrics-guess] سشن: artist={sess.get('_song_guess_artist')!r} "
            f"title={sess.get('_song_guess_title')!r}",
            flush=True,
        )

    await search_and_send_music_options(
        chat_id, ctx, queries[0], cb_prefix=cb_prefix, result_key=result_key,
        extra_queries=queries[1:], count=8,
        artist=sess.get("_song_guess_artist"),
        title=sess.get("_song_guess_title"),
    )


async def search_and_send_music_options(chat_id, ctx, search_query, cb_prefix, result_key, update=None, auto_pick=False, artist=None, title=None, extra_queries=None, count=5, silent_not_found=False, genesis_url=None, verify_url=None):
    """
    جستجوی یوتیوب برای یک عبارت مشخص.
    auto_pick=True: چون آهنگ خودمون (از متادیتا یا AudD) تشخیص داده شده، به‌جای نمایش
    لیست، مستقیم مرتبط‌ترین نتیجه (اولین نتیجه‌ی جستجو) رو دانلود می‌کنه.
    auto_pick=False: لیست ۵تایی نشون می‌ده تا خودت انتخاب کنی (برای وقتی خودت دستی
    اسم آهنگ رو تایپ کردی و معلوم نیست دقیقاً منظورت کدومه).
    artist/title: اگه از قبل (مثلاً از AudD) اسم دقیق خواننده/آهنگ رو داریم، برای
    گرفتن متن آهنگ و تگ‌گذاری ID3 استفاده می‌شه (دقیق‌تر از حدس‌زدن رو عنوان یوتیوب).
    extra_queries: حدس‌های جایگزین (مثلاً از تشخیص شعر با LLM) که نتایجشون هم به
    همین لیست اضافه می‌شه تا شانس پیدا کردن آهنگ درست بیشتر بشه.
    count: تعداد نتیجه‌ی هر جستجو (ytsearchN).
    """
    msg = await ctx.bot.send_message(chat_id, f"🔍 جستجوی آهنگ: {search_query}")
    if genesis_url:
        # لینک ریلز برای دکمه‌ی جنسیس — مسیر انتخاب دستی (igms) هم از سشن می‌خونه
        SESS.setdefault(chat_id, {})[result_key + "_genesis_url"] = genesis_url

    # نکته‌ی مهم: برای «جستجو» فقط عنوان/مدت‌زمان/کاور لازمه، نه فرمت‌های دانلود.
    # قبلاً extract_info بدون extract_flat هر کدوم از ۵ نتیجه رو کامل پردازش
    # می‌کرد (یعنی فرمت‌هاشم می‌رفت چک می‌کرد) — اگه فقط یکی از اون ۵ تا (مثلاً
    # پخش زنده/محدودیت سنی/فرمت خاص) مشکل داشت، کل جستجو با خطای «Requested
    # format is not available» شکست می‌خورد، حتی اگه ۴ تای دیگه سالم بودن.
    # با extract_flat فقط اطلاعات صفحه‌ی نتایج جستجو خونده می‌شه، بدون باز کردن
    # تک‌تک ویدیوها — نه دیگه اون خطا، نه نیاز به کوکی برای خود جستجو.
    async def _try_search(q, use_cookies):
        opts = dl.ydl_base(use_cookies=use_cookies)
        opts["default_search"] = f"ytsearch{count}"
        opts["noplaylist"] = True
        opts["extract_flat"] = "in_playlist"
        opts["ignoreerrors"] = True
        with yt_dlp.YoutubeDL(opts) as ydl:
            result = await asyncio.to_thread(ydl.extract_info, f"ytsearch{count}:{q}", False)
        return result

    async def _search_one(q):
        found = []
        err = None
        # لاین سریع: اول innertube — یه کال مستقیم، بدون اسکرپ yt-dlp
        try:
            _fast = await asyncio.to_thread(_yt_innertube_search, q, max(count * 2, 10))
        except Exception:
            _fast = []
        if _fast:
            return _fast, None
        for use_cookies in (False, True):
            try:
                result = await _try_search(q, use_cookies)
                found = [e for e in (result.get("entries") if result else []) if e]
                if found:
                    err = None
                    break
            except Exception as e:
                err = e
                print(f"[music] جستجوی یوتیوب ناموفق (q={q!r}, cookies={use_cookies}): {e}", flush=True)
                continue
        return found, err

    entries = []
    last_err = None
    seen_ids = set()
    for q in [search_query, *(extra_queries or [])]:
        found, err = await _search_one(q)
        last_err = last_err or err
        for e in found:
            eid = e.get("id") or e.get("url")
            if eid and eid in seen_ids:
                continue
            if eid:
                seen_ids.add(eid)
            entries.append(e)
        if len(entries) >= count and not extra_queries:
            break

    if last_err and not entries:
        await msg.edit_text(f"❌ خطا در جستجو: {last_err}")
        return

    if not entries:
        print(f"[music] یوتیوب هیچ نتیجه‌ای نداد برای: {search_query!r} (extra={extra_queries!r})", flush=True)
        if silent_not_found:
            # صدا زننده خودش تصمیم می‌گیره (مثلاً می‌ره سراغ تشخیص از روی صدا)
            try:
                await msg.delete()
            except Exception:
                pass
            return "NOT_FOUND"
        await msg.edit_text("❌ آهنگی پیدا نشد. اسم دقیق‌تری امتحان کن.")
        return

    # فیلم/سریال/کلیپ‌های دوبله معمولاً خیلی طولانی‌ترن یا کلمات مشخصی تو عنوانشونه —
    # اینا رو کنار می‌ذاریم تا جستجوی گنگ (مثل عبارت نصفه‌نیمهٔ رونویسی‌شده) به‌جای
    # آهنگ، یه فیلم/سریال دوبله برنگردونه
    NON_MUSIC_HINTS = ("engdub", "دوبله", "زیرنویس فارسی", "قسمت", "فصل", "تریلر", "trailer", "episode", "فیلم کامل")

    def _looks_like_music(e):
        dur = e.get("duration")
        title_low = (e.get("title") or "").lower()
        if dur and (dur < 25 or dur > 8 * 60):
            return False
        if any(h in title_low for h in NON_MUSIC_HINTS):
            return False
        return True

    # لیست خام قبل از فیلتر مدت/موضوع نگه داشته می‌شه: مچِ عنوانِ دقیق
    # (مثلاً ستِ طولانیِ خودِ آهنگ) باید از همین لیست پیدا بشه، نه از
    # لیستِ فیلترشده‌ای که آپلودهای بالای ۸ دقیقه رو حذف کرده.
    all_entries = list(entries)
    music_entries = [e for e in entries if _looks_like_music(e)]
    if music_entries:
        entries = music_entries

    _vref = None
    _saw_mismatch = False
    try:
        if auto_pick and update is not None:
            # صدای منبعِ تشخیص (اگه از مسیر پیدا کردن آهنگ اومدیم) برای
            # وریفای قبل از ارسال برداشته می‌شه؛ ته تابع (finally) پاکش
            # می‌کنیم — مگر اینکه جاب بره تو صف بچ (اون‌جا مالکیتش با جابه).
            if verify_url:
                _vref = _SONG_VERIFY_SRC.pop(verify_url, None)
            # اولویت‌بندی: اگه artist/title تشخیص‌داده‌شده داریم، فقط نتایجی که
            # عنوانشون با اون همخوانی دارن رو قبول کن. وگرنه اولین نتیجه رو
            # برمی‌داره که باعث می‌شه آهنگ کاملاً غلط دانلود شه (مثل «Call My
            # Name» به‌جای چیزی که AudD تشخیص داده بود).
            chosen = None
            candidates = list(entries)
            if artist or title:
                q = f"{artist} {title}".strip().lower()
                target_words = [w for w in re.split(r"\s+", q) if len(w) > 2]
                _title_norm = _lyr_norm(title) if title else ""

                def _base_score(e):
                    hay = ((e.get("title") or "") + " " + (e.get("channel") or e.get("uploader") or "")).lower()
                    return sum(1 for w in target_words if w in hay)

                def _exact_title(e):
                    return bool(_title_norm) and _title_norm in _lyr_norm(e.get("title") or "")

                def _match_score(e):
                    sc = _base_score(e)
                    # عنوانِ کاملِ آهنگِ تشخیص‌داده‌شده عیناً تو عنوان
                    # کاندیدا باشه → +۱۰ (آپلودِ دقیقِ خودِ آهنگ، حتی اگه
                    # طولانی باشه، روی میکسِ هم‌کلمه‌ای برنده می‌شه)؛
                    # کانال Topic (آپلود رسمی ناشر) → +۲.
                    if _exact_title(e):
                        sc += 10
                    _chan = (e.get("channel") or e.get("uploader") or "").lower()
                    if "topic" in _chan:
                        sc += 2
                    return sc

                _need = 2 if len(target_words) >= 2 else 1
                # مچ از لیست خام (قبل از فیلتر مدت) حساب می‌شه تا آپلودِ
                # طولانیِ دقیق (مثل ستِ ۲۶ دقیقه‌ایِ خودِ آهنگ) حذف نشه.
                # صلاحیت: یا امتیاز کلمه‌ای کافی، یا عنوانِ دقیقِ کامل.
                matched = [e for e in all_entries
                           if _base_score(e) >= _need or _exact_title(e)]
                if matched:
                    matched.sort(key=_match_score, reverse=True)
                    candidates = matched
                    chosen = matched[0]
                elif all_entries:
                    # برگشت به رفتار قبل (دستور پرهام ۲۰۲۶-۱۲-۰۷): هیچ
                    # آپلودی از بارِ سخت‌گیر رد نشد → از کاربر انتخاب
                    # نمی‌خوایم؛ بهترین امتیازِ موجود خودکار انتخاب می‌شه.
                    ranked = sorted(all_entries, key=_match_score, reverse=True)
                    candidates = ranked
                    chosen = ranked[0]
            if not chosen and not (artist or title):
                chosen = entries[0]
            if not chosen:
                # تشخیص داریم ولی هیچ آپلود مطمئنی تو یوتیوب نیست — فایل
                # هم‌اسمِ نامربوط خودکار نفرست؛ لیست رو نشون بده خودش انتخاب کنه.
                print(f"[music] auto_pick: نتیجهٔ مطمئن نیست برای {artist!r} {title!r}", flush=True)
                kb2 = []
                for i, e in enumerate(entries[:5]):
                    _t2 = e.get("title") or "بدون عنوان"
                    _d2 = e.get("duration")
                    _ds2 = ""
                    if _d2:
                        _m2, _s2 = divmod(int(_d2), 60)
                        _ds2 = f" ({_m2}:{_s2:02d})"
                    kb2.append([InlineKeyboardButton(f"🎵 {_t2}{_ds2}", callback_data=f"{cb_prefix}:{i}")])
                kb2.append([InlineKeyboardButton("❌ لغو", callback_data=f"{cb_prefix}:cancel")])
                SESS.setdefault(chat_id, {})[result_key] = entries[:5]
                await msg.edit_text(
                    f"🎧 آهنگ تشخیص داده شد: {(artist or '')} — {(title or '')}\n"
                    "ولی آپلود مطمئنی ازش تو یوتیوب پیدا نشد که خودکار بفرستم.\n"
                    "اگه یکی از اینا درسته خودت انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(kb2))
                return
            # فال‌بک دانلود: تا ۴ آپلود اول نگه داشته می‌شن؛ اگه دانلود اولی
            # از یوتیوب نشد (مثلاً آپلود Topic که از آی‌پی سرور فرمت نمی‌ده)،
            # بقیه به‌ترتیب امتحان می‌شن تا یکی دانلود بشه.
            candidates = candidates[:4]
            t = chosen.get("title") or "بدون عنوان"
            uploader = chosen.get("channel") or chosen.get("uploader") or "ناشناس"
            duration = chosen.get("duration")
            dur_str = ""
            if duration:
                m, s = divmod(int(duration), 60)
                dur_str = f"\n⏱ {m}:{s:02d}"
            caption = f"🎵 {t}\n👤 {uploader}{dur_str}"
            chosen_url = chosen.get("url") or chosen.get("webpage_url") or chosen.get("id")
            if chosen_url and "http" not in str(chosen_url):
                chosen_url = f"https://www.youtube.com/watch?v={chosen_url}"
            if not chosen_url:
                await msg.edit_text("❌ لینک این نتیجه پیدا نشد. یه اسم دیگه امتحان کن.")
                return
            # کاور رو بفرست
            thumb_url = chosen.get("thumbnail")
            if not thumb_url:
                try:
                    thumb_url = (chosen.get("thumbnails") or [{}])[-1].get("url")
                except Exception:
                    thumb_url = None
            try:
                if thumb_url:
                    await msg.edit_text(f"🎵 پیدا شد: {t}\n🖼 ارسال کاور...")
                    await ctx.bot.send_photo(chat_id, photo=thumb_url, caption=caption)
                else:
                    await msg.edit_text(f"🎵 {t}")
            except Exception as e:
                print(f"[music] ارسال کاور ناموفق: {e}", flush=True)

            # اسم خواننده/آهنگ برای متن آهنگ و تگ ID3: اول از AudD (دقیق‌تر)، وگرنه
            # حدس از رو عنوان یوتیوب (الگوی معمول "خواننده - اسم آهنگ")
            lyrics_artist, lyrics_title = artist, title
            if not lyrics_title:
                t_clean = _clean_song_title(t)
                lyrics_artist, lyrics_title = _guess_artist_title(t_clean, lyrics_artist)

            # همیشه دکمه‌ی «متن آهنگ» زیر فایل — متن رو اینجا نمی‌گیریم تا
            # دانلود منتظر جستجوی متن نمونه؛ دکمه موقع زدن خودش می‌گیره.
            lyrics_id = _cache_lyrics_ref(lyrics_artist, lyrics_title, None, raw=t)
            extra_markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("📝 متن آهنگ", callback_data=f"lyrics:{lyrics_id}")]
            ])

            # دانلود و ارسال فایل صوتی + دکمه‌ی متن آهنگ
            if chosen_url:
                await msg.edit_text(f"🎵 {t}\n⏳ در حال آوردن آهنگ...")
                job = await make_song_download_job(
                    chosen if isinstance(chosen, dict) else {"url": chosen_url, "title": t},
                    artist=lyrics_artist,
                    title=lyrics_title,
                    prefetch_lyrics=False,
                )
                job["auto_picked"] = True
                job["verify_ref"] = _vref
                # زنجیره‌ی خودکار: رد شدنِ هر آپلود پیام «رد شد» نفرسته
                job["quiet_mismatch"] = True
                if thumb_url:
                    job["tag_cover_url"] = thumb_url
                if genesis_url:
                    _attach_genesis_retry(job, genesis_url)
                sess = SESS.get(chat_id) or {}
                if sess.get("mode") == "batch":
                    # چند لینک: بره تو صف و لینک بعدی
                    sess.setdefault("jobs", []).append(job)
                    sess["idx"] = sess.get("idx", 0) + 1
                    # جاب صف‌رفته بعداً اجرا می‌شه و verify_ref رو لازم داره؛
                    # مالکیت فایل اسنیپت می‌ره به جاب (finally این‌جا پاکش نکنه)
                    _vref = None
                    await process_next_in_batch(update, ctx)
                else:
                    result = await run_single_job(update, ctx, job, quiet_fail=True)
                    if result == "__mismatch__":
                        _saw_mismatch = True
                        result = None
                    # دستور پرهام ۲۰۲۶-۱۲-۰۹: چرخه‌ی «آپلود جایگزین» کلاً
                    # حذف شد — اون هیچ‌وقت همچین چیزی نخواسته بود («من اینی
                    # که ۴ بار تلاش میکنه رو نگفتم و نمیخوام»). فقط یه تلاش:
                    # آپلود اول یا وریفای می‌شه و می‌ره، یا مستقیم فال‌بک
                    # جنسیسِ پایین اجرا می‌شه.
                    if result and result != "__cancelled__":
                        await send_spotify_link_if_available(chat_id, ctx, search_query, artist=lyrics_artist, title=lyrics_title)
                    elif result != "__cancelled__":
                        # فال‌بک خودکار جنسیس (دستور پرهام ۲۰۲۶-۱۲-۰۹):
                        # بات با موتورهای خودش به آهنگِ وریفای‌شده نرسید
                        # (اسم اشتباه، یا همه‌ی آپلودها با صدای منبع
                        # نخوردن) → خودکار لینک ریلز می‌ره به جنسیس و
                        # هرچی جنسیس آورد همون فرستاده می‌شه. فقط اگه
                        # جنسیس هم نتونست، پیام صادقانه‌ی زیر می‌ره.
                        _g_sent = False
                        if genesis_url:
                            try:
                                await msg.edit_text("🎵 با موتورهای خودم به آهنگِ درست نرسیدم — خودکار میدمش به جنسیس...")
                            except Exception:
                                pass
                            _gfid = await _harvest_reel_link_from_genesis(genesis_url)
                            if _gfid:
                                try:
                                    await msg.delete()
                                except Exception:
                                    pass
                                await _send_genesis_reel_song(
                                    ctx, chat_id,
                                    f"reel:{_reel_shortcode(genesis_url)}", _gfid)
                                _g_sent = True
                        if _g_sent:
                            pass
                        elif _saw_mismatch:
                            # فایل‌ها دانلود شدن ولی صداشون با صدای منبع
                            # نخوند — عمداً نفرستادیم تا آهنگ اشتباه دستت
                            # نرسه. (دستور پرهام ۲۰۲۶-۱۲-۰۷: لیست و
                            # «کدومو می‌خوای» نشون نده — فقط پیام صادقانه.)
                            await msg.edit_text(
                                "🤔 یه آهنگ با این اسم پیدا کردم، ولی وقتی صداش رو با صدای ریلز/ویدیو مقایسه کردم بهش نخورد — واسه همین نفرستادمش که آهنگ اشتباهی دستت نرسه.")
                        else:
                            await msg.edit_text("❌ دانلود ناموفق بود — یوتیوب این آهنگ رو از این سرور نمی‌ده.")
            return

        kb = []
        for i, e in enumerate(entries[:5]):
            t = e.get("title") or "بدون عنوان"
            dur = e.get("duration")
            dur_str = ""
            if dur:
                m_s, sec = divmod(int(dur), 60)
                dur_str = f" ({m_s}:{sec:02d})"
            kb.append([InlineKeyboardButton(f"🎵 {t}{dur_str}", callback_data=f"{cb_prefix}:{i}")])
        kb.append([InlineKeyboardButton("❌ لغو", callback_data=f"{cb_prefix}:cancel")])
        SESS.setdefault(chat_id, {})[result_key] = entries[:5]
        await msg.edit_text(f"🎵 نتایج جستجو برای:\n{search_query}\n\nیکی رو انتخاب کن:",
                            reply_markup=InlineKeyboardMarkup(kb))
    except Exception as e:
        await msg.edit_text(f"❌ خطا بعد از پیدا کردن نتیجه: {e}")
    finally:
        # فایل اسنیپتِ وریفای فقط برای همین فلوی auto_pick بود؛ پاکش کن
        # (تو حالت بچ، _vref موقع صف‌رفتن None شده و فایل مال جابه).
        if _vref:
            try:
                if os.path.exists(_vref):
                    os.remove(_vref)
            except Exception:
                pass


async def _mirror_to_owner(ctx, chat_id, kind, file_id, url=None, quality=None, title=None):
    """کپیِ هر دانلودِ کاربر (غیر از خود پرهام) برای مالک، با کپشن کامل:
    اسمِ قابل‌کلیک (tg://user — حتی بدون یوزرنیم می‌ره تو پروفایل)، یوزرنیم،
    آیدی عددی، کیفیت دانلود و لینک منبع. (دستور پرهام ۲۰۲۶-۱۲-۰۶)"""
    if not file_id or str(chat_id) == "8055210419":
        return
    try:
        import html as _html
        _name = _uname = None
        try:
            _ch = await ctx.bot.get_chat(chat_id)
            _name = getattr(_ch, "first_name", None) or getattr(_ch, "title", None)
            _uname = getattr(_ch, "username", None)
        except Exception:
            pass
        if _name and int(chat_id) > 0:
            _who = f'<a href="tg://user?id={chat_id}">{_html.escape(str(_name))}</a>'
        elif _name:
            _who = _html.escape(str(_name))
        else:
            _who = f"کاربر {chat_id}"
        _cap = f"📩 دانلودِ {_who}"
        if _uname:
            _cap += f" (@{_uname})"
        _cap += f" — {chat_id}"
        if title:
            _cap += f"\n🎬 {_html.escape(str(title))}"
        if quality:
            _cap += f"\n🎞 کیفیت: {_html.escape(str(quality))}"
        if url:
            _cap += f"\n🔗 {_html.escape(str(url))}"
        _kw = dict(caption=_cap, parse_mode=ParseMode.HTML,
                   read_timeout=600, write_timeout=600)
        if kind == "video":
            await ctx.bot.send_video(8055210419, video=file_id, **_kw)
        elif kind == "audio":
            await ctx.bot.send_audio(8055210419, audio=file_id, **_kw)
        else:
            await ctx.bot.send_document(8055210419, document=file_id, **_kw)
        print(f"[mirror] کپی کامل به مالک فرستاده شد ({chat_id})", flush=True)
    except Exception as _me:
        print(f"[mirror] کپی به مالک ناموفق: {_me}", flush=True)


async def deliver_share(update, ctx, share_id, password=None):
    """کسی لینک t.me/bot?start=s_xxx رو باز کرده → فایل رو براش بفرست (با رمز اختیاری)."""
    chat_id = update.effective_chat.id
    rec, err_code, err = get_valid_share(share_id, password=password)
    if err_code == "need_password":
        SESS[chat_id] = {"mode": "share_pw", "share_id": share_id}
        await update.message.reply_text(
            f"🔐 این لینک رمز داره.\n"
            f"📦 {rec.get('title') or 'فایل'}\n\n"
            f"رمز رو همین‌جا بفرست:"
        )
        return
    if err_code == "bad_password":
        SESS[chat_id] = {"mode": "share_pw", "share_id": share_id}
        await update.message.reply_text("❌ رمز اشتباهه. دوباره بفرست:")
        return
    if err:
        await update.message.reply_text(err)
        return
    path = rec.get("path") or ""
    title = rec.get("title") or "فایل"
    kind = rec.get("kind") or "file"
    is_audio_file = kind == "song" or path.lower().endswith((".mp3", ".m4a", ".opus", ".ogg"))
    try:
        await update.message.reply_text(f"⏳ در حال ارسال: {title}")
        sent_msg = None
        song_markup = None
        if is_audio_file:
            _t, _a = title, ""
            for _sep in (" – ", " — ", " - "):
                if _sep in _t:
                    _a, _t = _t.split(_sep, 1)
                    break
            song_markup = _song_full_markup(
                {"tag_title": _t.strip(), "tag_artist": _a.strip()}, None)
        cached_file_id = rec.get("file_id")

        if cached_file_id:
            try:
                if is_audio_file:
                    sent_msg = await ctx.bot.send_audio(chat_id, audio=cached_file_id, caption=f"🎵 {title}", reply_markup=song_markup)
                else:
                    sent_msg = await ctx.bot.send_document(chat_id, document=cached_file_id, caption=f"🎬 {title}")
            except Exception as e:
                print(f"[share] ارسال با file_id ناموفق، آپلود از نو: {e}", flush=True)
                sent_msg = None

        if sent_msg is None:
            # ممکن است این لینک قبل از ساخته شدن share ایجاد شده باشد؛
            # file_id را از کاتالوگ هم امتحان کن.
            cached_from_catalog = get_ig_catalog_file_id(path)
            if cached_from_catalog:
                try:
                    if is_audio_file:
                        sent_msg = await ctx.bot.send_audio(chat_id, audio=cached_from_catalog, caption=f"🎵 {title}", reply_markup=song_markup)
                    else:
                        sent_msg = await ctx.bot.send_document(chat_id, document=cached_from_catalog, caption=f"🎬 {title}")
                    print(f"[share] ارسال مستقیم با file_id کاتالوگ؛ بدون آپلود مجدد", flush=True)
                except Exception as e:
                    print(f"[share] file_id کاتالوگ ناموفق: {e}", flush=True)
                    sent_msg = None

        if sent_msg is None and not (path and os.path.exists(path)):
            await update.message.reply_text("❌ فایل این لینک دیگه در دسترس نیست.")
            return

        if sent_msg is None:
            with open(path, "rb") as f:
                if is_audio_file:
                    try:
                        sent_msg = await ctx.bot.send_audio(
                            chat_id, audio=f, caption=f"🎵 {title}",
                            reply_markup=song_markup,
                            read_timeout=900, write_timeout=900,
                        )
                    except Exception:
                        f.seek(0)
                        sent_msg = await ctx.bot.send_document(
                            chat_id, document=f, caption=f"🎬 {title}",
                            read_timeout=900, write_timeout=900,
                        )
                else:
                    sent_msg = await ctx.bot.send_document(
                        chat_id, document=f, caption=f"🎬 {title}",
                        read_timeout=900, write_timeout=900,
                    )
            new_file_id = None
            if sent_msg.audio:
                new_file_id = sent_msg.audio.file_id
            elif sent_msg.document:
                new_file_id = sent_msg.document.file_id
            if new_file_id:
                shares = load_shares()
                if share_id in shares:
                    shares[share_id]["file_id"] = new_file_id
                    save_shares(shares)

        if sent_msg is not None and is_audio_file:
            _note_audio_name(song_markup, sent_msg)
            try:
                _full = await _fetch_full_info_retry(_t, _a, None)
                if _full:
                    try:
                        await ctx.bot.edit_message_caption(
                            chat_id=chat_id,
                            message_id=sent_msg.message_id,
                            caption=_music.build_caption(
                                _full, _music.DEFAULT_QUALITY),
                            reply_markup=song_markup)
                    except Exception as e:
                        print(f"[share] ویرایش کپشن ناموفق: {e}", flush=True)
                    _fm = []
                    try:
                        if path and os.path.exists(path):
                            _fm.append(f"{os.path.getsize(path) / 1048576:.1f}MB")
                    except Exception:
                        pass
                    for _p in _music.chunk(_music.build_dossier(_full, _fm), 4000):
                        await ctx.bot.send_message(chat_id, _p)
            except Exception as e:
                print(f"[share] ارسال پرونده ناموفق: {e}", flush=True)

        if sent_msg is not None:
            _sfid = None
            _skind = "document"
            if getattr(sent_msg, "audio", None):
                _sfid, _skind = sent_msg.audio.file_id, "audio"
            elif getattr(sent_msg, "video", None):
                _sfid, _skind = sent_msg.video.file_id, "video"
            elif getattr(sent_msg, "document", None):
                _sfid = sent_msg.document.file_id
            await _mirror_to_owner(ctx, chat_id, _skind, _sfid, title=title)
        consume_share(share_id)
        left = int(rec.get("max_uses", 1)) - int(rec.get("used", 0)) - 1
        await update.message.reply_text(
            f"✅ ارسال شد.\n"
            f"باقی‌مانده دانلود این لینک: {max(0, left)}"
        )
    except Exception as e:
        await update.message.reply_text(f"❌ ارسال ناموفق: {e}")


async def help_cmd(update, ctx):
    """راهنمای دستورات ربات."""
    lines = [
        "📖 راهنمای ربات",
        "",
        "/start",
        "",
        "کاربرد: شروع ربات",
        "",
        "طرز استفاده: /start",
        "",
        "━━━━━━━━━━━━━━━",
        "",
        "/music",
        "",
        "کاربرد: جستجوی اهنگ با متن",
        "",
        "طرز استفاده: /music مجنون تو - مرضیه",
        "",
        "━━━━━━━━━━━━━━━",
        "",
        "/settings",
        "",
        "کاربرد: تنظیم کیفیت پیش‌فرض",
        "",
        "طرز استفاده: /settings",
        "",
        "━━━━━━━━━━━━━━━",
        "",
        "/mystats",
        "",
        "کاربرد: آمار دانلودهای خودت",
        "",
        "طرز استفاده: /mystats",
        "",
        "━━━━━━━━━━━━━━━",
        "",
        "/users — فقط ادمین",
        "",
        "کاربرد: مدیریت کاربران",
        "",
        "طرز استفاده: /users",
        "",
        "━━━━━━━━━━━━━━━",
        "",
        "/mstats — فقط ادمین",
        "",
        "کاربرد: آمار کلی ربات",
        "",
        "طرز استفاده: /mstats",
    ]
    await update.message.reply_text("\n".join(lines))


async def start_cmd(update, ctx):
    args = ctx.args or []
    is_owner = update.effective_user and ua.is_owner(update.effective_user.id)
    # لینک اشتراک: /start s_xxxxxxxxxx — برای همه بازه
    if args:
        payload = (args[0] or "").strip()
        if payload.startswith("s_"):
            await deliver_share(update, ctx, payload)
            return
        # دیپ‌لینک موزیک از حالت اینلاین: /start dl_<youtube_id> — برای همه بازه
        if payload.startswith("dl_"):
            await _music.handle_inline_deep_link(update, ctx, payload[3:])
            return
        # payload ناشناخته
        if not is_owner:
            await update.message.reply_text("سیکتیر")
            return
        if payload:
            await update.message.reply_text(
                "❌ این لینک معتبر نیست یا منقضی شده.\n"
                f"شناسه: `{payload}`",
            )
            return
    # /start ساده (منو اصلی) — مالک: منوی کامل، کاربر مدیریت‌شده: دسترسی‌هاش، غریبه: موزیک
    if not is_owner:
        _suid = update.effective_user.id if update.effective_user else None
        if ua.is_managed(_suid):
            _mp = ua.get_perms(_suid)
            await update.message.reply_text(
                "👋🏻 سلام!\n\n"
                f"دسترسی‌های تو: {ua.perms_label(_mp)}\n\n"
                + ("🎧 بخش موزیک برات بازه:\n"
                   "• لینک آهنگ بفرست (اسپاتیفای، اپل موزیک، دیزر، ساندکلاد)\n"
                   "• یا با /music اسم آهنگ رو سرچ کن"
                   if "music" in _mp else
                   "لینک بفرست تا دانلودش کنم 📥")
            )
        else:
            await update.message.reply_text(
                "👋🏻 سلام! من ربات موزیکم 🎵\n\n"
                "🎧 لینک آهنگ بفرست (اسپاتیفای، اپل موزیک، دیزر، ساندکلاد)\n"
                "🔍 یا با دستور /music اسم آهنگ رو سرچ کن\n"
                "⚙️ با /settings کیفیت پیش‌فرضت رو ست کن"
            )
        return

    text = (
        "👋🏻 سلام\n\n"
        "📥 من می‌تونم ویدیو و عکس دانلود کنم از:\n\n"
        "🌐 YouTube\n"
        "🌐 Instagram (ریلز / پست / استوری / هایلایت)\n"
        "🌐 TikTok\n"
        "🌐 Pinterest\n"
        "🌐 VK\n"
        "🌐 Facebook\n"
        "🌐 Twitter / X\n"
        "🌐 Likee\n"
        "🌐 Snapchat\n"
        "🎵 Music\n\n"
        "• لینک بفرست برای دانلود 📤\n"
        "• ویس بفرست تا آهنگ رو تشخیص بدم 🎤\n\n"
        "از دکمه‌های پایین صفحه استفاده کن:\n"
        "🔗 ساخت لینک — اشتراک موقت ریلز/آهنگ اینستا\n"
        "📜 تاریخچه — دانلودهای قبلی\n"
        "📊 آمار — گزارش هفتگی دانلودها\n"
        "❌ لغو — توقف عملیات جاری"
    )
    await update.message.reply_text(text, reply_markup=MAIN_REPLY_KB)


def _cancel_chat(chat_id):
    """لغو کامل یک چت: دانلود در حال اجرا + صف/بچ + سشن + موزیک.

    نسل لغو جلو می‌ره تا صف‌هایی که لیست جابشون لوکاله (run_job_queue،
    کالکشن موزیک) بین جاب‌ها بفهمن و ادامه ندن."""
    key = str(chat_id)
    _CANCEL_GEN[key] = _CANCEL_GEN.get(key, 0) + 1
    # همه‌ی دانلودهای در حال اجرای این چت (کلید: f"{chat_id}:{id(job)}")
    for cid, ev in list(CANCEL_EVENTS.items()):
        if str(cid).rsplit(":", 1)[0] == key:
            try:
                ev.set()
            except Exception:
                pass
    # منتظر انتخاب کیفیت آهنگه؟ بیدارش کن؛ run_single_job با ایونت لغو برمی‌گرده
    for hk, fut in list(_PENDING_HQ.items()):
        if str(_PENDING_HQ_CHAT.get(hk)) == key and not fut.done():
            try:
                fut.set_result(_music.DEFAULT_QUALITY)
            except Exception:
                pass
    # صف ذخیره‌شده روی دیسک (لینک‌های بچ) هم خالی بشه
    try:
        if hasattr(dl, "save_queue"):
            dl.save_queue([])
    except Exception:
        pass
    try:
        _music.cancel_chat(chat_id)
    except Exception:
        pass
    _QUEUE_PAUSED_CHATS.discard(key)
    SESS.pop(chat_id, None)


async def cancel_cmd(update, ctx):
    _cancel_chat(update.effective_chat.id)
    await update.message.reply_text("❌ لغو شد.", reply_markup=MAIN_REPLY_KB)


async def queue_cmd(update, ctx):
    q = dl.load_queue() if hasattr(dl, "load_queue") else []
    if q:
        await update.message.reply_text("📋 صف ذخیره‌شده:\n" + "\n".join(q))
    else:
        await update.message.reply_text("صفت خالیه.")


async def stats_cmd(update, ctx):
    chat_id = update.effective_chat.id
    report = build_stats_report(chat_id, days=7)
    await update.message.reply_text(report, parse_mode="Markdown")


async def history_cmd(update, ctx):
    hist = load_history()
    if not hist:
        await update.message.reply_text("📭 تاریخچه خالیه.")
        return
    lines = []
    kb = []
    for i, h in enumerate(hist[:15]):
        title = (h.get("title") or "بدون عنوان")[:40]
        sz = h.get("size_mb")
        sz_str = f" · {sz:.1f}MB" if sz else ""
        kind = "🎵" if h.get("is_audio") else "🎬"
        lines.append(f"{i+1}. {kind} {title}{sz_str}")
        kb.append([InlineKeyboardButton(
            f"🔄 {i+1}. {title[:30]}",
            callback_data=f"hist:{i}",
        )])
    await update.message.reply_text(
        "📜 آخرین دانلودها:\n" + "\n".join(lines) + "\n\nبرای دانلود دوباره بزن:",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def library_search_cmd(update, ctx, query):
    """جستجو در کتابخانه / تاریخچه / آهنگ‌های پیدا‌شده."""
    q = (query or "").strip().lower()
    if not q:
        await update.message.reply_text(
            "🔍 جستجو در کتابخانه:\n"
            "بنویس: `جستجو اسم آهنگ` یا `🔍 اسم`\n"
            "یا تاریخ مثل `2026-08`",
            parse_mode="Markdown",
        )
        return
    hits = []
    for e in load_history():
        t = (e.get("title") or "") + " " + (e.get("url") or "")
        ts = e.get("ts") or 0
        date_s = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else ""
        if q in t.lower() or q in date_s:
            hits.append(("hist", e.get("title"), e.get("path"), date_s))
    for e in load_ig_catalog():
        t = (e.get("title") or "") + " " + (e.get("kind") or "")
        if q in t.lower():
            hits.append(("ig", e.get("title"), e.get("path"), e.get("kind")))
    for e in load_found_songs():
        t = f"{e.get('artist','')} {e.get('title','')}"
        if q in t.lower():
            hits.append(("song", t, e.get("path"), "آهنگ"))
    if not hits:
        await update.message.reply_text("چیزی پیدا نشد.")
        return
    lines = [f"🔍 نتایج برای «{query}»:\n"]
    kb = []
    SESS.setdefault(update.effective_chat.id, {})["lib_search"] = []
    for i, (src, title, path, extra) in enumerate(hits[:15]):
        lines.append(f"{i+1}. {(title or 'بدون عنوان')[:40]} ({extra})")
        if path and os.path.exists(path):
            SESS[update.effective_chat.id]["lib_search"].append(path)
            kb.append([InlineKeyboardButton(
                f"📤 {i+1}. {(title or 'فایل')[:30]}", callback_data=f"libsrch:{i}"
            )])
    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(kb) if kb else None,
    )


async def library_cmd(update, ctx):
    """کتابخانه: تاریخچه + کاتالوگ با فایل موجود روی گوشی."""
    chat_id = update.effective_chat.id
    items = []
    seen = set()
    for e in load_history():
        p = e.get("path")
        if not p or not os.path.exists(p) or p in seen:
            continue
        seen.add(p)
        items.append({
            "path": p,
            "title": e.get("title") or os.path.basename(p),
            "kind": "audio" if e.get("is_audio") else "video",
            "ts": e.get("ts") or "",
        })
    for e in load_ig_catalog():
        p = e.get("path")
        if not p or not os.path.exists(p) or p in seen:
            continue
        seen.add(p)
        items.append({
            "path": p,
            "title": e.get("title") or os.path.basename(p),
            "kind": e.get("kind") or "file",
            "ts": e.get("saved_at") or "",
        })
    if not items:
        await update.message.reply_text("📚 کتابخانه خالیه — هنوز فایل ذخیره‌شده‌ای نیست.")
        return
    SESS.setdefault(chat_id, {})["lib_items"] = items[:40]
    kb = []
    lines = ["📚 *کتابخانه* — بزن تا بفرستم:\n"]
    for i, it in enumerate(items[:25]):
        icon = "🎵" if it["kind"] in ("audio", "song") else "🎬"
        lines.append(f"{i+1}. {icon} {it['title'][:40]}")
        kb.append([InlineKeyboardButton(f"{icon} {it['title'][:35]}", callback_data=f"lib:send:{i}")])
    await update.message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(kb),
        parse_mode="Markdown",
    )


async def _ask_share_expiry(update, ctx, chat_id):
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("۱ ساعت", callback_data="shareexp:1"),
            InlineKeyboardButton("۶ ساعت", callback_data="shareexp:6"),
        ],
        [
            InlineKeyboardButton("۱۲ ساعت", callback_data="shareexp:12"),
            InlineKeyboardButton("۱ روز", callback_data="shareexp:24"),
        ],
        [
            InlineKeyboardButton("۳ روز", callback_data="shareexp:72"),
            InlineKeyboardButton("۷ روز", callback_data="shareexp:168"),
        ],
        [InlineKeyboardButton("✍️ دلخواه (ساعت)", callback_data="shareexp:custom")],
        [InlineKeyboardButton("❌ لغو", callback_data="sharepick:cancel")],
    ])
    await ctx.bot.send_message(chat_id, "⏱ لینک بعد از چقدر منقضی بشه؟", reply_markup=kb)


async def _finalize_share_create(update, ctx, chat_id, expire_hours, password=None):
    s = SESS.get(chat_id) or {}
    item = s.pop("share_item", None)
    max_uses = s.pop("share_max_uses", 1)
    password = password if password is not None else s.pop("share_password", None)
    s.pop("awaiting_share_exp", None)
    s.pop("awaiting_share_uses", None)
    s.pop("awaiting_share_pw", None)
    if not item:
        await ctx.bot.send_message(chat_id, "❌ چیزی انتخاب نشده.")
        return
    # فقط ریلز و آهنگ
    kind = item.get("kind") or "reel"
    if kind not in ("song", "reel"):
        kind = "reel"
    link, err = create_share(
        item.get("path"),
        item.get("title"),
        kind,
        max_uses,
        expire_hours,
        password=password,
        file_id=item.get("file_id") or get_ig_catalog_file_id(item.get("path")),
    )
    if err:
        await ctx.bot.send_message(chat_id, f"❌ {err}")
        return
    kind_txt = "🎵 آهنگ" if kind == "song" else "🎬 ریلز"
    exp_txt = f"{expire_hours:g} ساعت" if expire_hours < 24 else f"{expire_hours/24:g} روز"
    # HTML و نه Markdown: تو Markdown آندرلاین‌های یوزرنیم ربات و آیدی لینک (s_xxx)
    # به‌عنوان ایتالیک خورده می‌شن و لینک خراب تحویل می‌ره
    import html as _h
    ttl = _h.escape((item.get("title") or "")[:60])
    lnk = _h.escape(link)
    if password:
        body = (
            f"✅ لینک موقت ساخته شد\n\n"
            f"{kind_txt}: {ttl}\n"
            f"👥 سقف دانلود: {max_uses} نفر\n"
            f"⏱ انقضا: {exp_txt}\n"
            f"🔐 رمز: <code>{_h.escape(str(password))}</code>\n\n"
            f"🔗 {lnk}\n\n"
            f"گیرنده باید رمز رو بزنه تا فایل بیاد."
        )
    else:
        body = (
            f"✅ لینک موقت ساخته شد\n\n"
            f"{kind_txt}: {ttl}\n"
            f"👥 سقف دانلود: {max_uses} نفر\n"
            f"⏱ انقضا: {exp_txt}\n"
            f"🔓 بدون رمز\n\n"
            f"🔗 {lnk}\n\n"
            f"هرکی این لینک رو باز کنه، فایل براش ارسال می‌شه."
        )
    await ctx.bot.send_message(chat_id, body, reply_markup=MAIN_REPLY_KB,
                               parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def show_share_catalog(update, ctx):
    """لیست آهنگ‌ها و ریلزهای اینستا برای ساخت لینک."""
    cat = load_ig_catalog()
    # فایل موجود روی دیسک، یا file_id تلگرام (برای آیتم‌هایی که فایل
    # لوکالشون با ریدیپلوی‌های قبلی رفته ولی خود فایل توی تلگرام هست)
    items = [c for c in cat
             if (c.get("path") and os.path.exists(c["path"])) or c.get("file_id")]
    if not items:
        await update.message.reply_text(
            "📭 هنوز ریلز یا آهنگی از اینستا ذخیره نشده.\n"
            "اول از اینستا دانلود/استخراج کن، بعد دوباره بزن.",
            reply_markup=MAIN_REPLY_KB,
        )
        return
    SESS.setdefault(update.effective_chat.id, {})["_share_items"] = items[:30]
    kb = []
    for i, it in enumerate(items[:30]):
        kind = "🎵" if it.get("kind") == "song" else "🎬"
        title = (it.get("title") or "بدون عنوان")[:28]
        try:
            ts = _tehran_str(datetime.fromisoformat(it["saved_at"])) if it.get("saved_at") else "?"
        except Exception:
            ts = "?"
        kb.append([InlineKeyboardButton(
            f"{kind} {title} · {ts}",
            callback_data=f"sharepick:{i}",
        )])
    kb.append([InlineKeyboardButton("❌ بستن", callback_data="sharepick:cancel")])
    await update.message.reply_text(
        "🔗 کدوم فایل رو می‌خوای لینک موقت بسازی؟\n"
        "(ساعت به وقت ایران 🇮🇷)",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def start_rocky_reel(update, ctx, url):
    """کاربر محدود: بدون هیچ منویی، مستقیم دانلود ریلز با بهترین کیفیت + دکمه پیدا کردن آهنگ."""
    chat_id = update.effective_chat.id
    msg = await update.message.reply_text("⏳ در حال دانلود با بهترین کیفیت...")
    try:
        inf = await asyncio.wait_for(asyncio.to_thread(dl.info, url), timeout=40)
    except Exception as e:
        try:
            await msg.edit_text(f"❌ خطا در دریافت اطلاعات: {e}")
        except Exception:
            pass
        return
    if (inf or {}).get("entries"):
        try:
            await msg.edit_text("🖼 کاروسل رو پشتیبانی نمی‌کنم — لینک تک‌ریلز بفرست 🎵")
        except Exception:
            pass
        return
    token = secrets.token_hex(4)
    FINDSONG_CACHE[token] = {"url": url, "inf": inf}
    if len(FINDSONG_CACHE) > FINDSONG_CACHE_MAX:
        try:
            for k in list(FINDSONG_CACHE)[:len(FINDSONG_CACHE) - FINDSONG_CACHE_MAX]:
                FINDSONG_CACHE.pop(k, None)
        except Exception:
            pass
    job = {
        "url": url,
        "inf": inf,
        "fmt": None,
        "is_audio": False,
        "send_to_telegram": True,
        "ig_kind": "reel",
        "extra_markup": InlineKeyboardMarkup([[
            InlineKeyboardButton("🎵 پیدا کردن آهنگ", callback_data=f"findsong:{token}"),
        ]]),
    }
    try:
        await msg.delete()
    except Exception:
        pass
    await finalize_job(update, ctx, job)


# ---------------------------------------------------------------------------
# 👥 User access management (owner only, in-bot via /users)
# ---------------------------------------------------------------------------

def _ua_kb_list():
    users = ua.list_users()
    kb = []
    for uid in sorted(users):
        info = users[uid]
        label = f"👤 {uid} — {ua.perms_label(info.get('perms', ()))}"
        kb.append([InlineKeyboardButton(label[:60], callback_data=f"ua:view:{uid}")])
    kb.append([InlineKeyboardButton("➕ افزودن کاربر", callback_data="ua:add")])
    return InlineKeyboardMarkup(kb)


def _ua_kb_user(uid):
    uid = str(uid)
    perms = set((ua.list_users().get(uid) or {}).get("perms", ()))
    kb = []
    for cat, items in ua.PERM_CATS.items():
        kb.append([InlineKeyboardButton(f"── {cat} ──", callback_data="ua:noop")])
        row = []
        for key, label in items:
            mark = "✅" if key in perms else "❌"
            row.append(InlineKeyboardButton(f"{mark} {label}", callback_data=f"ua:toggle:{uid}:{key}"))
            if len(row) == 2:
                kb.append(row)
                row = []
        if row:
            kb.append(row)
    kb.append([InlineKeyboardButton("🗑 حذف کاربر", callback_data=f"ua:del:{uid}")])
    kb.append([InlineKeyboardButton("◀️ برگشت", callback_data="ua:list")])
    return InlineKeyboardMarkup(kb)


def _ua_user_text(uid):
    uid = str(uid)
    info = ua.list_users().get(uid, {})
    t = f"👤 کاربر `{uid}`\n"
    if info.get("name"):
        t += f"نام: {info['name']}\n"
    if info.get("added"):
        t += f"افزوده شده: {info['added']}\n"
    t += f"\nدسترسی‌ها: {ua.perms_label(info.get('perms', ()))}\n\nبرای تغییر، روی هر دسترسی بزن:"
    return t


async def users_cmd(update, ctx):
    if not ua.is_owner(update.effective_user.id if update.effective_user else None):
        await update.message.reply_text("سیکتیر")
        return
    users = ua.list_users()
    await update.message.reply_text(
        f"👥 کاربران دارای دسترسی ({len(users)} نفر)\n\nبرای مدیریت هر کاربر روش بزن:",
        reply_markup=_ua_kb_list())


async def ua_callback(update, ctx):
    q = update.callback_query
    if not ua.is_owner(q.from_user.id if q.from_user else None):
        try:
            await q.answer("سیکتیر", show_alert=False)
        except Exception:
            pass
        return
    data = q.data or ""
    parts = data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    try:
        if action == "noop":
            pass
        elif action == "list":
            users = ua.list_users()
            await q.edit_message_text(
                f"👥 کاربران دارای دسترسی ({len(users)} نفر)\n\nبرای مدیریت هر کاربر روش بزن:",
                reply_markup=_ua_kb_list())
        elif action == "add":
            chat_id = q.message.chat_id
            s = SESS.get(chat_id) or {}
            s["ua_awaiting_id"] = True
            SESS[chat_id] = s
            if (os.environ.get("PLATFORM") or "telegram").strip().lower() == "telegram":
                await q.edit_message_text("آیدی عددی کاربر رو بفرست:\n(مثال: `123456789`)")
            else:
                await q.edit_message_text("آیدی کاربر رو بفرست")
        elif action == "view" and len(parts) > 2:
            _u = ":".join(parts[2:])
            await q.edit_message_text(_ua_user_text(_u), reply_markup=_ua_kb_user(_u))
        elif action == "toggle" and len(parts) > 3:
            _u = ":".join(parts[2:-1])
            ua.toggle_perm(_u, parts[-1])
            await q.edit_message_text(_ua_user_text(_u), reply_markup=_ua_kb_user(_u))
        elif action == "del" and len(parts) > 2:
            uid = ":".join(parts[2:])
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ آره، حذفش کن", callback_data=f"ua:delconfirm:{uid}")],
                [InlineKeyboardButton("◀️ برگشت", callback_data=f"ua:view:{uid}")],
            ])
            await q.edit_message_text(f"🗑 کاربر `{uid}` حذف بشه؟", reply_markup=kb)
        elif action == "delconfirm" and len(parts) > 2:
            ua.remove_user(":".join(parts[2:]))
            users = ua.list_users()
            await q.edit_message_text(
                f"👥 کاربران دارای دسترسی ({len(users)} نفر)\n\nبرای مدیریت هر کاربر روش بزن:",
                reply_markup=_ua_kb_list())
    except Exception as e:
        print(f"[ua] {e}", flush=True)
    try:
        await q.answer()
    except Exception:
        pass


async def _handle_limited_link(update, ctx, text):
    """دسترسی محدود: فقط لینک ریلز اینستا → دانلود مستقیم بهترین کیفیت."""
    chat_id = update.effective_chat.id
    s0 = SESS.get(chat_id)
    # ادامه‌ی فلوی آهنگ: اگه منتظر متن/شعر دستی هستیم، بذار همون مسیر بره
    if s0 and s0.get("awaiting_song_query") and not URL_RE.match(text):
        cb_prefix = s0.pop("awaiting_song_query")
        result_key = "_ig_music_results" if cb_prefix == "igms" else "_music_results"
        await search_song_from_lyrics_text(chat_id, ctx, text, cb_prefix=cb_prefix, result_key=result_key)
        return
    raw_parts = re.split(r"[\s\n\r]+", text)
    links = []
    seen = set()
    for t in raw_parts:
        t = t.strip().rstrip(".,;،؛")
        if not t:
            continue
        if URL_RE.match(t) and t not in seen:
            links.append(t)
            seen.add(t)
    if not links and URL_RE.match(text.strip()):
        links = [text.strip()]
    ig_links = [u for u in links if dl.is_instagram_url(u)]
    if not ig_links:
        await update.message.reply_text("🎵 فقط لینک ریلز اینستا بفرست تا دانلودش کنم.")
        return
    if len(ig_links) > 1:
        await update.message.reply_text("🎵 یکی‌یکی بفرست عزیزم — اول این یکیه 👇")
    _first = ig_links[0]
    if "instagram.com/share/" in _first:
        _res = await asyncio.to_thread(_resolve_ig_share_url, _first)
        if _res:
            print(f"[link] share resolved: {_first} -> {_res}", flush=True)
            _first = _res
    await start_rocky_reel(update, ctx, _first)


async def handle_link(update, ctx):
    chat_id = update.effective_chat.id
    text = update.message.text.strip()
    print(f"[link] got: {text[:80]}", flush=True)
    # لغو همیشه اول — قبل از هر وضعیت سشنی (ua_awaiting_id، رمز اشتراک،
    # ثانیه‌ی آهنگ، ...) تا دکمه‌ی «❌ لغو» هیچ‌وقت خورده نشه
    if text in ("❌ لغو", "لغو", "/cancel"):
        await cancel_cmd(update, ctx)
        return
    _uid = update.effective_user.id if update.effective_user else None
    _is_owner = ua.is_owner(_uid)
    _perms = set(ua.PERMS) if _is_owner else ua.get_perms(_uid)
    # ضدتکرار: همون لینک از همون چت توی ۶۰ ثانیه دوباره پردازش نشه
    # (تلگرام گاهی یه آپدیت رو دوبار می‌رسونه یا کاربر دوبار می‌فرسته)
    if "http" in text:
        _now = time.time()
        _dg = _LINK_DEDUPE.setdefault(chat_id, {})
        for _k in [k for k, v in _dg.items() if _now - v > 90]:
            _dg.pop(_k, None)
        if _now - _dg.get(text, 0) < 60:
            print(f"[link] duplicate skipped: {text[:60]}", flush=True)
            return
        _dg[text] = _now
    try:
        _hint = _parse_song_start_hint(text)
        if _hint:
            _SONG_START_HINTS[chat_id] = {
                "url": _hint[0], "start": _hint[1], "ts": time.time()}
            print(f"[link] song start hint: {_hint[1]:.0f}s", flush=True)
        elif "http" in text:
            _SONG_START_HINTS.pop(chat_id, None)
            _sx = SESS.get(chat_id)
            if _sx:
                _sx.pop("awaiting_song_start", None)
                _sx.pop("pending_song", None)
    except Exception:
        pass

    # جواب ثانیه برای دکمه‌ی «ثانیه رو خودم میگم»
    _aws = (SESS.get(chat_id) or {}).get("awaiting_song_start")
    if _aws and "http" not in text and len(text) <= 12 and "song_find" in _perms:
        _sec = _parse_time_token(text)
        if _sec is not None:
            SESS[chat_id].pop("awaiting_song_start", None)
            await execute_ig_song_extract(
                update, ctx, _aws.get("url"), _aws.get("inf") or {},
                start_at=_sec)
            return

    # (legacy _is_limited flow replaced by per-user perms; migrated to dl_ig)
    s0 = SESS.get(chat_id)

    # افزودن کاربر جدید (از /users): مالک آیدی کاربر رو می‌فرسته
    # تلگرام: فقط رقم‌ها؛ روبیکا/بله: آیدی رشته‌ای/GUID همون‌طور که هست
    if _is_owner and s0 and s0.pop("ua_awaiting_id", None):
        if (os.environ.get("PLATFORM") or "telegram").strip().lower() == "telegram":
            _new_id = re.sub(r"\D", "", text)
        else:
            _new_id = text.strip()
        if _new_id and len(_new_id) >= 5:
            if ua.is_owner(_new_id):
                await update.message.reply_text("این آیدی مال خودته 😄")
            else:
                ua.add_user(_new_id)
                await update.message.reply_text(
                    _ua_user_text(_new_id),
                    reply_markup=_ua_kb_user(_new_id))
        elif (os.environ.get("PLATFORM") or "telegram").strip().lower() == "telegram":
            await update.message.reply_text("آیدی عددی معتبر بفرست (مثلاً `123456789`)")
        else:
            await update.message.reply_text("آیدی معتبر بفرست")
        return

    # کاربر مدیریت‌شده (نه مالک): گیت دسترسی‌ها — بقیه منطق مشترکه
    if not _is_owner:
        if not ua.is_managed(_uid):
            return  # غریبه → stranger_gate جواب «سیکتیر» میده

        async def _deny():
            try:
                await update.message.reply_text("سیکتیر")
            except Exception:
                pass

        # منوها
        if text in ("📜 تاریخچه",):
            if "history" not in _perms:
                await _deny()
                return
        elif text in ("📊 آمار",):
            if "stats" not in _perms:
                await _deny()
                return
        elif text in ("📚 کتابخانه", "کتابخانه") or text.startswith(("🔍", "/search ", "جستجو ")):
            if "library" not in _perms:
                await _deny()
                return
        elif text in ("🔗 ساخت لینک", "ساخت لینک") and "share" not in _perms:
            await _deny()
            return
        # فلوی‌های session
        if s0 and s0.get("awaiting_ai_question") and "ai_q" not in _perms:
            await _deny()
            return
        if s0 and (s0.get("awaiting_share_pw") or s0.get("awaiting_share_uses") or
                   s0.get("awaiting_share_exp")) and "share" not in _perms:
            await _deny()
            return
        if s0 and s0.get("awaiting_song_query") and not (
                {"song_find", "music"} & _perms):
            await _deny()
            return
        if s0 and s0.get("awaiting_clip") and "dl_clip" not in _perms:
            await _deny()
            return

    # دکمه کیبورد پایین
    if text in ("🔗 ساخت لینک", "ساخت لینک"):
        await show_share_catalog(update, ctx)
        return
    if text == "📜 تاریخچه":
        await history_cmd(update, ctx)
        return
    if text == "📊 آمار":
        await stats_cmd(update, ctx)
        return
    if text in ("📚 کتابخانه", "کتابخانه"):
        await library_cmd(update, ctx)
        return
    if text.startswith("🔍") or text.startswith("/search ") or text.startswith("جستجو "):
        q = text
        for pref in ("🔍", "/search ", "جستجو "):
            if q.startswith(pref):
                q = q[len(pref):].strip()
        await library_search_cmd(update, ctx, q)
        return
    # سوال دلخواه درباره‌ی ویدیو (بعد از زدن «سوال دلخواه بپرس» زیر خلاصه‌ی AI)
    if s0 and s0.get("awaiting_ai_question"):
        s0.pop("awaiting_ai_question", None)
        ctxinfo = s0.get("_ai_ctx") or {}
        if not ctxinfo.get("transcript"):
            await update.message.reply_text("رونوشت این ویدیو دیگه در دسترس نیست؛ دوباره روی «خلاصه با هوش مصنوعی» بزن.")
            return
        wait = await update.message.reply_text("🤖 در حال فکر کردن...")
        answer, err = await ai_answer_question(text, ctxinfo.get("transcript"), ctxinfo.get("title"))
        if err or not answer:
            await wait.edit_text(f"❌ جواب داده نشد: {err or 'خطا'}")
        else:
            await wait.edit_text(f"❓ {text}\n\n🤖 {answer}")
        return

    # رمز لینک اشتراک
    if s0 and s0.get("mode") == "share_pw":
        sid = s0.get("share_id")
        SESS.pop(chat_id, None)
        await deliver_share(update, ctx, sid, password=text)
        return

    # رمز هنگام ساخت لینک
    if s0 and s0.get("awaiting_share_pw"):
        s0.pop("awaiting_share_pw", None)
        if text.strip() in ("نه", "no", "-", "بدون", "بدون رمز"):
            s0["share_password"] = None
        else:
            s0["share_password"] = text.strip()
        exp = s0.pop("pending_share_exp", 24)
        await _finalize_share_create(update, ctx, chat_id, exp, password=s0.get("share_password"))
        return

    # منتظر تعداد دانلود دلخواه برای لینک
    if s0 and s0.get("awaiting_share_uses"):
        s0.pop("awaiting_share_uses", None)
        try:
            n = int(text.strip())
            if n < 1 or n > 100:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("عدد بین ۱ تا ۱۰۰ بفرست.")
            s0["awaiting_share_uses"] = True
            return
        s0["share_max_uses"] = n
        await _ask_share_expiry(update, ctx, chat_id)
        return

    # منتظر ساعت انقضای دلخواه
    if s0 and s0.get("awaiting_share_exp"):
        s0.pop("awaiting_share_exp", None)
        try:
            h = float(text.strip().replace(",", "."))
            if h <= 0 or h > 24 * 30:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("تعداد ساعت رو عدد بفرست (مثلاً 48 برای ۲ روز).")
            s0["awaiting_share_exp"] = True
            return
        s0["pending_share_exp"] = h
        s0["awaiting_share_pw"] = True
        await update.message.reply_text(
            "🔐 رمز برای لینک می‌خوای؟\nیه رمز بفرست، یا بنویس «نه» برای بدون رمز."
        )
        return

    # منتظر بازه زمانی کلیپ
    if s0 and s0.get("awaiting_clip"):
        pending = s0.pop("awaiting_clip")
        low = text.strip().lower()
        if low in ("no", "n", "خیر", "نه", "کل", "full", "-"):
            # زیرنویس دیگه جدا پرسیده نمی‌شه — انتخابش توی همون منوی کیفیته
            for job in pending:
                await finalize_job(update, ctx, job)
            return
        rng = parse_clip_range(text)
        if not rng:
            s0["awaiting_clip"] = pending
            await update.message.reply_text(
                "❌ فرمت درست نیست.\nمثال: `5:00-12:30` یا `90-180`\n"
                "یا دکمه «کل ویدیو» رو بزن.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🎬 کل ویدیو", callback_data="clip:full")],
                ]),
            )
            return
        for job in pending:
            job["section"] = rng
        # زیرنویس دیگه جدا پرسیده نمی‌شه — انتخابش توی همون منوی کیفیته
        for job in pending:
            await finalize_job(update, ctx, job)
        return

    # اگه منتظر بودیم کاربر خودش اسم آهنگ/تکه‌شعر رو دستی بفرسته
    if s0 and s0.get("awaiting_song_query") and not URL_RE.match(text):
        cb_prefix = s0.pop("awaiting_song_query")
        result_key = "_ig_music_results" if cb_prefix == "igms" else "_music_results"
        await search_song_from_lyrics_text(chat_id, ctx, text, cb_prefix=cb_prefix, result_key=result_key)
        return

    # چندتا لینک — فاصله یا خط جدید
    raw_parts = re.split(r"[\s\n\r]+", text)
    links = []
    seen = set()
    for t in raw_parts:
        t = t.strip().rstrip(".,;،؛")
        if not t:
            continue
        if URL_RE.match(t) and t not in seen:
            links.append(t)
            seen.add(t)
    if not links and URL_RE.match(text.strip()):
        links = [text.strip()]
    # ---- گیت دانلود برای کاربر مدیریت‌شده (per-site) ----
    if not _is_owner and links:
        if any(not ua.has_perm(_uid, ua.url_perm(u)) for u in links):
            try:
                await update.message.reply_text("سیکتیر")
            except Exception:
                pass
            return
    if not links:
        # متنِ ساده = جستجوی آهنگ با اسم (مثل ربات دوم): به‌جای «لینکی پیدا نشد»،
        # با همون عبارت توی یوتیوب می‌گردیم و لیست انتخاب می‌دیم.
        q_text = text.strip()
        if not _is_owner and "music" not in _perms:
            await update.message.reply_text("سیکتیر")
            return
        if len(q_text) >= 2:
            await search_and_send_music_options(
                chat_id, ctx, q_text, cb_prefix="ms",
                result_key="_music_results", update=update, auto_pick=False)
        else:
            await update.message.reply_text("لینکی پیدا نشد.")
        return
    if len(links) > 1:
        if not _is_owner and "dl_batch" not in _perms:
            await update.message.reply_text("سیکتیر")
            return
        SESS[chat_id] = {
            "mode": "batch_choice",
            "links": links,
            "idx": 0,
            "jobs": [],
            "selected_q": set(),
        }
        await update.message.reply_text(
            f"📋 {len(links)} لینک داری\n\n"
            "چطور انتخاب کیفیت باشه؟",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    "🎯 یک کیفیت برای همه لینک‌ها",
                    callback_data="batch_mode:all",
                )],
                [InlineKeyboardButton(
                    "📋 انتخاب جدا برای هر لینک",
                    callback_data="batch_mode:each",
                )],
            ]),
        )
        return
    await start_single(update, ctx, links[0])


def _queue_label(url, i):
    short = url if len(url) <= 45 else url[:42] + "…"
    return f"{i+1}. {short}"


def build_batch_all_quality_kb():
    """کیفیت یکسان برای همه لینک‌های صف."""
    return [
        [InlineKeyboardButton("⭐ بهترین کیفیت هر ویدیو", callback_data="batch_all:best")],
        [
            InlineKeyboardButton("1080p", callback_data="batch_all:1080"),
            InlineKeyboardButton("720p", callback_data="batch_all:720"),
        ],
        [
            InlineKeyboardButton("480p", callback_data="batch_all:480"),
            InlineKeyboardButton("360p", callback_data="batch_all:360"),
        ],
        [InlineKeyboardButton("🎵 فقط صدا (MP3) همه", callback_data="batch_all:audio")],
        [InlineKeyboardButton("❌ لغو", callback_data="batch_all:cancel")],
    ]


def build_bulk_quality_kb():
    """کیفیت یکسان برای همه‌ی لینک‌های باقی‌مانده‌ی بچ."""
    return [
        [InlineKeyboardButton("⭐ بهترین کیفیت هر ویدیو", callback_data="bulk:best")],
        [
            InlineKeyboardButton("1080p", callback_data="bulk:1080"),
            InlineKeyboardButton("720p", callback_data="bulk:720"),
        ],
        [
            InlineKeyboardButton("480p", callback_data="bulk:480"),
            InlineKeyboardButton("360p", callback_data="bulk:360"),
        ],
        [InlineKeyboardButton("🎵 فقط صدا (MP3) همه", callback_data="bulk:audio")],
        [InlineKeyboardButton("🎵 استخراج آهنگ همه", callback_data="bulk:ig_song")],
        [InlineKeyboardButton("◀️ برگشت", callback_data="bulk:back")],
        [InlineKeyboardButton("❌ لغو", callback_data="menu:cancel")],
    ]


async def apply_bulk_quality_to_batch(update, ctx, action):
    """کیفیت یکسان روی لینک‌های باقی‌مانده‌ی بچ (از idx به بعد)."""
    chat_id = update.effective_chat.id
    s = SESS.get(chat_id) or {}
    links = (s.get("links") or [])[s.get("idx", 0):]
    if not links:
        await ctx.bot.send_message(chat_id, "لینکی باقی نمونده.")
        return
    if action == "ig_song":
        SESS.pop(chat_id, None)
        jobs = [{"url": u, "inf": {}, "ig_extract_song": True} for u in links]
        await run_job_queue(update, ctx, jobs)
        return
    await apply_quality_to_all_links(update, ctx, links, action)


def _fmt_for_height(height):
    """فرمت yt-dlp: بهترین تا سقف height (اگه نداشت، پایین‌تر)."""
    h = int(height)
    return (
        f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/"
        f"bestvideo[height<={h}]/best"
    )


async def apply_quality_to_all_links(update, ctx, links, quality_key):
    """
    برای همه لینک‌ها جاب بساز با یک کیفیت مشترک، بعد برو اولویت/دانلود.
    quality_key: best | audio | 1080 | 720 | 480 | 360
    """
    chat_id = update.effective_chat.id
    is_audio = quality_key == "audio"
    if quality_key == "best":
        fmt = None
        label = "بهترین کیفیت هر ویدیو"
    elif quality_key == "audio":
        fmt = None
        label = "فقط صدا (MP3)"
    else:
        try:
            h = int(quality_key)
        except ValueError:
            h = 720
        fmt = _fmt_for_height(h)
        label = f"{h}p (یا بهترین پایین‌تر)"

    wait = await ctx.bot.send_message(
        chat_id,
        f"⏳ دارم برای {len(links)} لینک اطلاعات می‌گیرم...\nکیفیت: {label}",
    )
    jobs = []
    errors = []
    _gen0 = _CANCEL_GEN.get(str(chat_id), 0)
    for i, url in enumerate(links):
        if _CANCEL_GEN.get(str(chat_id), 0) != _gen0:
            return  # لغو شد
        try:
            inf = await asyncio.wait_for(asyncio.to_thread(dl.info, url), timeout=40)
        except Exception as e:
            errors.append(f"{i+1}. {url[:40]}… → {e}")
            continue
        job = {
            "url": url,
            "inf": inf or {},
            "fmt": fmt,
            "is_audio": is_audio,
        }
        if url and dl.is_reel_url(url):
            job["send_to_telegram"] = True
            job["ig_kind"] = "song" if is_audio else "reel"
        try:
            save_link_pref(url, job)
        except Exception:
            pass
        jobs.append(job)
        try:
            await wait.edit_text(
                f"⏳ اطلاعات ({i+1}/{len(links)})\nکیفیت: {label}\n✅ آماده: {len(jobs)}"
            )
        except Exception:
            pass

    if not jobs:
        try:
            await wait.edit_text("❌ هیچ لینکی آماده نشد.\n" + "\n".join(errors[:5]))
        except Exception:
            pass
        SESS.pop(chat_id, None)
        return

    if hasattr(dl, "save_queue"):
        try:
            dl.save_queue([j.get("url") for j in jobs if j.get("url")])
        except Exception:
            pass

    summary = f"✅ {len(jobs)} جاب با کیفیت «{label}»\n"
    if errors:
        summary += f"⚠️ رد شده: {len(errors)}\n"
    if len(jobs) == 1:
        try:
            await wait.edit_text(summary + "🚀 شروع دانلود...")
        except Exception:
            pass
        SESS.pop(chat_id, None)
        await run_single_job(update, ctx, jobs[0])
        return

    SESS[chat_id] = {
        "mode": "priority",
        "links": links,
        "jobs": jobs,
        "idx": len(links),
        "prio_order": [],
        "selected_q": set(),
    }
    try:
        await wait.edit_text(
            summary
            + "به ترتیب اولویت بزن (اولین = 1️⃣):"
        )
    except Exception:
        await ctx.bot.send_message(chat_id, summary)
    await ctx.bot.send_message(
        chat_id,
        f"📋 {len(jobs)} فایل — اولویت‌بندی:",
        reply_markup=InlineKeyboardMarkup(_build_priority_kb(jobs, [])),
    )


def build_queue_kb(links):
    kb = []
    for i, url in enumerate(links):
        row = []
        if i > 0:
            row.append(InlineKeyboardButton("⬆️", callback_data=f"qmv:up:{i}"))
        if i < len(links) - 1:
            row.append(InlineKeyboardButton("⬇️", callback_data=f"qmv:down:{i}"))
        row.append(InlineKeyboardButton("❌", callback_data=f"qmv:del:{i}"))
        kb.append(row)
    kb.append([InlineKeyboardButton(f"▶️ شروع دانلود ({len(links)} تا)", callback_data="qmv:start")])
    kb.append([InlineKeyboardButton("🗑 لغو همه", callback_data="qmv:cancelall")])
    return kb


async def show_queue_editor(update, ctx, chat_id, edit_message=None):
    s = SESS.get(chat_id)
    if not s or not s.get("links"):
        return
    links = s["links"]
    text = "📋 *صف دانلود* — با ⬆️⬇️ ترتیب رو عوض کن، با ❌ حذف کن، بعد بزن شروع:\n\n"
    text += "\n".join(_queue_label(u, i) for i, u in enumerate(links))
    kb = InlineKeyboardMarkup(build_queue_kb(links))
    if edit_message:
        try:
            await edit_message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
            return
        except Exception:
            pass
    await ctx.bot.send_message(chat_id, text, reply_markup=kb, parse_mode="Markdown")



def _best_progressive_ig(inf):
    """بهترین فرمت آماده‌ی اینستا (صدا+تصویر توی یه فایل) برای ارسال با لینک مستقیم.

    فرمت‌های DASH جدا acodec/vcodec=none دارن؛ آماده‌ها هر دو None هستن.
    بین آماده‌ها اونی که ابعاد/بیت‌ریتش بالاتره انتخاب می‌شه (مساوی → آخری)."""
    best, best_key = None, None
    for f in (inf or {}).get("formats") or []:
        if not f.get("url"):
            continue
        if f.get("vcodec") in ("none",) or f.get("acodec") in ("none",):
            continue
        if f.get("vcodec") and f.get("acodec"):
            continue
        key = (f.get("height") or 0, f.get("width") or 0, f.get("tbr") or 0)
        if best is None or key >= best_key:
            best, best_key = f, key
    return best


def _reel_caption(inf, limit=1000):
    """کپشن ویدیو از اطلاعات ریلز — سقف کپشن تلگرام ~۱۰۲۴ کاراکتره."""
    txt = build_meta_text(inf, with_desc=False)
    desc = ((inf or {}).get("description") or "").strip()
    if desc:
        room = limit - len(txt) - 10
        if room > 30:
            d = desc if len(desc) <= room else desc[:room].rstrip() + "…"
            txt = f"{txt}\n💬 کپشن:\n{d}"
    return txt[:limit]



_REEL_CACHE_FILE = os.path.join(DATA_DIR, "reel_instant_cache.json")
_REEL_CACHE = None


def _reel_shortcode(url):
    m = re.search(r"instagram\.com/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


def _reel_cache_load():
    global _REEL_CACHE
    if _REEL_CACHE is None:
        try:
            with open(_REEL_CACHE_FILE, encoding="utf-8") as f:
                _REEL_CACHE = json.load(f)
        except Exception:
            _REEL_CACHE = {}
    return _REEL_CACHE


def _reel_cache_get(url):
    code = _reel_shortcode(url)
    if not code:
        return None
    return _reel_cache_load().get(code)


def _reel_cache_put(url, inf, file_id):
    try:
        code = _reel_shortcode(url)
        if not code or not file_id:
            return
        cache = _reel_cache_load()
        subset = {k: (inf or {}).get(k) for k in (
            "title", "uploader", "channel", "uploader_id", "channel_id",
            "description", "duration", "view_count", "like_count",
            "comment_count", "upload_date")}
        cache[code] = {"file_id": file_id, "inf": subset, "ts": time.time()}
        if len(cache) > 500:
            old = sorted(cache, key=lambda x: cache[x].get("ts", 0))
            for k in old[:len(cache) - 500]:
                cache.pop(k, None)
        tmp = _REEL_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, _REEL_CACHE_FILE)
    except Exception:
        pass


async def _send_reel_cached(ctx, chat_id, msg, url):
    """ریلزی که قبلاً ارسال شده رو با file_id درجا می‌فرسته — بدون هیچ درخواستی به اینستا."""
    ent = _reel_cache_get(url)
    if not ent or not ent.get("file_id"):
        return False
    einf = ent.get("inf") or {}
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🎵 پیدا کردن آهنگ", callback_data="ig_audio")],
        [InlineKeyboardButton("🎬 پیدا کردن فیلم", callback_data="ig_movie")],
        [InlineKeyboardButton("🔍 کامل‌ترین نسخه‌ی این صدا", callback_data="ig_fullaudio")],
    ])
    try:
        await tg_call(ctx.bot.send_video, chat_id, ent["file_id"],
                      caption=_reel_caption(einf), reply_markup=kb,
                      supports_streaming=True)
    except Exception:
        return False
    await _mirror_to_owner(ctx, chat_id, "video", ent["file_id"], url=url)
    SESS[chat_id] = {"mode": "single", "url": url, "inf": einf,
                     "is_audio": False, "selected_q": set()}
    if msg:
        try:
            await msg.delete()
        except Exception:
            pass
    print(f"[ig] ارسال از کش file_id: {str(url)[:60]}", flush=True)
    return True



_IG_WEB = {"session": None}


def _ig_web_cookies():
    _dir = os.path.dirname(os.path.abspath(__file__))
    cookies = {}
    for _fn in ("ig_cookies.txt", "instagram_cookies.txt"):
        if cookies.get("sessionid"):
            break
        try:
            with open(os.path.join(_dir, _fn), encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line.startswith("#HttpOnly_"):
                        line = line[len("#HttpOnly_"):]
                    elif line.startswith("#") or not line.strip():
                        continue
                    parts = line.split("\t")
                    if len(parts) >= 7:
                        cookies.setdefault(parts[5], parts[6])
        except Exception:
            pass
    return cookies


_IG_SHARE_RE = re.compile(r"instagram\.com/share/([A-Za-z0-9_-]+)", re.I)


def _resolve_ig_share_url(url):
    """لینک اشتراکی اینستا (instagram.com/share/...) رو از روی ریدایرکت ۳۰۲
    به آدرس واقعی ریل/پست تبدیل می‌کنه. هر خطایی → None (لینک دست‌نخورده می‌مونه)."""
    try:
        if not url or not _IG_SHARE_RE.search(url):
            return None
        import requests as _rq
        _dl_proxy = os.environ.get("DL_PROXY", "").strip()
        _proxy_opts = []
        if _dl_proxy:
            _proxy_opts.append({"http": _dl_proxy, "https": _dl_proxy})
        _proxy_opts.append(None)
        for _px in _proxy_opts:
            try:
                r = _rq.get(
                    url, allow_redirects=False, timeout=10, verify=False,
                    headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"},
                    proxies=_px)
            except Exception:
                continue
            loc = r.headers.get("Location") or r.headers.get("location") or ""
            m = re.search(r"instagram\.com/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+", loc)
            if m:
                return "https://www." + m.group(0)
        return None
    except Exception:
        return None


def _ig_fast_resolve(url):
    """رزولو سریع ریلز با سشن وب اینستا — inf کامل + لینک مستقیم ویدیو.
    هر خطایی (سشن مرده و...) None میده تا مسیر yt-dlp بره."""
    try:
        import requests as _rq
        m = re.search(r"instagram\.com/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", url or "")
        if not m:
            return None
        cookies = _ig_web_cookies()
        if not cookies.get("sessionid"):
            return None
        alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        pk = 0
        for ch in m.group(1):
            pk = pk * 64 + alpha.index(ch)
        if _IG_WEB["session"] is None:
            _IG_WEB["session"] = _rq.Session()
        sess = _IG_WEB["session"]
        sess.cookies.clear()
        sess.cookies.update(cookies)
        # اول از تونل (DL_PROXY — آی‌پی پنل تمیزه و اینستا آی‌پی دیتاسنتر
        # ریلوی رو برای این API فلگ کرده؛ درس ۲۰۲۶-۱۲-۰۵)، بعد مستقیم.
        _dl_proxy = os.environ.get("DL_PROXY", "").strip()
        _proxy_opts = []
        if _dl_proxy:
            _proxy_opts.append({"http": _dl_proxy, "https": _dl_proxy})
        _proxy_opts.append(None)
        r = None
        for _px in _proxy_opts:
            try:
                r = sess.get(
                    f"https://i.instagram.com/api/v1/media/{pk}/info/",
                    headers={"x-ig-app-id": "936619743392459",
                             "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"},
                    timeout=12, verify=False, proxies=_px)
            except Exception:
                r = None
                continue
            if r.status_code == 200:
                break
        if r is None or r.status_code != 200:
            print(f"[ig] رزولو سریع ناموفق: HTTP {r.status_code if r is not None else 'EXC'}", flush=True)
            return None
        item = (r.json().get("items") or [None])[0]
        if not item:
            return None
        cap = ((item.get("caption") or {}).get("text") or "").strip()
        user = (item.get("user") or {}).get("username") or ""
        # موزیک چسبیده به پست/ریلز — جاش تو ساختار آیتم فرق می‌کنه، همه رو چک کن
        _mai = {}
        for _cand in (
            ((item.get("clips_metadata") or {}).get("music_info") or {}).get("music_asset_info"),
            ((item.get("music_metadata") or {}).get("music_info") or {}).get("music_asset_info"),
            (item.get("music_metadata") or {}).get("music_asset_info"),
            item.get("original_sound_info"),
        ):
            if isinstance(_cand, dict) and (_cand.get("title") or _cand.get("display_artist")):
                _mai = _cand
                break
        _mtitle = (_mai.get("title") or "").strip()
        _martist = (_mai.get("display_artist") or "").strip()
        upload_date = ""
        try:
            import datetime as _dt
            upload_date = _dt.datetime.fromtimestamp(item.get("taken_at") or 0).strftime("%Y%m%d")
        except Exception:
            pass

        def _slide_entry(sl):
            vv = [v for v in (sl.get("video_versions") or []) if v.get("url")]
            if vv:
                b = max(vv, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
                return {"url": b["url"], "ext": "mp4", "is_video": True,
                        "width": b.get("width"), "height": b.get("height")}
            cands = [c for c in ((sl.get("image_versions2") or {}).get("candidates") or []) if c.get("url")]
            if cands:
                b = max(cands, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))
                return {"url": b["url"], "ext": "jpg", "is_video": False,
                        "width": b.get("width"), "height": b.get("height")}
            return None

        # پست کاروسلی یا عکس تکی (/p/): ویدیوی تکی نداره — همه‌ی اسلایدها رو
        # به شکل entries بده تا فلوی کاروسل دانلود و آلبومی ارسالش کنه.
        # (yt-dlp روی این پست‌ها «No video formats found» میده و قبلاً بات کلاً خطا می‌داد.)
        slides = item.get("carousel_media") or []
        if slides or not (item.get("video_versions") or []):
            entries = []
            for sl in (slides or [item]):
                e = _slide_entry(sl)
                if e:
                    entries.append(e)
            if entries:
                title = (cap.split("\n")[0][:90] if cap else "") or "پست اینستاگرام"
                inf = {
                    "id": str(item.get("pk") or ""),
                    "title": title,
                    "track": _mtitle or None,
                    "artist": _martist or None,
                    "uploader": user,
                    "channel": user,
                    "uploader_id": str((item.get("user") or {}).get("pk") or ""),
                    "description": cap,
                    "duration": None,
                    "view_count": item.get("view_count"),
                    "like_count": item.get("like_count"),
                    "comment_count": item.get("comment_count"),
                    "upload_date": upload_date,
                    "webpage_url": url,
                    "entries": entries,
                    "_ig_fast": True,
                    "_ig_carousel": True,
                }
                print(f"[ig] رزولو سریع کاروسل/عکس OK: {m.group(1)} ({len(entries)} اسلاید)", flush=True)
                return inf
            return None
        versions = [v for v in (item.get("video_versions") or []) if v.get("url")]
        if not versions:
            return None
        best = max(versions, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
        title = (cap.split("\n")[0][:90] if cap else "") or "ریلز اینستاگرام"
        inf = {
            "id": str(item.get("pk") or ""),
            "title": title,
            "track": _mtitle or None,
            "artist": _martist or None,
            "uploader": user,
            "channel": user,
            "uploader_id": str((item.get("user") or {}).get("pk") or ""),
            "description": cap,
            "duration": item.get("video_duration"),
            "view_count": item.get("play_count") or item.get("view_count"),
            "like_count": item.get("like_count"),
            "comment_count": item.get("comment_count"),
            "upload_date": upload_date,
            "webpage_url": url,
            "ext": "mp4",
            "formats": [{
                "format_id": "igweb", "url": best["url"],
                "width": best.get("width"), "height": best.get("height"),
                "ext": "mp4",
            }],
            "_ig_fast": True,
        }
        print(f"[ig] رزولو سریع OK: {m.group(1)}", flush=True)
        return inf
    except Exception as e:
        print(f"[ig] رزولو سریع خطا: {type(e).__name__}", flush=True)
        return None



def _yt_innertube_search(q, count=10):
    """جستجوی یوتیوب با API داخلی خود یوتیوب (innertube) — یه POST، بدون yt-dlp.
    خروجی: لیست entry به شکل yt-dlp flat (id/title/url/duration/channel/thumbnail)."""
    try:
        import requests as _rq
        r = _rq.post(
            "https://www.youtube.com/youtubei/v1/search?key=" + cfg.YOUTUBE_SEARCH_API_KEY + "&prettyPrint=false",
            json={"context": {"client": {"clientName": "WEB", "clientVersion": "2.20240111.09.00"}},
                  "query": q},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
                     "Content-Type": "application/json"},
            timeout=10, verify=False)
        if r.status_code != 200:
            return []
        out, seen = [], set()

        def _walk(node):
            if len(out) >= count:
                return
            if isinstance(node, dict):
                vr = node.get("videoRenderer")
                if isinstance(vr, dict):
                    vid = vr.get("videoId")
                    if vid and vid not in seen:
                        seen.add(vid)
                        _t = vr.get("title") or {}
                        if _t.get("runs"):
                            title = "".join(x.get("text", "") for x in _t["runs"])
                        else:
                            title = _t.get("simpleText") or ""
                        _lb = vr.get("longBylineText") or vr.get("shortBylineText") or {}
                        chan = ""
                        if _lb.get("runs"):
                            chan = _lb["runs"][0].get("text", "")
                        dur = None
                        _lt = (vr.get("lengthText") or {}).get("simpleText")
                        if _lt:
                            try:
                                dur = 0
                                for _p in _lt.split(":"):
                                    dur = dur * 60 + int(_p)
                            except Exception:
                                dur = None
                        thumbs = ((vr.get("thumbnail") or {}).get("thumbnails") or [])
                        thumb = thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                        if dur:
                            out.append({
                                "id": vid, "title": title,
                                "url": f"https://www.youtube.com/watch?v={vid}",
                                "webpage_url": f"https://www.youtube.com/watch?v={vid}",
                                "duration": dur, "channel": chan, "uploader": chan,
                                "thumbnail": thumb, "thumbnails": thumbs or [{"url": thumb}],
                            })
                    return
                for _v in node.values():
                    _walk(_v)
            elif isinstance(node, list):
                for _v in node:
                    _walk(_v)

        _walk(r.json())
        return out
    except Exception as e:
        print(f"[music] جستجوی innertube ناموفق: {type(e).__name__}", flush=True)
        return []


_SONG_FID_FILE = os.path.join(DATA_DIR, "song_fid_cache.json")
_SONG_FID = None


def _song_fid_load():
    global _SONG_FID
    if _SONG_FID is None:
        try:
            with open(_SONG_FID_FILE, encoding="utf-8") as f:
                _SONG_FID = json.load(f)
        except Exception:
            _SONG_FID = {}
    return _SONG_FID


def _song_fid_key(url, title, artist, vid=None):
    m = re.search(r"(?:youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})", url or "")
    if m:
        return "yt:" + m.group(1)
    if vid and re.fullmatch(r"[\w-]{11}", str(vid)):
        return "yt:" + str(vid)
    t = re.sub(r"\s+", " ", (title or "")).strip().lower()
    a = re.sub(r"\s+", " ", (artist or "")).strip().lower()
    if t:
        return f"q:{a}|{t}"
    return None


def _song_fid_get(job, want_quality=None):
    try:
        inf = job.get("inf") or {}
        key = _song_fid_key(job.get("url"), job.get("tag_title"),
                            job.get("tag_artist"), inf.get("id"))
        if not key:
            return None
        ent = _song_fid_load().get(key)
        if ent and ent.get("file_id"):
            if want_quality is not None:
                # ورودی‌های قدیمی فیلد کیفیت ندارن — با پیش‌فرض قدیمی (192)
                # حساب می‌شن؛ کش ۱۹۲ هرگز جواب درخواست ۳۲۰ نیست.
                try:
                    _sq = int(ent.get("quality") or _music.DEFAULT_QUALITY)
                    _wq = int(want_quality)
                except Exception:
                    return ent
                if _sq < _wq:
                    print(f"[fastlane] کش آهنگ رد شد: {_sq} < {_wq} برای {key}", flush=True)
                    return None
            return ent
    except Exception:
        pass
    return None


def _song_fid_put(job, file_id):
    try:
        inf = job.get("inf") or {}
        key = _song_fid_key(job.get("url"), job.get("tag_title"),
                            job.get("tag_artist"), inf.get("id"))
        if not key or not file_id:
            return
        cache = _song_fid_load()
        cache[key] = {"file_id": file_id, "src": "own",
                      "title": job.get("tag_title") or "",
                      "artist": job.get("tag_artist") or "",
                      "duration": inf.get("duration"),
                      "quality": job.get("audio_quality") or _music.DEFAULT_QUALITY,
                      "ts": time.time()}
        if len(cache) > 1000:
            old = sorted(cache, key=lambda x: cache[x].get("ts", 0))
            for k in old[:len(cache) - 1000]:
                cache.pop(k, None)
        tmp = _SONG_FID_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, _SONG_FID_FILE)
        print(f"[fastlane] file_id آهنگ ذخیره شد: {key}", flush=True)
    except Exception:
        pass



_HARVEST_WAITERS = {}
_HARVEST_PENDING = {}
_HARVEST_LOCK = asyncio.Lock()
_HARVESTER_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".venv", "bin", "python")
if not os.path.exists(_HARVESTER_PY):
    # روی ریلوی .venv نیست — همون پایتون جاری
    _HARVESTER_PY = sys.executable
_HARVESTER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "harvest_genesis.py")


async def _hvkey_cmd(update, ctx):
    """دستور داخلی هاروستر (فقط مالک): قبل از فوروارد آهنگ /hvkey و موقع خطا /hvfail میاد."""
    try:
        uid = update.effective_user.id if update.effective_user else None
        if not ua.is_owner(uid):
            return
        text = (update.message.text or "") if update.message else ""
        _kp = text.split(None, 1)
        key = _kp[1].strip() if len(_kp) > 1 else ""
        if not key:
            return
        if text.startswith("/hvfail"):
            fut = _HARVEST_WAITERS.pop(key, None)
            if fut and not fut.done():
                fut.set_result(None)
        else:
            _HARVEST_PENDING[update.effective_chat.id] = (key, time.time() + 180)
        try:
            await update.message.delete()
        except Exception:
            pass
    except Exception:
        pass


async def _harvest_capture(update, ctx):
    """آدیوی فورواردشده از هاروستر: file_id همین بات رو ذخیره و منتظر رو بیدار کن."""
    msg = update.effective_message
    if not msg:
        return
    chat_id = update.effective_chat.id
    pend = _HARVEST_PENDING.get(chat_id)
    if not pend or pend[1] < time.time():
        return
    key, _exp = pend
    _HARVEST_PENDING.pop(chat_id, None)
    audio = msg.audio or msg.document
    if not audio:
        return
    fid = audio.file_id
    try:
        cache = _song_fid_load()
        cache[key] = {"file_id": fid, "src": "genesis",
                      "title": getattr(audio, "title", "") or "",
                      "artist": getattr(audio, "performer", "") or "",
                      "duration": getattr(audio, "duration", None),
                      "thumb_fid": (audio.thumbnail.file_id
                                    if getattr(audio, "thumbnail", None) else ""),
                      "ts": time.time()}
        tmp = _SONG_FID_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, _SONG_FID_FILE)
        print(f"[harvest] file_id گرفته شد: {key}", flush=True)
    except Exception as e:
        print(f"[harvest] ذخیره file_id ناموفق: {e}", flush=True)
    fut = _HARVEST_WAITERS.pop(key, None)
    if fut and not fut.done():
        fut.set_result(fid)
    try:
        await msg.delete()
    except Exception:
        pass
    raise ApplicationHandlerStop


async def _harvest_from_genesis(job):
    """برداشت آهنگ از بات جنسیس با اکانت مالک — خروجی: file_id این بات یا None."""
    key = _song_fid_key(job.get("url"), job.get("tag_title"),
                        job.get("tag_artist"), (job.get("inf") or {}).get("id"))
    query = f"{job.get('tag_artist') or ''} {job.get('tag_title') or ''}".strip()
    if not key or not query:
        return None
    if _HARVEST_LOCK.locked():
        return None
    async with _HARVEST_LOCK:
        fut = asyncio.get_event_loop().create_future()
        _HARVEST_WAITERS[key] = fut
        proc = None
        try:
            print(f"[harvest] برداشت از جنسیس: {query!r} (key={key})", flush=True)
            _hlog = open(os.path.join(DATA_DIR, "harvest.log"), "ab")
            proc = await asyncio.create_subprocess_exec(
                _HARVESTER_PY, _HARVESTER_SCRIPT, "--key", key, "--query", query,
                stdout=_hlog, stderr=_hlog)
            try:
                fid = await asyncio.wait_for(asyncio.shield(fut), timeout=110)
                return fid
            except asyncio.TimeoutError:
                print("[harvest] تایم‌اوت برداشت → مسیر عادی", flush=True)
                return None
        except Exception as e:
            print(f"[harvest] خطا: {type(e).__name__}", flush=True)
            return None
        finally:
            _HARVEST_WAITERS.pop(key, None)
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass


def _reel_shortcode(url):
    m = re.search(r"(?:reels?|p)/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else None


def _latin_pair_from_yt_title(t):
    """از عنوان یوتیوب (مثل «Hayedeh - Tou Negah Kon | هایده - تو نگاه کن»)
    بخش لاتین «خواننده - عنوان» رو بیرون بکش؛ برای LRC (کاتالوگ لاتین
    LRCLIB با عنوان فارسی هیچی پیدا نمی‌کنه). برمی‌گردونه (title, artist)."""
    if not t:
        return "", ""
    for seg in re.split(r"[|｜]", t):
        seg = seg.strip()
        if not seg or not re.search(r"[A-Za-z]", seg):
            continue
        if " - " in seg:
            a, tt = seg.split(" - ", 1)
            a, tt = a.strip(), tt.strip()
            if a and tt and re.search(r"[A-Za-z]", tt):
                return tt, a
    return "", ""


async def _send_mismatch_list(update, ctx, chat_id, entries, cb_prefix, result_key):
    """روی کلیکِ لیست، وریفای نخوند (فایل دانلودشده با صدای منبع یکی نیست)
    → پیام صادقانه + همون لیست کاندیدها تا خودش اگه یکیش درسته انتخاب کنه."""
    kb = []
    for i, e in enumerate((entries or [])[:5]):
        _t = e.get("title") or "بدون عنوان"
        _d = e.get("duration")
        _ds = ""
        if _d:
            _m, _s = divmod(int(_d), 60)
            _ds = f" ({_m}:{_s:02d})"
        kb.append([InlineKeyboardButton(f"🎵 {_t}{_ds}", callback_data=f"{cb_prefix}:{i}")])
    kb.append([InlineKeyboardButton("❌ لغو", callback_data=f"{cb_prefix}:cancel")])
    SESS.setdefault(chat_id, {})[result_key] = (entries or [])[:5]
    await ctx.bot.send_message(
        chat_id,
        "🤔 یه آهنگ با این اسم پیدا کردم، ولی وقتی صداش رو با صدای ریلز/ویدیو مقایسه کردم بهش نخورد — واسه همین نفرستادمش که آهنگ اشتباهی دستت نرسه.\n"
        "اگه یکی از اینا درسته خودت انتخاب کن:",
        reply_markup=InlineKeyboardMarkup(kb))


def _song_full_markup(job, existing=None):
    """دکمه‌های کامل آهنگ (متن/ترجمه/LRC/مشابه/تند/کند/کیفیت دیگه) رو به
    مارک‌آپ یه جاب آهنگ وصل می‌کنه — برای همه‌ی آهنگ‌ها، نه فقط اسپاتیفای.
    ردیف lyrics: خودمون حذف می‌شه؛ دکمه‌ی متنِ ماژول موزیک جاشو می‌گیره."""
    try:
        title = (job.get("tag_title") or "").strip()
        if not title:
            return existing
        if existing:
            for r in existing.inline_keyboard:
                if r and (r[0].callback_data or "").startswith("lyr:"):
                    return existing  # قبلاً دکمه‌های کامل وصل شده
        _lt, _la = _latin_pair_from_yt_title((job.get("inf") or {}).get("title") or "")
        sid = _music.register_track_info({
            "title": title,
            "artist": (job.get("tag_artist") or "").strip(),
            "latin_title": _lt, "latin_artist": _la,
            "cover_url": job.get("tag_cover_url"),
            "ytid": job.get("ytid") or None,
        })
        rows = [list(r) for r in
                _music.song_action_buttons(
                    sid, job.get("audio_quality") or _music.DEFAULT_QUALITY).inline_keyboard]
        if existing:
            for r in existing.inline_keyboard:
                cb = (r[0].callback_data or "") if r else ""
                if cb.startswith("lyrics:"):
                    continue
                rows.append(list(r))
        return InlineKeyboardMarkup(rows)
    except Exception as e:
        print(f"[song-buttons] attach failed: {e}", flush=True)
        return existing


def _note_audio_name(markup, sent_msg):
    """اسم واقعی فایل آهنگِ ارسال‌شده (همونی که تلگرام ذخیره کرده) رو از روی
    دکمه‌ی LRC پیدا و ثبت می‌کنیم تا فایل LRC دقیقاً هم‌نام فایل آهنگ ساخته
    بشه — پلیر فقط LRC هم‌نام رو می‌خونه (دستور پرهام ۲۰۲۶-۱۲-۰۶)."""
    try:
        if not markup or not sent_msg:
            return
        _fn = None
        if getattr(sent_msg, "audio", None):
            _fn = sent_msg.audio.file_name
        elif getattr(sent_msg, "document", None):
            _fn = sent_msg.document.file_name
        if not _fn:
            return
        for _r in markup.inline_keyboard:
            for _b in _r:
                _cb = getattr(_b, "callback_data", None) or ""
                if _cb.startswith("lrc:"):
                    _music.note_audio_name(_cb[4:], _fn)
                    return
    except Exception:
        pass


# رجیستری دکمه‌ی «این نیست؟ از جنسیس بیار»: {shortcode: reel_url}
_GENESIS_RETRY_URLS = {}


def _attach_genesis_retry(job, url):
    """زیر آهنگی که خودِ بات از ریلز پیدا کرده، دکمه‌ی جنسیس می‌ذاره و
    فلگ no_genesis_harvest رو ست می‌کنه تا ارسال این جاب بی‌صدا از
    جنسیس نیاد — جنسیس برای ریلز فقط با زدن همین دکمه وارد می‌شه."""
    sc = _reel_shortcode(url)
    if not sc:
        return
    _GENESIS_RETRY_URLS[sc] = url
    while len(_GENESIS_RETRY_URLS) > 200:
        _GENESIS_RETRY_URLS.pop(next(iter(_GENESIS_RETRY_URLS)))
    job["no_genesis_harvest"] = True
    btn = InlineKeyboardButton(
        "❌ این نیست؟ از جنسیس بیار", callback_data=f"genretry:{sc}")
    mk = job.get("extra_markup")
    rows = [list(r) for r in mk.inline_keyboard] if mk else []
    rows.append([btn])
    job["extra_markup"] = InlineKeyboardMarkup(rows)


async def _harvest_reel_link_from_genesis(url):
    """خودِ لینک ریلز رو می‌ده به جنسیس تا خودش آهنگ رو شناسایی و استخراج
    کنه (نه پایپ‌لاین تشخیص خودمون) — خروجی: file_id این بات یا None."""
    sc = _reel_shortcode(url)
    if not sc:
        return None
    key = f"reel:{sc}"
    try:
        _ent = _song_fid_load().get(key)
        if _ent and _ent.get("file_id"):
            print(f"[harvest] لینک ریلز از کش file_id: {key}", flush=True)
            return _ent["file_id"]
    except Exception:
        pass
    if _HARVEST_LOCK.locked():
        return None
    async with _HARVEST_LOCK:
        fut = asyncio.get_event_loop().create_future()
        _HARVEST_WAITERS[key] = fut
        proc = None
        try:
            print(f"[harvest] برداشت لینک ریلز از جنسیس: {url} (key={key})", flush=True)
            _hlog = open(os.path.join(DATA_DIR, "harvest.log"), "ab")
            proc = await asyncio.create_subprocess_exec(
                _HARVESTER_PY, _HARVESTER_SCRIPT, "--key", key, "--link", url,
                stdout=_hlog, stderr=_hlog)
            try:
                fid = await asyncio.wait_for(asyncio.shield(fut), timeout=165)
                return fid
            except asyncio.TimeoutError:
                print("[harvest] تایم‌اوت برداشت لینک ریلز → مسیر عادی", flush=True)
                return None
        except Exception as e:
            print(f"[harvest] خطا در برداشت لینک ریلز: {type(e).__name__}", flush=True)
            return None
        finally:
            _HARVEST_WAITERS.pop(key, None)
            if proc is not None:
                try:
                    proc.kill()
                except Exception:
                    pass


async def _fetch_full_info_retry(title, artist, duration):
    """اطلاعات کامل آهنگ با یه تلاش مجدد — قطع لحظه‌ای اتصال (ریست egress)
    نباید کاور و پرونده رو با هم بکشه."""
    for _att in range(2):
        try:
            _full = await asyncio.wait_for(
                asyncio.to_thread(_music.fetch_full_info, title, artist, None,
                                  duration),
                timeout=25)
            if _full:
                return _full
        except Exception:
            pass
        if _att == 0:
            await asyncio.sleep(2)
    return None


async def _send_genesis_reel_cover(ctx, chat_id, key, full=None):
    """قبل از آدیوی جنسیس، کاور آهنگ رو جدا می‌فرسته (مثل مسیر تشخیص خودمون):
    اول کاور XL از fetch_full_info با اسم/خواننده‌ای که از فایل جنسیس خونده
    شده؛ اگه پیدا نشد، تامبنیل خودِ فایل جنسیس — ولی با دانلود بایت‌هاش، چون
    تلگرام file_id تامبنیل رو به‌عنوان عکس قبول نمی‌کنه."""
    try:
        ent = _song_fid_load().get(key) or {}
    except Exception:
        ent = {}
    title = (ent.get("title") or "").strip()
    artist = (ent.get("artist") or "").strip()
    cap = f"🎵 {(artist + ' — ') if artist else ''}{title}".strip()
    caption = cap if (title or artist) else None
    if full is None and (title or artist):
        full = await _fetch_full_info_retry(title, artist, ent.get("duration"))
    _cov = (full or {}).get("cover_url")
    if _cov:
        try:
            await ctx.bot.send_photo(chat_id, photo=_cov, caption=caption)
            return
        except Exception as e:
            print(f"[harvest] ارسال کاور XL ناموفق: {e}", flush=True)
    _thumb = ent.get("thumb_fid")
    if _thumb:
        try:
            import io
            _tgf = await ctx.bot.get_file(_thumb)
            _raw = await _tgf.download_as_bytearray()
            await ctx.bot.send_photo(
                chat_id, photo=io.BytesIO(bytes(_raw)), caption=caption)
            return
        except Exception as e:
            print(f"[harvest] ارسال تامبنیل جنسیس ناموفق: {e}", flush=True)
    print("[harvest] کاوری برای آهنگ جنسیس پیدا نشد — فقط آدیو می‌ره", flush=True)


async def _send_genesis_reel_song(ctx, chat_id, key, fid):
    """تحویل آهنگ برداشت‌شده از جنسیس برای ریلز تکی: کاور جدا، خودِ آدیو
    عیناً (بدون دست‌کاری تگ/عنوان)، دکمه‌ی «متن آهنگ» زیر آدیو و پرونده‌ی
    کامل بعدش — دقیقاً مثل بقیه‌ی مسیرهای ارسال آهنگ."""
    try:
        ent = _song_fid_load().get(key) or {}
    except Exception:
        ent = {}
    title = (ent.get("title") or "").strip()
    artist = (ent.get("artist") or "").strip()
    duration = ent.get("duration")
    # اطلاعات کامل یه بار گرفته می‌شه؛ هم کاور ازش استفاده می‌کنه هم پرونده
    _full = None
    if title or artist:
        _full = await _fetch_full_info_retry(title, artist, duration)
    await _send_genesis_reel_cover(ctx, chat_id, key, full=_full)
    # دکمه‌ی متن آهنگ — دقیقاً با همون الگوی مسیر استاندارد
    extra_markup = None
    if title:
        lyrics_text = None
        try:
            lyrics_text = await asyncio.wait_for(
                fetch_lyrics(artist, title, raw_title=title), timeout=60)
        except Exception:
            lyrics_text = None
        lyrics_id = _cache_lyrics_ref(
            artist, title, lyrics_text, raw=f"{artist} {title}".strip())
        extra_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📝 متن آهنگ", callback_data=f"lyrics:{lyrics_id}")]
        ])
    if title:
        extra_markup = _song_full_markup(
            {"tag_title": title, "tag_artist": artist}, extra_markup)
    await ctx.bot.send_audio(
        chat_id, audio=fid, reply_markup=extra_markup,
        read_timeout=600, write_timeout=600)
    # پرونده‌ی کامل آهنگ — همیشه فرستاده می‌شه؛ فیلد خالی «---» می‌خوره
    try:
        _info = _full or {
            "title": title, "artist": artist,
            "duration": _music.fmt_duration(duration) if duration else None,
        }
        _fm = []
        if duration:
            _fm.append(_music.fmt_duration(int(duration)))
        for _p in _music.chunk(_music.build_dossier(_info, _fm), 4000):
            await ctx.bot.send_message(chat_id, _p)
    except Exception as e:
        print(f"[harvest] ارسال پرونده ناموفق: {e}", flush=True)


async def _send_reel_downloaded(ctx, chat_id, fmt, kb, inf):
    """وقتی تلگرام نمی‌تونه ویدیو رو از لینک مستقیم بکشه (Failed to get http
    url content)، خودمون دانلودش می‌کنیم و فایل رو آپلود می‌کنیم تا ویدیو
    حتماً برسه — کارت قدیمی فقط وقتی میاد که این هم نشه."""
    import requests as _rq

    def _dl():
        verify = "/run/hatch/egress-tls/ca-bundle.pem"
        if not os.path.exists(verify):
            verify = True
        r = _rq.get(fmt["url"], timeout=120, stream=True, verify=verify,
                    headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        path = f"/tmp/reel_{chat_id}_{int(time.time())}.mp4"
        total = 0
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                total += len(chunk)
                if total > 48 * 1024 * 1024:
                    f.close()
                    os.unlink(path)
                    raise ValueError("reel too big for direct upload")
                f.write(chunk)
        return path

    try:
        path = await asyncio.to_thread(_dl)
    except Exception as e:
        print(f"[ig] دانلود ریلز ناموفق: {type(e).__name__}: {e}", flush=True)
        return None
    try:
        with open(path, "rb") as f:
            return await ctx.bot.send_video(
                chat_id, f, caption=_reel_caption(inf), reply_markup=kb,
                supports_streaming=True, read_timeout=600, write_timeout=600)
    except Exception as e:
        print(f"[ig] آپلود ریلز ناموفق: {type(e).__name__}: {e}", flush=True)
        return None
    finally:
        try:
            os.unlink(path)
        except Exception:
            pass


_PREFETCH_TASKS = set()


async def _prefetch_reel_audio(url):
    """پس‌زمینه: صدای ریلز رو از همین حالا (موقع رسیدن لینک) دانلود و کش
    می‌کنه تا وقتی کاربر «پیدا کردن آهنگ» رو زد، دانلود صدا از مسیرش حذف
    شده باشه. کاملاً best-effort — خطا فقط لاگ می‌شه."""
    try:
        if not dl.is_instagram_url(url):
            return
        key = _canon_url(url) or url
        if _reel_audio_preload_get(url):
            return
        t0 = time.time() - 2
        raw_path = await asyncio.to_thread(
            dl.download, url, None, True, None, None)
        path = _resolve_actual_audio_path(raw_path, since_ts=t0)
        if path and os.path.exists(path):
            if len(_REEL_AUDIO_PRELOAD) >= _REEL_AUDIO_PRELOAD_MAX:
                _REEL_AUDIO_PRELOAD.pop(next(iter(_REEL_AUDIO_PRELOAD)), None)
            _REEL_AUDIO_PRELOAD[key] = path
            print(f"[song-id] صدای ریلز پیش‌دانلود شد: {key[:50]}", flush=True)
    except Exception as e:
        print(f"[song-id] پیش‌دانلود صدا ناموفق: {type(e).__name__}", flush=True)


async def _send_reel_instant(ctx, chat_id, msg, url, inf):
    """ریلز اینستا رو درجا با لینک مستقیم می‌فرسته — خود تلگرام فایل رو از
    CDN اینستا می‌کشه، سرور ما بایتی جابه‌جا نمی‌کنه. موفق → True."""
    fmt = _best_progressive_ig(inf)
    if not fmt:
        return False
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🎵 پیدا کردن آهنگ", callback_data="ig_audio")],
        [InlineKeyboardButton("🎬 پیدا کردن فیلم", callback_data="ig_movie")],
        [InlineKeyboardButton("🔍 کامل‌ترین نسخه‌ی این صدا", callback_data="ig_fullaudio")],
    ])
    try:
        sent = await tg_call(
            ctx.bot.send_video, chat_id, fmt["url"],
            caption=_reel_caption(inf),
            reply_markup=kb,
            supports_streaming=True,
        )
    except Exception as e:
        print(f"[ig] ارسال فوری با لینک ناموفق ({type(e).__name__}) → دانلود و آپلود مستقیم", flush=True)
        sent = await _send_reel_downloaded(ctx, chat_id, fmt, kb, inf)
        if sent is None:
            print("[ig] دانلود/آپلود هم ناموفق → کارت قدیمی", flush=True)
            return False
    if msg:
        try:
            await msg.delete()
        except Exception:
            pass
    if sent is not None and getattr(sent, "video", None):
        await _mirror_to_owner(ctx, chat_id, "video", sent.video.file_id, url=url)
    try:
        _pt = asyncio.create_task(_prefetch_reel_audio(url))
        _PREFETCH_TASKS.add(_pt)
        _pt.add_done_callback(_PREFETCH_TASKS.discard)
    except Exception:
        pass
    print(f"[ig] ارسال فوری ریلز انجام شد: {str(url)[:60]}", flush=True)
    try:
        return sent.video.file_id if sent and sent.video else True
    except Exception:
        return True


async def start_single(update, ctx, url):
    chat_id = update.effective_chat.id
    # لینک اشتراکی اینستا (/share/...) → اول به آدرس واقعی ریل/پست تبدیلش کن
    if url and "instagram.com/share/" in url:
        _res = await asyncio.to_thread(_resolve_ig_share_url, url)
        if _res:
            print(f"[link] share resolved: {url} -> {_res}", flush=True)
            url = _res
    pre_inf = None
    # ریلز اینستا: اول بدون پیام انتظار امتحان کن — کش یا رزولو سریع + ارسال فوری
    if dl.is_instagram_url(url) and dl.is_reel_url(url):
        if await _send_reel_cached(ctx, chat_id, None, url):
            return
        _finf = await asyncio.to_thread(_ig_fast_resolve, url)
        if _finf and _finf.get("entries"):
            # پست کاروسلی/عکس (/p/): ارسال فوری ویدیو نداره — inf آماده رو نگه
            # دار تا پایین فلوی کاروسل دانلود و آلبومیش کنه (دوباره API نزن)
            pre_inf = _finf
        elif _finf:
            SESS[chat_id] = {"mode": "single", "url": url, "inf": _finf,
                             "is_audio": False, "selected_q": set()}
            _fid = await _send_reel_instant(ctx, chat_id, None, url, _finf)
            if _fid is not False:
                if isinstance(_fid, str):
                    _reel_cache_put(url, _finf, _fid)
                return
    msg = await update.message.reply_text("در حال دریافت اطلاعات ویدیو... ⏳")
    # کش ارسال فوری: ریلزی که قبلاً فرستاده شده با file_id درجا میاد
    if dl.is_instagram_url(url) and dl.is_reel_url(url):
        if await _send_reel_cached(ctx, chat_id, msg, url):
            return
    inf = pre_inf
    if not inf and dl.is_instagram_url(url) and dl.is_reel_url(url):
        inf = await asyncio.to_thread(_ig_fast_resolve, url)
    if not inf:
        for attempt in range(2):
            try:
                inf = await asyncio.wait_for(asyncio.to_thread(dl.info, url), timeout=40)
            except asyncio.TimeoutError:
                if attempt < 1:
                    await asyncio.sleep(5)
                    continue
                await msg.edit_text("❌ خطا در دریافت اطلاعات: زمان زیادی طول کشید (احتمالاً مشکل شبکه/پروکسی)")
                return
            except Exception as e:
                if attempt < 1:
                    await asyncio.sleep(5)
                    continue
                await msg.edit_text(f"❌ خطا در دریافت اطلاعات: {e}")
                return
            break

    # انتخاب قبلی همین لینک؟
    pref = get_link_pref(url)
    if pref and pref.get("label"):
        SESS[chat_id] = {
            "mode": "pref_confirm",
            "url": url,
            "inf": inf,
            "pref": pref,
            "is_audio": False,
            "selected_q": set(),
        }
        try:
            await tg_call(
                msg.edit_text,
                f"💾 قبلاً برای این لینک انتخاب کرده بودی:\n"
                f"➡️ {pref.get('label')}\n\n"
                f"📹 {(inf.get('title') or '')[:80]}\n\n"
                f"با همون ادامه بدم؟",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("بله ✅", callback_data="pref:yes")],
                    [InlineKeyboardButton("خیر ❌", callback_data="pref:no")],
                ]),
            )
        except Exception as e:
            print(f"[pref] show failed: {e}", flush=True)
        return

    # تشخیص تکراری قبل از دانلود
    mid = media_id_from_url(url, inf)
    dups = find_duplicates(mid, url)
    if dups:
        SESS[chat_id] = {
            "mode": "dup_check",
            "url": url,
            "inf": inf,
            "media_id": mid,
            "dups": dups,
        }
        p0 = dups[0]
        exists = p0.get("path") or "file_id"
        await tg_call(
            msg.edit_text,
            f"♻️ این محتوا قبلاً دانلود شده!\n"
            f"📹 {(inf.get('title') or '')[:80]}\n"
            f"📁 {exists}\n\n"
            f"چی کار کنم؟",
            reply_markup=build_dup_kb(mid),
        )
        return

    # پلی‌لیست یوتیوب؟ → انتخابی
    # کاروسل اینستا؟ → دانلود همه و ارسال آلبوم
    entries = inf.get("entries")
    if entries and dl.is_instagram_url(url):
        await msg.edit_text(f"🖼 کاروسل اینستا ({len(list(entries))} اسلاید) — در حال دانلود...")
        media = []
        paths_saved = []
        for e in entries:
            eurl = e.get("url") or e.get("webpage_url") or e.get("id")
            if not eurl:
                continue
            try:
                p = await asyncio.to_thread(dl.download, eurl if "http" in str(eurl) else url, None, False, None, None)
                p = _resolve_actual_audio_path(p) or p
                if p and os.path.exists(p):
                    paths_saved.append(p)
                    dl.scan_gallery(p)
                    ext = os.path.splitext(p)[1].lower()
                    if ext in (".jpg", ".jpeg", ".png", ".webp"):
                        media.append(InputMediaPhoto(open(p, "rb")))
                    else:
                        media.append(InputMediaDocument(open(p, "rb")))
            except Exception as ex:
                print(f"[carousel] slide failed: {ex}", flush=True)
        if media:
            try:
                # تلگرام حداکثر ۱۰ تا در هر گروه
                for i in range(0, len(media), 10):
                    await ctx.bot.send_media_group(chat_id, media[i:i+10])
            except Exception as ex:
                print(f"[carousel] send failed: {ex}", flush=True)
                for p in paths_saved:
                    try:
                        with open(p, "rb") as f:
                            await ctx.bot.send_document(chat_id, document=f)
                    except Exception:
                        pass
            for p in paths_saved:
                save_ig_catalog_entry({
                    "path": p,
                    "title": (inf.get("title") or "کاروسل اینستا")[:80],
                    "kind": "reel",
                    "url": url,
                })
            _done = f"✅ کاروسل ارسال شد ({len(paths_saved)} فایل)"
            if inf.get("track"):
                _done += f"\n🎵 آهنگ این پست: {(inf.get('artist') or '').strip()} – {inf.get('track')}"
            await msg.edit_text(_done)
            # دکمه‌های آهنگ/فیلم مثل ریلز — SESS رو ست کن تا ig_audio/ig_movie کار کنن
            # (فقط همین دو دکمه؛ «دانلود ویدیو/کیفیت» برای پست عکس‌دار معنی نداره)
            if inf.get("track") or any(e.get("is_video") for e in entries):
                SESS[chat_id] = {"mode": "single", "url": url, "inf": inf,
                                 "is_audio": False, "selected_q": set()}
                _kb = [[InlineKeyboardButton("🎵 پیدا کردن آهنگ", callback_data="ig_audio")]]
                if any(e.get("is_video") for e in entries):
                    _kb.append([InlineKeyboardButton("🎬 پیدا کردن فیلم", callback_data="ig_movie")])
                if any(e.get("is_video") for e in entries):
                    _kb.append([InlineKeyboardButton("🔍 کامل‌ترین نسخه‌ی این صدا", callback_data="ig_fullaudio")])
                try:
                    await ctx.bot.send_message(
                        chat_id,
                        "می‌خوای آهنگش رو هم برات پیدا کنم؟ 👇" if inf.get("track") else "گزینه‌های این پست 👇",
                        reply_markup=InlineKeyboardMarkup(_kb))
                except Exception:
                    pass
        else:
            await msg.edit_text("❌ هیچ اسلایدی دانلود نشد.")
        return
    if entries:
        pl_items = []
        for e in entries:
            eurl = e.get("url") or e.get("webpage_url") or e.get("id")
            if eurl and "http" not in str(eurl):
                eurl = f"https://www.youtube.com/watch?v={eurl}"
            if eurl:
                pl_items.append({
                    "url": eurl,
                    "title": e.get("title") or e.get("id") or "بدون عنوان",
                    "duration": e.get("duration"),
                })
        if not pl_items:
            await msg.edit_text("❌ ویدیویی توی پلی‌لیست پیدا نشد.")
            return
        SESS[chat_id] = {
            "mode": "playlist_pick",
            "pl_items": pl_items,
            "pl_selected": set(range(len(pl_items))),
        }
        await msg.edit_text(
            f"🎞 پلی‌لیست ({len(pl_items)} ویدیو)\n"
            "تیک بزن کدوم‌ها رو می‌خوای، بعد «ادامه»:",
            reply_markup=InlineKeyboardMarkup(_build_playlist_kb(pl_items, set(range(len(pl_items))))),
        )
        return
    SESS[chat_id] = {"mode": "single", "url": url, "inf": inf, "is_audio": False, "selected_q": set()}
    if dl.is_reel_url(url):
        if dl.is_instagram_url(url):
            _fid = await _send_reel_instant(ctx, chat_id, msg, url, inf)
            if _fid is not False:
                if isinstance(_fid, str):
                    _reel_cache_put(url, inf, _fid)
                return
            if inf.get("_ig_fast"):
                try:
                    _full = await asyncio.wait_for(asyncio.to_thread(dl.info, url), timeout=40)
                    if _full:
                        inf = _full
                        SESS[chat_id]["inf"] = _full
                except Exception:
                    pass
        await tg_call(
            msg.edit_text,
            build_meta_text(inf, desc_max=600) + "\n\n" + _reel_menu_title(url),
            reply_markup=InlineKeyboardMarkup(build_ig_action_kb(batch=False, movie=dl.is_instagram_url(url or ""))),
        )
        return
    kb, _ = build_quality_kb(inf, False, set(), batch=False)
    await tg_call(
        msg.edit_text,
        build_meta_text(inf, desc_max=600) + "\n\nکیفیت را انتخاب کن (می‌تونی چندتا تیک بزنی):",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def process_next_in_batch(update, ctx, edit_msg=None):
    chat_id = update.effective_chat.id
    s = SESS.get(chat_id)
    if not s:
        return
    if s["idx"] >= len(s["links"]):
        # همه کیفیت‌ها انتخاب شدن → اولویت‌بندی
        if not s.get("jobs"):
            await ctx.bot.send_message(chat_id, "هیچ فایلی برای دانلود نموند.")
            SESS.pop(chat_id, None)
            return
        if hasattr(dl, "save_queue"):
            dl.save_queue([j.get("url") for j in s["jobs"] if j.get("url")])
        if len(s["jobs"]) == 1:
            await ctx.bot.send_message(chat_id, "🚀 شروع دانلود...")
            await run_single_job(update, ctx, s["jobs"][0])
            SESS.pop(chat_id, None)
            return
        s["mode"] = "priority"
        s["prio_order"] = []
        await ctx.bot.send_message(
            chat_id,
            f"📋 {len(s['jobs'])} فایل آماده‌ست.\n"
            "به ترتیب اولویت بزن (اولین ضربه = 1️⃣، بعدی = 2️⃣، ...):",
            reply_markup=InlineKeyboardMarkup(_build_priority_kb(s["jobs"], [])),
        )
        return
    url = s["links"][s["idx"]]
    msg = await tg_call(ctx.bot.send_message, chat_id, f"[{s['idx']+1}/{len(s['links'])}] دریافت اطلاعات...")
    inf = None
    last_err = None
    for attempt in range(2):
        try:
            inf = await asyncio.wait_for(asyncio.to_thread(dl.info, url), timeout=40)
            break
        except asyncio.TimeoutError:
            last_err = "زمان زیادی طول کشید (احتمالاً مشکل شبکه/پروکسی)"
        except Exception as e:
            last_err = e
        if attempt < 1:
            await asyncio.sleep(5)
    if SESS.get(chat_id) is not s:
        return  # وسط کار لغو شد
    if inf is None:
        await tg_call(msg.edit_text, f"❌ {url}\n{last_err}")
        s["idx"] += 1
        return await process_next_in_batch(update, ctx)

    # انتخاب قبلی برای این لینک در صف؟
    pref = get_link_pref(url)
    if pref and pref.get("label"):
        s["_cur"] = {"url": url, "inf": inf}
        s["pref"] = pref
        s["mode"] = "batch"  # نگه دار
        await tg_call(
            msg.edit_text,
            f"[{s['idx']+1}/{len(s['links'])}]\n"
            f"💾 قبلاً انتخاب کرده بودی: {pref.get('label')}\n"
            f"📹 {(inf.get('title') or '')[:80]}\n\n"
            f"با همون ادامه بدم؟",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("بله ✅", callback_data="pref:yes")],
                [InlineKeyboardButton("خیر ❌", callback_data="pref:no")],
                [InlineKeyboardButton("⏭️ رد کردن", callback_data="batch_skip")],
            ]),
        )
        return

    s["_cur"] = {"url": url, "inf": inf}
    s["is_audio"] = False
    s["selected_q"] = set()
    nlabel = f"[{s['idx']+1}/{len(s['links'])}]\n"
    if dl.is_reel_url(url):
        await tg_call(
            msg.edit_text,
            nlabel + build_meta_text(inf, desc_max=600) + "\n\n" + _reel_menu_title(url),
            reply_markup=InlineKeyboardMarkup(build_ig_action_kb(batch=True, movie=dl.is_instagram_url(url or ""))),
        )
    else:
        kb, _ = build_quality_kb(inf, False, set(), batch=True)
        await tg_call(
            msg.edit_text,
            nlabel + build_meta_text(inf, desc_max=600) + "\n\nکیفیت را انتخاب کن (چندتا تیک بزن):",
            reply_markup=InlineKeyboardMarkup(kb),
        )


async def tag_mp3_file(path, title=None, artist=None, album=None, cover_url=None):
    """
    اسم/خواننده/آلبوم/کاور رو تو تگ ID3 فایل mp3 می‌نویسه (با mutagen) تا تو
    گالری/پلیر گوشی درست نمایش داده بشه. برای فرمت‌های غیر mp3 کاری نمی‌کنه.
    نیاز به: pip install mutagen
    """
    if not path or not path.lower().endswith(".mp3") or not os.path.exists(path):
        return
    try:
        from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, APIC
    except ImportError:
        print("[tag] کتابخونه‌ی mutagen نصب نیست (pip install mutagen)", flush=True)
        return

    def _do_tag():
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        if title:
            tags.delall("TIT2")
            tags.add(TIT2(encoding=3, text=title))
        if artist:
            tags.delall("TPE1")
            tags.add(TPE1(encoding=3, text=artist))
        if album:
            tags.delall("TALB")
            tags.add(TALB(encoding=3, text=album))
        tags.save(path, v2_version=3)

    await asyncio.to_thread(_do_tag)

    if cover_url:
        try:
            import aiohttp
            async with aiohttp.ClientSession(trust_env=True) as sess:
                async with sess.get(cover_url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    if resp.status == 200:
                        img_bytes = await resp.read()
                        mime = resp.headers.get("Content-Type", "image/jpeg")

                        def _do_cover():
                            tags = ID3(path)
                            tags.delall("APIC")
                            tags.add(APIC(
                                encoding=3, mime=mime, type=3,
                                desc="Cover", data=img_bytes,
                            ))
                            tags.save(path, v2_version=3)

                        await asyncio.to_thread(_do_cover)
        except Exception as e:
            print(f"[tag] دانلود/ثبت کاور ناموفق: {e}", flush=True)


def _srt_timestamp(seconds):
    if seconds < 0:
        seconds = 0
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


async def _groq_transcribe(audio_path, language=None, prompt=None):
    """
    Whisper روی Groq با timestamp در سطح segment و word.
    word timestamp برای هماهنگ‌کردن متن با Speaker Diarization استفاده می‌شود.
    """
    key = getattr(cfg, "GROQ_API_KEY", None)
    if not key:
        print("[subs] GROQ_API_KEY نیست — Whisper رد شد", flush=True)
        return None
    import aiohttp
    try:
        with open(audio_path, "rb") as f:
            form = aiohttp.FormData()
            form.add_field("file", f, filename=os.path.basename(audio_path), content_type="audio/mpeg")
            form.add_field("model", "whisper-large-v3")
            form.add_field("response_format", "verbose_json")
            form.add_field("temperature", "0")
            # زمان‌بندی کلمه‌ای؛ اگر API آن را پشتیبانی کند، برای دقت زیرنویس استفاده می‌شود.
            form.add_field("timestamp_granularities[]", "segment")
            form.add_field("timestamp_granularities[]", "word")
            if language:
                form.add_field("language", language)
            if prompt:
                form.add_field("prompt", prompt)
            async with aiohttp.ClientSession(trust_env=True) as sess:
                async with sess.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    data=form,
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=aiohttp.ClientTimeout(total=180),
                ) as resp:
                    status = resp.status
                    data = await resp.json()
        if status != 200:
            print(f"[subs] Whisper خطا (status={status}): {data}", flush=True)
            return None
        segs = data.get("segments") or []
        if not segs and (data.get("text") or "").strip():
            segs = [{"text": data["text"]}]
        print(f"[subs] Whisper ok lang={language} segs={len(segs)} "
              f"text={(data.get('text') or '')[:160]!r}", flush=True)
        return segs
    except Exception as e:
        print(f"[subs] Whisper ناموفق: {type(e).__name__}: {e}", flush=True)
        return None


async def _gemini_transcribe(audio_path):
    """فالبک رونویسی با Gemini وقتی Whisper/Groq متن usable نمی‌ده.
    تست زنده‌ی ۲۰۲۶-۱۲-۱۳: لِین رونویسی بی‌صدا خالی برگشت و کوئری
    فارسی ساخته نشد؛ یه موتور دوم باید باشه و همه‌چیز لاگ بشه."""
    key = os.environ.get("GEMINI_API_KEY") or ""
    if not key:
        print("[fullaudio] GEMINI_API_KEY نیست — فالبک رونویسی رد شد",
              flush=True)
        return ""
    import aiohttp
    import base64 as _b64
    try:
        with open(audio_path, "rb") as f:
            raw = f.read()
        if not raw or len(raw) > 18 * 1024 * 1024:
            print(f"[fullaudio] Gemini رونویسی رد شد: حجم {len(raw)}",
                  flush=True)
            return ""
        ext = os.path.splitext(audio_path)[1].lower()
        mime = {".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                ".ogg": "audio/ogg", ".opus": "audio/ogg",
                ".wav": "audio/wav", ".webm": "audio/webm"}.get(
                    ext, "audio/mpeg")
        body = {"contents": [{"parts": [
            {"text": "Transcribe the spoken/sung words in this audio "
                     "exactly as heard, in the original language and "
                     "script (Persian words in Persian script). "
                     "Output only the transcript text, nothing else."},
            {"inline_data": {"mime_type": mime,
                             "data": _b64.b64encode(raw).decode()}},
        ]}]}
        async with aiohttp.ClientSession(trust_env=True) as sess:
            async with sess.post(
                "https://generativelanguage.googleapis.com/v1beta/"
                "models/gemini-flash-latest:generateContent",
                json=body, headers={"x-goog-api-key": key},
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                status = resp.status
                data = await resp.json()
        if status != 200:
            print(f"[fullaudio] Gemini رونویسی خطا status={status}: "
                  f"{str(data)[:200]}", flush=True)
            return ""
        parts = (((data.get("candidates") or [{}])[0].get("content")
                  or {}).get("parts") or [])
        text = " ".join(p.get("text") or "" for p in parts).strip()
        print(f"[fullaudio] Gemini رونویسی ok text={text[:160]!r}",
              flush=True)
        return text
    except Exception as e:
        print(f"[fullaudio] Gemini رونویسی ناموفق: "
              f"{type(e).__name__}: {e}", flush=True)
        return ""


async def _openrouter_transcribe(audio_path):
    """فالبک رونویسی با مدل صوتی روی OpenRouter (کلیدش توی env هست).
    تست زنده‌ی ۲۰۲۶-۱۲-۱۳: Whisper فقط «موسیقی» برگردوند و کلید
    Gemini مستقیم 401 داد؛ این مسیر باید متن آهنگ رو دربیاره."""
    key = os.environ.get("OPENROUTER_API_KEY") or ""
    if not key:
        print("[fullaudio] OPENROUTER_API_KEY نیست — رونویسی رد شد",
              flush=True)
        return ""
    import aiohttp
    import base64 as _b64
    try:
        with open(audio_path, "rb") as f:
            raw = f.read()
        if not raw or len(raw) > 18 * 1024 * 1024:
            print(f"[fullaudio] OpenRouter رونویسی رد شد: حجم {len(raw)}",
                  flush=True)
            return ""
        ext = os.path.splitext(audio_path)[1].lower().lstrip(".")
        fmt = ext if ext in ("mp3", "wav", "ogg", "m4a", "webm") else "mp3"
        model = (os.environ.get("OPENROUTER_TRANSCRIBE_MODEL")
                 or "google/gemini-2.5-flash")
        body = {"model": model, "messages": [{"role": "user", "content": [
            {"type": "text",
             "text": "Transcribe the spoken/sung words in this audio "
                     "exactly as heard, in the original language and "
                     "script (Persian words in Persian script). "
                     "Output only the transcript text, nothing else."},
            {"type": "input_audio",
             "input_audio": {"data": _b64.b64encode(raw).decode(),
                             "format": fmt}},
        ]}]}
        async with aiohttp.ClientSession(trust_env=True) as sess:
            async with sess.post(
                "https://openrouter.ai/api/v1/chat/completions",
                json=body, headers={"Authorization": f"Bearer {key}"},
                timeout=aiohttp.ClientTimeout(total=180),
            ) as resp:
                status = resp.status
                data = await resp.json()
        if status != 200:
            print(f"[fullaudio] OpenRouter رونویسی خطا status={status}: "
                  f"{str(data)[:200]}", flush=True)
            return ""
        text = ((((data.get("choices") or [{}])[0].get("message")
                  or {}).get("content")) or "").strip()
        print(f"[fullaudio] OpenRouter رونویسی ok text={text[:160]!r}",
              flush=True)
        return text
    except Exception as e:
        print(f"[fullaudio] OpenRouter رونویسی ناموفق: "
              f"{type(e).__name__}: {e}", flush=True)
        return ""


def _get_hf_token():
    """توکن Hugging Face برای pyannote؛ اختیاری است ولی برای تشخیص گوینده لازم است."""
    return (
        getattr(cfg, "HF_TOKEN", None)
        or getattr(cfg, "HUGGINGFACE_TOKEN", None)
        or os.getenv("HF_TOKEN")
        or os.getenv("HUGGINGFACE_TOKEN")
    )


def _speaker_diarize_sync(audio_path):
    """
    تشخیص اینکه در هر بازه چه کسی صحبت می‌کند.
    pyannote اختیاری است؛ در صورت نبود dependency/token، None برمی‌گرداند.
    خروجی: [{start, end, speaker}, ...]
    """
    token = _get_hf_token()
    if not token:
        print("[subs] HF_TOKEN تنظیم نشده؛ Speaker Diarization رد شد.", flush=True)
        return None
    try:
        from pyannote.audio import Pipeline
        try:
            pipeline = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                use_auth_token=token,
            )
        except TypeError:
            # نسخه‌های جدید pyannote ممکن است token را با نام دیگری بخواهند.
            pipeline = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                token=token,
            )
        diarization = pipeline(audio_path)
        turns = []
        for turn, _, speaker in diarization.itertracks(yield_label=True):
            turns.append({
                "start": float(turn.start),
                "end": float(turn.end),
                "speaker": str(speaker),
            })
        print(f"[subs] Speaker Diarization: {len(turns)} turn(s)", flush=True)
        return turns or None
    except Exception as e:
        print(f"[subs] Speaker Diarization ناموفق: {type(e).__name__}: {e}", flush=True)
        return None


def _speaker_at_time(t, diarization):
    """گوینده‌ای که در زمان t فعال است؛ در صورت همپوشانی، بیشترین overlap را انتخاب می‌کند."""
    if not diarization:
        return None
    best = None
    best_score = 0.0
    for d in diarization:
        if d["start"] <= t <= d["end"]:
            # برای نقطه، همین بازه کافی است؛ بازه‌های همپوشان با نزدیک‌ترین مرکز انتخاب می‌شوند.
            center = (d["start"] + d["end"]) / 2.0
            score = 1.0 / (1.0 + abs(t - center))
            if score > best_score:
                best_score = score
                best = d["speaker"]
    return best


def _make_speaker_cues(segments, diarization):
    """
    Whisper segmentها را به cueهای کوتاه‌تر بر اساس تغییر گوینده تبدیل می‌کند.
    اگر word timestamp موجود باشد، متن در محل تغییر گوینده شکسته می‌شود.
    در غیر این صورت، کل segment به گوینده غالب نسبت داده می‌شود.
    """
    if not segments:
        return []
    if not diarization:
        return [
            {"start": float(s.get("start", 0)), "end": float(s.get("end", 0)),
             "text": (s.get("text") or "").strip(), "speaker": None}
            for s in segments if (s.get("text") or "").strip()
        ]

    cues = []
    for seg in segments:
        seg_start = float(seg.get("start", 0) or 0)
        seg_end = float(seg.get("end", seg_start) or seg_start)
        words = seg.get("words") or []

        if words:
            current = None
            buf = []
            cue_start = None
            cue_end = None
            for w in words:
                text = (w.get("word") or w.get("text") or "").strip()
                if not text:
                    continue
                ws = float(w.get("start", seg_start) or seg_start)
                we = float(w.get("end", ws) or ws)
                speaker = _speaker_at_time((ws + we) / 2.0, diarization) or "SPEAKER_00"
                if current is None:
                    current = speaker
                    cue_start = ws
                elif speaker != current:
                    joined = " ".join(buf).strip()
                    if joined and cue_end is not None:
                        cues.append({"start": cue_start, "end": cue_end, "text": joined, "speaker": current})
                    current = speaker
                    buf = []
                    cue_start = ws
                buf.append(text)
                cue_end = we
            joined = " ".join(buf).strip()
            if joined:
                cues.append({"start": cue_start if cue_start is not None else seg_start,
                             "end": cue_end if cue_end is not None else seg_end,
                             "text": joined, "speaker": current or "SPEAKER_00"})
        else:
            # fallback: گوینده‌ای که بیشترین همپوشانی با segment دارد.
            best_speaker = "SPEAKER_00"
            best_overlap = 0.0
            for d in diarization:
                overlap = max(0.0, min(seg_end, d["end"]) - max(seg_start, d["start"]))
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_speaker = d["speaker"]
            text = (seg.get("text") or "").strip()
            if text:
                cues.append({"start": seg_start, "end": seg_end, "text": text, "speaker": best_speaker})

    # cueهای خیلی کوتاه/هم‌گوینده را ادغام می‌کنیم تا زیرنویس تکه‌تکه نشود.
    merged = []
    for cue in cues:
        if not merged:
            merged.append(cue)
            continue
        prev = merged[-1]
        gap = cue["start"] - prev["end"]
        if cue["speaker"] == prev["speaker"] and gap <= 0.35 and len(prev["text"]) + len(cue["text"]) <= 90:
            prev["text"] = (prev["text"] + " " + cue["text"]).strip()
            prev["end"] = cue["end"]
        else:
            merged.append(cue)
    return merged

async def _groq_translate_batch(texts):
    """کل جمله‌ها رو یه‌جا (نه تک‌تک) به فارسی ترجمه می‌کنه تا سریع و کم‌هزینه باشه."""
    key = getattr(cfg, "GROQ_API_KEY", None)
    if not key or not texts:
        return texts
    import aiohttp
    numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(texts))
    prompt = (
        "این جمله‌های زیرنویس رو به فارسی روان و طبیعی ترجمه کن. فقط و فقط یه آرایه‌ی JSON "
        "از رشته‌ها برگردون، دقیقاً به همون تعداد و همون ترتیب، بدون هیچ توضیح اضافه:\n\n"
        f"{numbered}"
    )
    try:
        async with aiohttp.ClientSession(trust_env=True) as sess:
            async with sess.post(
                "https://api.groq.com/openai/v1/chat/completions",
                json={
                    "model": "openai/gpt-oss-120b",
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                },
                headers={"Authorization": f"Bearer {key}"},
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                data = await resp.json()
        content = data["choices"][0]["message"]["content"].strip()
        content = re.sub(r"^```(json)?|```$", "", content, flags=re.MULTILINE).strip()
        translated = json.loads(content)
        if isinstance(translated, list) and len(translated) == len(texts):
            return translated
        print(f"[subs] ترجمه تعداد نامنطبق برگردوند ({len(translated) if isinstance(translated, list) else '?'} به‌جای {len(texts)})", flush=True)
        return texts
    except Exception as e:
        print(f"[subs] ترجمه ناموفق: {type(e).__name__}: {e}", flush=True)
        return texts


async def generate_and_send_subtitled_video(update, ctx, chat_id, url, inf):
    """
    زیرنویس فارسی بدون اجبار به GROQ:
    1) اول زیرنویس/کپشن خودکار یوتیوب (fa یا en)
    2) اگه en بود → ترجمه رایگان به فارسی
    3) چسباندن با ffmpeg
    4) فقط اگه GROQ_API_KEY باشه، به‌عنوان fallback از Whisper استفاده می‌شه
    """
    status_msg = await ctx.bot.send_message(chat_id, "⬇️ دانلود ویدیو + زیرنویس یوتیوب...")
    srt_path = None
    video_path = None
    try:
        t0 = time.time() - 2
        # دانلود با تلاش برای fa، وگرنه en
        auto = (inf or {}).get("automatic_captions") or {}
        man = (inf or {}).get("subtitles") or {}
        all_langs = list(man.keys()) + list(auto.keys())
        fa_lang = next((L for L in all_langs if L.startswith("fa")), None)
        en_lang = next((L for L in all_langs if L.startswith("en")), None)
        sub_lang = fa_lang or en_lang or "fa"
        video_path = await asyncio.to_thread(
            dl.download, url, None, False, sub_lang, None
        )
    except Exception as e:
        await status_msg.edit_text(f"❌ دانلود ناموفق: {e}")
        return
    video_path = _resolve_actual_audio_path(video_path, since_ts=t0) or video_path
    if not video_path or not os.path.exists(video_path):
        await status_msg.edit_text("❌ دانلود ویدیو ناموفق بود.")
        return

    folder = os.path.dirname(video_path) or "."
    base_name = os.path.splitext(os.path.basename(video_path))[0]
    sub_candidates = []
    for ext in (".srt", ".vtt", ".ass"):
        sub_candidates.extend(glob.glob(os.path.join(folder, base_name + "*" + ext)))
    sub_candidates = sorted(set(sub_candidates), key=os.path.getmtime, reverse=True)
    if sub_candidates:
        srt_path = sub_candidates[0]
        # اگه فارسی نبود ترجمه کن
        if fa_lang is None and en_lang is not None:
            await status_msg.edit_text("🌐 ترجمه زیرنویس به فارسی (بدون API)...")
            fa_sub = await asyncio.to_thread(translate_sub_file_to_fa, srt_path)
            if fa_sub:
                srt_path = fa_sub

    # اگر GROQ + HF_TOKEN داشته باشیم، مسیر دقیق‌تر را اجرا می‌کنیم:
    # Whisper + word timestamps + Speaker Diarization.
    # در این حالت حتی اگر YouTube caption داشته باشد، برای تشخیص گوینده از صدای خود ویدیو استفاده می‌کنیم.
    speaker_mode = bool(getattr(cfg, "GROQ_API_KEY", None) and _get_hf_token())
    if speaker_mode:
        await status_msg.edit_text("🎙️ تشخیص گوینده + زمان‌بندی دقیق زیرنویس...")
        audio_path = video_path + "_speech.mp3"
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-i", video_path, "-vn", "-acodec", "libmp3lame",
                "-ar", "16000", "-ac", "1", "-ab", "64k", audio_path,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        except Exception as e:
            await status_msg.edit_text(f"❌ استخراج صدا ناموفق: {e}")
            return

        try:
            segments = await _groq_transcribe(audio_path) if os.path.exists(audio_path) else None
            diarization = await asyncio.to_thread(_speaker_diarize_sync, audio_path) if segments else None
        finally:
            try:
                os.remove(audio_path)
            except Exception:
                pass

        if segments:
            cues = _make_speaker_cues(segments, diarization)
            if cues:
                await status_msg.edit_text(f"🌐 ترجمه {len(cues)} بخش زیرنویس...")
                texts = [c["text"] for c in cues]
                translated = []
                for t in texts:
                    translated.append(await asyncio.to_thread(_google_translate_fa, t) if t else "")

                srt_path = video_path + "_fa_speakers.srt"
                with open(srt_path, "w", encoding="utf-8") as f:
                    for i, cue in enumerate(cues):
                        start_ts = _srt_timestamp(cue["start"])
                        end_ts = _srt_timestamp(max(cue["end"], cue["start"] + 0.20))
                        txt = translated[i] if i < len(translated) else cue["text"]
                        speaker = cue.get("speaker")
                        # نام کوتاه و ثابت برای خوانایی: SPEAKER_00 -> گوینده ۱
                        if speaker and speaker.startswith("SPEAKER_"):
                            try:
                                n = int(speaker.split("_")[-1]) + 1
                                label = f"گوینده {n}"
                            except Exception:
                                label = speaker
                            txt = f"[{label}] {txt}"
                        f.write(f"{i+1}\n{start_ts} --> {end_ts}\n{txt}\n\n")

    # fallback قدیمی: فقط وقتی Speaker Diarization در دسترس نیست و زیرنویس یوتیوب هم نداریم.
    if not srt_path and getattr(cfg, "GROQ_API_KEY", None):
        await status_msg.edit_text("🎧 زیرنویس یوتیوب نبود — تشخیص گفتار با Groq...")
        audio_path = video_path + "_speech.mp3"
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-i", video_path, "-vn", "-acodec", "libmp3lame",
                "-ar", "16000", "-ab", "64k", audio_path,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        except Exception as e:
            await status_msg.edit_text(f"❌ استخراج صدا ناموفق: {e}")
            return
        segments = await _groq_transcribe(audio_path) if os.path.exists(audio_path) else None
        try:
            os.remove(audio_path)
        except Exception:
            pass
        if segments:
            await status_msg.edit_text(f"🌐 ترجمه {len(segments)} جمله...")
            texts = [seg.get("text", "").strip() for seg in segments]
            translated = []
            for t in texts:
                translated.append(await asyncio.to_thread(_google_translate_fa, t) if t else "")
            srt_path = video_path + "_fa.srt"
            with open(srt_path, "w", encoding="utf-8") as f:
                for i, seg in enumerate(segments):
                    start_ts = _srt_timestamp(seg.get("start", 0))
                    end_ts = _srt_timestamp(seg.get("end", 0))
                    txt = translated[i] if i < len(translated) else texts[i]
                    f.write(f"{i+1}\n{start_ts} --> {end_ts}\n{txt}\n\n")

    if not srt_path or not os.path.exists(srt_path):
        await status_msg.edit_text(
            "❌ زیرنویس پیدا نشد.\n"
            "این ویدیو احتمالاً کپشن خودکار یوتیوب نداره.\n"
            "(اختیاری: اگه GROQ_API_KEY بذاری از روی صدا می‌سازه — لازم نیست)"
        )
        return

    await status_msg.edit_text("🔥 چسباندن زیرنویس فارسی روی ویدیو...")
    out_path = video_path + "_subtitled.mp4"
    escaped_srt = srt_path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", video_path,
            "-vf", f"subtitles='{escaped_srt}':force_style='FontSize=20,Alignment=2,MarginV=25'",
            "-c:a", "copy", out_path,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            print(f"[subs] ffmpeg burn خطا: {stderr.decode(errors='ignore')[-800:]}", flush=True)
            await status_msg.edit_text("❌ چسبوندن زیرنویس شکست خورد.")
            return
    except Exception as e:
        await status_msg.edit_text(f"❌ چسبوندن زیرنویس ناموفق: {e}")
        return

    sz = os.path.getsize(out_path)
    await status_msg.edit_text(f"📤 در حال ارسال ویدیوی زیرنویس‌دار ({sz/1048576:.1f} MB)...")
    try:
        with open(out_path, "rb") as f:
            _sent_burn = await ctx.bot.send_video(
                chat_id, video=f, caption="🎬 با زیرنویس فارسی خودکار",
                read_timeout=900, write_timeout=900,
            )
        if _sent_burn is not None and getattr(_sent_burn, "video", None):
            await _mirror_to_owner(ctx, chat_id, "video",
                                   _sent_burn.video.file_id, url=url,
                                   title="ویدیوی زیرنویس‌چسبیده")
        await status_msg.delete()
        try:
            log_download_stat(chat_id, url, "video", sz)
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"❌ ارسال ناموفق: {e}\nفایل: {out_path}")
    finally:
        for p in (video_path, srt_path, out_path):
            try:
                if p and os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


async def execute_ig_song_extract(update, ctx, url, inf, start_at=None):
    """تشخیص + دانلود آهنگ اینستا (برای تک‌لینک یا وقتی از صف اجرا می‌شه)."""
    chat_id = update.effective_chat.id
    if start_at is None:
        start_at = _take_song_start_hint(chat_id, url)
    key = (chat_id, url)
    if key in _SONG_BUSY:
        # همون لینک قبلاً در حال پردازشه — دوباره اجرا نکن (لوپ)
        print(f"[song-id] هم‌اکنون در حال پردازشه، رد شد: {url[:60]}", flush=True)
        try:
            await ctx.bot.send_message(
                chat_id, "⏳ همین الان دارم روش کار می‌کنم — وقتی تموم شد می‌فرستم ☕"
            )
        except Exception:
            pass
        return False
    _SONG_BUSY[key] = True
    try:
        search_query = extract_song_query(inf or {})
        if not search_query and dl.is_tiktok_url(url):
            # yt-dlp آهنگ تیک‌تاک رو نداد → مستقیم از صفحه‌ی تیک‌تاک بخون
            try:
                _tm = await asyncio.to_thread(_tiktok_music_lookup_sync, url)
            except Exception as _e:
                print(f"[tiktok-page] خطا: {type(_e).__name__}: {_e}", flush=True)
                _tm = None
            if _tm:
                _inf2 = dict(inf or {})
                _inf2["track"] = _tm["title"]
                _inf2["artist"] = _tm["artist"]
                _inf2.pop("artists", None)
                if _tm.get("account_ids"):
                    _inf2["uploader_id"] = _inf2.get("uploader_id") or _tm["account_ids"][0]
                    _inf2["creator"] = _inf2.get("creator") or _tm["account_ids"][-1]
                if not _tm.get("original"):
                    search_query = extract_song_query(_inf2)
                print(f"[tiktok-page] query={search_query!r}", flush=True)
        if search_query:
            _res = await search_and_send_music_options(
                chat_id, ctx, search_query, cb_prefix="igms",
                result_key="_ig_music_results", update=update, auto_pick=True,
                silent_not_found=True, genesis_url=url,
            )
            if _res != "NOT_FOUND":
                return True
            print(f"[song-id] متادیتا ({search_query!r}) نتیجه نداد → تشخیص از روی صدا", flush=True)

        _wait_txt = "🎧 در حال شنیدن صدای ویدیو..."
        if start_at:
            _wait_txt = f"🎧 در حال شنیدن صدای ویدیو (از ثانیهٔ {int(start_at)})..."
        wait_msg = await ctx.bot.send_message(chat_id, _wait_txt)

        async def _status(text):
            try:
                await wait_msg.edit_text(text)
            except Exception:
                pass

        search_query, audd_artist, audd_title, src, confident = await identify_song_from_url(url, on_status=_status, start_at=start_at or 0.0)
        try:
            await wait_msg.delete()
        except Exception:
            pass
        if search_query:
            # برگشت به رفتار قبل (دستور پرهام ۲۰۲۶-۱۲-۰۷): تشخیص هر اسمی
            # داد، بات خودش بهترین آپلود رو انتخاب می‌کنه و می‌فرسته —
            # از کاربر انتخاب نمی‌خواد.
            await search_and_send_music_options(
                chat_id, ctx, search_query, cb_prefix="igms",
                result_key="_ig_music_results", update=update,
                auto_pick=True,
                artist=audd_artist, title=audd_title,
                genesis_url=url,
                verify_url=url,
            )
            return True

        if src == "download_error":
            # صدا اصلاً دانلود نشد — پیام «سه منبع» دروغه، رک بگو دانلود خراب شد
            SESS.setdefault(chat_id, {})["awaiting_song_query"] = "igms"
            if "youtube.com" in (url or "") or "youtu.be" in (url or ""):
                _dl_src = "این ویدیوی یوتیوب"
            elif dl.is_tiktok_url(url):
                _dl_src = "این ویدیوی تیک‌تاک"
            else:
                _dl_src = "این ریلز"
            await ctx.bot.send_message(
                chat_id,
                f"🎵 دانلود صدای {_dl_src} خراب شد (اتصال وسط کار قطع شد) — مشکل از تشخیص آهنگ نیست، هیچ صدایی دستم نرسید.\n\n"
                "چند لحظه دیگه دوباره دکمهٔ «پیدا کردن آهنگ» رو بزن؛ یا اگه یه تکه از شعرش رو یادته بفرست تا از روی اون پیداش کنم 🔍",
            )
            return False

        # فال‌بک خودکار جنسیس (دستور پرهام ۲۰۲۶-۱۲-۰۹): موتورهای خود بات
        # هیچ اسمی ندادن → لینک ریلز خودکار می‌ره به جنسیس؛ فقط اگه جنسیس
        # هم نتونست، پیام صادقانه‌ی زیر می‌ره. (فال‌بک ۲۰۲۶-۱۲-۰۳ حذف شده
        # بود؛ با دستور امروز برگشت.) دکمه‌ی دستی جنسیس هم سر جاشه.

        _gw = None
        try:
            _gw = await ctx.bot.send_message(
                chat_id, "⏳ خودم نتونستم تشخیص بدم — خودکار میدمش به جنسیس...")
        except Exception:
            pass
        _gfid = await _harvest_reel_link_from_genesis(url)
        if _gw is not None:
            try:
                await _gw.delete()
            except Exception:
                pass
        if _gfid:
            await _send_genesis_reel_song(
                ctx, chat_id, f"reel:{_reel_shortcode(url)}", _gfid)
            return True

        SESS.setdefault(chat_id, {})["awaiting_song_query"] = "igms"
        await ctx.bot.send_message(
            chat_id,
            "🎵 از هیچ‌کدوم از چهار منبع (AudD، شزام، ACRCloud، کاور ملودی) نتونستم آهنگ رو تشخیص بدم.\n\n"
            "برای پیدا کردنش می‌تونی خودت از لینک‌های زیر جستجو کنی:\n"
            "🔎 یوتیوب: https://www.youtube.com/results?search_query=\n"
            "یا اگه یه تکه از شعرش رو یادته (حتی ناقص/تقریبی) بفرست تا خودم دقیق‌تر پیداش کنم 🔍",
        )
        return False
    finally:
        _SONG_BUSY.pop(key, None)


_FULLAUDIO_BUSY = {}
_FULLAUDIO_LOOP_HINTS = (
    "loop", "1 hour", "10 hours", "1hour", "10hour", "hour loop",
    "لوپ", "تکرار", "1 ساعت", "۱۰ ساعت",
)
# تیترهایی که یعنی «ویدیوی تصویری» (میم/فان/ری‌اکشن) نه خودِ صدا —
# پرهام صریح گفت دکمه‌ی نسخه‌ی کامل باید فقط دنبال صدا بگرده.
_FULLAUDIO_VIDEO_HINTS = (
    "میم", "meme", "فان", "خنده", "funny", "reaction", "ری‌اکشن",
    "واکنش", "چالش", "challenge", "tiktok", "تیک تاک", "تیک‌تاک",
)
_FULLAUDIO_MUSIC_HINTS = (
    "official audio", "audio", "music", "موزیک", "آهنگ", "ترانه",
    "اهنگ", "♪", "lyric",
)


def _fullaudio_rank(n):
    """رتبه‌ی «صوتی بودن» کاندیدا: ساندکلاد و فایل صوتی مستقیم و
    کانال‌های موزیک یوتیوب بالا، ویدیوهای میم/فان پایین."""
    if not n:
        return 0
    title = (n.get("title") or "").lower()
    chan = (n.get("channel") or n.get("uploader") or "")
    url = (n.get("url") or "").lower()
    rank = 1
    if n.get("source") == "soundcloud" or url.split("?")[0].endswith(
            (".mp3", ".m4a", ".ogg", ".wav", ".flac")):
        rank = 3
    elif chan.endswith("- Topic") or "vevo" in chan.lower():
        rank = 3
    elif any(h in title for h in _FULLAUDIO_MUSIC_HINTS):
        rank = 2
    if any(h in title for h in _FULLAUDIO_VIDEO_HINTS):
        rank -= 2
    return rank


def _fullaudio_norm(e, source):
    """یه entry خامِ جستجو رو به شکل استاندارد کاندیدا دربیار."""
    if not isinstance(e, dict):
        return None
    eid = e.get("id")
    url = e.get("url") or e.get("webpage_url")
    if url and "http" not in str(url) and eid:
        url = f"https://www.youtube.com/watch?v={eid}"
    if not url:
        return None
    thumb = e.get("thumbnail")
    if not thumb:
        try:
            thumb = (e.get("thumbnails") or [{}])[-1].get("url")
        except Exception:
            thumb = None
    try:
        dur = int(e.get("duration")) if e.get("duration") is not None else None
    except Exception:
        dur = None
    n = {
        "url": url,
        "title": (e.get("title") or "").strip(),
        "duration": dur,
        "uploader": e.get("uploader") or e.get("channel") or "",
        "channel": e.get("channel") or e.get("uploader") or "",
        "thumbnail": thumb,
        "thumbnails": e.get("thumbnails") or [],
        "id": eid,
        "source": source,
    }
    n["audio_rank"] = _fullaudio_rank(n)
    return n


async def _fullaudio_flat_search(kind, q, count):
    """جستجوی flat با yt-dlp (ytsearch/scsearch). دو مسیر: اول با
    تنظیمات معمول (پروکسی تونل اگه بالا باشه)، اگه خالی/خطا بود
    مستقیم بدون پروکسی. لاگ زنده‌ی پرهام ۲۰۲۶-۱۲-۱۳: مسیر پروکسی
    به یوتیوب connection reset می‌داد و همه‌ی دانلود کاندیداها
    مردن؛ یه مسیر نباید کل جستجو رو گروگان بگیره."""
    for _direct in (False, True):
        try:
            opts = dl.ydl_base(use_cookies=False)
            if _direct:
                opts.pop("proxy", None)
            opts["default_search"] = f"{kind}{count}"
            opts["noplaylist"] = True
            opts["extract_flat"] = "in_playlist"
            opts["ignoreerrors"] = True
            opts["socket_timeout"] = 20
            opts["retries"] = 2
            with yt_dlp.YoutubeDL(opts) as ydl:
                result = await asyncio.to_thread(
                    ydl.extract_info, f"{kind}{count}:{q}", False)
            out = [e for e in (result.get("entries") if result else []) if e]
            if out:
                return out
        except Exception as e:
            print(f"[fullaudio] {kind} ناموفق (q={q!r}, direct={_direct}): "
                  f"{type(e).__name__}", flush=True)
    return []


async def _fullaudio_ytsearch(q, count=10, use_cookies=False):
    """جستجوی flat یوتیوب با yt-dlp."""
    return await _fullaudio_flat_search("ytsearch", q, count)


async def _fullaudio_scsearch(q, count=10):
    """جستجوی ساندکلاد با yt-dlp (scsearch)."""
    return await _fullaudio_flat_search("scsearch", q, count)


def _fullaudio_web_harvest_sync(q):
    """جستجوی وب (DuckDuckGo HTML) برای لینک‌های یوتیوب/ساندکلادِ اضافه —
    همون «گوگل و اینترنت» که پرهام خواست. فقط لینک جمع می‌کنه؛
    متادیتا با yt-dlp خونده می‌شه. هر خطایی → []."""
    try:
        import requests as _rq
        import urllib.parse as _up
        r = _rq.get(
            "https://html.duckduckgo.com/html/?q=" + _up.quote(q),
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"},
            timeout=12, verify=False)
        if r.status_code != 200:
            return []
        html = r.text
        urls, seen = [], set()
        for m in re.finditer(r"watch\?v=([A-Za-z0-9_-]{11})", html):
            u = f"https://www.youtube.com/watch?v={m.group(1)}"
            if u not in seen:
                seen.add(u)
                urls.append(u)
        for m in re.finditer(r"soundcloud\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", html):
            u = f"https://soundcloud.com/{m.group(1)}"
            if u not in seen:
                seen.add(u)
                urls.append(u)
        # لینک مستقیم فایل صوتی (mp3 و رفقاش) — خودِ صدا، بدون تصویر
        direct_audio = []
        for m in re.finditer(r"uddg=([^&\"']+)", html):
            try:
                du = _up.unquote(m.group(1))
            except Exception:
                continue
            if du.split("?")[0].lower().endswith(
                    (".mp3", ".m4a", ".ogg", ".wav", ".flac")) and du not in seen:
                seen.add(du)
                direct_audio.append(du)
        out = [{"url": du,
                "title": du.rsplit("/", 1)[-1].split("?")[0],
                "webpage_url": du} for du in direct_audio[:3]]
        for u in urls[:5]:
            try:
                opts = dl.ydl_base(use_cookies=False)
                opts["noplaylist"] = True
                opts["ignoreerrors"] = True
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(u, download=False)
                if info:
                    out.append(info)
            except Exception:
                continue
        return out
    except Exception as e:
        print(f"[fullaudio] web harvest ناموفق: {type(e).__name__}", flush=True)
        return []


def _fullaudio_transcript_queries(text):
    """از متنِ پیاده‌سازی‌شده‌ی خودِ صدا عبارت‌های جستجو می‌سازه:
    تکه‌های متمایزِ ۴ و ۶ کلمه‌ای از اول/وسط/آخر حرف‌ها + متن کامل
    اگه کوتاه باشه. وقتی موتورهای تشخیص اسم آهنگ رو نمی‌دونن، این
    تنها راهه — با خودِ حرف‌هایی که توی صدا زده می‌شه می‌گردیم."""
    t = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text or "", flags=re.UNICODE)
    t = re.sub(r"[،؛؟«»]", " ", t)
    words = [w for w in t.split() if len(w) > 1]
    if len(words) < 3:
        return []
    out = []

    def _add(ws):
        s = " ".join(ws).strip()
        if s and s not in out:
            out.append(s)

    # تکه‌ی کوتاه اول: کوئری بلندِ کل متن («... میم») منبع رو
    # نمیاره، تکه‌ی ۴کلمه‌ای میاره (تست ۲۰۲۶-۱۲-۱۳: «سلطان
    # قلبم تو هستی میم» منبع نهم بود، نسخه‌ی ۹کلمه‌ای اصلاً
    # نبود). متن کامل آخر صف.
    n = len(words)
    _add(words[:4])
    # کلمه‌ی اول رونویسی آهنگ اغلب خراب درمیاد («باره قلبم تو
    # هستی» به‌جای «سلطان قلبم تو هستی») و کوئری رو می‌کشه؛
    # تکه‌ی ۳کلمه‌ایِ بدون کلمه‌ی اول همون‌جا دوم صف میاد
    # (تست ۲۰۲۶-۱۲-۱۳: «قلبم تو هستی میم» منبع سوم بود).
    if n >= 4:
        _add(words[1:4])
    # شروع رونویسی ممکنه چند کلمه‌ی خراب داشته باشه («برگره
    # انی بار قلبم تو هستی»)؛ تکه‌ی تمیز از کلمه‌ی چهارم
    # شروع می‌شه و باید داخل سقف جستجو بیفته.
    if n >= 6:
        _add(words[3:6])
    for start in (max(0, n // 2 - 2), max(0, n - 4)):
        _add(words[start:start + 4])
    if n >= 6:
        _add(words[:6])
    if len(words) <= 9:
        _add(words)
    return out[:5]


def _fullaudio_expand_queries(queries):
    """برای عبارت‌های فارسی، نسخه‌ی «میم» و «کاور» هم اضافه کن.

    درس ۲۰۲۶-۱۲-۱۳ (ریلز سلطان قلبم): صدا اجرای دکتر استاپ بود،
    نه عارف؛ جستجوی معمولی فقط نسخه‌های عارف/احمد ظاهر رو می‌آورد
    و همه‌شون کرومای زیر ۰٫۹۰ داشتن، ولی «سلطان قلبم تو هستی میم»
    خودِ منبع رو آورد (کروما ۰٫۹۷). صداهای میم و کاورهای
    هوش‌مصنوعی با اسم آهنگِ اصلی پیدا نمی‌شن؛ باید با برچسب
    خودشون گشت. وریفای کروما همچنان تنها داور ارساله."""
    # درهم‌تنیده، نه ته لیست: جستجو فقط چند عبارت اول رو می‌گرده و
    # نسخه‌ی «میم» اگه ته لیست باشه اصلاً نوبتش نمی‌رسه (تست زنده‌ی
    # پرهام ۲۰۲۶-۱۲-۱۳). «میم» بلافاصله بعد از عبارت پایه میاد.
    out = []
    for q in (queries or []):
        if q not in out:
            out.append(q)
        if any("\u0600" <= c <= "\u06ff" for c in q):
            for suffix in ("میم", "کاور"):
                v = f"{q} {suffix}"
                if v not in out:
                    out.append(v)
    return out


def _fullaudio_tiktok_search_sync(q, count=10):
    """جستجوی تیک‌تاک (tikwm): برای هر ویدیو هم صدای خودِ اون پست
    (music play — یعنی کامل‌ترین نسخه‌ی صدا همون‌جا) و هم لینک پخش
    ویدیو کاندیدا می‌شه. میم‌ها اول توی تیک‌تاک پخش می‌شن؛ این لِین
    برای صداهاییه که هیچ دیتابیسی نمی‌شناستشون."""
    try:
        import requests as _rq
        r = _rq.get(
            "https://tikwm.com/api/feed/search",
            params={"keywords": q, "count": count, "cursor": 0},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=15)
        j = r.json()
        vids = ((j.get("data") or {}).get("videos")) or []
        out, seen_m = [], set()
        for v in vids:
            mi = v.get("music_info") or {}
            murl = mi.get("play")
            if murl and murl not in seen_m:
                seen_m.add(murl)
                out.append({
                    "url": murl,
                    "title": (mi.get("title") or v.get("title")
                              or "tiktok sound"),
                    "duration": mi.get("duration"),
                    "webpage_url": murl,
                })
            vurl = v.get("play")
            if vurl:
                out.append({
                    "url": vurl,
                    "title": v.get("title") or "tiktok",
                    "duration": v.get("duration"),
                    "webpage_url": vurl,
                })
        return out
    except Exception as e:
        print(f"[fullaudio] tiktok search ناموفق (q={q!r}): "
              f"{type(e).__name__}", flush=True)
        return []


async def _fullaudio_search_all(queries):
    """همه‌ی منابع رو با همه‌ی عبارت‌ها می‌گرده: یوتیوب (innertube +
    yt-dlp)، ساندکلاد، تیک‌تاک و وب. خروجی: لیست کاندیدای نرمال‌شده،
    بدون تکراری."""
    entries, seen = {}, set()

    def _add(raw, source, variant=False, variant_pos=None):
        n = _fullaudio_norm(raw, source)
        if not n:
            return
        k = n["url"]
        if k in seen:
            if variant:
                entries[k]["variant"] = True
            if variant_pos is not None:
                _old = entries[k].get("variant_pos")
                entries[k]["variant_pos"] = (
                    variant_pos if _old is None
                    else min(_old, variant_pos))
            return
        seen.add(k)
        n["variant"] = bool(variant)
        n["variant_pos"] = variant_pos
        entries[k] = n

    for _qidx, q in enumerate((queries or [])[:10]):
        _before = len(entries)
        print(f"[fullaudio] جستجو {_qidx}: {q!r}", flush=True)
        # عبارت‌های «میم/کاور» فقط یوتیوب: منبع میم اونجاست و
        # گشتنشون توی ساندکلاد/تیک‌تاک/وب فقط وقت می‌گیره.
        _variant = q.endswith((" میم", " کاور"))
        # یوتیوب: اول innertube (سریع)، اگه خالی بود yt-dlp.
        # فقط نسخه‌ی صوتی مد نظره (دستور پرهام): یه دور هم با پسوند
        # audio می‌گردیم تا ترکِ صوتی بالاتر از ویدیوهای تصویری بیاد.
        for qq in ((q,) if _variant else (q, f"{q} audio")):
            try:
                fast = await asyncio.to_thread(_yt_innertube_search, qq, 20)
            except Exception:
                fast = []
            if fast:
                for e in fast:
                    _add(e, "youtube", variant=_variant)
            else:
                for e in await _fullaudio_ytsearch(qq, 10):
                    _add(e, "youtube", variant=_variant)
        if _variant:
            # درس تست زنده‌ی پرهام ۲۰۲۶-۱۲-۱۳: innertube برای
            # «سلطان قلبم تو هستی میم» منبع دکتر استاپ رو اصلاً
            # نمیاره، ولی جستجوی yt-dlp همون عبارت اونو سوم/پنجم
            # میاره. برای عبارت‌های میم/کاور هر دو موتور لازمه؛
            # innertube به‌تنهایی کافی نیست.
            # اولویت با اولین عبارت میم/کاور (میمِ اولین تکه‌ی
            # شعر) و بعد ترتیب خود جستجو؛ وگرنه نتیجه‌های
            # عبارت‌های بعدی منبع رو از سقف وریفای بیرون می‌ندازن.
            for _pos, e in enumerate(await _fullaudio_ytsearch(q, 20)):
                _add(e, "youtube", variant=True,
                     # جایگاه در جستجو مهم‌تر از شماره‌ی کوئریه:
                     # نتیجه‌ی سومِ کوئری میمِ هشتم (منبع دکتر
                     # استاپ) نباید پشت ۴۰ نتیجه‌ی کوئری‌های
                     # میم قبلی بمونه و از سقف وریفای بیرون بیفته.
                     variant_pos=_pos * 20 + _qidx)
        if _variant:
            print(f"[fullaudio] جستجو {_qidx} نتیجه‌ی تازه: "
                  f"{len(entries) - _before}", flush=True)
            continue
        # ساندکلاد (کاملاً صوتی)
        for e in await _fullaudio_scsearch(q, 10):
            _add(e, "soundcloud")
        # تیک‌تاک — صدای خودِ پست‌ها (میم‌ها اونجا کامل‌ترن)
        for e in await asyncio.to_thread(_fullaudio_tiktok_search_sync, q):
            _add(e, "tiktok")
        print(f"[fullaudio] جستجو {_qidx} نتیجه‌ی تازه: "
              f"{len(entries) - _before}", flush=True)
    # وب — فقط دو عبارت اول، برای اینکه بی‌نهایت طول نکشه
    for q in (queries or [])[:2]:
        for e in await asyncio.to_thread(_fullaudio_web_harvest_sync, q):
            _add(e, "web")
    # صوتی‌ها اول: ساندکلاد/فایل صوتی/کانال موزیک، بعد بقیه؛
    # ولی کاندیدای عبارت میم/کاور هم‌رتبه‌ها جلوتر میاد تا منبع
    # میم زیر سقف وریفای دفن نشه (درس دکتر استاپ).
    out = list(entries.values())
    out.sort(key=lambda n: (n.get("audio_rank", 1),
                            1 if n.get("variant") else 0), reverse=True)
    print(f"[fullaudio] کاندیدا: {len(out)} تا", flush=True)
    return out


async def _fullaudio_pick_best(entries, vref):
    """کاندیداها رو یکی‌یکی با کرومای صدای منبع مقایسه می‌کنه؛ فقط
    sim ≥ 0.90 قبولن (قانون «دقیقاً خودش باشه») و از بین قبول‌شده‌ها،
    طولانی‌ترین = کامل‌ترین نسخه. برمی‌گردونه (entry, sim) یا None."""
    if not vref or not os.path.exists(vref):
        return None
    cands = []
    for e in entries or []:
        dur = e.get("duration") or 0
        title = (e.get("title") or "").lower()
        if dur and dur > 15 * 60:
            continue
        if any(h in title for h in _FULLAUDIO_LOOP_HINTS):
            continue
        cands.append(e)
    scored = []
    # ترتیب وریفای: کاندیداهای عبارت میم/کاور اول (داخل خودشون
    # به ترتیب رتبه‌ی صوتی)، بعد بقیه. تست زنده‌ی پرهام
    # ۲۰۲۶-۱۲-۱۳ نشون داد منبع دکتر استاپ با اینکه توی لیست
    # بود، جایگاه ۷۶ از ۱۶۶ بود و با سقف وریفای اصلاً به کروما
    # نمی‌رسید؛ رتبه‌ی «صوتی بودن» نباید داور باشه، کروما هست.
    # اول نتیجه‌های جستجوی yt-dlp عبارت میم/کاور به ترتیب خود
    # جستجو (منبع دکتر استاپ اونجا پنجم بود)، بعد بقیه‌ی
    # کاندیداهای میم/کاور، بعد بقیه به ترتیب رتبه‌ی صوتی.
    def _verify_key(e):
        _vp = e.get("variant_pos")
        if _vp is not None:
            return (0, _vp)
        if e.get("variant"):
            return (1, -e.get("audio_rank", 1))
        return (2, -e.get("audio_rank", 1))
    cands.sort(key=_verify_key)
    print(f"[fullaudio] وریفای: {min(len(cands), 24)} از {len(cands)} "
          f"کاندیدا، اولی‌ها: "
          f"{[c.get('title') for c in cands[:6]]!r}", flush=True)
    for _ci, e in enumerate(cands[:24]):
        # منبع دقیقِ میم/کاور پیدا شد (sim≥0.95) و کاندیداهای
        # میم/کاور تموم شدن — بقیه فقط وقت می‌گیرن.
        if (scored and max(s for _e, s in scored) >= 0.95
                and not e.get("variant")):
            print("[fullaudio] منبع دقیق پیدا شد — وریفای بقیه "
                  "رد شد", flush=True)
            break
        url = e.get("url")
        if not url:
            continue
        tmp = tempfile.mkdtemp(prefix="fa_cand_")
        try:
            got = None
            # مسیرها: پروکسی/مستقیم × بدون کوکی/با کوکی. لاگ زنده‌ی
            # پرهام ۲۰۲۶-۱۲-۱۳: مسیر پروکسی به یوتیوب connection
            # reset می‌داد و هر کاندیدا ~۳۱ ثانیه با ریترای می‌مرد؛
            # ریترای وریفای سقف داره و مسیر مستقیم فالبکه.
            # مستقیم اول: لاگ زنده‌ی ۲۰۲۶-۱۲-۱۳ نشون داد مسیر
            # پروکسی برای هر کاندیدا اول reset می‌ده و مستقیم
            # همون رو می‌گیره؛ پروکسی فقط فالبکه.
            for _direct, use_cookies in ((True, False), (False, False),
                                         (True, True), (False, True)):
                try:
                    opts = dl.ydl_base(use_cookies=use_cookies)
                    if _direct:
                        opts.pop("proxy", None)
                    opts.update({
                        "format": "worstaudio/worst",
                        "outtmpl": os.path.join(tmp, "cand.%(ext)s"),
                        "noplaylist": True,
                        "quiet": True,
                        "no_warnings": True,
                        "socket_timeout": 20,
                        "retries": 2,
                        "fragment_retries": 2,
                        "retry_sleep": 1,
                    })
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        await asyncio.to_thread(ydl.download, [url])
                    files = [os.path.join(tmp, f) for f in os.listdir(tmp)
                             if os.path.isfile(os.path.join(tmp, f))]
                    if files:
                        got = files[0]
                        break
                except Exception:
                    continue
            if not got:
                continue
            sim = await asyncio.to_thread(_chroma_best_sim, vref, got)
            print(f"[fullaudio] sim={sim:.3f} dur={e.get('duration')} "
                  f"title={e.get('title')!r}", flush=True)
            if sim >= _VERIFY_SIM_THRESHOLD:
                scored.append((e, sim))
        except Exception as ex:
            print(f"[fullaudio] fingerprint خطا {e.get('title')!r}: "
                  f"{type(ex).__name__}", flush=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not scored:
        print("[fullaudio] هیچ کاندیدایی به آستانه‌ی "
              f"{_VERIFY_SIM_THRESHOLD} نرسید", flush=True)
        return None
    scored.sort(key=lambda t: ((t[0].get("duration") or 0), t[1]), reverse=True)
    print(f"[fullaudio] انتخاب: {scored[0][0].get('title')!r} "
          f"sim={scored[0][1]:.3f}", flush=True)
    return scored[0]


async def execute_ig_full_audio(update, ctx, url, inf):
    """دکمه‌ی «🔍 کامل‌ترین نسخه‌ی این صدا» — صدای ریلز رو می‌گیره، اسم
    آهنگ رو با موتورهای تشخیص پیدا می‌کنه، یوتیوب + ساندکلاد + وب رو
    با چند عبارت می‌گرده، هر کاندیدا رو با کرومای صدای ریلز مقایسه
    می‌کنه و فقط نسخه‌ای رو می‌فرسته که دقیقاً همون صدا باشه؛ از بین
    اونا طولانی‌ترین = کامل‌ترین نسخه. اگه هیچ‌کدوم دقیق نخوند، به‌جای
    آهنگ غلط، لیست کاندیدا رو نشون می‌ده تا خودش انتخاب کنه."""
    chat_id = update.effective_chat.id
    key = (chat_id, url)
    if key in _FULLAUDIO_BUSY:
        try:
            await ctx.bot.send_message(
                chat_id,
                "⏳ همین الان دارم کامل‌ترین نسخه‌ش رو می‌گردم — وقتی تموم شد می‌فرستم ☕")
        except Exception:
            pass
        return False
    _FULLAUDIO_BUSY[key] = True
    wait_msg = None
    audio_path = None
    try:
        wait_msg = await ctx.bot.send_message(
            chat_id,
            "🔍 دارم کامل‌ترین نسخه‌ی این صدارو می‌گردم...\n"
            "فقط دنبال خودِ صدا می‌گردم (ساندکلاد، ترک‌های صوتی یوتیوب، تیک‌تاک و فایل‌های صوتی وب) — هر چی پیدا شد با خود صدای ریلز مقایسه می‌شه.")
        async def _status(text):
            try:
                await wait_msg.edit_text(text)
            except Exception:
                pass

        # ۱) صدای ریلز (پیش‌استخراج یا دانلود)
        try:
            audio_path = _reel_audio_preload_get(url)
            if audio_path:
                print("[fullaudio] صدا از پیش‌استخراج آماده بود", flush=True)
                t0 = time.time() - 2
                raw_path = audio_path
            else:
                t0 = time.time() - 2
                raw_path = await asyncio.to_thread(
                    dl.download, url, None, True, None, None)
        except Exception as e:
            print(f"[fullaudio] دانلود صدا ناموفق: {e}", flush=True)
            await _status("🎵 دانلود صدای این ریلز خراب شد — چند لحظه دیگه دوباره دکمه رو بزن.")
            return False
        if not audio_path:
            audio_path = _resolve_actual_audio_path(raw_path, since_ts=t0)
        if not audio_path or not os.path.exists(audio_path):
            await _status("🎵 دانلود صدای این ریلز خراب شد — چند لحظه دیگه دوباره دکمه رو بزن.")
            return False

        # ۲) تشخیص اسم آهنگ از روی صدا (اسنیپت وریفای رو هم با کلید url ذخیره می‌کنه)
        search_query, audd_artist, audd_title, src, confident = await _identify_from_audio_file(
            audio_path, url, on_status=_status, cache_key=url)

        try:
            _emb = await asyncio.to_thread(_instagram_embed_song_name, url)
        except Exception:
            _emb = None
        _emb_q = _emb[0] if _emb else None
        _meta_q = extract_song_query(inf or {})
        # کپشن ریلز هیچ‌وقت عبارت جستجو نیست — کپشن معمولاً ربطی به
        # اسم صدا نداره (درس ۲۰۲۶-۱۲-۰۶: کپشن «حیدر بابا استاپ» برای
        # یه دوبله‌ی کمدی آذری بود که کلمه‌ی حیدر بابا اصلاً توی صداش
        # نیست؛ کوئریِ کپشنی فقط آشغال جمع می‌کرد).
        # ۲.۵) وقتی موتورهای تشخیص اسم نمی‌دن، «نتونست» نداریم
        # (دستور پرهام ۲۰۲۶-۱۲-۰۷: باید پیداش کنه، راه دیگه‌ای نداره):
        # خودِ حرف‌های صدا رو با Whisper پیاده می‌کنیم — یه بار با
        # زبانِ خودکار (خط لاتین) و یه بار فارسی (خط فارسی) — و با
        # تکه‌های متمایزِ همون حرف‌ها توی یوتیوب/ساندکلاد/تیک‌تاک/وب
        # می‌گردیم. صداهای میم و دوبله‌های کمدی اسم ندارن ولی حرف دارن.
        # تشخیصِ تک‌موتوره (confident=False) هم کافی نیست: شزام
        # روی ریلز دکتر استاپ فقط بیت پس‌زمینه رو شناخت
        # (daniel.mp3) و لِین متن اصلاً اجرا نشد. حتی تشخیص قطعی
        # هم کافی نیست: موتور ممکنه آهنگ اصلی (عارف) رو قطعی
        # بشناسه ولی صدای ریلز اجرای میم/کاور همون آهنگ باشه؛
        # بدون حرف‌های خود صدا عبارت فارسی و نسخه‌ی «میم» ساخته
        # نمی‌شه. پس لِین متن همیشه اجرا می‌شه.
        await _status(
            "🎧 دارم حرف‌های خودِ صدا رو هم پیاده می‌کنم تا "
            "اگه اجرای میم/کاور بود از روی خودِ حرفاش پیداش کنم...")
        # فارسی اول: کوئری میم/کاور از همین ساخته می‌شه و نباید
        # زیر سقف جستجو دفن بشه (تست زنده‌ی ۲۰۲۶-۱۲-۱۳: کوئری
        # تشخیص بیت اول بود و هیچ کوئری فارسی‌ای اجرا نشد).
        _fa_qs, _auto_qs = [], []
        for _lang in ("fa", None):
            try:
                _segs = await _groq_transcribe(
                    audio_path, language=_lang,
                    prompt=("متن آهنگ فارسی، خواننده می‌خواند:"
                            if _lang == "fa" else None))
            except Exception as _e:
                print(f"[fullaudio] رونویسی {_lang} خطا: "
                      f"{type(_e).__name__}: {_e}", flush=True)
                _segs = None
            _txt = " ".join(
                (s.get("text") or "") for s in (_segs or [])).strip()
            print(f"[fullaudio] رونویسی lang={_lang} "
                  f"text={_txt[:160]!r}", flush=True)
            (_fa_qs if _lang == "fa" else _auto_qs).extend(
                _fullaudio_transcript_queries(_txt))
        if not _fa_qs:
            # Whisper روی صدای خام فقط «موسیقی» گفت (تست زنده‌ی
            # ۲۰۲۶-۱۲-۱۳)؛ صدا رو کند و باند صدای انسان رو جدا
            # می‌کنیم و دوباره می‌خونیم — محلی همین کار متن
            # آهنگ رو درآورد.
            # چند نسخه‌ی پردازش‌شده پشت سر هم: Whisper روی یکی
            # ممکنه فقط «موسیقی» بگه یا پرامپت رو تکرار کنه
            # (تست زنده‌ی ۲۰۲۶-۱۲-۱۳ هر دو دیده شد)؛ اولی که
            # متن واقعی داد برنده‌ست.
            for _vi, (_vf, _vp) in enumerate((
                    ("atempo=0.85,highpass=f=250,lowpass=f=3800,"
                     "loudnorm", "متن آهنگ فارسی، خواننده می‌خواند:"),
                    ("highpass=f=250,lowpass=f=3800,loudnorm",
                     "متن آهنگ فارسی، خواننده می‌خواند:"),
                    ("pan=mono|c0=0.5*c0+0.5*c1,highpass=f=250,"
                     "lowpass=f=3800,loudnorm",
                     "متن آهنگ فارسی، خواننده می‌خواند:"),
                    ("atempo=0.9,highpass=f=200,lowpass=f=4500,"
                     "loudnorm", None),
                    ("atempo=0.8,highpass=f=300,lowpass=f=3400,"
                     "loudnorm", "ترانه‌ی فارسی:"),
                    ("atempo=0.85,highpass=f=250,lowpass=f=3800,"
                     "loudnorm", None))):
                if _fa_qs:
                    break
                try:
                    _proc = audio_path + f".voc{_vi}.mp3"
                    _pr = await asyncio.create_subprocess_exec(
                        "ffmpeg", "-y", "-v", "error", "-i", audio_path,
                        "-af", _vf, _proc,
                        stdout=asyncio.subprocess.DEVNULL,
                        stderr=asyncio.subprocess.DEVNULL)
                    await asyncio.wait_for(_pr.wait(), timeout=120)
                    if not (os.path.exists(_proc)
                            and os.path.getsize(_proc) > 1000):
                        continue
                    _segs = await _groq_transcribe(
                        _proc, language="fa", prompt=_vp)
                    _txt = " ".join(
                        (s.get("text") or "")
                        for s in (_segs or [])).strip()
                    print(f"[fullaudio] رونویسی صدای پردازش‌شده "
                          f"v{_vi} text={_txt[:160]!r}", flush=True)
                    if "موسیقی" in _txt or "خواننده" in _txt:
                        continue
                    _fa_qs.extend(_fullaudio_transcript_queries(_txt))
                except Exception as _e:
                    print(f"[fullaudio] رونویسی پردازش‌شده خطا: "
                          f"{type(_e).__name__}: {_e}", flush=True)
        if not _fa_qs:
            # موتور دوم و سوم: OpenRouter، بعد Gemini مستقیم.
            _otxt = await _openrouter_transcribe(audio_path)
            _fa_qs.extend(_fullaudio_transcript_queries(_otxt))
        if not _fa_qs:
            _gtxt = await _gemini_transcribe(audio_path)
            _fa_qs.extend(_fullaudio_transcript_queries(_gtxt))
        # ترتیب: اولین تکه‌ی فارسی (+میم/کاورش) اول، بعد اسم
        # تشخیصی، بعد بقیه‌ی تکه‌ها — همه داخل سقف جستجو.
        queries = []
        def _addq(q):
            q = (q or "").strip()
            if q and q not in queries:
                queries.append(q)
        if _fa_qs:
            _addq(_fa_qs[0])
        _addq(search_query)
        for _q in _fa_qs[1:]:
            _addq(_q)
        for _q in _auto_qs:
            _addq(_q)
        _addq(_emb_q)
        _addq(_meta_q)
        print(f"[fullaudio] کوئری‌ها: {queries!r}", flush=True)
        if not queries:
            try:
                await wait_msg.delete()
            except Exception:
                pass
            SESS.setdefault(chat_id, {})["awaiting_song_query"] = "igms"
            await ctx.bot.send_message(
                chat_id,
                "🎵 از هیچ‌کدوم از موتورهای تشخیص نتونستم اسم این صدا رو پیدا کنم، پس چیزی برای جستجو ندارم.\n\n"
                "اگه یه تکه از شعرش رو یادته بفرست تا از روی اون پیداش کنم 🔍")
            return False

        # عبارت‌های میم/کاور برای صداهای میم و کاور هوش‌مصنوعی
        queries = _fullaudio_expand_queries(queries)

        # ۳) جستجوی کاندیدا — یوتیوب + ساندکلاد + وب
        entries = await _fullaudio_search_all(queries)
        if not entries:
            await _status("❌ توی یوتیوب و ساندکلاد و وب هیچ نسخه‌ای از این صدا پیدا نشد.")
            return False

        # ۴) وریفای کاندیداها با کروما + انتخاب طولانی‌ترینِ دقیق
        await _status(f"🔎 {len(entries)} کاندیدا پیدا شد — دارم تک‌تک با صدای ریلز مقایسه می‌کنم...")
        vref = _SONG_VERIFY_SRC.get(url)
        best = await _fullaudio_pick_best(entries, vref)
        if not best:
            try:
                await wait_msg.delete()
            except Exception:
                pass
            SESS.setdefault(chat_id, {})["url"] = url
            await _send_mismatch_list(update, ctx, chat_id, entries[:5],
                                      "igms", "_ig_music_results")
            return False
        chosen, sim = best
        _cd = chosen.get("duration")
        _cds = f"{int(_cd) // 60}:{int(_cd) % 60:02d}" if _cd else "؟"
        await _status(f"✅ نسخه‌ی کامل پیدا شد ({_cds}، تطابق {sim:.2f}) — دارم می‌فرستم...")

        # ۵) ارسال نسخه‌ی کامل با گیت نهایی وریفای روی فایل واقعی
        job = await make_song_download_job(
            chosen, artist=audd_artist, title=audd_title, prefetch_lyrics=False)
        job["auto_picked"] = True
        _vref2 = _SONG_VERIFY_SRC.pop(url, None)
        if _vref2:
            job["verify_ref"] = _vref2
        _attach_genesis_retry(job, url)
        try:
            await wait_msg.delete()
        except Exception:
            pass
        result = await run_single_job(update, ctx, job, quiet_fail=True)
        if result == "__mismatch__":
            SESS.setdefault(chat_id, {})["url"] = url
            await _send_mismatch_list(update, ctx, chat_id, entries[:5],
                                      "igms", "_ig_music_results")
            return False
        if result:
            await send_spotify_link_if_available(chat_id, ctx, search_query, artist=audd_artist, title=audd_title)
            return True
        await ctx.bot.send_message(
            chat_id,
            "❌ دانلود نسخه‌ی کامل ناموفق بود — چند لحظه دیگه دوباره دکمه رو بزن.")
        return False
    finally:
        _FULLAUDIO_BUSY.pop(key, None)
        try:
            if audio_path and os.path.exists(audio_path):
                os.remove(audio_path)
        except Exception:
            pass


def _job_size_bytes(job):
    """حجم تقریبی جاب از info."""
    inf = job.get("inf") or {}
    return int(inf.get("filesize") or inf.get("filesize_approx") or 0)


async def run_single_job(update, ctx, job, queue_info=None, quiet_fail=False):
    """
    queue_info (اختیاری): {"idx": 1, "total": 5, "remaining_bytes": 123}
    برای نمایش زمان کل باقی‌ماندهٔ صف روی نوار پیشرفت.
    """
    chat_id = update.effective_chat.id
    # جاب معوق استخراج آهنگ اینستا (از صف چندلینک)
    if job.get("ig_extract_song"):
        await execute_ig_song_extract(update, ctx, job.get("url"), job.get("inf") or {}, start_at=job.get("song_start"))
        return None
    if job.get("ig_full_audio"):
        await execute_ig_full_audio(update, ctx, job.get("url"), job.get("inf") or {})
        return None
    url = job["url"]
    # لاین سریع (مکانیزم جنسیس): اطلاعات کامل آهنگ هم‌زمان با دانلود گرفته می‌شه
    # و آهنگی که قبلاً ارسال شده با file_id تلگرام درجا میاد — بدون دانلود و آپلود.
    if job.get("is_audio") and (job.get("tag_title") or job.get("tag_artist")) and not job.get("verify_ref"):
        try:
            _wd0 = (job.get("inf") or {}).get("duration")
            _base0 = None
            _m0 = re.search(
                r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)"
                r"([A-Za-z0-9_-]{11})", job.get("url") or "")
            if _m0:
                _base0 = {"sid": f"yt:{_m0.group(1)}"}
            job["_fullinfo_fut"] = asyncio.ensure_future(asyncio.to_thread(
                _music.fetch_full_info, job.get("tag_title") or "",
                job.get("tag_artist") or "", _base0, int(_wd0) if _wd0 else None))
        except Exception:
            pass
        # کیفیت درخواستی برای لاین سریع: ذخیره‌شده یا پیش‌فرض — کشی که
        # کیفیتش از این کمتره (مثلاً ۱۹۲ برای درخواست ۳۲۰) استفاده نمی‌شه.
        _req_q = None
        try:
            _uid0 = update.effective_user.id if update.effective_user else None
            _req_q = _music.get_user_quality(_uid0) if _uid0 else None
        except Exception:
            _req_q = None
        _req_q = _req_q or _music.DEFAULT_QUALITY
        _fid_ent = _song_fid_get(job, _req_q)
        if not _fid_ent and queue_info is None and not job.get("no_genesis_harvest"):
            _hfid = await _harvest_from_genesis(job)
            if _hfid:
                # کیفیت فایل جنسیس نامعلومه — مثل پیش‌فرض (۱۹۲) حساب می‌شه؛
                # برای درخواست بالاتر (۳۲۰) کش جنسیس استفاده نمی‌شه.
                if int(_req_q) <= int(_music.DEFAULT_QUALITY):
                    _fid_ent = {"file_id": _hfid, "src": "genesis",
                                "duration": (job.get("inf") or {}).get("duration")}
        if _fid_ent:
            try:
                _exact = _fid_ent.get("src") == "genesis"
                sent_msg = await ctx.bot.send_audio(
                    chat_id, audio=_fid_ent["file_id"],
                    caption=job.get("caption") or f"🎵 {job.get('tag_title') or ''}",
                    title=None if _exact else (job.get("tag_title") or None),
                    performer=None if _exact else (job.get("tag_artist") or None),
                    reply_markup=job.get("extra_markup"),
                    read_timeout=600, write_timeout=600)
                job["file_id"] = _fid_ent["file_id"]
                _note_audio_name(job.get("extra_markup"), sent_msg)
                print(f"[fastlane] ارسال با file_id کش: {job.get('tag_title')!r}", flush=True)
                try:
                    _full = await job["_fullinfo_fut"]
                except Exception:
                    _full = None
                if _full:
                    job["full_info"] = _full
                    try:
                        await ctx.bot.edit_message_caption(
                            chat_id=chat_id,
                            message_id=sent_msg.message_id,
                            caption=_music.build_caption(_full, _req_q))
                    except Exception as e:
                        print(f"[fastlane] ویرایش کپشن ناموفق: {e}", flush=True)
                    try:
                        _fm = []
                        if _fid_ent.get("duration"):
                            _fm.append(_music.fmt_duration(int(_fid_ent["duration"])))
                        for _p in _music.chunk(_music.build_dossier(_full, _fm), 4000):
                            await ctx.bot.send_message(chat_id, _p)
                    except Exception as e:
                        print(f"[fastlane] ارسال پرونده ناموفق: {e}", flush=True)
                await _mirror_to_owner(
                    ctx, chat_id, "audio", _fid_ent["file_id"],
                    url=job.get("url"), quality=f"{_req_q} kbps")
                return sent_msg
            except Exception as e:
                print(f"[fastlane] file_id ناموفق ({type(e).__name__}) → مسیر عادی", flush=True)
    cancel_event = asyncio.Event()
    job["_cancel_id"] = f"{chat_id}:{id(job)}"
    CANCEL_EVENTS[job["_cancel_id"]] = cancel_event
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ cancel", callback_data=f"cancel:{job['_cancel_id']}")]])
    q_hdr = ""
    if queue_info and queue_info.get("total", 0) > 1:
        q_hdr = f"📋 {queue_info['idx']}/{queue_info['total']}\n"
    prog_msg = await ctx.bot.send_message(chat_id, f"{q_hdr}⬇️ 0.0%", reply_markup=kb)

    # انتخاب کیفیت صدا برای همه‌ی مسیرهای دانلود آهنگ (دستور پرهام
    # ۲۰۲۶-۱۲-۰۵): دانلودِ دستی همیشه اول از کاربر می‌پرسه (128/192/320) —
    # کیفیت ذخیره‌شده فقط فال‌بکِ بی‌پاسخی و مسیرهای خودکاره، نه جای سؤال.
    # آهنگی که بات خودش پیدا کرده (ریلز) و صف/بچ سؤال نمی‌پرسن (سرعت).
    if job.get("is_audio") and not job.get("audio_quality"):
        _uid = update.effective_user.id if update.effective_user else None
        _saved_q = None
        try:
            _saved_q = _music.get_user_quality(_uid) if _uid else None
        except Exception:
            _saved_q = None
        if job.get("auto_picked"):
            # آهنگی که بات خودش پیدا کرده (مثلاً از ریلز) نباید پشت سؤال
            # کیفیت وایسه — سرعت مهم‌تره؛ دکمه‌ی «کیفیت دیگه» زیر آهنگ هست.
            job["audio_quality"] = _saved_q or _music.DEFAULT_QUALITY
        elif queue_info is not None or (SESS.get(chat_id) or {}).get("mode") == "batch":
            job["audio_quality"] = _saved_q or _music.DEFAULT_QUALITY
        else:
            import uuid as _uuid
            _hk = _uuid.uuid4().hex[:8]
            _fut = asyncio.get_event_loop().create_future()
            _PENDING_HQ[_hk] = _fut
            _PENDING_HQ_CHAT[_hk] = chat_id
            try:
                _hq_rows = [list(r) for r in
                            _music.quality_keyboard("hq", _hk).inline_keyboard]
                _hq_rows.append([InlineKeyboardButton(
                    "❌ لغو", callback_data=f"cancel:{job['_cancel_id']}")])
                await prog_msg.edit_text(
                    "🎧 کیفیت دانلود آهنگ رو انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(_hq_rows))
                job["audio_quality"] = await asyncio.wait_for(_fut, timeout=45)
            except Exception:
                job["audio_quality"] = _saved_q or _music.DEFAULT_QUALITY
            finally:
                _PENDING_HQ.pop(_hk, None)
                _PENDING_HQ_CHAT.pop(_hk, None)
            if cancel_event.is_set():
                try:
                    await prog_msg.edit_text("🚫 دانلود لغو شد.")
                except Exception:
                    pass
                CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
                return "__cancelled__"
            try:
                await prog_msg.edit_text(f"{q_hdr}⬇️ 0.0%", reply_markup=kb)
            except Exception:
                pass

    # فقط زیرنویس: کاربر فقط فایل زیرنویس رو تیک زده — ویدیو دانلود نمی‌شه،
    # فقط ترک زیرنویس گرفته/ترجمه و همون فایل تنها فرستاده می‌شه.
    if job.get("subs_only"):
        try:
            await prog_msg.edit_text("📄 گرفتن زیرنویس...")
            sub_path = await asyncio.to_thread(
                dl.download_subtitles_only, url, job.get("sub_lang"))
            if sub_path and job.get("translate_fa"):
                try:
                    await prog_msg.edit_text("🌐 ترجمه زیرنویس به فارسی...")
                except Exception:
                    pass
                fa_sub = await asyncio.to_thread(translate_sub_file_to_fa, sub_path)
                if fa_sub:
                    sub_path = fa_sub
                else:
                    print("[subs-only] ترجمه ناموفق — فایل انگلیسی فرستاده نمی‌شه", flush=True)
                    sub_path = None
            if sub_path and os.path.exists(sub_path):
                try:
                    with open(sub_path, "rb") as sf:
                        _sent_sub = await ctx.bot.send_document(
                            chat_id, document=sf,
                            caption="📄 زیرنویس — تو پلیر روشن/خاموشش کن",
                            filename=os.path.basename(sub_path) if sub_path.endswith(".srt") else "subs_fa.srt",
                        )
                    if _sent_sub is not None and getattr(_sent_sub, "document", None):
                        await _mirror_to_owner(
                            ctx, chat_id, "document", _sent_sub.document.file_id,
                            url=url, title="زیرنویس")
                    try:
                        await prog_msg.edit_text("✅ زیرنویس آماده شد")
                    except Exception:
                        pass
                except Exception as e:
                    print(f"[subs-only] ارسال ناموفق: {e}", flush=True)
                    try:
                        await prog_msg.edit_text(f"❌ ارسال زیرنویس ناموفق بود: {e}")
                    except Exception:
                        pass
            else:
                try:
                    await prog_msg.edit_text(
                        "⚠️ زیرنویس فارسیِ این ویدیو آماده نشد (یا زیرنویس نداشت یا ترجمه‌ش نشد).")
                except Exception:
                    pass
        finally:
            CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
        return None

    state = {"done": False, "downloaded": 0, "total": 0, "speed": 0, "eta": 0}

    def _eta_str(sec):
        if not sec or sec < 0:
            return "—"
        sec = int(sec)
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"

    async def progress_edit():
        last = ""
        while not state["done"]:
            await asyncio.sleep(1)
            if state["done"]:
                break
            mb = state["downloaded"] / 1048576
            speed = state["speed"] or 0
            spd = f" | {_fmt_speed(speed)}" if speed else ""
            # ETA این فایل از سرعت واقعی yt-dlp
            file_eta = state["eta"] or 0
            if not file_eta and speed and state["total"]:
                left = max(0, state["total"] - state["downloaded"])
                file_eta = left / speed if speed else 0
            eta_file = _eta_str(file_eta) if (state["total"] or file_eta) else "—"

            # ETA کل صف با همون سرعت لحظه‌ای
            eta_queue_txt = ""
            if speed and speed > 1024:
                rem_cur = max(0, (state["total"] or 0) - (state["downloaded"] or 0))
                if not state["total"]:
                    rem_cur = max(0, _job_size_bytes(job) - (state["downloaded"] or 0))
                if queue_info and queue_info.get("total", 0) > 1:
                    rem_rest = int(queue_info.get("remaining_bytes") or 0)
                    # اگه حجم بقیه صفره، از حجم این فایل × تعداد باقی تخمین بزن
                    if rem_rest <= 0:
                        per = state["total"] or _job_size_bytes(job) or 0
                        rem_rest = per * int(queue_info.get("remaining_jobs") or 0)
                    eta_q = (rem_cur + rem_rest) / speed
                    eta_queue_txt = (
                        f"\n⏱ این فایل: {eta_file}"
                        f" | کل صف: {_eta_str(eta_q)}"
                        f" ({queue_info['idx']}/{queue_info['total']})"
                    )
                else:
                    eta_queue_txt = f"\n⏱ باقی: {eta_file}"

            est_total = _job_size_bytes(job)
            if state.get("pct") is not None:
                pct = state["pct"]
            elif state["total"]:
                pct = state["downloaded"] / state["total"] * 100
            elif est_total:
                pct = state["downloaded"] / est_total * 100
            else:
                pct = 0
            filled = int(min(pct, 100) / 5)
            bar = "▓" * filled + "░" * (20 - filled)
            tmb = (state["total"] or est_total) / 1048576
            hdr = ""
            if queue_info and queue_info.get("total", 0) > 1:
                hdr = f"📋 {queue_info['idx']}/{queue_info['total']}  "
            size_txt = f"({mb:.1f}/{tmb:.1f} MB)" if tmb else f"({mb:.1f} MB)"
            txt = f"{hdr}⬇️ {bar} {pct:.1f}%\n{size_txt}{spd}{eta_queue_txt}"
            if txt != last:
                last = txt
                try:
                    await prog_msg.edit_text(txt, reply_markup=kb)
                except Exception:
                    pass
        try:
            await prog_msg.edit_text(
                f"{q_hdr}⬇️ {'▓' * 20} ۱۰۰.۰٪\nدر حال پردازش/ادغام فایل…", reply_markup=kb)
        except Exception:
            pass

    def ydl_hook(d):
        if cancel_event.is_set():
            raise Exception("__cancel__")
        if d.get("status") == "downloading":
            state["downloaded"] = d.get("downloaded_bytes", 0)
            state["total"] = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            state["speed"] = d.get("speed") or 0
            state["eta"] = d.get("eta") or 0
            pc = d.get("_percent")
            if pc is not None:
                try:
                    if isinstance(pc, str) and pc.endswith("%"):
                        state["pct"] = float(pc[:-1])
                    elif isinstance(pc, (int, float)):
                        state["pct"] = float(pc)
                except Exception:
                    pass


    # ارتفاعی که کاربر از منو انتخاب کرده (format_id → height از همون inf
    # منو): دانلودر بعد از دانلود با ffprobe چک می‌کنه و اگه کمتر بود،
    # فایل رو دور می‌ریزه و کلاینت بعدی رو امتحان می‌کنه — به‌جای اینکه
    # بی‌سروصدا ۱۰۸۰ تحویل بده. (گزارش پرهام ۲۰۲۶-۱۱-۳۰)
    _req_h = None
    _fmt = job.get("fmt")
    if _fmt and str(_fmt).isdigit():
        for _f in ((job.get("inf") or {}).get("formats") or []):
            if str(_f.get("format_id")) == str(_fmt) and _f.get("height"):
                _req_h = int(_f["height"])
                break

    # ── دانلود تکه‌ای برای فایل‌های بزرگ‌تر از سقف دیسک (ریلوی ~۵۰۰MB):
    # هر تکه جدا دانلود، ارسال و بلافاصله پاک می‌شه؛ دیسک هیچ‌وقت
    # بیشتر از یه تکه رو نگه نمی‌داره. (ایده‌ی خود پرهام، ۲۰۲۶-۱۱-۲۸)
    _chunked = False
    if (not job.get("is_audio") and not job.get("section")
            and not job.get("burn_subs") and not job.get("translate_fa")
            and not job.get("compress") and not job.get("sub_lang")):
        try:
            _est = _job_size_bytes(job)
            _dur = float((job.get("inf") or {}).get("duration") or 0)
            if _est > 0 and _dur > 0:
                import shutil as _sh0
                _dldir0 = getattr(dl, "DOWNLOAD_DIR", None) or getattr(cfg, "DOWNLOAD_DIR", ".")
                _free0 = _sh0.disk_usage(_dldir0).free
                # بودجه‌ی یه تکه: فضای خالیِ واقعیِ والیوم منهای ذخیره‌ی امن،
                # تقسیم بر ۲ (فرگمنت‌ها و خروجیِ ادغام هم‌زمان رو دیسکن).
                _budget0 = max(60 * 1024 * 1024, (_free0 - 60 * 1024 * 1024) // 2)
                if _est > _budget0:
                    _chunked = True
        except Exception:
            _chunked = False
    if _chunked:
        import math, shutil
        _bps = _est / _dur
        _dldir = getattr(dl, "DOWNLOAD_DIR", None) or getattr(cfg, "DOWNLOAD_DIR", ".")

        def _part_budget():
            # قبل از هر تکه، فضای خالیِ همون لحظه دوباره اندازه گرفته می‌شه.
            try:
                _free = shutil.disk_usage(_dldir).free
            except Exception:
                _free = 0
            return max(60 * 1024 * 1024, (_free - 60 * 1024 * 1024) // 2)

        _n = max(2, math.ceil(_est / max(1, _part_budget())))
        _title = ((job.get("inf") or {}).get("title") or "ویدیو")[:70]
        _sent = 0
        _t = 0.0
        try:
            while _t < _dur - 0.5:
                if cancel_event.is_set():
                    await prog_msg.edit_text("🚫 دانلود لغو شد.")
                    CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
                    return "__cancelled__"
                _i = _sent
                _sec_len = _part_budget() / _bps
                if _sec_len < 30:
                    _sec_len = 30.0
                _s = _t
                _e = min(_dur, _t + _sec_len)
                try:
                    await prog_msg.edit_text(
                        f"{q_hdr}📦 قسمت {_i + 1} از {_n} — در حال دانلود…",
                        reply_markup=kb)
                except Exception:
                    pass
                _pp = await asyncio.to_thread(
                    dl.download, url, job.get("fmt"), is_audio=False,
                    progress_hook=ydl_hook, section=(_s, _e), exact_cut=False,
                    requested_height=_req_h)
                if not _pp or not os.path.exists(_pp):
                    raise RuntimeError("خروجی دانلود این تکه خالی بود")
                try:
                    await prog_msg.edit_text(
                        f"{q_hdr}📦 قسمت {_i + 1} از {_n} — در حال ارسال…",
                        reply_markup=kb)
                except Exception:
                    pass
                await send_file_smart(
                    ctx.bot, chat_id, _pp,
                    caption=f"📦 قسمت {_i + 1} از {_n} — {_title}")
                cleanup_path(_pp)
                _sent += 1
                _t = _e
            try:
                await prog_msg.edit_text(
                    f"✅ همه‌ی {_sent} قسمت ارسال شد — {_title}")
            except Exception:
                pass
            CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
            return None
        except Exception as e:
            if str(e) == "__cancel__":
                try:
                    await prog_msg.edit_text("🚫 دانلود لغو شد.")
                except Exception:
                    pass
                CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
                return "__cancelled__"
            try:
                await prog_msg.edit_text(
                    f"❌ دانلود تکه‌ای در قسمت {_sent + 1} از {_n} ناموفق بود: {e}")
            except Exception:
                pass
            CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
            return None

    # دانلود مستقیم — ری‌ترای توی downloader.py هندل میشه (با continuedl)
    path = None
    state["downloaded"] = 0
    state["total"] = 0
    state["done"] = False
    task = asyncio.create_task(progress_edit())
    t0 = time.time() - 2
    try:
        path = await asyncio.to_thread(
            dl.download, url, job.get("fmt"), is_audio=job.get("is_audio", False),
            sub_lang=job.get("sub_lang"), progress_hook=ydl_hook,
            section=job.get("section"),
            audio_quality=job.get("audio_quality"),
            requested_height=_req_h,
        )
    except Exception as e:
        if str(e) == "__cancel__":
            state["done"] = True
            try:
                await task
            except Exception:
                pass
            await prog_msg.edit_text("🚫 دانلود لغو شد.")
            CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
            return "__cancelled__"
        state["done"] = True
        await task
        if quiet_fail:
            try:
                await prog_msg.delete()
            except Exception:
                pass
        else:
            await prog_msg.edit_text(f"❌ دانلود ناموفق بود: {e}")
        return
    state["done"] = True
    await task

    if path:
        resolved = _resolve_actual_audio_path(path, since_ts=t0)
        if resolved:
            path = resolved
            dl.scan_gallery(path)
        else:
            # fallback: آخرین فایل تو دایرکتوری دانلود
            dl_dir = getattr(cfg, "DOWNLOAD_DIR", "")
            if dl_dir and os.path.isdir(dl_dir):
                files = sorted(
                    [os.path.join(dl_dir, f) for f in os.listdir(dl_dir)],
                    key=os.path.getmtime, reverse=True
                )
                if files:
                    path = files[0]
                    print(f"[done] fallback to newest file: {path}", flush=True)
        # کاور + اطلاعات ویدیو همیشه فرستاده می‌شه
        th = dl.fetch_thumbnail(job.get("inf") or {})
        # بهینه‌سازی ۶: پیش‌استخراج صدا برای ریلز اینستا (پس‌زمینه)
        # تا موقع زدن «پیدا کردن آهنگ» صدا آماده باشه و دانلود لازم نباشه
        try:
            _rurl = job.get("url") or url
            if _rurl and dl.is_instagram_url(_rurl) and path and os.path.exists(path):
                asyncio.create_task(_reel_audio_preload(_rurl, path))
        except Exception:
            pass
        if th:
            try:
                cap = build_meta_text(job.get("inf") or {}, with_desc=False)
                await ctx.bot.send_photo(chat_id, photo=open(th, "rb"),
                                         caption=cap or "🖼 کاور")
            except Exception:
                pass
        # کپشن کامل جدا از کاور می‌ره: سقف کپشن عکس در تلگرام ۱۰۲۴ کاراکتره،
        # پس داخل کپشن عکس جا نمی‌شه و باید پیام مستقل باشه.
        desc_full = ((job.get("inf") or {}).get("description") or "").strip()
        if desc_full:
            body = f"💬 کپشن:\n{desc_full}"
            while body:
                cut = body.rfind("\n", 0, 3500) if len(body) > 3500 else len(body)
                if cut < 1750:
                    cut = min(3500, len(body))
                part, body = body[:cut], body[cut:].lstrip("\n")
                try:
                    await tg_call(ctx.bot.send_message, chat_id, part)
                except Exception:
                    break

        # زیرنویس فارسی: ترجمه EN→FA (اگه لازم) + burn-in
        if path and not job.get("is_audio") and (job.get("burn_subs") or job.get("translate_fa")):
            folder = os.path.dirname(path) or "."
            base_name = os.path.splitext(os.path.basename(path))[0]
            sub_candidates = []
            for ext in (".srt", ".vtt", ".ass"):
                sub_candidates.extend(glob.glob(os.path.join(folder, base_name + "*" + ext)))
            # فقط فایل‌های تازه همین ویدیو
            sub_candidates = sorted(set(sub_candidates), key=os.path.getmtime, reverse=True)
            sub_file = sub_candidates[0] if sub_candidates else None
            if job.get("translate_fa") and sub_file:
                try:
                    await prog_msg.edit_text("🌐 ترجمه زیرنویس به فارسی...")
                except Exception:
                    pass
                fa_sub = await asyncio.to_thread(translate_sub_file_to_fa, sub_file)
                if fa_sub:
                    sub_file = fa_sub
                else:
                    # ترجمه نشد — فایل انگلیسی رو به اسم زیرنویس فارسی نمی‌فرستیم
                    print("[sub-tr] ترجمه ناموفق — زیرنویس کنار می‌ره", flush=True)
                    sub_file = None
            if job.get("burn_subs") and sub_file:
                try:
                    await prog_msg.edit_text("🔥 چسباندن زیرنویس فارسی روی ویدیو...")
                except Exception:
                    pass
                burned = await burn_subtitle_ffmpeg(path, sub_file)
                if burned:
                    path = burned
                    dl.scan_gallery(path)
                else:
                    print("[burn-sub] ffmpeg ناموفق", flush=True)
            # زیرنویس نرم = فایل جدا تا هر وقت خواستی روشنش کنی
            if job.get("soft_subs") and sub_file and os.path.exists(sub_file):
                try:
                    await prog_msg.edit_text("📄 ارسال فایل زیرنویس جدا (.srt)...")
                except Exception:
                    pass
                try:
                    with open(sub_file, "rb") as sf:
                        await ctx.bot.send_document(
                            chat_id, document=sf,
                            caption="📄 زیرنویس — تو پلیر روشن/خاموشش کن",
                            filename=os.path.basename(sub_file) if sub_file.endswith(".srt") else "subs_fa.srt",
                        )
                except Exception as e:
                    print(f"[soft-sub] send failed: {e}", flush=True)
            elif not sub_file and (job.get("burn_subs") or job.get("soft_subs")):
                print("[sub] فایل زیرنویس کنار ویدیو پیدا نشد", flush=True)
                try:
                    await ctx.bot.send_message(
                        chat_id,
                        "⚠️ زیرنویس فارسیِ این ویدیو آماده نشد (یا زیرنویس نداشت یا ترجمه‌ش نشد) — ویدیو بدون زیرنویس میاد.",
                    )
                except Exception:
                    pass

        # فشرده‌سازی هوشمند
        if path and job.get("compress") and not job.get("is_audio"):
            try:
                await prog_msg.edit_text("🗜 فشرده‌سازی هوشمند...")
            except Exception:
                pass
            base, _ext = os.path.splitext(path)
            out_c = base + "_cmp.mp4"
            try:
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-i", path,
                    "-vf", "scale=-2:720",
                    "-c:v", "libx264", "-crf", "28", "-preset", "fast",
                    "-c:a", "aac", "-b:a", "128k",
                    out_c,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
                if os.path.exists(out_c) and os.path.getsize(out_c) > 1000:
                    path = out_c
                    dl.scan_gallery(path)
            except Exception as e:
                print(f"[compress] {e}", flush=True)

        # تگ‌گذاری خودکار ID3 (اسم/خواننده/کاور) برای فایل‌های صوتی آهنگ
        if path and job.get("is_audio"):
            # اگه اسم/خواننده روی جاب نیست، از عنوان ویدیو یا اسم فایل درش بیار
            # تا اطلاعات کامل (پرونده) برای هر آهنگی بیاد، نه فقط بعضی مسیرها.
            if not job.get("tag_title"):
                _raw = str((job.get("inf") or {}).get("title")
                           or os.path.splitext(os.path.basename(path))[0])
                _dt2, _da2 = _raw, ""
                for _sep in (" – ", " — ", " - ", " | "):
                    if _sep in _raw:
                        _da2, _dt2 = (x.strip() for x in _raw.split(_sep, 1))
                        break
                if _dt2:
                    job["tag_title"] = _dt2
                if _da2 and not job.get("tag_artist"):
                    job["tag_artist"] = _da2
            try:
                await tag_mp3_file(
                    path,
                    title=job.get("tag_title"),
                    artist=job.get("tag_artist"),
                    album=job.get("tag_album"),
                    cover_url=job.get("tag_cover_url"),
                )
            except Exception as e:
                print(f"[tag] تگ‌گذاری ID3 ناموفق: {e}", flush=True)
            # اطلاعات کامل آهنگ (دیزر/آیتونز/موزیک‌برینز) + تگ‌های اضافهٔ ID3
            try:
                _fut = job.get("_fullinfo_fut")
                if _fut is not None:
                    try:
                        _full = await _fut
                    except Exception:
                        _full = None
                else:
                    _wd = (job.get("inf") or {}).get("duration")
                    _base1 = None
                    _m1 = re.search(
                        r"(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)"
                        r"([A-Za-z0-9_-]{11})", url or "")
                    if _m1:
                        _base1 = {"sid": f"yt:{_m1.group(1)}"}
                    _full = await asyncio.to_thread(
                        _music.fetch_full_info,
                        job.get("tag_title") or "",
                        job.get("tag_artist") or "",
                        _base1,
                        int(_wd) if _wd else None,
                    )
                if _full:
                    job["full_info"] = _full
                    await asyncio.to_thread(_music.apply_full_tags, path, _full)
                    # کپشن کامل روی خود آهنگ — دقیقاً مثل خروجی اسپاتیفای
                    # (همیشه بازنویسی کن: جاب از اول یه کپشن حداقلی «🎵 خواننده — آهنگ»
                    # داره و شرط «اگه کپشن خالی بود» جلوی ساخته‌شدن کپشن کامل رو می‌گرفت)
                    try:
                        if _full.get("artist") and _full.get("title"):
                            job["caption"] = _music.build_caption(
                                _full,
                                job.get("audio_quality") or _music.DEFAULT_QUALITY)
                    except Exception:
                        pass
            except Exception as e:
                print(f"[fullinfo] ناموفق: {e}", flush=True)
            # کپشن حداقلی تضمینی: حتی اگه اطلاعات کامل پیدا نشد، اسم + کیفیت
            # روی خود آهنگ باشه — مثل خروجی اسپاتیفای.
            if job.get("tag_title") and "🎧" not in (job.get("caption") or ""):
                _ca = job.get("tag_artist")
                job["caption"] = (
                    f"🎵 {(_ca + ' – ') if _ca else ''}{job['tag_title']}\n"
                    f"🎧 کیفیت: {job.get('audio_quality') or _music.DEFAULT_QUALITY}kbps")
            try:
                save_found_song({
                    "title": job.get("tag_title"),
                    "artist": job.get("tag_artist"),
                    "path": path,
                    "url": url,
                })
            except Exception:
                pass

        # توقف موقت صف (لغو هم این حلقه رو می‌شکنه)
        while QUEUE_PAUSED or str(chat_id) in _QUEUE_PAUSED_CHATS:
            if cancel_event.is_set():
                try:
                    await prog_msg.edit_text("🚫 دانلود لغو شد.")
                except Exception:
                    pass
                CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
                return "__cancelled__"
            try:
                await prog_msg.edit_text("⏸ صف متوقف است — دکمه «ادامه صف» را بزن")
            except Exception:
                pass
            await asyncio.sleep(2)
        if cancel_event.is_set():
            try:
                await prog_msg.edit_text("🚫 دانلود لغو شد.")
            except Exception:
                pass
            CANCEL_EVENTS.pop(job.get("_cancel_id"), None)
            return "__cancelled__"

        sz = os.path.getsize(path) if path and os.path.exists(path) else 0
        mb = sz / (1024 * 1024)
        title = ((job.get("inf") or {}).get("title") or "بدون عنوان")[:80]
        try:
            save_history_entry({
                "title": title,
                "url": url,
                "path": path,
                "size_mb": round(mb, 2),
                "is_audio": bool(job.get("is_audio")),
                "fmt": job.get("fmt"),
                "media_id": media_id_from_url(url, job.get("inf")),
                "ts": _now_tehran().isoformat(),
            })
        except Exception as e:
            print(f"[history] save failed: {e}", flush=True)
        # حالت سرور محلی Bot API (پیش‌فرض روی ریلوی): فایل با مسیر فرستاده
        # می‌شه و اسمش از روی اسم فایل روی دیسک برداشته می‌شه — پس برای
        # آهنگ، خود فایل رو همین‌جا روی دیسک با اسم پاکیزه بازنام می‌کنیم
        # تا آدیو دقیقاً هم‌نام فایل LRC برسه (دستور پرهام ۲۰۲۶-۱۲-۰۶).
        if job.get("is_audio") and path and os.path.exists(path):
            try:
                _clean_bn = _music.safe_file_name(os.path.basename(path))
                if _clean_bn and _clean_bn != os.path.basename(path):
                    _np = os.path.join(os.path.dirname(path), _clean_bn)
                    if os.path.exists(_np):
                        os.remove(_np)
                    os.replace(path, _np)
                    path = _np
                    if "path" in job:
                        job["path"] = _np
            except Exception:
                pass
        # کاتالوگ اینستا برای ساخت لینک موقت (ریلز + آهنگ استخراج‌شده)
        # نکته: این بلاک قبلاً تو try/except نبود — اگه یه خط وسطش (مثلاً
        # media_id_from_url) خطا می‌داد، کل ذخیره‌سازی کاتالوگ بی‌صدا از دست
        # می‌رفت و تو «قسمت لینک» اون فایل اصلاً دیده نمی‌شد
        try:
            is_ig = bool(job.get("ig_kind")) or bool(url and dl.is_reel_url(url))
            if path and os.path.exists(path) and is_ig:
                kind = job.get("ig_kind") or ("song" if job.get("is_audio") else "reel")
                save_ig_catalog_entry({
                    "path": path,
                    "title": title,
                    "kind": kind,
                    "url": url,
                    "media_id": media_id_from_url(url, job.get("inf")),
                })
                print(f"[ig_catalog] ذخیره شد: kind={kind} title={title[:40]!r}", flush=True)
                # ریلز اینستا همیشه تو چت هم بره
                if kind == "reel" or (url and dl.is_reel_url(url) and not job.get("is_audio")):
                    job["send_to_telegram"] = True
            else:
                print(
                    f"[ig_catalog] رد شد — path={bool(path)} exists={path and os.path.exists(path)} "
                    f"ig_kind={job.get('ig_kind')!r} is_instagram={url and dl.is_instagram_url(url)}",
                    flush=True,
                )
        except Exception as e:
            print(f"[ig_catalog] save failed: {e}", flush=True)

        # شناسه کوتاه برای دکمه‌های باز/فشرده
        file_key = f"{chat_id}:{abs(hash(path)) % 10**8}"
        SESS.setdefault("_files", {})[file_key] = path

        # روی VPS همیشه به تلگرام می‌فرستیم (ذخیره روی گوشی نداریم)
        send_to_tg = True
        if False:
            return

        # ارسال با نوار پیشرفت زمان‌محور (نه read دیسک)
        max_retries = 3
        extra_markup = job.get("extra_markup")
        if job.get("is_audio"):
            extra_markup = _song_full_markup(job, extra_markup)
        sent_msg = None
        kind_label = "آهنگ" if job.get("is_audio") else "فایل"

        # وریفای قبل از ارسال: جاب‌های مسیر «پیدا کردن آهنگ» صدای منبع رو
        # دارن — فایل دانلودشده باهاش مقایسه می‌شه؛ اگه نخوند، فایل
        # اشتباهه و فرستاده نمی‌شه (قانون پرهام: «تا وقتی مطمئن نشده
        # از یه اهنگ نفرسته»). برخلاف نسخه‌ی قبل از برگشت، صدا زننده
        # دیگه لیست «کدومو می‌خوای» نشون نمی‌ده — پیام صادقانه می‌ده.
        if job.get("verify_ref") and job.get("is_audio"):
            _sim = await asyncio.to_thread(
                _chroma_best_sim, job["verify_ref"], path)
            print(f"[verify] sim={_sim:.3f} threshold={_VERIFY_SIM_THRESHOLD} path={path}", flush=True)
            if _sim < _VERIFY_SIM_THRESHOLD:
                print(f"[verify] mismatch sim={_sim:.3f} < {_VERIFY_SIM_THRESHOLD} → skip send", flush=True)
                try:
                    if path and os.path.exists(path):
                        os.remove(path)
                except Exception:
                    pass
                try:
                    if job.get("quiet_mismatch"):
                        # زنجیره‌ی خودکار کاندیداها: پیام «رد شد» برای هر
                        # آپلود نفرست — صدا زننده خودش بی‌صدا می‌ره بعدی
                        # (و تهش جنسیس). پرهام ۲۰۲۶-۱۲-۰۹: این اسپم رو
                        # هیچ‌وقت نخواسته بود.
                        await prog_msg.delete()
                    else:
                        await prog_msg.edit_text("🤔 صدای این فایل با صدای منبع نمی‌خونه — رد شد.")
                except Exception:
                    pass
                return "__mismatch__"

        for attempt in range(max_retries):
            assumed_bps = get_assumed_upload_bps()
            t_start = time.time()
            upload_state = {"done": False, "t0": t_start, "bps": assumed_bps, "sent": 0}

            async def upload_progress_edit():
                last = ""
                while not upload_state["done"]:
                    await asyncio.sleep(1.2)
                    if upload_state["done"]:
                        break
                    elapsed = max(0.1, time.time() - upload_state["t0"])
                    _real = upload_state.get("sent") or 0
                    if _real > 0:
                        bps = _real / elapsed
                        est_sent = min(_real, sz * 0.99)
                    else:
                        bps = upload_state["bps"] or (20 * 1024)
                        est_sent = min(elapsed * bps, sz * 0.97)
                    pct = min(est_sent / max(sz, 1) * 100, 97.0)
                    filled = int(pct / 5)
                    bar = "▓" * filled + "░" * (20 - filled)
                    mb_ = est_sent / 1048576
                    tmb = sz / 1048576
                    remain = max(0, (sz - est_sent) / bps)
                    txt = (
                        f"📤 آپلود {kind_label}\n"
                        f"{bar} {pct:.0f}%\n"
                        f"({mb_:.1f}/{tmb:.1f} MB) | {_fmt_speed(bps)}\n"
                        f"⏱ باقیمانده حدودی: {_fmt_eta(remain)}"
                    )
                    if _real == 0 and elapsed > 120:
                        txt += "\n⚠️ هنوز انتقالی شروع نشده — اگه آپلود گیر کرده باشه خودکار دوباره تلاش می‌کنه"
                    if txt != last:
                        last = txt
                        try:
                            await prog_msg.edit_text(txt)
                        except Exception:
                            pass

            upload_task = asyncio.create_task(upload_progress_edit())
            try:
                print(f"[done] path={path} size={sz} attempt={attempt+1} bps≈{assumed_bps:.0f}", flush=True)
                try:
                    await prog_msg.edit_text(
                        f"📤 شروع آپلود {kind_label} ({sz / 1048576:.1f} MB)\n"
                        f"سرعت تخمینی: {_fmt_speed(assumed_bps)}"
                    )
                except Exception:
                    pass

                audio_caption = job.get("caption") or (
                    f"🎵 {job.get('tag_title')}" if job.get("tag_title") else "✅ دانلود تمام شد"
                )
                # اگر بزرگ‌تر از سقف تلگرام باشد با تقسیم ارسال کن
                # (ابری: ۵۰MB — سرور محلی: ~۱۹۰۰MB، یعنی عملاً یک‌جا)
                if sz > getattr(cfg, "TELEGRAM_MAX_BYTES", 50 * 1024 * 1024) and SPLIT_OK:
                    try:
                        await prog_msg.edit_text(
                            f"📦 فایل بزرگ ({sz/1048576:.1f} MB) — تقسیم و ارسال تکه‌های ~۴۵MB…"
                        )
                    except Exception:
                        pass
                    sent_msg = await send_file_smart(
                        ctx.bot, chat_id, path,
                        caption="✅ دانلود تمام شد",
                        is_audio=bool(job.get("is_audio")),
                        chunk_size=getattr(cfg, "SPLIT_CHUNK_BYTES", 45*1024*1024),
                    )
                    upload_state["done"] = True
                    try:
                        await upload_task
                    except Exception:
                        pass
                    elapsed = max(0.5, time.time() - t_start)
                    real_bps = sz / elapsed
                    save_measured_upload_bps(real_bps)
                    try:
                        await prog_msg.edit_text(
                            f"✅ ارسال چندتکه‌ای تمام شد\n"
                            f"📦 {sz/1048576:.1f} MB\n"
                            f"⚡️ سرعت واقعی آپلود: {_fmt_speed(real_bps)}\n"
                            f"⏱ {int(elapsed)} ثانیه"
                        )
                    except Exception:
                        pass
                    break

                # حالت سرور محلی: فایل رو با مسیر می‌فرستیم تا خود Bot API از دیسک بخونه —
                # رد کردن کل فایل از توی پایتون کانتینر رو وسط ارسال می‌کشت (ری‌استارت بی‌ارور).
                _LOCAL_PATH_SEND = bool(getattr(cfg, "TELEGRAM_LOCAL_API", False))
                # برای آهنگ: فایل رو با اسم پاکیزه می‌فرستیم تا تلگرام عیناً
                # همونو ذخیره کنه و فایل LRC بتونه دقیقاً هم‌نامش ساخته بشه
                # (تلگرام نویسه‌ی تمام‌عرض ｜ رو تو اسم داکیومنت به فاصله
                # تبدیل می‌کنه ولی تو اسم آدیو نه — دستور پرهام ۲۰۲۶-۱۲-۰۶).
                _up_name = _music.safe_file_name(os.path.basename(path)) if job.get("is_audio") else None

                def _mk_pf():
                    _p = _UploadProgressFile(f, sz, on_progress=lambda s: upload_state.__setitem__("sent", s))
                    if _LOCAL_PATH_SEND:
                        return path
                    if _up_name:
                        return InputFile(_p, filename=_up_name)
                    return _p

                with open(path, "rb") as f:
                    pf = _mk_pf()
                    if job.get("is_audio"):
                        try:
                            sent_msg = await ctx.bot.send_audio(
                                chat_id, audio=pf,
                                caption=audio_caption,
                                title=job.get("tag_title") or None,
                                performer=job.get("tag_artist") or None,
                                reply_markup=extra_markup,
                                read_timeout=900, write_timeout=900,
                            )
                        except Exception as ea:
                            print(f"[done] send_audio failed: {ea}", flush=True)
                            f.seek(0)
                            pf = _mk_pf()
                            sent_msg = await ctx.bot.send_document(
                                chat_id, document=pf,
                                caption=audio_caption,
                                reply_markup=extra_markup,
                                read_timeout=900, write_timeout=900,
                            )
                    else:
                        _v_exts = (".mp4", ".mkv", ".mov", ".webm", ".m4v", ".ts", ".avi")
                        if os.path.splitext(path)[1].lower() in _v_exts:
                            try:
                                sent_msg = await ctx.bot.send_video(
                                    chat_id, video=pf,
                                    caption="✅ دانلود تمام شد",
                                    supports_streaming=True,
                                    reply_markup=extra_markup,
                                    read_timeout=900, write_timeout=900,
                                )
                            except Exception as ev:
                                print(f"[done] send_video failed, fallback to document: {ev}", flush=True)
                                f.seek(0)
                                pf = _mk_pf()
                                sent_msg = await ctx.bot.send_document(
                                    chat_id, document=pf,
                                    caption="✅ دانلود تمام شد",
                                    reply_markup=extra_markup,
                                    read_timeout=900, write_timeout=900,
                                )
                        else:
                            sent_msg = await ctx.bot.send_document(
                                chat_id, document=pf,
                                caption="✅ دانلود تمام شد",
                                reply_markup=extra_markup,
                                read_timeout=900, write_timeout=900,
                            )

                elapsed = max(0.5, time.time() - t_start)
                real_bps = sz / elapsed
                save_measured_upload_bps(real_bps)
                upload_state["done"] = True
                try:
                    await upload_task
                except Exception:
                    pass
                try:
                    await prog_msg.edit_text(
                        f"✅ {kind_label} ارسال شد\n"
                        f"📦 {sz / 1048576:.1f} MB\n"
                        f"⚡️ سرعت واقعی آپلود: {_fmt_speed(real_bps)}\n"
                        f"⏱ {int(elapsed)} ثانیه"
                    )
                except Exception:
                    pass
                # مهم: Telegram بعد از اولین آپلود یک file_id پایدار می‌دهد.
                # آن را ذخیره می‌کنیم تا لینک‌های اشتراک بعدی بدون آپلود مجدد ارسال شوند.
                try:
                    sent_file_id = None
                    if sent_msg:
                        if getattr(sent_msg, "audio", None):
                            sent_file_id = sent_msg.audio.file_id
                        elif getattr(sent_msg, "video", None):
                            sent_file_id = sent_msg.video.file_id
                        elif getattr(sent_msg, "document", None):
                            sent_file_id = sent_msg.document.file_id
                    if sent_file_id:
                        job["file_id"] = sent_file_id
                        update_ig_catalog_file_id(path, sent_file_id)
                        if job.get("is_audio"):
                            _song_fid_put(job, sent_file_id)
                        print(f"[telegram-cache] file_id ذخیره شد برای {os.path.basename(path)}", flush=True)
                except Exception as e:
                    print(f"[telegram-cache] ذخیره file_id ناموفق: {e}", flush=True)
                # اسم واقعی فایل آهنگ رو هم ثبت می‌کنیم تا LRC هم‌نام بیاد.
                if job.get("is_audio"):
                    _note_audio_name(extra_markup, sent_msg)
                # میرور برای مالک: هر فایلی که ربات برای هرکی (غیر از خود پرهام)
                # می‌فرسته، کپیِ کاملش (لینک منبع + کیفیت + هویت کاربر) هم به
                # پرهام می‌ره. (دستور پرهام ۲۰۲۶-۱۲-۰۶)
                if sent_file_id:
                    _mkind = "document"
                    if getattr(sent_msg, "video", None):
                        _mkind = "video"
                    elif getattr(sent_msg, "audio", None):
                        _mkind = "audio"
                    _mq = None
                    if _mkind == "video" and _req_h:
                        _mq = f"{_req_h}p"
                    elif _mkind == "audio" and job.get("audio_quality"):
                        _mq = f"{job.get('audio_quality')} kbps"
                    await _mirror_to_owner(ctx, chat_id, _mkind, sent_file_id,
                                           url=url, quality=_mq)
                print(f"[done] sent ok real_bps={real_bps:.0f} elapsed={elapsed:.1f}s", flush=True)
                try:
                    # فایل‌های کاتالوگ اینستا (ریلز/آهنگ) برای «ساخت لینک» نگه داشته
                    # می‌شن — پاک کردنشون بعد ارسال، لیست لینک رو همیشه خالی می‌کرد.
                    _is_ig_keep = bool(job.get("ig_kind")) or bool(
                        url and dl.is_reel_url(url)
                    )
                    if (not _is_ig_keep) and getattr(cfg, "DELETE_AFTER_SEND", True) and path and os.path.isfile(path):
                        cleanup_path(path)
                        print(f"[cleanup] حذف فایل لوکال: {path}", flush=True)
                    elif _is_ig_keep:
                        print(f"[cleanup] نگه داشته شد برای لینک: {path}", flush=True)
                except Exception as _ce:
                    print(f"[cleanup] {_ce}", flush=True)
                try:
                    log_download_stat(chat_id, url, "audio" if job.get("is_audio") else "video", sz)
                except Exception as e:
                    print(f"[stats] ثبت آمار ناموفق: {e}", flush=True)
                break
            except Exception as e:
                upload_state["done"] = True
                try:
                    await upload_task
                except Exception:
                    pass
                print(f"[done] attempt {attempt+1} failed: {type(e).__name__}: {e}", flush=True)
                traceback.print_exc()
                if attempt < max_retries - 1:
                    try:
                        await prog_msg.edit_text(f"🔄 تلاش مجدد ارسال ({attempt+2}/{max_retries})...")
                    except Exception:
                        pass
                    await asyncio.sleep(5)
                    continue
                try:
                    await prog_msg.edit_text(
                        f"❌ ارسال فایل در تلگرام ناموفق بود (بعد از {max_retries} تلاش).\n"
                        f"فایل در مسیر زیر ذخیره شده:\n{path}"
                    )
                except Exception:
                    pass
                # فایلِ ارسال‌نشده هم نمونه تا volume پر نشه (به‌جز فایل اینستا
                # که برای لینک‌های اشتراک نگه داشته می‌شه).
                try:
                    _is_ig_keep = bool((job or {}).get("ig_kind")) or bool(
                        url and dl.is_reel_url(url)
                    )
                    if (not _is_ig_keep) and getattr(cfg, "DELETE_AFTER_SEND", True) and path and os.path.isfile(path):
                        cleanup_path(path)
                        print(f"[cleanup] حذف فایل ارسال‌نشده: {path}", flush=True)
                except Exception:
                    pass
    else:
        if quiet_fail:
            try:
                await prog_msg.delete()
            except Exception:
                pass
        else:
            try:
                await prog_msg.edit_text("❌ دانلود ناموفق بود.")
            except Exception:
                pass
    # پروندهٔ کامل آهنگ، بلافاصله بعد از ارسال خود آهنگ
    if sent_msg and job.get("full_info"):
        try:
            _fm = []
            try:
                if path and os.path.exists(path):
                    _fm.append(f"{os.path.getsize(path) / 1048576:.1f}MB")
            except Exception:
                pass
            try:
                from mutagen.mp3 import MP3 as _MP3
                _au = _MP3(path)
                if _au is not None and _au.info is not None:
                    _fm.insert(0, _music.fmt_duration(int(_au.info.length)))
                    _fm.insert(0, f"{int(_au.info.bitrate / 1000)}kbps")
            except Exception:
                pass
            for _p in _music.chunk(_music.build_dossier(job["full_info"], _fm), 4000):
                await ctx.bot.send_message(chat_id, _p)
        except Exception as e:
            print(f"[fullinfo] ارسال پرونده ناموفق: {e}", flush=True)
    return sent_msg


async def button(update, ctx):
    q = update.callback_query
    chat_id = q.message.chat_id
    data = q.data or ""
    # فقط مالک — بقیه «سیکتیر»
    # (استثنا: کاربر محدود فقط برای دکمه‌های مسیر آهنگ / کاربر مدیریت‌شده بر اساس دسترسی)
    _quid = q.from_user.id if q.from_user else None
    _is_owner_q = ua.is_owner(_quid)
    # لغو همیشه کار می‌کنه — حتی اگه دسترسی کاربر وسط کار برداشته شده باشه
    _is_cancel_cb = (
        data.startswith("cancel:") or data.endswith(":cancel")
        or data.endswith(":cancelall") or data == "menu:cancel")
    if not _is_owner_q and not _is_cancel_cb:
        if ua.is_managed(_quid):
            _need = ua.cb_perm(data)
            if _need == "owner" or not ua.has_perm(_quid, _need):
                try:
                    await q.answer("سیکتیر", show_alert=False)
                except Exception:
                    pass
                return
            # دسترسی داره → ادامه
        else:
            try:
                await q.answer("سیکتیر", show_alert=False)
            except Exception:
                pass
            return
    if not _is_owner_q and _is_cancel_cb and not ua.is_managed(_quid):
        try:
            await q.answer("سیکتیر", show_alert=False)
        except Exception:
            pass
        return
    s = SESS.get(chat_id)

    # فقط یک‌بار answer — دوبار زدن باعث می‌شه دکمه‌ها «کار نکنن»
    _answered = {"v": False}

    async def _ans(text=None, alert=False):
        if _answered["v"]:
            return
        try:
            await q.answer(text=text, show_alert=alert)
            _answered["v"] = True
        except Exception:
            _answered["v"] = True

    await _ans()

    # ─── لغوها: قبل از هر گیت سشنی، حتی بدون سشن فعال کار می‌کنن ───
    if data.startswith("cancel:"):
        cid = data[len("cancel:"):]
        ev = CANCEL_EVENTS.get(cid)
        if ev:
            ev.set()
            try:
                await q.edit_message_text("🚫 در حال لغو...")
            except Exception:
                pass
        else:
            try:
                await q.edit_message_text("🚫 لغو شد.")
            except Exception:
                pass
        return
    if data in ("ms:cancel", "igms:cancel", "menu:cancel"):
        try:
            await q.message.delete()
        except Exception:
            pass
        # در بچ فقط همین یکی رد می‌شه، بقیه‌ی صف می‌مونه
        if s and s.get("mode") == "batch" and s.get("links"):
            s["idx"] = s.get("idx", 0) + 1
            await process_next_in_batch(update, ctx)
        else:
            _cancel_chat(chat_id)
            await ctx.bot.send_message(chat_id, "❌ لغو شد.",
                                       reply_markup=MAIN_REPLY_KB)
        return
    if data == "dup:cancel":
        SESS.pop(chat_id, None)
        try:
            await q.message.delete()
        except Exception:
            pass
        await ctx.bot.send_message(chat_id, "❌ لغو شد.", reply_markup=MAIN_REPLY_KB)
        return
    if data == "qmv:cancelall":
        _cancel_chat(chat_id)
        try:
            await q.message.edit_text("🗑 صف لغو شد.")
        except Exception:
            await ctx.bot.send_message(chat_id, "❌ لغو شد.",
                                       reply_markup=MAIN_REPLY_KB)
        return

    # ─── «🎵 پیدا کردن آهنگ» زیر ویدیوی کاربر محدود → همان موتور استخراج آهنگ اینستا ───
    if data.startswith("findsong:"):
        rec = FINDSONG_CACHE.get(data.split(":", 1)[1])
        if not rec or not rec.get("url"):
            try:
                await q.answer("منقضی شده — ریلز رو دوباره بفرست", show_alert=True)
            except Exception:
                pass
            return
        await execute_ig_song_extract(update, ctx, rec["url"], rec.get("inf") or {})
        return

    # ─── دکمه‌های کارت فیلم (مشابه‌ها، بازیگران، تریلر، فصل‌ها ...) → ماژول movie_bot ───
    if MOVIE_OK and data.split(":", 1)[0] in MOVIE_CB_PREFIXES:
        try:
            await mv_handle_callback(update, ctx)
        except Exception as e:
            print(f"[movie] کال‌بک کارت خطا داد: {type(e).__name__}: {e}", flush=True)
            try:
                await ctx.bot.send_message(chat_id, "❌ این دکمه خطا داد.")
            except Exception:
                pass
        return

    # ─── چند لینک: یک کیفیت برای همه / جدا ───
    if data.startswith("batch_mode:"):
        mode = data.split(":", 1)[1]
        links = (s or {}).get("links") or []
        if not links:
            await ctx.bot.send_message(chat_id, "لینکی نیست — دوباره بفرست")
            return
        try:
            await q.message.delete()
        except Exception:
            pass
        if mode == "each":
            SESS[chat_id] = {
                "mode": "batch",
                "links": links,
                "idx": 0,
                "jobs": [],
                "selected_q": set(),
            }
            await ctx.bot.send_message(
                chat_id,
                f"📋 {len(links)} لینک — برای هر کدوم جدا انتخاب کن:",
            )
            await process_next_in_batch(update, ctx)
            return
        if mode == "all":
            SESS[chat_id] = {
                "mode": "batch_all",
                "links": links,
                "idx": 0,
                "jobs": [],
                "selected_q": set(),
            }
            await ctx.bot.send_message(
                chat_id,
                f"🎯 یک کیفیت برای هر {len(links)} لینک:\n"
                "اگه ویدیویی اون کیفیت رو نداشت، بهترین پایین‌تر گرفته می‌شه.",
                reply_markup=InlineKeyboardMarkup(build_batch_all_quality_kb()),
            )
            return
        return

    if data.startswith("batch_all:"):
        key = data.split(":", 1)[1]
        links = (s or {}).get("links") or []
        try:
            await q.message.delete()
        except Exception:
            pass
        if key == "cancel":
            _cancel_chat(chat_id)
            await ctx.bot.send_message(chat_id, "❌ لغو شد.",
                                       reply_markup=MAIN_REPLY_KB)
            return
        if not links:
            await ctx.bot.send_message(chat_id, "لینکی نیست")
            return
        await apply_quality_to_all_links(update, ctx, links, key)
        return

    # توقف / ادامه صف
    if data == "queue:pause":
        _QUEUE_PAUSED_CHATS.add(str(chat_id))
        await ctx.bot.send_message(chat_id, "⏸ صف متوقف شد. برای ادامه «▶️ ادامه صف» رو بزن.")
        return
    if data == "queue:resume":
        global QUEUE_PAUSED
        QUEUE_PAUSED = False
        _QUEUE_PAUSED_CHATS.discard(str(chat_id))
        await ctx.bot.send_message(chat_id, "▶️ صف ادامه پیدا کرد.")
        return

    # یک کیفیت برای همه لینک‌های صف
    if data.startswith("bulk:"):
        action = data[5:]
        if action == "menu":
            try:
                await q.edit_message_text(
                    "🎯 یک کیفیت برای *همه* لینک‌های باقی‌مانده انتخاب کن:\n"
                    "• بهترین = هر ویدیو بالاترین کیفیت خودش\n"
                    "• 1080/720/... = همون رزولوشن (اگه نداشت پایین‌تر)",
                    reply_markup=InlineKeyboardMarkup(build_bulk_quality_kb()),
                    parse_mode="Markdown",
                )
            except Exception:
                await ctx.bot.send_message(
                    chat_id,
                    "🎯 یک کیفیت برای همه لینک‌ها:",
                    reply_markup=InlineKeyboardMarkup(build_bulk_quality_kb()),
                )
            return
        if action == "back":
            cur = (s or {}).get("_cur") or {}
            inf = cur.get("inf") or (s or {}).get("inf") or {}
            url = cur.get("url") or (s or {}).get("url") or ""
            is_batch = (s or {}).get("mode") == "batch" or bool((s or {}).get("links"))
            if url and dl.is_reel_url(url):
                kb = build_ig_action_kb(batch=is_batch, movie=dl.is_instagram_url(url or ""))
            else:
                kb, _ = build_quality_kb(inf, False, set(), batch=is_batch)
            try:
                await q.edit_message_text(
                    build_meta_text(inf, desc_max=600) + "\n\nکیفیت را انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(kb),
                )
            except Exception:
                await ctx.bot.send_message(
                    chat_id, "برگشت به منو:", reply_markup=InlineKeyboardMarkup(kb)
                )
            return
        if action in ("best", "1080", "720", "480", "360", "audio", "ig_song"):
            try:
                await q.message.delete()
            except Exception:
                pass
            await apply_bulk_quality_to_batch(update, ctx, action)
            return
        return

    # نتیجه جستجوی کتابخانه
    if data.startswith("libsrch:"):
        try:
            idx = int(data.split(":")[1])
        except ValueError:
            return
        paths = (s or {}).get("lib_search") or []
        if idx >= len(paths):
            return
        path = paths[idx]
        if not path or not os.path.exists(path):
            await ctx.bot.send_message(chat_id, "فایل روی گوشی نیست")
            return
        try:
            with open(path, "rb") as f:
                if path.lower().endswith((".mp3", ".m4a", ".ogg", ".flac")):
                    await ctx.bot.send_audio(chat_id, audio=f)
                else:
                    await ctx.bot.send_document(chat_id, document=f)
        except Exception as e:
            await ctx.bot.send_message(chat_id, f"خطا: {e}")
        return

    # ─── انتخاب قبلی لینک ───
    if data in ("pref:yes", "pref:no"):
        if not s:
            await ctx.bot.send_message(chat_id, "منقضی شده — لینک رو دوباره بفرست")
            return
        url = s.get("url") or (s.get("_cur") or {}).get("url")
        inf = s.get("inf") or (s.get("_cur") or {}).get("inf")
        pref = s.get("pref") or {}
        try:
            await q.message.delete()
        except Exception:
            pass

        if data == "pref:yes" and pref:
            job = {
                "url": url,
                "inf": inf,
                "is_audio": bool(pref.get("is_audio")),
                "fmt": pref.get("fmt"),
                "ig_extract_song": bool(pref.get("ig_extract_song")),
                "ig_full_audio": bool(pref.get("ig_full_audio")),
                "ig_kind": pref.get("ig_kind"),
                "send_to_telegram": bool(pref.get("send_to_telegram", False)),
                "caption": pref.get("caption"),
                "tag_artist": pref.get("tag_artist"),
                "tag_title": pref.get("tag_title"),
            }
            await finalize_job(update, ctx, job)
            return

        # خیر → منوی معمولی
        if s.get("mode") == "batch" or s.get("links"):
            s["mode"] = "batch"
            s["_cur"] = {"url": url, "inf": inf}
            s["is_audio"] = False
            s["selected_q"] = set()
            s.pop("pref", None)
            idx = s.get("idx", 0)
            total = len(s.get("links") or [])
            nlabel = f"[{idx+1}/{total}]\n"
            if dl.is_reel_url(url or ""):
                await tg_call(
                    ctx.bot.send_message,
                    chat_id,
                    nlabel + build_meta_text(inf or {}, desc_max=600) + "\n\n" + _reel_menu_title(url or ""),
                    reply_markup=InlineKeyboardMarkup(build_ig_action_kb(batch=True, movie=dl.is_instagram_url(url or ""))),
                )
            else:
                kb, _ = build_quality_kb(inf or {}, False, set(), batch=True)
                await tg_call(
                    ctx.bot.send_message,
                    chat_id,
                    nlabel + build_meta_text(inf or {}, desc_max=600) + "\n\nکیفیت را انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(kb),
                )
            return

        SESS[chat_id] = {"mode": "single", "url": url, "inf": inf, "is_audio": False, "selected_q": set()}
        if dl.is_reel_url(url or ""):
            await tg_call(
                ctx.bot.send_message,
                chat_id,
                build_meta_text(inf or {}, desc_max=600) + "\n\n" + _reel_menu_title(url or ""),
                reply_markup=InlineKeyboardMarkup(build_ig_action_kb(batch=False, movie=dl.is_instagram_url(url or ""))),
            )
        else:
            kb, _ = build_quality_kb(inf or {}, False, set(), batch=False)
            await tg_call(
                ctx.bot.send_message,
                chat_id,
                build_meta_text(inf or {}, desc_max=600) + "\n\nکیفیت را انتخاب کن (می‌تونی چندتا تیک بزنی):",
                reply_markup=InlineKeyboardMarkup(kb),
            )
        return

    # ─── ویرایش صف دانلود (فیچر ۱: صف با اولویت) ───
    if data.startswith("qmv:"):
        parts = data.split(":")
        action = parts[1]
        if not s or not s.get("links"):
            await ctx.bot.send_message(chat_id, "این صف دیگه معتبر نیست. لینک‌ها رو دوباره بفرست.")
            return
        links = s["links"]

        if action == "cancelall":
            SESS.pop(chat_id, None)
            try:
                await q.message.edit_text("🗑 صف لغو شد.")
            except Exception:
                pass
            return

        if action == "start":
            try:
                await q.message.delete()
            except Exception:
                pass
            await process_next_in_batch(update, ctx)
            return

        idx = int(parts[2])
        if action == "up" and idx > 0:
            links[idx - 1], links[idx] = links[idx], links[idx - 1]
        elif action == "down" and idx < len(links) - 1:
            links[idx + 1], links[idx] = links[idx], links[idx + 1]
        elif action == "del":
            if len(links) <= 1:
                SESS.pop(chat_id, None)
                try:
                    await q.message.edit_text("🗑 صف خالی شد و لغو شد.")
                except Exception:
                    pass
                return
            links.pop(idx)

        await show_queue_editor(update, ctx, chat_id, edit_message=q.message)
        return

    # ─── متن آهنگ — کامل، حتی اگه چند پیام بشه ───
    if data.startswith("lyrics:"):
        lyrics_id = data.split(":", 1)[1]
        entry = LYRICS_CACHE.get(lyrics_id)
        if entry is None:
            await q.answer("❌ متن آهنگ دیگه در دسترس نیست.", show_alert=True)
            return
        artist = title = None
        if isinstance(entry, dict) and entry.get("pending"):
            if lyrics_id in _LYRICS_BUSY:
                await q.answer("⏳ همین الان دارم می‌گیرمش — یک لحظه صبر کن ☕")
                return
            artist = entry.get("artist") or ""
            title = entry.get("title") or ""
            raw = entry.get("raw") or title
            # پیام ماندگار «در حال جستجو» — نه اینکه موقع زدن دکمه هیچی نیاد
            try:
                status_msg = await ctx.bot.send_message(
                    chat_id,
                    f"🔍 دارم دنبال متن کامل آهنگ می‌گردم"
                    + (f" برای «{title}»" if title else "")
                    + " — یک لحظه...",
                )
            except Exception as e:
                print(f"[lyrics] status send: {e}", flush=True)
                status_msg = None
            await q.answer("🔍 در حال جستجو...")
            _LYRICS_BUSY.add(lyrics_id)
            try:
                lyrics_text = await fetch_lyrics(artist, title, raw_title=raw)
            finally:
                _LYRICS_BUSY.discard(lyrics_id)
            if lyrics_text:
                LYRICS_CACHE[lyrics_id] = lyrics_text
                if status_msg is not None:
                    try:
                        await status_msg.delete()
                    except Exception:
                        pass
            else:
                fail_text = (
                    f"❌ متن آهنگ پیدا نشد"
                    + (f" برای «{title}»" if title else "")
                    + (f" — {artist}" if artist else "")
                    + "."
                )
                if status_msg is not None:
                    try:
                        await status_msg.edit_text(fail_text)
                        return
                    except Exception:
                        pass
                await ctx.bot.send_message(chat_id, fail_text)
                return
        else:
            lyrics_text = entry if isinstance(entry, str) else None
            if not lyrics_text:
                await q.answer("❌ متن آهنگ خالیه.", show_alert=True)
                return
        await q.answer()
        await send_full_lyrics(ctx, chat_id, lyrics_text, artist=artist, title=title)
        return

    # ─── کل ویدیو (بازه زمانی) ───
    if data == "clip:full":
        pending = (s or {}).pop("awaiting_clip", None) if s else None
        if not pending:
            await q.answer("چیزی در انتظار نیست", show_alert=True)
            return
        try:
            await q.message.delete()
        except Exception:
            pass
        # زیرنویس دیگه جدا پرسیده نمی‌شه — انتخابش توی همون منوی کیفیته
        for job in pending:
            await finalize_job(update, ctx, job)
        return

    # ─── ساخت لینک موقت ───
    if data.startswith("sharepick:"):
        action = data.split(":", 1)[1]
        if action == "cancel":
            try:
                await q.message.delete()
            except Exception:
                pass
            SESS.pop(chat_id, None)
            await ctx.bot.send_message(chat_id, "لغو شد.", reply_markup=MAIN_REPLY_KB)
            return
        try:
            idx = int(action)
        except ValueError:
            return
        items = (s or {}).get("_share_items") or []
        if idx < 0 or idx >= len(items):
            await q.answer("آیتم نامعتبر", show_alert=True)
            return
        SESS.setdefault(chat_id, {})["share_item"] = items[idx]
        try:
            await q.message.delete()
        except Exception:
            pass
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("۱ نفر", callback_data="shareuses:1"),
                InlineKeyboardButton("۲ نفر", callback_data="shareuses:2"),
            ],
            [
                InlineKeyboardButton("۳ نفر", callback_data="shareuses:3"),
                InlineKeyboardButton("۵ نفر", callback_data="shareuses:5"),
            ],
            [InlineKeyboardButton("✍️ دلخواه", callback_data="shareuses:custom")],
            [InlineKeyboardButton("❌ لغو", callback_data="sharepick:cancel")],
        ])
        title = (items[idx].get("title") or "")[:40]
        await ctx.bot.send_message(
            chat_id,
            f"👥 چند نفر بتونن دانلود کنن؟\n📁 {title}",
            reply_markup=kb,
        )
        return

    if data.startswith("shareuses:"):
        val = data.split(":", 1)[1]
        if val == "custom":
            SESS.setdefault(chat_id, {})["awaiting_share_uses"] = True
            try:
                await q.message.edit_text("تعداد نفر رو عدد بفرست (۱ تا ۱۰۰):")
            except Exception:
                await ctx.bot.send_message(chat_id, "تعداد نفر رو عدد بفرست (۱ تا ۱۰۰):")
            return
        try:
            n = int(val)
        except ValueError:
            return
        SESS.setdefault(chat_id, {})["share_max_uses"] = n
        try:
            await q.message.delete()
        except Exception:
            pass
        await _ask_share_expiry(update, ctx, chat_id)
        return

    if data.startswith("shareexp:"):
        val = data.split(":", 1)[1]
        if val == "custom":
            SESS.setdefault(chat_id, {})["awaiting_share_exp"] = True
            try:
                await q.message.edit_text("چند ساعت دیگه منقضی بشه؟ (عدد بفرست، مثلاً 48)")
            except Exception:
                await ctx.bot.send_message(chat_id, "چند ساعت دیگه منقضی بشه؟ (عدد بفرست)")
            return
        try:
            hours = float(val)
        except ValueError:
            return
        try:
            await q.message.delete()
        except Exception:
            pass
        # بعد از انقضا → رمز اختیاری
        SESS.setdefault(chat_id, {})["pending_share_exp"] = hours
        SESS[chat_id]["awaiting_share_pw"] = True
        await ctx.bot.send_message(
            chat_id,
            "🔐 رمز برای لینک می‌خوای؟\n"
            "یه رمز بفرست، یا بنویس «نه» برای بدون رمز.",
        )
        return

    # این‌ها حتی بدون سشن فعال کار می‌کنن
    if data.startswith("open:"):
        key = data[5:]
        path = (SESS.get("_files") or {}).get(key)
        if not path or not os.path.exists(path):
            await q.answer("فایل پیدا نشد", show_alert=True)
            return
        try:
            subprocess.run(
                ["am", "start", "-a", "android.intent.action.VIEW",
                 "-d", "file://" + path, "-t", "*/*"],
                stderr=subprocess.DEVNULL, timeout=10,
            )
            await q.answer("باز شد 📂")
        except Exception as e:
            await q.answer(f"خطا: {e}", show_alert=True)
        return

    if data.startswith("cmp:"):
        key = data[5:]
        path = (SESS.get("_files") or {}).get(key)
        if not path or not os.path.exists(path):
            await q.answer("فایل پیدا نشد", show_alert=True)
            return
        await q.answer("در حال فشرده‌سازی...")
        wait = await ctx.bot.send_message(chat_id, "🗜 در حال فشرده‌سازی با ffmpeg...")
        base, ext = os.path.splitext(path)
        out = base + "_compressed.mp4"
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-i", path,
                "-vf", "scale=-2:720",
                "-c:v", "libx264", "-crf", "28", "-preset", "fast",
                "-c:a", "aac", "-b:a", "128k",
                out,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            if os.path.exists(out) and os.path.getsize(out) > 0:
                dl.scan_gallery(out)
                old_mb = os.path.getsize(path) / 1048576
                new_mb = os.path.getsize(out) / 1048576
                fk = f"{chat_id}:{abs(hash(out)) % 10**8}"
                SESS.setdefault("_files", {})[fk] = out
                await wait.edit_text(
                    f"✅ فشرده شد\n"
                    f"📦 قبل: {old_mb:.1f} MB → بعد: {new_mb:.1f} MB\n"
                    f"📁 {out}",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("📂 باز کردن", callback_data=f"open:{fk}")],
                    ]),
                )
            else:
                await wait.edit_text("❌ فشرده‌سازی ناموفق بود.")
        except Exception as e:
            await wait.edit_text(f"❌ خطا در فشرده‌سازی: {e}")
        return

    if data.startswith("hist:"):
        try:
            idx = int(data[5:])
        except ValueError:
            return
        hist = load_history()
        if idx < 0 or idx >= len(hist):
            await q.answer("پیدا نشد", show_alert=True)
            return
        h = hist[idx]
        url = h.get("url")
        if not url:
            await q.answer("لینک نیست", show_alert=True)
            return
        await q.answer("در حال آماده‌سازی...")
        # start_single از update.message استفاده می‌کنه؛ برای callback یه فیک بساز
        class _FakeMsg:
            async def reply_text(self, *a, **k):
                return await ctx.bot.send_message(chat_id, *a, **k)
        class _FakeUpdate:
            effective_chat = type("C", (), {"id": chat_id})()
            message = _FakeMsg()
        await start_single(_FakeUpdate(), ctx, url)
        return

    # انتخاب کیفیت آهنگ وسط دانلود (فیوچرِ run_single_job رو کامل می‌کنه)
    if data.startswith("hq:"):
        _, _qual, _hk = data.split(":", 2)
        _fut = _PENDING_HQ.get(_hk)
        if _fut is not None and not _fut.done():
            _fut.set_result(_qual)
            await q.answer(f"🎧 {_qual}kbps")
        else:
            await q.answer("منقضی شده", show_alert=True)
        return

    if not s:
        # فقط برای دکمه‌هایی که به سشن نیاز دارن
        if data.startswith(("qt:", "q:", "qgo", "bq:", "ig_", "igms:", "ms:",
                            "batch_", "ch:", "sub", "pl:", "prio", "dup:",
                            "music_search", "ytfind", "songstart", "bulk:",
                            "clip:", "show_chapters", "sum", "lib:")):
            await ctx.bot.send_message(
                chat_id,
                "⏱ این منو منقضی شده.\nلینک‌ها رو دوباره بفرست تا دکمه‌ها کار کنن.",
            )
        return

    # ─── انتخاب کیفیت صدا (128/192/320) برای دانلود آهنگ ───
    if data.startswith("bq:"):
        _, _qual, _bk = data.split(":", 2)
        pend = (s or {}).get("pending_bq") or {}
        if pend.get("key") != _bk or not pend.get("jobs"):
            await q.answer("منقضی شده — لینک رو دوباره بفرست", show_alert=True)
            return
        s.pop("pending_bq", None)
        _jobs = pend["jobs"]
        for _j in _jobs:
            if _j.get("is_audio"):
                _j["audio_quality"] = _qual
        try:
            await q.message.delete()
        except Exception:
            pass
        if pend.get("mode") == "batch":
            s.setdefault("jobs", []).extend(_jobs)
            s["idx"] = s.get("idx", 0) + 1
            await process_next_in_batch(update, ctx)
        else:
            for _j in _jobs:
                await finalize_job(update, ctx, _j)
        return

    if data == "audio_toggle":
        s["is_audio"] = not s.get("is_audio", False)
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        kb, _ = build_quality_kb(inf, s["is_audio"], batch=(s.get("mode") == "batch"))
        await q.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(kb))
        return

    if data == "batch_skip":
        try:
            await q.message.delete()
        except Exception:
            pass
        s["idx"] = s.get("idx", 0) + 1
        await process_next_in_batch(update, ctx)
        return

    # ─── چندانتخابی کیفیت ───
    if data.startswith("qt:"):
        # شامل qt:subs_fa — فقط تیک می‌خوره و می‌ره تو صف با «ادامه»
        key = data[3:]
        sel = s.setdefault("selected_q", set())
        if key in sel:
            sel.discard(key)
        else:
            sel.add(key)
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        kb, _ = build_quality_kb(
            inf, s.get("is_audio", False), sel, batch=(s.get("mode") == "batch")
        )
        try:
            await q.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(kb))
        except Exception:
            pass
        return

    if data == "qgo":
        sel = s.get("selected_q") or set()
        if not sel:
            await q.answer("حداقل یکی رو تیک بزن", show_alert=True)
            return
        cur = s.get("_cur") or {}
        base_url = cur.get("url") or s.get("url")
        inf = cur.get("inf") or s.get("inf")
        jobs = []
        auto = (inf or {}).get("automatic_captions") or {}
        man = (inf or {}).get("subtitles") or {}
        # فارسی فقط وقتی «موجود» حساب می‌شه که زیرنویس دستیِ سازنده باشه؛
        # فارسیِ خودکارِ یوتیوب ترجمه‌ی ماشینیِ اشغاله (دستور پرهام ۲۰۲۶-۱۲-۰۴).
        # وگرنه از انگلیسی (اول دستی، بعد خودکار) با ترجمه‌ی روون ساخته می‌شه.
        fa_lang = next((L for L in man.keys() if L.startswith("fa")), None)
        en_lang = next((L for L in man.keys() if L.startswith("en")), None) \
            or next((L for L in auto.keys() if L.startswith("en")), None)

        # فلگ‌های مشترک روی همه جاب‌های این انتخاب
        want_soft = "subs_soft" in sel
        want_burn = "subs_fa" in sel
        want_compress = "compress" in sel
        for key in sel:
            if key in ("subs_soft", "subs_fa", "compress"):
                continue  # فلگ‌ها جدا اعمال می‌شن
            job = {"url": base_url, "inf": inf, "fmt": None, "is_audio": False}
            if key == "best":
                job["fmt"] = None
            elif key == "audio":
                job["is_audio"] = True
                job["fmt"] = None
            else:
                job["fmt"] = key
            if want_soft or want_burn:
                job["sub_lang"] = fa_lang or en_lang
                job["translate_fa"] = not bool(fa_lang)
                job["soft_subs"] = want_soft
                job["burn_subs"] = want_burn
            if want_compress:
                job["compress"] = True
            # فقط ریلز اینستا و آهنگ آپلود می‌شن — یوتیوب فقط روی گوشی ذخیره می‌شه
            if base_url and dl.is_reel_url(base_url):
                job["send_to_telegram"] = True
                job["ig_kind"] = "song" if job["is_audio"] else "reel"
            jobs.append(job)
        # فقط «زیرنویس فایل جدا» بدون کیفیت و بدون چسبیده: کاربر فقط زیرنویس
        # رو خواسته — ویدیو اصلاً دانلود نمی‌شه (دستور پرهام ۲۰۲۶-۱۲-۰۴:
        # فقط همونایی که تیک خوردن باید دانلود بشن).
        if not jobs and want_soft and not want_burn and not want_compress:
            job = {"url": base_url, "inf": inf, "fmt": None, "is_audio": False,
                   "subs_only": True, "soft_subs": True,
                   "sub_lang": fa_lang or en_lang,
                   "translate_fa": not bool(fa_lang)}
            jobs.append(job)
        # اگه فقط فلگ چسبیده/فشرده بدون کیفیت — بهترین + فلگ (چسبیده بدون
        # ویدیو معنی نداره؛ خود انتخابش ویدیو رو لازم داره)
        elif not jobs and (want_burn or want_compress):
            job = {"url": base_url, "inf": inf, "fmt": None, "is_audio": False}
            if want_soft or want_burn:
                job["sub_lang"] = fa_lang or en_lang
                job["translate_fa"] = not bool(fa_lang)
                job["soft_subs"] = want_soft
                job["burn_subs"] = want_burn
            if want_compress:
                job["compress"] = True
            if base_url and dl.is_reel_url(base_url):
                job["send_to_telegram"] = True
                job["ig_kind"] = "reel"
            jobs.append(job)
        # انتخاب کیفیت صدا برای آهنگ‌ها: همیشه اول بپرس (128/192/320)،
        # بعد جاب‌ها رو اجرا کن (دستور پرهام ۲۰۲۶-۱۲-۰۵: سؤال کیفیت برگرده؛
        # کیفیت ذخیره‌شده فقط فال‌بکه، جای سؤال رو نمی‌گیره).
        if any(j.get("is_audio") for j in jobs):
            import uuid as _uuid
            _bk = _uuid.uuid4().hex[:8]
            s["pending_bq"] = {"key": _bk, "jobs": jobs, "mode": s.get("mode")}
            try:
                await q.edit_message_text(
                    "🎧 کیفیت دانلود آهنگ رو انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(
                        [list(r) for r in
                         _music.quality_keyboard("bq", _bk).inline_keyboard]
                        + [[InlineKeyboardButton(
                            "❌ لغو", callback_data="menu:cancel")]]))
            except Exception:
                pass
            return
        try:
            await q.message.delete()
        except Exception:
            pass
        only_video = all(not j["is_audio"] and not j.get("subs_only") for j in jobs)
        if s.get("mode") != "batch" and only_video:
            SESS[chat_id]["awaiting_clip"] = jobs
            await ctx.bot.send_message(
                chat_id,
                "✂️ بازه زمانی می‌خوای؟\n"
                "مثال بفرست: `5:00-12:30` یا `90-180`\n"
                "یا دکمه زیر رو بزن:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🎬 کل ویدیو", callback_data="clip:full")],
                ]),
            )
            return
        if s.get("mode") == "batch":
            s.setdefault("jobs", []).extend(jobs)
            s["idx"] = s.get("idx", 0) + 1
            await process_next_in_batch(update, ctx)
        else:
            for job in jobs:
                await finalize_job(update, ctx, job)
        return

    # تک‌ضربه از منوی اینستا / کیفیت سریع (بهترین / صدا)
    if data.startswith("q:"):
        if not s:
            await q.answer("منقضی شده — لینک‌ها رو دوباره بفرست", show_alert=True)
            return
        sel = data[2:]
        cur = s.get("_cur") or {}
        base_url = cur.get("url") or s.get("url")
        inf = cur.get("inf") or s.get("inf")
        if not base_url:
            await q.answer("❌ لینک نیست", show_alert=True)
            return
        job = {"is_audio": False, "fmt": None, "inf": inf, "url": base_url}
        if sel == "best":
            job["fmt"] = None
        elif sel == "audio":
            job["is_audio"] = True
            job["fmt"] = None
        else:
            job["fmt"] = sel
        is_ig = bool(base_url and dl.is_reel_url(base_url))
        if is_ig:
            job["send_to_telegram"] = True
            job["ig_kind"] = "song" if job["is_audio"] else "reel"
        try:
            await q.message.delete()
        except Exception:
            pass
        # انتخاب کیفیت صدا برای آهنگ (اینستا/بچ) — همیشه بپرس
        if job.get("is_audio") and (s.get("mode") == "batch" or is_ig):
            import uuid as _uuid
            _bk = _uuid.uuid4().hex[:8]
            s["pending_bq"] = {"key": _bk, "jobs": [job], "mode": s.get("mode")}
            await ctx.bot.send_message(
                chat_id, "🎧 کیفیت دانلود آهنگ رو انتخاب کن:",
                reply_markup=InlineKeyboardMarkup(
                        [list(r) for r in
                         _music.quality_keyboard("bq", _bk).inline_keyboard]
                        + [[InlineKeyboardButton(
                            "❌ لغو", callback_data="menu:cancel")]]))
            return
        # batch یا اینستا → بدون فصل/کلیپ/زیرنویس، مستقیم صف/دانلود
        if s.get("mode") == "batch" or is_ig:
            await finalize_job(update, ctx, job)
            return
        if not job["is_audio"]:
            chs = get_chapters(inf or {})
            if chs:
                SESS[chat_id]["_pending_job"] = job
                SESS[chat_id]["chapters"] = chs
                SESS[chat_id]["ch_selected"] = set()
                await ctx.bot.send_message(
                    chat_id,
                    f"📑 این ویدیو {len(chs)} فصل داره.\n"
                    "فصل‌هایی که می‌خوای رو انتخاب کن (چندتا می‌تونی):\n"
                    "یا «بدون فصل» برای کل ویدیو / تایم دستی.",
                    reply_markup=InlineKeyboardMarkup(build_chapters_kb(chs, set())),
                )
                return
            SESS[chat_id]["awaiting_clip"] = [job]
            await ctx.bot.send_message(
                chat_id,
                "✂️ بازه زمانی می‌خوای؟\n"
                "مثال بفرست: `5:00-12:30` یا `90-180`\n"
                "یا دکمه زیر رو بزن:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🎬 کل ویدیو", callback_data="clip:full")],
                ]),
            )
            return
        # زیرنویس دیگه جدا پرسیده نمی‌شه — انتخابش توی همون منوی کیفیته
        await finalize_job(update, ctx, job)
        return

    # ─── انتخاب از پلی‌لیست ───
    if data.startswith("pl:"):
        action = data[3:]
        items = s.get("pl_items") or []
        selected = s.setdefault("pl_selected", set())
        if action == "all":
            selected.clear()
            selected.update(range(len(items)))
        elif action == "none":
            selected.clear()
        elif action == "go":
            if not selected:
                await q.answer("حداقل یکی رو انتخاب کن", show_alert=True)
                return
            links = [items[i]["url"] for i in sorted(selected) if i < len(items)]
            SESS[chat_id] = {"mode": "batch", "links": links, "idx": 0, "jobs": [], "selected_q": set()}
            try:
                await q.message.delete()
            except Exception:
                pass
            await process_next_in_batch(update, ctx)
            return
        else:
            try:
                idx = int(action)
            except ValueError:
                return
            if idx in selected:
                selected.discard(idx)
            else:
                selected.add(idx)
        try:
            await q.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(_build_playlist_kb(items, selected))
            )
        except Exception:
            pass
        return

    # ─── اولویت صف ───
    if data.startswith("prio:"):
        action = data[5:]
        jobs = s.get("jobs") or []
        order = s.setdefault("prio_order", [])
        if action == "reset":
            order.clear()
        elif action == "noop":
            await q.answer("روی ویدیوها بزن تا اولویت بدی")
            return
        elif action == "start":
            if len(order) < len(jobs):
                await q.answer("همه رو اولویت‌بندی کن", show_alert=True)
                return
            ordered = [jobs[i] for i in order]
            try:
                await q.message.delete()
            except Exception:
                pass
            await ctx.bot.send_message(
                chat_id,
                f"🚀 شروع دانلود {len(ordered)} فایل\n"
                f"⏱ زمان کل صف روی نوار پیشرفت با سرعت واقعی می‌آد.",
            )
            SESS.pop(chat_id, None)
            await run_job_queue(update, ctx, ordered)
            return
        else:
            try:
                idx = int(action)
            except ValueError:
                return
            if idx in order:
                order.remove(idx)
            else:
                order.append(idx)
        try:
            await q.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(_build_priority_kb(jobs, order))
            )
        except Exception:
            pass
        return

    # ─── دکمه‌ی «از اول بگیر» روی پیام پرسش ثانیه ───
    if data == "songstart:0":
        _aws0 = (s or {}).get("awaiting_song_start") or {}
        purl, pinf = _aws0.get("url"), _aws0.get("inf")
        if not purl:
            await q.answer("منقضی شده — لینک رو دوباره بفرست", show_alert=True)
            return
        s.pop("awaiting_song_start", None)
        _take_song_start_hint(chat_id, purl)  # هینت متنی قدیمی رو دور بریز
        try:
            await q.message.delete()
        except Exception:
            pass
        await execute_ig_song_extract(update, ctx, purl, pinf, start_at=0.0)
        return

    # ─── یوتیوب: پیدا کردن آهنگ (مثل ریلز — از روی صدای ویدیو) ───
    if data == "ytfind":
        if not s:
            await ctx.bot.send_message(chat_id, "منقضی شده — لینک رو دوباره بفرست")
            return
        _cur_yt = s.get("_cur") or {}
        _url_yt = _cur_yt.get("url") or s.get("url")
        _inf_yt = _cur_yt.get("inf") or s.get("inf")
        if not _url_yt:
            await q.answer("منقضی شده — لینک رو دوباره بفرست", show_alert=True)
            return
        s["awaiting_song_start"] = {"url": _url_yt, "inf": _inf_yt}
        _kb_yt = InlineKeyboardMarkup([
            [InlineKeyboardButton("⏮ از اول بگیر", callback_data="songstart:0")],
        ])
        await tg_call(
            ctx.bot.send_message, chat_id,
            "🎧 از چه ثانیه‌ای آهنگو تشخیص بدم؟\n"
            "عددشو بنویس (مثلاً 20 یا 0:20) — یا دکمه‌ی از اول رو بزن 👇",
            reply_markup=_kb_yt)
        return

    # ─── Instagram: پیدا کردن آهنگ کامل ───
    if data == "ig_audio":
        if not s:
            await ctx.bot.send_message(chat_id, "منقضی شده — لینک‌ها رو دوباره بفرست")
            return
        # در batch اطلاعات تو _cur است، در تک‌لینک تو s
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        url = cur.get("url") or s.get("url")
        if not inf or not url:
            await ctx.bot.send_message(chat_id, "❌ اطلاعات ویدیو نیست — دوباره لینک بفرست")
            return

        if not getattr(q.message, "video", None):
            try:
                await q.message.delete()
            except Exception:
                pass

        # چند لینک: فقط تو صف بذار — الان دانلود/تشخیص نکن
        if s.get("mode") == "batch":
            job = {
                "url": url,
                "inf": inf,
                "is_audio": True,
                "ig_extract_song": True,
                "song_start": _take_song_start_hint(chat_id, url),
                "send_to_telegram": True,
                "ig_kind": "song",
            }
            try:
                save_link_pref(url, job)
            except Exception:
                pass
            s.setdefault("jobs", []).append(job)
            n = s.get("idx", 0) + 1
            total = len(s.get("links") or [])
            await tg_call(
                ctx.bot.send_message,
                chat_id,
                f"✅ استخراج آهنگ به صف اضافه شد ({n}/{total})\n"
                f"بعد از انتخاب همه‌ی لینک‌ها، یکی‌یکی دانلود می‌شه.",
            )
            s["idx"] = n
            await process_next_in_batch(update, ctx)
            return

        # جنسیس اولِ کار صدا زده نمی‌شه (دستور پرهام ۲۰۲۶-۱۱-۱۵): بات اول
        # خودش می‌گرده؛ فال‌بک خودکار جنسیس فقط وقتیه که بات با موتورهای
        # خودش به آهنگِ وریفای‌شده نرسه (دستور پرهام ۲۰۲۶-۱۲-۰۹) — به‌علاوه‌ی
        # دکمه‌ی دستی «این نیست؟ از جنسیس بیار» زیر آهنگِ فرستاده‌شده.

        # تک‌لینک: یه پیام میاد — یا عدد ثانیه رو می‌نویسه یا دکمه‌ی از اول رو می‌زنه
        # (اگه با خود لینک ثانیه گفته باشه، دیگه نمی‌پرسیم)
        if _peek_song_start_hint(chat_id, url) is not None:
            await execute_ig_song_extract(update, ctx, url, inf)
            return
        s["awaiting_song_start"] = {"url": url, "inf": inf}
        _kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("⏮ از اول بگیر", callback_data="songstart:0")],
        ])
        await tg_call(
            ctx.bot.send_message, chat_id,
            "🎧 از چه ثانیه‌ای آهنگو تشخیص بدم؟\n"
            "عددشو بنویس (مثلاً 20 یا 0:20) — یا دکمه‌ی از اول رو بزن 👇",
            reply_markup=_kb)
        return

    # ─── Instagram: کامل‌ترین نسخه‌ی صدا (یوتیوب + ساندکلاد + وب، وریفای دقیق) ───
    if data == "ig_fullaudio":
        if not s:
            await ctx.bot.send_message(chat_id, "منقضی شده — لینک‌ها رو دوباره بفرست")
            return
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        url = cur.get("url") or s.get("url")
        if not inf or not url:
            await ctx.bot.send_message(chat_id, "❌ اطلاعات ویدیو نیست — دوباره لینک بفرست")
            return

        if not getattr(q.message, "video", None):
            try:
                await q.message.delete()
            except Exception:
                pass

        # چند لینک: فقط تو صف بذار — الان دانلود/تشخیص نکن
        if s.get("mode") == "batch":
            job = {
                "url": url,
                "inf": inf,
                "is_audio": True,
                "ig_full_audio": True,
                "send_to_telegram": True,
                "ig_kind": "song",
            }
            try:
                save_link_pref(url, job)
            except Exception:
                pass
            s.setdefault("jobs", []).append(job)
            n = s.get("idx", 0) + 1
            total = len(s.get("links") or [])
            await tg_call(
                ctx.bot.send_message,
                chat_id,
                f"✅ جستجوی نسخه‌ی کامل به صف اضافه شد ({n}/{total})\n"
                f"بعد از انتخاب همه‌ی لینک‌ها، یکی‌یکی انجام می‌شه.",
            )
            s["idx"] = n
            await process_next_in_batch(update, ctx)
            return

        await q.answer("🔍 دارم کامل‌ترین نسخه رو می‌گردم...")
        await execute_ig_full_audio(update, ctx, url, inf)
        return

    # ─── فایل صوتی/ویدیویی ارسالی: پیدا کردن آهنگ (دکمه‌ی قدیمی) ───
    if data == "vf_find":
        vf = (s or {}).get("vf_file") or {}
        file_id = vf.get("file_id")
        if not file_id:
            await q.answer("منقضی شده — فایل رو دوباره بفرست", show_alert=True)
            return
        await q.answer("🎵 دارم روش کار می‌کنم...")
        await _vf_identify(update, ctx, file_id, vf.get("kind") or "audio")
        return

    # ─── Instagram: شناسایی فیلم با جستجوی تصویری واقعی گوگل لنز (SerpApi) ───
    if data == "ig_movie":
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        url = cur.get("url") or s.get("url")
        if not inf or not url:
            await ctx.bot.send_message(chat_id, "❌ اطلاعات ویدیو نیست — دوباره لینک بفرست")
            return
        if not MOVIE_OK:
            await ctx.bot.send_message(chat_id, "❌ ماژول فیلم‌یاب لود نشده — لاگ ربات رو چک کن.")
            return

        _key = (chat_id, url)
        if _key in _MOVIE_BUSY:
            await q.answer("⏳ همین الان دارم روش کار می‌کنم — صبر کن ☕")
            return

        await q.answer("🎬 در حال آماده‌سازی...")
        if not getattr(q.message, "video", None):
            try:
                await q.message.delete()
            except Exception:
                pass
        wait_msg = await ctx.bot.send_message(chat_id, "🔎 لینک دریافت شد؛ در حال شروع تشخیص…")

        async def _mv_status(text):
            try:
                await wait_msg.edit_text(text)
            except Exception:
                pass

        _MOVIE_BUSY[_key] = True
        video_path = None
        frames = []
        try:
            # ۱) دانلود ریلز — دقیقاً همان پایپ‌لاین movie_bot
            video_path = await mv_download_reel(url, dest_dir=None, status_cb=_mv_status)
            if not video_path:
                await _mv_status("❌ دانلود ناموفق بود. لینک را چک کن.")
                return

            # ۲) استخراج فریم (مؤقت؛ بعد از تشخیص پاک می‌شود)
            await _mv_status("🖼 دارم فریم‌های کلیدی رو در می‌آرم...")
            frames = await asyncio.to_thread(mv_extract_frames, Path(video_path), MV_IMAGES_DIR)
            if not frames:
                await _mv_status("❌ فریمی استخراج نشد.")
                return
            # __MV_TAIL__

            # تحویل به مهسا (به‌جای شناسایی داخلی بات که خراب است):
            # فریم‌ها + لینک در صف مهسا ذخیره می‌شود؛ او خودش نگاه می‌کند،
            # فیلم را پیدا می‌کند و کارت کامل را در همین چت می‌فرستد.
            try:
                _req_id = f"{chat_id}_{int(time.time())}"
                _req_dir = Path("/home/hatch/workspace/mahsa-movie/inbox") / _req_id
                _req_dir.mkdir(parents=True, exist_ok=True)
                for _fp in frames:
                    shutil.copy(_fp, _req_dir / Path(_fp).name)
                _meta = {
                    "request_id": _req_id,
                    "chat_id": chat_id,
                    "url": url,
                    "frames_dir": str(_req_dir),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "source": "song_bot_button",
                }
                (_req_dir / "request.json").write_text(
                    json.dumps(_meta, ensure_ascii=False), encoding="utf-8"
                )
                print(f"[movie->mahsa] queued {_req_id} url={url}", flush=True)
                await _mv_status(
                    "🎬 فرستادمش برای مهسا — خودش نگاهش می‌کنه و کارت کامل فیلم رو همین‌جا برات می‌فرسته."
                )
            except Exception as e:
                print(f"[movie->mahsa] queue failed: {type(e).__name__}: {e}", flush=True)
                await _mv_status("❌ نشد بفرستم برای مهسا — دوباره تلاش کن.")
            return
        finally:
            _MOVIE_BUSY.pop(_key, None)
            for p in frames:
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass
            if video_path:
                try:
                    Path(video_path).unlink(missing_ok=True)
                except Exception:
                    pass
        return

    # ─── رد کردن نتیجهٔ شناسایی و تلاش دوباره با دقت بالاتر ───
    if data == "mv_retry":
        url = s.get("_cur", {}).get("url") or s.get("url")
        if not url:
            await q.answer("❌ لینک ویدیو پیدا نشد — دوباره بفرست", show_alert=True)
            return
        if not MOVIE_OK:
            await q.answer("❌ ماژول فیلم‌یاب لود نشده", show_alert=True)
            return

        _key = (chat_id, url)
        if _key in _MOVIE_BUSY:
            await q.answer("⏳ همین الان دارم روش کار می‌کنم — صبر کن ☕")
            return

        await q.answer("🔁 دوباره با دقت بالاتر می‌گردم...")
        try:
            await q.message.delete()
        except Exception:
            pass
        wait_msg = await ctx.bot.send_message(
            chat_id, "🔁 در حال جستجوی دقیق‌تر — این بار با تمرکز روی گزینه‌های جایگزین…"
        )

        async def _mv_status2(text):
            try:
                await wait_msg.edit_text(text)
            except Exception:
                pass

        _MOVIE_BUSY[_key] = True
        video_path = None
        frames = []
        try:
            video_path = await mv_download_reel(url, dest_dir=None, status_cb=_mv_status2)
            if not video_path:
                await _mv_status2("❌ دانلود ناموفق بود. لینک را چک کن.")
                return

            await _mv_status2("🖼 فریم‌های بیشتری (با پوشش کامل‌تر) در می‌آرم…")
            # در حالت دقت بالا فریم‌های بیشتری می‌گیریم
            _HIGH_PCT = tuple(i * (100.0 / 20) for i in range(1, 20))
            frames = await asyncio.to_thread(
                mv_extract_frames, Path(video_path), MV_IMAGES_DIR, _HIGH_PCT
            )
            if not frames:
                await _mv_status2("❌ فریمی استخراج نشد.")
                return

            # تحویل به مهسا (به‌جای شناسایی داخلی بات که خراب است):
            # فریم‌ها + لینک در صف مهسا ذخیره می‌شود؛ او خودش نگاه می‌کند،
            # فیلم را پیدا می‌کند و کارت کامل را در همین چت می‌فرستد.
            try:
                _req_id = f"{chat_id}_{int(time.time())}"
                _req_dir = Path("/home/hatch/workspace/mahsa-movie/inbox") / _req_id
                _req_dir.mkdir(parents=True, exist_ok=True)
                for _fp in frames:
                    shutil.copy(_fp, _req_dir / Path(_fp).name)
                _meta = {
                    "request_id": _req_id,
                    "chat_id": chat_id,
                    "url": url,
                    "frames_dir": str(_req_dir),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "source": "song_bot_button_high",
                }
                (_req_dir / "request.json").write_text(
                    json.dumps(_meta, ensure_ascii=False), encoding="utf-8"
                )
                print(f"[movie->mahsa] queued {_req_id} url={url}", flush=True)
                await _mv_status2(
                    "🎬 فرستادمش برای مهسا — خودش نگاهش می‌کنه و کارت کامل فیلم رو همین‌جا برات می‌فرسته."
                )
            except Exception as e:
                print(f"[movie->mahsa] queue failed: {type(e).__name__}: {e}", flush=True)
                await _mv_status2("❌ نشد بفرستم برای مهسا — دوباره تلاش کن.")
            return
        finally:
            _MOVIE_BUSY.pop(_key, None)
            for p in frames:
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass
            if video_path:
                try:
                    Path(video_path).unlink(missing_ok=True)
                except Exception:
                    pass
        return

    if data == "ig_video_menu":
        if not s:
            await q.answer("منقضی شده", show_alert=True)
            return
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        if not inf:
            await q.answer("❌ اطلاعات ویدیو نیست", show_alert=True)
            return
        s["selected_q"] = set()
        kb, _ = build_quality_kb(inf, False, set(), batch=(s.get("mode") == "batch"))
        try:
            await q.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(kb))
        except Exception:
            await ctx.bot.send_message(
                chat_id,
                "⭐ کیفیت ویدیو رو انتخاب کن:",
                reply_markup=InlineKeyboardMarkup(kb),
            )
        return

    # ─── دکمه‌ی «این نیست؟ از جنسیس بیار» زیر آهنگِ پیداشده توسط خود بات ───
    if data.startswith("genretry:"):
        if not _is_owner_q:
            await q.answer("فقط مالک می‌تونه از جنسیس بیاره", show_alert=True)
            return
        _gurl = _GENESIS_RETRY_URLS.get(data[len("genretry:"):])
        if not _gurl:
            await q.answer("منقضی شده — لینک رو دوباره بفرست", show_alert=True)
            return
        await q.answer("🎵 میدمش به جنسیس...")
        _gw = None
        try:
            _gw = await tg_call(ctx.bot.send_message, chat_id, "⏳ جنسیس داره می‌گرده...")
        except Exception:
            pass
        _gfid = await _harvest_reel_link_from_genesis(_gurl)
        if _gw is not None:
            try:
                await _gw.delete()
            except Exception:
                pass
        if _gfid:
            await _send_genesis_reel_song(
                ctx, chat_id, f"reel:{_reel_shortcode(_gurl)}", _gfid)
        else:
            await tg_call(ctx.bot.send_message, chat_id, "❌ جنسیس هم نتونست اینو پیدا کنه")
        return

    if data.startswith("igms:"):
        if not s:
            await q.answer("منقضی شده", show_alert=True)
            return
        sel = data[5:]
        if sel == "cancel":
            try:
                await q.message.delete()
            except Exception:
                pass
            # در batch فقط این یکی رو رد کن، بقیه بمونن
            if s.get("mode") == "batch":
                s["idx"] = s.get("idx", 0) + 1
                await process_next_in_batch(update, ctx)
            else:
                SESS.pop(chat_id, None)
            return
        results = s.get("_ig_music_results") or []
        try:
            idx = int(sel)
        except ValueError:
            return
        if idx >= len(results):
            return
        chosen = results[idx]
        chosen_url = chosen.get("url") or chosen.get("webpage_url") or chosen.get("id")
        if not chosen_url:
            await q.answer("❌ لینک این نتیجه پیدا نشد", show_alert=True)
            return
        await q.answer("🎵 دانلود آهنگ...")
        try:
            await q.message.delete()
        except Exception:
            pass
        job = await _job_from_music_pick(chat_id, ctx, chosen)
        # وریفای قبل از ارسال (قانون پرهام): اگه این آهنگ از مسیر «پیدا کردن
        # آهنگ» اومده، اسنیپت صدای منبع رو به جاب بچسبون تا run_single_job
        # قبل از ارسال با فایل دانلودشده مقایسه‌ش کنه؛ نخوند → نفرست.
        _vsrc = _SONG_VERIFY_SRC.pop(s.get("url") or "", None)
        if _vsrc and job.get("is_audio"):
            job["verify_ref"] = _vsrc
        _gurl = s.get("_ig_music_results_genesis_url")
        if _gurl:
            _attach_genesis_retry(job, _gurl)
        if s.get("mode") == "batch":
            # مثل یوتیوب: بره تو صف جاب‌ها و لینک بعدی
            s.setdefault("jobs", []).append(job)
            s["idx"] = s.get("idx", 0) + 1
            await process_next_in_batch(update, ctx)
        else:
            _res = await run_single_job(update, ctx, job)
            if _res == "__mismatch__":
                await _send_mismatch_list(update, ctx, chat_id, results, "igms", "_ig_music_results")
            else:
                await send_spotify_link_if_available(chat_id, ctx, chosen.get("title") or "")
        return

    if data == "music_search":
        if not s:
            await ctx.bot.send_message(chat_id, "منقضی شده — لینک رو دوباره بفرست")
            return
        cur = s.get("_cur") or {}
        inf = cur.get("inf") or s.get("inf")
        url = cur.get("url") or s.get("url")
        if not inf or not url:
            await ctx.bot.send_message(chat_id, "❌ اطلاعات ویدیو نیست — دوباره لینک بفرست")
            return
        search_query = extract_song_query(inf)
        if search_query:
            await q.answer("🔍 در حال جستجو...")
            await search_and_send_music_options(chat_id, ctx, search_query, cb_prefix="ms", result_key="_music_results", update=update, auto_pick=True)
            return

        _key = (chat_id, url)
        if _key in _SONG_BUSY:
            await q.answer("⏳ همین الان دارم روش کار می‌کنم — صبر کن ☕")
            return
        await q.answer("🎧 دارم تشخیص می‌دم...")
        wait_msg = await ctx.bot.send_message(chat_id, "🎧 در حال شنیدن صدای ویدیو...")

        async def _status(text):
            try:
                await wait_msg.edit_text(text)
            except Exception:
                pass

        _SONG_BUSY[_key] = True
        try:
            search_query, audd_artist, audd_title, src, confident = await identify_song_from_url(url, on_status=_status, start_at=(_take_song_start_hint(chat_id, url) or 0.0))
        finally:
            _SONG_BUSY.pop(_key, None)
        try:
            await wait_msg.delete()
        except Exception:
            pass
        if search_query:
            await search_and_send_music_options(
                chat_id, ctx, search_query, cb_prefix="ms",
                result_key="_music_results", update=update,
                auto_pick=True,
                artist=audd_artist, title=audd_title,
                verify_url=url,
            )
            return
        if src == "download_error":
            SESS.setdefault(chat_id, {})["awaiting_song_query"] = "ms"
            await ctx.bot.send_message(
                chat_id,
                "🎵 دانلود صدای این ویدیو خراب شد (اتصال وسط کار قطع شد) — مشکل از تشخیص آهنگ نیست، هیچ صدایی دستم نرسید.\n\n"
                "چند لحظه دیگه دوباره امتحان کن؛ یا اگه اسم آهنگ یا چند کلمه از شعرش رو می‌دونی بفرست تا جستجو کنم 🔍",
            )
            return
        SESS.setdefault(chat_id, {})["awaiting_song_query"] = "ms"
        await ctx.bot.send_message(
            chat_id,
            "🎵 نه از اثر انگشت صدا و نه از روی متن/شعر نتونستم آهنگ رو پیدا کنم.\n\n"
            "اگه اسم آهنگ یا چند کلمه از شعرش رو می‌دونی بفرست تا جستجو کنم 🔍",
        )
        return

    if data.startswith("ms:"):
        sel = data[3:]
        if sel == "cancel":
            try:
                await q.message.delete()
            except Exception:
                pass
            SESS.pop(chat_id, None)
            return
        results = s.get("_music_results") or []
        idx = int(sel)
        if idx >= len(results):
            return
        chosen = results[idx]
        chosen_url = chosen.get("url") or chosen.get("webpage_url") or chosen.get("id")
        if not chosen_url:
            await q.answer("❌ لینک پیدا نشد", show_alert=True)
            return
        if "http" not in str(chosen_url):
            chosen_url = f"https://www.youtube.com/watch?v={chosen_url}"
        await q.answer("🎵 در حال دانلود موزیک...")
        try:
            await q.message.delete()
        except Exception:
            pass
        job = await _job_from_music_pick(chat_id, ctx, chosen)
        # وریفای قبل از ارسال (قانون پرهام): مثل مسیر igms — اسنیپت صدای
        # منبع رو به جاب بچسبون تا قبل از ارسال مقایسه بشه.
        _vsrc = _SONG_VERIFY_SRC.pop(s.get("url") or "", None)
        if _vsrc and job.get("is_audio"):
            job["verify_ref"] = _vsrc
        sess = SESS.get(chat_id) or {}
        if sess.get("mode") == "batch":
            sess.setdefault("jobs", []).append(job)
            sess["idx"] = sess.get("idx", 0) + 1
            await process_next_in_batch(update, ctx)
        else:
            _res = await run_single_job(update, ctx, job)
            if _res == "__mismatch__":
                await _send_mismatch_list(update, ctx, chat_id, results, "ms", "_music_results")
            else:
                await send_spotify_link_if_available(chat_id, ctx, chosen.get("title") or "")
        return

    if data.startswith("sub:"):
        job = s.pop("_pending_job", None)
        if not job:
            return
        if data == "sub:yes":
            cur = s.get("_cur") or {}
            inf_src = cur.get("inf") or s.get("inf") or {}
            langs = sorted(set(list((inf_src.get("subtitles") or {}).keys()) +
                               list((inf_src.get("automatic_captions") or {}).keys())))
            kb = [[InlineKeyboardButton(l, callback_data=f"sublang:{l}")] for l in langs[:12]]
            await q.edit_message_text("زبان زیرنویس را انتخاب کن:",
                                      reply_markup=InlineKeyboardMarkup(kb))
            return
        else:
            await finalize_job(update, ctx, job, del_msg=q.message)
            return

    if data.startswith("sublang:"):
        job = s.pop("_pending_job", None)
        if job:
            job["sub_lang"] = data.split(":", 1)[1]
            await finalize_job(update, ctx, job, del_msg=q.message)
        return

    # ─── زیرنویس فارسی ───
    if data.startswith("subx:"):
        job = s.pop("_pending_job", None)
        if not job:
            await q.answer("منقضی شده", show_alert=True)
            return
        mode = data.split(":", 1)[1]
        inf_src = job.get("inf") or s.get("inf") or {}
        auto = (inf_src.get("automatic_captions") or {})
        man = (inf_src.get("subtitles") or {})
        all_langs = list(man.keys()) + list(auto.keys())

        def _pick_lang(prefix):
            for L in all_langs:
                if L.startswith(prefix):
                    return L
            return None

        if mode == "no":
            job.pop("sub_lang", None)
            job.pop("burn_subs", None)
            job.pop("translate_fa", None)
        elif mode in ("fa_soft", "soft", "smart_fa"):
            # همیشه اول فارسی
            job["sub_lang"] = _pick_lang("fa") or "fa"
            job["burn_subs"] = False
            job["translate_fa"] = not bool(_pick_lang("fa"))  # اگه fa نبود بعداً از en ترجمه
            if not _pick_lang("fa") and _pick_lang("en"):
                job["sub_lang"] = _pick_lang("en")
                job["translate_fa"] = True
            await q.answer("🇮🇷 زیرنویس فارسی (نرم)", show_alert=False)
        elif mode in ("fa_burn", "burn"):
            job["sub_lang"] = _pick_lang("fa") or "fa"
            job["burn_subs"] = True
            job["translate_fa"] = not bool(_pick_lang("fa"))
            if not _pick_lang("fa") and _pick_lang("en"):
                job["sub_lang"] = _pick_lang("en")
                job["translate_fa"] = True
            await q.answer("🔥 فارسی چسبیده روی ویدیو", show_alert=False)
        elif mode == "smart_fa_tr":
            job["sub_lang"] = _pick_lang("en") or "en"
            job["burn_subs"] = True
            job["translate_fa"] = True
            await q.answer("در حال ترجمه انگلیسی → فارسی...", show_alert=False)
        await finalize_job(update, ctx, job, del_msg=q.message)
        return

    # ─── فصل‌های یوتیوب ───
    if data.startswith("ch:") or data == "show_chapters":
        if data == "show_chapters":
            inf = (s.get("_cur") or {}).get("inf") or s.get("inf") or {}
            chs = get_chapters(inf)
            if not chs:
                await q.answer("فصلی نداره", show_alert=True)
                return
            SESS[chat_id]["chapters"] = chs
            SESS[chat_id]["ch_selected"] = set()
            # job هنوز از کیفیت نیومده — فقط نمایش
            await q.edit_message_text(
                f"📑 {len(chs)} فصل:\n(بعد از انتخاب کیفیت می‌تونی فصل دانلود کنی)",
                reply_markup=InlineKeyboardMarkup(build_chapters_kb(chs, set())),
            )
            return
        action = data[3:]
        chs = s.get("chapters") or []
        selected = s.setdefault("ch_selected", set())
        if action == "all":
            selected.clear()
            selected.update(range(len(chs)))
        elif action == "none":
            selected.clear()
        elif action == "go":
            job = s.pop("_pending_job", None)
            if not job:
                await q.answer("منقضی", show_alert=True)
                return
            if selected:
                # هر فصل یک جاب جدا
                try:
                    await q.message.delete()
                except Exception:
                    pass
                ordered = sorted(selected)
                await ctx.bot.send_message(chat_id, f"🚀 دانلود {len(ordered)} فصل...")
                _gen0 = _CANCEL_GEN.get(str(chat_id), 0)
                for i in ordered:
                    if _CANCEL_GEN.get(str(chat_id), 0) != _gen0:
                        return  # لغو شد — فصل‌های بعدی نمی‌رن
                    if i >= len(chs):
                        continue
                    c = chs[i]
                    j = dict(job)
                    j["section"] = (c["start"], c["end"])
                    j["chapter_title"] = c["title"]
                    await run_single_job(update, ctx, j)
                SESS.pop(chat_id, None)
                return
            # بدون فصل → بازه دستی یا زیرنویس
            try:
                await q.message.delete()
            except Exception:
                pass
            SESS[chat_id]["awaiting_clip"] = [job]
            await ctx.bot.send_message(
                chat_id,
                "✂️ بازه زمانی می‌خوای؟\nمثال: `5:00-12:30`\nیا کل ویدیو:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🎬 کل ویدیو", callback_data="clip:full")],
                ]),
            )
            return
        else:
            try:
                idx = int(action)
            except ValueError:
                return
            if idx in selected:
                selected.remove(idx)
            else:
                selected.add(idx)
        try:
            await q.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(build_chapters_kb(chs, selected))
            )
        except Exception:
            pass
        return

    # ─── تکراری ───
    if data.startswith("dup:"):
        action = data.split(":")[1]
        if action == "cancel":
            SESS.pop(chat_id, None)
            try:
                await q.message.delete()
            except Exception:
                pass
            return
        mid = data.split(":")[2] if len(data.split(":")) > 2 else s.get("media_id")
        dups = s.get("dups") or find_duplicates(mid)
        if action == "open":
            if not dups:
                await q.answer("فایل پیدا نشد", show_alert=True)
                return
            p = dups[0].get("path")
            if p and os.path.exists(p):
                try:
                    with open(p, "rb") as f:
                        if p.lower().endswith((".mp3", ".m4a", ".ogg")):
                            await ctx.bot.send_audio(chat_id, audio=f, caption="📂 از فایل قبلی")
                        else:
                            await ctx.bot.send_document(chat_id, document=f, caption="📂 از فایل قبلی")
                except Exception as e:
                    await q.answer(str(e)[:100], show_alert=True)
            else:
                await q.answer("مسیر فایل نیست", show_alert=True)
            return
        if action == "share":
            if not dups or not dups[0].get("path"):
                await q.answer("فایل برای شیر نیست", show_alert=True)
                return
            SESS[chat_id] = {
                "share_pick": {
                    "path": dups[0]["path"],
                    "title": dups[0].get("title") or "فایل",
                    "kind": "file",
                }
            }
            await ctx.bot.send_message(chat_id, "تعداد کاربر لینک؟", reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("1", callback_data="shareuses:1"),
                 InlineKeyboardButton("2", callback_data="shareuses:2"),
                 InlineKeyboardButton("3", callback_data="shareuses:3"),
                 InlineKeyboardButton("5", callback_data="shareuses:5")],
                [InlineKeyboardButton("دلخواه", callback_data="shareuses:custom")],
            ]))
            return
        if action == "redownload":
            url = s.get("url")
            inf = s.get("inf")
            if not url:
                return
            SESS[chat_id] = {"mode": "single", "url": url, "inf": inf, "selected_q": set()}
            kb, _ = build_quality_kb(inf, False, set())
            try:
                await q.edit_message_text(
                    build_meta_text(inf, desc_max=600) + "\n\nکیفیت رو انتخاب کن:",
                    reply_markup=InlineKeyboardMarkup(kb),
                )
            except Exception:
                await ctx.bot.send_message(chat_id, build_meta_text(inf), reply_markup=InlineKeyboardMarkup(kb))
            return
        return

    # ─── خلاصه با هوش مصنوعی (AI) — دقیقا مثل خلاصه/Ask خود یوتیوب ───
    if data == "sum:video":
        if s is None:
            s = {}
            SESS[chat_id] = s
        url = (s.get("_cur") or {}).get("url") or s.get("url")
        inf = (s.get("_cur") or {}).get("inf") or s.get("inf") or {}
        if not url:
            await q.answer("لینک نیست", show_alert=True)
            return
        await q.answer("در حال ساخت خلاصه‌ی هوشمند...")
        wait = await ctx.bot.send_message(chat_id, "🤖 دارم از روی رونوشت واقعی ویدیو خلاصه‌ی هوشمند می‌سازم...")
        result, transcript, err = await ai_summarize_video(url, inf)
        if err or not result:
            # اگه AI شکست خورد (مثلاً سهمیه تموم شده)، از همون رونوشتی که قبلاً
            # گرفته شده (اگه گرفته شده باشه) خلاصه‌ی ساده بساز — بدون درخواست
            # دوباره به یوتیوب (که ریسک ۴۲۹ رو دوبرابر می‌کنه)
            simple = _simple_summary_from_text(transcript) if transcript else None
            if simple:
                await wait.edit_text(
                    f"⚠️ خلاصه‌ی AI ممکن نشد ({err or 'خطا'})؛ خلاصه‌ی ساده:\n\n{simple}"
                )
            else:
                await wait.edit_text(f"❌ خلاصه نشد: {err or 'رونوشت نبود'}")
            return
        s["_ai_ctx"] = {
            "transcript": transcript,
            "title": result.get("title") or "",
            "questions": result.get("questions") or [],
        }
        text = f"🤖 خلاصه‌ی هوشمند ویدیو:\n\n{result['summary']}"
        if result.get("key_points"):
            pts = "\n".join(f"• {p}" for p in result["key_points"])
            text += f"\n\n📌 نکات کلیدی:\n{pts}"
        kb = []
        for i, ques in enumerate(result.get("questions") or []):
            label = ques if len(ques) <= 60 else ques[:57] + "…"
            kb.append([InlineKeyboardButton(f"❓ {label}", callback_data=f"sumq:{i}")])
        kb.append([InlineKeyboardButton("✍️ سوال دلخواه بپرس", callback_data="sumq:custom")])
        kb.append([InlineKeyboardButton("🔁 دوباره خلاصه کن", callback_data="sum:video")])
        await wait.edit_text(text, reply_markup=InlineKeyboardMarkup(kb))
        return

    # ─── جواب به یکی از سوال‌های پیشنهادی زیر خلاصه‌ی AI ───
    if data.startswith("sumq:"):
        if s is None:
            await q.answer("این خلاصه منقضی شده، دوباره بزن رو «خلاصه با هوش مصنوعی».", show_alert=True)
            return
        ctxinfo = s.get("_ai_ctx") or {}
        arg = data.split(":", 1)[1]
        if arg == "custom":
            await q.answer()
            s["awaiting_ai_question"] = True
            await ctx.bot.send_message(chat_id, "✍️ سوالت درباره‌ی این ویدیو رو بنویس و بفرست:")
            return
        try:
            idx = int(arg)
            question = (ctxinfo.get("questions") or [])[idx]
        except (ValueError, IndexError):
            await q.answer("این سوال دیگه در دسترس نیست.", show_alert=True)
            return
        if not ctxinfo.get("transcript"):
            await q.answer("رونوشت این ویدیو دیگه در دسترس نیست.", show_alert=True)
            return
        await q.answer("در حال پاسخ...")
        wait = await ctx.bot.send_message(chat_id, f"❓ {question}\n\n🤖 در حال فکر کردن...")
        answer, err = await ai_answer_question(question, ctxinfo.get("transcript"), ctxinfo.get("title"))
        if err or not answer:
            await wait.edit_text(f"❌ جواب داده نشد: {err or 'خطا'}")
        else:
            await wait.edit_text(f"❓ {question}\n\n🤖 {answer}")
        return

    # ─── کتابخانه ───
    if data.startswith("lib:"):
        action = data.split(":", 1)[1]
        if action.startswith("send:"):
            idx = int(action.split(":")[1])
            items = s.get("lib_items") or []
            if idx < len(items):
                p = items[idx].get("path")
                if p and os.path.exists(p):
                    try:
                        with open(p, "rb") as f:
                            if p.lower().endswith((".mp3", ".m4a", ".ogg", ".flac")):
                                await ctx.bot.send_audio(chat_id, audio=f)
                            else:
                                await ctx.bot.send_document(chat_id, document=f)
                    except Exception as e:
                        await q.answer(str(e)[:120], show_alert=True)
                else:
                    await q.answer("فایل روی گوشی نیست", show_alert=True)
        return

async def finalize_job(update, ctx, job, del_msg=None):
    chat_id = update.effective_chat.id
    # کیفیت صدای آهنگ برای همه‌ی مسیرها: انتخاب ذخیره‌شده‌ی کاربر توی ماژول
    # موزیک، وگرنه پیش‌فرض همون ماژول — مثل مسیر اسپاتیفای.
    if job.get("is_audio") and not job.get("audio_quality"):
        try:
            _uid = update.effective_user.id if update.effective_user else None
            job["audio_quality"] = (
                _music.get_user_quality(_uid) if _uid else None
            ) or _music.DEFAULT_QUALITY
        except Exception:
            job["audio_quality"] = _music.DEFAULT_QUALITY
    # حذف خودکار پيام «زيرنويس بذارم؟»
    if del_msg:
        try:
            await del_msg.delete()
        except Exception:
            pass
    # ذخیره انتخاب برای دفعات بعد
    try:
        if job.get("url"):
            save_link_pref(job["url"], job)
    except Exception as e:
        print(f"[prefs] {e}", flush=True)
    s = SESS.get(chat_id)
    if s and s.get("mode") == "batch":
        s["jobs"].append(job)
        s["idx"] += 1
        await process_next_in_batch(update, ctx)
    else:
        # تكي
        SESS.pop(chat_id, None)
        await run_single_job(update, ctx, job)


async def handle_voice(update, ctx):
    """ویس/فایل صوتی ارسالی → تشخیص خودکار آهنگ."""
    _vuid = update.effective_user.id if update.effective_user else None
    if not ua.is_owner(_vuid) and not ua.has_perm(_vuid, "voice"):
        return  # غریبه/بدون دسترسی → stranger_gate جواب «سیکتیر» میده
    media = update.message.voice or update.message.audio
    if not media:
        return
    await _vf_identify(update, ctx, media.file_id, "audio")


async def handle_video(update, ctx):
    """ویدیو/ویدیونوت/فایل ویدیویی ارسالی → تشخیص خودکار آهنگ از صدای ویدیو."""
    _vuid = update.effective_user.id if update.effective_user else None
    if not ua.is_owner(_vuid) and not ua.has_perm(_vuid, "voice"):
        return  # غریبه/بدون دسترسی → stranger_gate جواب «سیکتیر» میده
    msg = update.message
    vid = msg.video or msg.video_note
    if not vid and msg.document and (msg.document.mime_type or "").startswith("video/"):
        vid = msg.document
    if not vid:
        return
    await _vf_identify(update, ctx, vid.file_id, "video")


async def _vf_identify(update, ctx, file_id, kind):
    """دکمه‌ی «🎵 پیدا کردن آهنگ» روی فایل ارسالی: دانلود فایل، تمیزکاری
    صدا، همون موتور تشخیص ریلز/ویس (_identify_from_audio_file)، بعد لیست
    آهنگ + دانلود با وریفای صدا."""
    chat_id = update.effective_chat.id
    wait = await ctx.bot.send_message(chat_id, "🎤 در حال تشخیص آهنگ...")
    _ts = int(datetime.now().timestamp())
    _dir = getattr(cfg, "DOWNLOAD_DIR", getattr(dl, "DOWNLOAD_DIR", "/tmp"))
    raw = os.path.join(_dir, f"vf_{chat_id}_{_ts}.src")
    clean = os.path.join(_dir, f"vf_{chat_id}_{_ts}.mp3")
    vkey = f"{kind}:{chat_id}:{_ts}"
    try:
        tg_file = await ctx.bot.get_file(file_id)
        await tg_file.download_to_drive(raw)
        _af = ("highpass=f=60,lowpass=f=17000,"
               "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.3,"
               "loudnorm=I=-15:TP=-1.5:LRA=11")
        try:
            _proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-i", raw, "-vn", "-ac", "1", "-ar", "44100",
                "-af", _af, "-b:a", "160k", clean,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(_proc.communicate(), timeout=300)
        except Exception as e:
            print(f"[vf-id] تمیزکاری ناموفق: {type(e).__name__} → فایل خام", flush=True)
        src_path = clean if (os.path.exists(clean) and os.path.getsize(clean) > 2000) else raw
        if kind == "video" and src_path == raw:
            await wait.edit_text(
                "❌ از این ویدیو صدایی درنیومد — یا صدا نداره یا فرمتش رو نتونستم بخونم.")
            return

        async def _vstatus(txt):
            try:
                await wait.edit_text(txt)
            except Exception:
                pass

        query, artist, title, source, confident = await _identify_from_audio_file(
            src_path, vkey, on_status=_vstatus)
        if not query:
            await wait.edit_text(
                "❌ آهنگی تشخیص داده نشد. فایل واضح‌تر و نزدیک‌تر به منبع صدا بفرست.")
            return
        _label = f"{artist} - {title}" if title else query
        await wait.edit_text(f"🎵 پیدا شد: {_label}\n🔍 در حال جستجو...")
        await search_and_send_music_options(
            chat_id, ctx, query,
            cb_prefix="ms", result_key="_music_results",
            update=update, auto_pick=True,
            artist=artist, title=title, verify_url=vkey,
        )
        if not confident:
            try:
                SESS.setdefault(chat_id, {})["url"] = vkey
            except Exception:
                pass
    except Exception as e:
        try:
            await wait.edit_text(f"❌ خطا در تشخیص: {e}")
        except Exception:
            pass
    finally:
        for _p in (raw, clean):
            try:
                if _p and os.path.exists(_p):
                    os.remove(_p)
            except Exception:
                pass


XRAY_CONFIG_PATH = os.path.join(
    getattr(dl, "SCRIPT_DIR", os.path.dirname(os.path.abspath(__file__))),
    "xray_tunnel_config.json",
)
_xray_process = None


def _port_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def start_internal_tunnel():
    """
    به‌جای وابستگی به اپ v2box (که باید دستی روشن باشه)، خود ربات با xray-core
    و یکی از کانفیگ‌های ذخیره‌شده (با انتخاب خودکار کمترین پینگ بین چند سرور
    و fallback خودکار) یه تونل محلی رو پورت 10810 می‌سازه. اگه از قبل چیزی رو
    این پورت گوش می‌ده (مثلاً خود v2box دستی روشنه)، دست بهش نمی‌زنیم.
    """
    global _xray_process
    if _port_open("127.0.0.1", 10810):
        print("[tunnel] یه چیزی از قبل رو پورت 10810 هست (احتمالاً v2box) - همون استفاده می‌شه.", flush=True)
        return True

    xray_bin = shutil.which("xray")
    if not xray_bin:
        print(
            "[tunnel] باینری xray پیدا نشد. یا v2box رو دستی روشن کن، یا xray رو نصب کن "
            "(pkg install xray یا از github.com/XTLS/Xray-core دانلود کن).",
            flush=True,
        )
        return False
    if not os.path.exists(XRAY_CONFIG_PATH):
        print(f"[tunnel] فایل کانفیگ پیدا نشد: {XRAY_CONFIG_PATH}", flush=True)
        return False

    try:
        _xray_process = subprocess.Popen(
            [xray_bin, "run", "-c", XRAY_CONFIG_PATH],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        print(f"[tunnel] اجرای xray ناموفق: {e}", flush=True)
        return False

    for _ in range(20):
        if _port_open("127.0.0.1", 10810):
            print("[tunnel] تونل داخلی xray بالا اومد (127.0.0.1:10810).", flush=True)
            return True
        time.sleep(0.5)
    print("[tunnel] بعد از ۱۰ ثانیه تونل هنوز آماده نشد؛ همه‌ی سرورهای داخل کانفیگ شاید خراب/بلاک باشن.", flush=True)
    return False


def stop_internal_tunnel():
    global _xray_process
    if _xray_process:
        try:
            _xray_process.terminate()
        except Exception:
            pass
        _xray_process = None


def _sweep_stale_downloads():
    """جاروی شروع ربات: فایل‌های قدیمی پوشه دانلود پاک می‌شن تا volume پر نشه.

    فایل‌های کاتالوگ اینستا (برای لینک‌های اشتراک) دست نمی‌خورن؛ بقیه
    (یوتیوب و...) که از CLEANUP_AFTER_HOURS ساعت قدیمی‌ترن حذف می‌شن.
    """
    try:
        max_age = float(getattr(cfg, "CLEANUP_AFTER_HOURS", 6)) * 3600
    except (TypeError, ValueError):
        max_age = 6 * 3600
    if max_age <= 0:
        return
    try:
        keep = set()
        for e in load_ig_catalog():
            p = (e or {}).get("path")
            if p:
                keep.add(os.path.abspath(p))
        ddir = getattr(cfg, "DOWNLOAD_DIR", None) or os.path.join(
            getattr(cfg, "BASE_DIR", "/app"), "downloads")
        now = time.time()
        n, freed = 0, 0
        for root, _dirs, files in os.walk(ddir):
            for fn in files:
                fp = os.path.abspath(os.path.join(root, fn))
                if fp in keep:
                    continue
                try:
                    if now - os.path.getmtime(fp) < max_age:
                        continue
                    freed += os.path.getsize(fp)
                    os.remove(fp)
                    n += 1
                except Exception:
                    pass
        if n:
            print(f"[sweep] {n} فایل قدیمی پاک شد ({freed/1048576:.0f}MB آزاد شد).", flush=True)
    except Exception as exc:
        print(f"[sweep] خطا: {exc}", flush=True)



# ---- اینستاگرام: عکس پروفایل ----
class _IgProfileFilter(filters.UpdateFilter):
    """لینک پروفایل اینستا یا @یوزرنیم — فقط برای مالک/کاربرای مجاز."""

    def filter(self, update):
        if not IGP_OK:
            return False
        msg = update.effective_message
        if not msg or not msg.text:
            return False
        user = update.effective_user
        if not user:
            return False
        if not (ua.is_owner(user.id) or ua.has_perm(user.id, "igpic")):
            return False
        return bool(_igp.extract_usernames(msg.text))


async def ig_profile_handler(update, ctx):
    _uid = update.effective_user.id if update.effective_user else None
    if not (ua.is_owner(_uid) or ua.has_perm(_uid, "igpic")):
        await update.message.reply_text("سیکتیر")
        return
    text = update.message.text or ""
    if text.startswith("/"):
        parts = text.split(None, 1)
        text = parts[1] if len(parts) > 1 else ""
    targets = _igp.extract_usernames(text)
    if not targets:
        await update.message.reply_text(
            "📸 یه لینک پروفایل اینستا یا @یوزرنیم بفرست تا عکس پروفایلش رو بگیرم.")
        return
    for uname in targets:
        prof = await asyncio.to_thread(_igp.fetch_profile, uname)
        if not prof:
            await update.message.reply_text(f"❌ @{uname} پیدا نشد یا خطا خورد.")
            continue
        caption = _igp.build_caption(prof)
        raw_pic = await asyncio.to_thread(
            _igp.download_pic, prof.get("profile_pic_url", ""))
        if raw_pic:
            pic, _ext = _igp.to_file_bytes(raw_pic)
            await update.message.reply_document(
                document=InputFile(pic, filename=f"{prof['username']}_profile{_ext}"),
                caption=caption,
                read_timeout=120, write_timeout=120,
            )
        else:
            await update.message.reply_text(caption)
        dossier = _igp.build_full_dossier(prof, raw_pic)
        for i in range(0, len(dossier), 4000):
            await update.message.reply_text(dossier[i:i + 4000])


async def _whitelist_gate(update, ctx):
    """گیت سراسری لیست مجاز: فقط مالک و کاربرایی که توی پنل /users ثبت شدن
    می‌تونن از ربات استفاده کنن؛ غریبه‌ها همه‌جا (دانلود، موزیک، اینلاین،
    دکمه‌ها) بسته‌ان و فقط «سیکتیر» می‌گیرن.
    استثنا: لینک اشتراکی که مالک ساخته (s_...) و ورود رمز اون — اون لینک+رمز
    خودش مجوزه و گیرنده نباید نیاز به ثبت داشته باشه."""
    user = update.effective_user
    if user is None:
        return
    uid = user.id
    if ua.is_owner(uid) or ua.is_managed(uid):
        return
    msg = update.effective_message
    chat = update.effective_chat
    if msg is not None and chat is not None:
        txt = (msg.text or "").strip()
        parts = txt.split()
        if len(parts) > 1 and parts[0].startswith("/start") and parts[1].startswith("s_"):
            return
        s0 = SESS.get(chat.id)
        if s0 and s0.get("mode") == "share_pw" and txt:
            return
    try:
        if update.callback_query is not None:
            await update.callback_query.answer("سیکتیر")
        elif update.inline_query is not None:
            await update.inline_query.answer([], cache_time=5)
        elif msg is not None:
            await msg.reply_text("سیکتیر")
    except Exception:
        pass
    raise ApplicationHandlerStop


def main():
    # نسخه مستقیم: بدون تونل داخلی xray
    # ترافیک از VPN/فیلترشکن سیستم گوشی رد می‌شه
    # HOST FIX (Mahsa VM): keep proxy env when BOT_KEEP_PROXY=1 — this host's
    # direct egress is intercepted, the proxy is the only working way out.
    if os.environ.get("BOT_KEEP_PROXY") != "1":
        for k in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            os.environ.pop(k, None)

    _sweep_stale_downloads()

    def build_app():
        from telegram.request import HTTPXRequest
        # حالت سرور محلی Bot API (آپلود یک‌جای تا ~۲ گیگ): تایم‌اوت‌ها بلندتر.
        _local = bool(getattr(cfg, "TELEGRAM_LOCAL_API", False))
        _big = 1800.0 if _local else 15.0
        # تایم‌اوت بلندتر برای شبکه ضعیف ایران
        req = HTTPXRequest(
            connect_timeout=15.0,
            read_timeout=_big,
            write_timeout=_big,
            pool_timeout=15.0,
        )
        b = (
            Application.builder()
            .token(cfg.BOT_TOKEN)
            .request(req)
            .get_updates_request(req)
            .concurrent_updates(True)
        )
        if _local:
            _base = str(getattr(cfg, "LOCAL_API_URL", "http://127.0.0.1:8081")).rstrip("/")
            b = b.base_url(f"{_base}/bot").base_file_url(f"{_base}/file/bot").local_mode(True)
        a = b.build()
        # گیت لیست مجاز — قبل از همه‌ی هندلرها (حتی گروه ‎-۱‎)
        a.add_handler(TypeHandler(Update, _whitelist_gate), group=-2)
        # فیلتر تلگرام فقط آیدی عددی می‌گیره؛ آیدی رشته‌ای پلتفرم‌های دیگه
        # از گیت _whitelist_gate (مقایسه‌ی رشته‌ای) رد می‌شه
        _owner_ints = [int(x) for x in cfg.OWNER_ID if str(x).lstrip("-").isdigit()]
        owner_f = filters.User(user_id=_owner_ints)
        limited_ids = [int(x) for x in set(getattr(cfg, "LIMITED_USERS", ()) or ())
                       if str(x).lstrip("-").isdigit()]
        allowed_f = filters.User(user_id=list(set(_owner_ints + limited_ids))) if limited_ids else owner_f
        a.add_handler(CommandHandler("start", start_cmd))
        a.add_handler(CommandHandler("help", help_cmd))
        # ---- owner user-management ----
        a.add_handler(CommandHandler("cancel", cancel_cmd))
        a.add_handler(CommandHandler("users", users_cmd))
        a.add_handler(CallbackQueryHandler(ua_callback, pattern=r"^ua:"))
        # ---- merged music features (public) — registered BEFORE owner-gated handlers
        a.add_handler(CommandHandler("music", _music.music_cmd))
        a.add_handler(CommandHandler("settings", _music.settings_cmd))
        a.add_handler(CommandHandler("mystats", _music.mystats_cmd))
        a.add_handler(CommandHandler("mstats", _music.stats_cmd))
        a.add_handler(CallbackQueryHandler(_music.on_callback, pattern=_music.MUSIC_CB_PATTERN))
        a.add_handler(CommandHandler("igpic", ig_profile_handler))
        a.add_handler(CommandHandler("hvkey", _hvkey_cmd))
        a.add_handler(CommandHandler("hvfail", _hvkey_cmd))
        a.add_handler(MessageHandler(filters.AUDIO, _harvest_capture), group=-1)
        a.add_handler(MessageHandler(_IgProfileFilter(), ig_profile_handler))
        a.add_handler(MessageHandler(_music.music_url_filter(), _music.music_link_handler))
        a.add_handler(InlineQueryHandler(_music.on_inline))
        # ---- bridge handlers (owner-gated as before)
        a.add_handler(CallbackQueryHandler(button))
        a.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
        a.add_handler(MessageHandler(
            filters.VIDEO | filters.VIDEO_NOTE | filters.Document.VIDEO,
            handle_video))
        a.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))

        # غیر از مالک: فقط جوابِ «سیکتیر»
        # استثنا: کسی که لینک اشتراک رو باز کرده و منتظر رمزه — باید رمزش خونده بشه
        # و فایل براش بره، وگرنه لینک اشتراک برای غیرِ مالک همیشه به «سیکتیر» می‌خورد.
        async def stranger_gate(update, ctx):
            if not update.message:
                return
            chat_id = update.effective_chat.id
            s0 = SESS.get(chat_id)
            if s0 and s0.get("mode") == "share_pw" and (update.message.text or "").strip():
                sid = s0.get("share_id")
                SESS.pop(chat_id, None)
                try:
                    await deliver_share(update, ctx, sid,
                                        password=update.message.text.strip())
                except Exception as e:
                    print(f"[share] تحویل به غریبه ناموفق: {e}", flush=True)
                return
            try:
                await update.message.reply_text("سیکتیر")
            except Exception:
                pass

        a.add_handler(MessageHandler(filters.ALL & ~owner_f, stranger_gate))

        async def on_error(update, context):
            from telegram.error import NetworkError, TimedOut, Conflict
            err = context.error
            print(f"[error-handler] {type(err).__name__}: {err}", flush=True)
            if isinstance(err, (NetworkError, TimedOut)):
                # فقط لاگ؛ tg_call و _runner دوباره تلاش می‌کنن
                return
            if isinstance(err, Conflict):
                print("[error-handler] conflict — نمونهٔ دیگری از ربات در حال اجراست", flush=True)
                return
            # بقیه خطاها
            try:
                if update and getattr(update, "effective_chat", None):
                    await context.bot.send_message(
                        update.effective_chat.id,
                        f"⚠️ خطای موقت: {type(err).__name__}\nدوباره تلاش می‌کنم...",
                    )
            except Exception:
                pass

        a.add_error_handler(on_error)
        return a

    # انتقال فایل‌های قدیمی کنار اسکریپت به bot_data ثابت
    try:
        old_dir = getattr(dl, "SCRIPT_DIR", os.path.dirname(os.path.abspath(__file__)))
        mapping = {
            ".dl_history.json": HISTORY_FILE,
            ".dl_link_prefs.json": LINK_PREFS_FILE,
            ".dl_shares.json": SHARE_FILE,
            ".dl_ig_catalog.json": IG_CATALOG_FILE,
            ".dl_stats.json": STATS_FILE,
            ".dl_upload_speed.json": _upload_speed_path(),
        }
        for old_name, new_path in mapping.items():
            old_path = os.path.join(old_dir, old_name)
            if os.path.isfile(old_path) and not os.path.isfile(new_path):
                try:
                    shutil.copy2(old_path, new_path)
                    print(f"[data] منتقل شد: {old_name} → {new_path}", flush=True)
                except Exception as e:
                    print(f"[data] انتقال {old_name} ناموفق: {e}", flush=True)
    except Exception as e:
        print(f"[data] migrate: {e}", flush=True)

    print(f"ربات بریج دانلودر روشن شد (حالت مستقیم — VPN گوشی).", flush=True)
    print(f"💾 داده‌های دائمی: {DATA_DIR}", flush=True)

    async def _runner(app):
        import asyncio as _asyncio
        from telegram.error import NetworkError, TimedOut, Conflict
        while True:
            try:
                async with app:
                    await app.start()
                    try:
                        # یوزرنیم واقعی ربات رو مستقیم از تلگرام می‌گیریم — دیگه
                        # به BOT_USERNAME تو کانفیگ (که چندبار غلط تایپ شده بود) وابسته نیست
                        try:
                            me = await app.bot.get_me()
                            if me and me.username:
                                global BOT_USERNAME
                                BOT_USERNAME = me.username
                                _music.BOT_USERNAME = me.username
                                print(f"[startup] یوزرنیم ربات: @{BOT_USERNAME}", flush=True)
                        except Exception as e:
                            print(f"[startup] get_me ناموفق، از BOT_USERNAME کانفیگ استفاده می‌شه: {e}", flush=True)
                        # منوی دستورات برای مالک‌ها — پنل مدیریت دسترسی: /users
                        try:
                            from telegram import BotCommand as _BC, BotCommandScopeChat as _BCS
                            _cmds = [_BC("start", "🏠 منوی اصلی"),
                                     _BC("users", "👥 مدیریت دسترسی کاربران"),
                                     _BC("help", "❓ راهنما")]
                            for _oid in list(getattr(cfg, "OWNER_ID", ()) or ()):
                                try:
                                    await app.bot.set_my_commands(
                                        _cmds, scope=_BCS(chat_id=int(_oid)))
                                except Exception:
                                    pass
                        except Exception:
                            pass
                        # delete_webhook هم با retry
                        while True:
                            try:
                                await app.bot.delete_webhook(drop_pending_updates=True)
                                break
                            except (NetworkError, TimedOut) as e:
                                print(f"[reconnect] delete_webhook: {e}", flush=True)
                                await _asyncio.sleep(5)
                        await app.updater.start_polling(
                            drop_pending_updates=True,
                            allowed_updates=["message", "callback_query", "inline_query"],
                            timeout=10,
                            bootstrap_retries=0,
                        )
                        while app.updater.running:
                            await _asyncio.sleep(1)
                    finally:
                        try:
                            await app.stop()
                        except Exception:
                            pass
                # polling تموم شد بدون ارور شبکه → خروج
                break
            except (NetworkError, TimedOut) as e:
                print(f"[reconnect] {e} — دوباره وصل می‌شم...", flush=True)
                await _asyncio.sleep(5)
                continue
            except Conflict as e:
                print(f"[conflict] یه نمونه‌ی دیگه از این ربات در حال اجراست: {e}", flush=True)
                await _asyncio.sleep(15)
                continue
            except Exception as e:
                print(f"[runner] {type(e).__name__}: {e} — ۵ ثانیه بعد دوباره...", flush=True)
                await _asyncio.sleep(5)
                continue

    import asyncio as _asyncio
    _asyncio.run(_runner(build_app()))


if __name__ == "__main__":
    main()
