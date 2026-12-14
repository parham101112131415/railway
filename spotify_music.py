"""Spotify -> MP3 module for bridge_bot (merged single-bot).
Public music features: track/album/playlist links, text search, quality select (128/192/320),
per-user default quality (/settings), download progress, per-user download queue,
full track info captions, nightcore/slowed variants, similar songs, lyrics,
inline mode, admin stats (/stats).

Run: python3 bot.py   (token built in; BOT_TOKEN / ADMIN_ID env overrides work)
"""
import logging
import asyncio
import os
import re
import json
import tempfile
import subprocess
import urllib.request
import urllib.parse
from datetime import datetime

try:
    import imageio_ffmpeg
    _FF = _FF
except Exception:
    import shutil as _shutil
    _FF = _shutil.which("ffmpeg") or "ffmpeg"
from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup,
                      InlineQueryResultArticle, InputTextMessageContent,
                      InputFile)
from telegram.ext import (ApplicationBuilder, CommandHandler, MessageHandler,
                          CallbackQueryHandler, InlineQueryHandler,
                          ContextTypes, filters)

FF = _FF
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

SP_RE = re.compile(r"open\.spotify\.com/(track|album|playlist|artist)/([A-Za-z0-9]+)")
YT_RE = re.compile(r"(youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})")
SC_RE = re.compile(r"soundcloud\.com/([A-Za-z0-9_.\-/]+)")
APPLE_RE = re.compile(r"music\.apple\.com/[a-z]{2}/(?:album|song)/[^/\s]+/(\d+)(?:\?i=(\d+))?")
DEEZER_RE = re.compile(r"deezer\.com/(?:[a-z]{2}/)?track/(\d+)")
URL_RE = re.compile(r"https?://[^\s]+")

# اگر DATA_DIR ست نشده ولی والیوم پایدار /data هست (ریلوی)، تنظیمات روی
# همون والیوم می‌رن — /tmp با هر ریدیپلوی پاک می‌شه و تنظیم ۳۲۰ گم می‌شد.
DATA_DIR = os.environ.get("DATA_DIR") or ("/data" if os.path.isdir("/data") else "/tmp/spotibot_data")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STATS_FILE = os.path.join(DATA_DIR, "stats.json")
PENDING_FILE = os.path.join(DATA_DIR, "track_pending.json")
# ADMIN_ID replaced by OWNER_IDS (set by bridge_bot)

QUALITIES = ["128", "192", "320"]
DEFAULT_QUALITY = "192"

BOT_USERNAME = ""  # set by bridge_bot at startup
OWNER_IDS = set()  # set by bridge_bot from cfg.OWNER_ID

# دسترسی کاربر مدیریت‌شده (لیست /users در bridge_bot) — اگه ماژول تنها اجرا
# بشه و user_access نباشه، رفتار قدیمی (باز برای همه) حفظ می‌شه.
try:
    import user_access as _ua
except Exception:
    _ua = None


def _is_owner(uid):
    if uid is None:
        return False
    if _ua is not None and _ua.is_owner(uid):
        return True
    return str(uid) in {str(o) for o in OWNER_IDS}


def _allowed(uid, perm="music"):
    """مالک همیشه؛ کاربر مدیریت‌شده فقط با دسترسی مربوطه."""
    if _ua is None:
        return True
    return _is_owner(uid) or _ua.has_perm(uid, perm)


_PLATFORM_BASES = {
    "telegram": "https://t.me",
    "rubika": "https://rubika.ir",
    "bale": "https://ble.ir",
}


def build_deep_link(payload):
    """لینک شروع ربات روی پلتفرم جاری (PLATFORM / SHARE_LINK_BASE از env)."""
    if not BOT_USERNAME:
        return ""
    base = (os.environ.get("SHARE_LINK_BASE") or "").strip()
    if base:
        if "{" in base:
            return base.format(username=BOT_USERNAME, share_id=payload,
                               payload=payload)
        return f"{base.rstrip('/')}/{BOT_USERNAME}?start={payload}"
    platform = (os.environ.get("PLATFORM") or "telegram").strip().lower()
    root = _PLATFORM_BASES.get(platform, "https://t.me")
    return f"{root}/{BOT_USERNAME}?start={payload}"


# لغو دانلود موزیک: رویدادهای در حال اجرا به تفکیک چت + نسل لغو برای
# صف‌ها (کالکشن/چند لینک) که بین آهنگ‌ها چک می‌شه.
import threading as _threading
_MUSIC_CANCEL_EVENTS = {}  # chat_id(str) -> set[threading.Event]
_MUSIC_CANCEL_GEN = {}     # chat_id(str) -> int


def cancel_chat(chat_id):
    """همه‌ی دانلودهای موزیک این چت رو لغو کن (دکمه لغو/دستور /cancel)."""
    key = str(chat_id)
    _MUSIC_CANCEL_GEN[key] = _MUSIC_CANCEL_GEN.get(key, 0) + 1
    for ev in list(_MUSIC_CANCEL_EVENTS.get(key, ())):
        ev.set()


def _cancel_gen(chat_id):
    return _MUSIC_CANCEL_GEN.get(str(chat_id), 0)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("spotibot")


# ---------------------------------------------------------------- storage ---
def _load_json(path, default):
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        log.warning("load %s failed: %s", path, e)
    return default


def _save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        log.warning("save %s failed: %s", path, e)


def get_user_quality(user_id):
    s = _load_json(SETTINGS_FILE, {})
    return s.get(str(user_id), {}).get("quality")


def set_user_quality(user_id, quality):
    s = _load_json(SETTINGS_FILE, {})
    u = s.get(str(user_id), {})
    u["quality"] = quality
    s[str(user_id)] = u
    _save_json(SETTINGS_FILE, s)


def record_download(user_id, artist=None):
    st = _load_json(STATS_FILE, {"total_downloads": 0, "users": {}})
    st["total_downloads"] = st.get("total_downloads", 0) + 1
    users = st.setdefault("users", {})
    u = users.get(str(user_id), {"count": 0, "first": None, "last": None, "artists": {}})
    now = datetime.utcnow().isoformat(timespec="seconds")
    u["count"] += 1
    u["last"] = now
    if not u.get("first"):
        u["first"] = now
    if artist:
        arts = u.setdefault("artists", {})
        arts[artist] = arts.get(artist, 0) + 1
    users[str(user_id)] = u
    _save_json(STATS_FILE, st)


# ---------------------------------------------------------------- http -------
def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def _embed_json(kind, sid):
    """Return parsed __NEXT_DATA__ dict (or None)."""
    try:
        raw = http_get(f"https://open.spotify.com/embed/{kind}/{sid}").decode("utf-8", "ignore")
        m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', raw, re.S)
        if m:
            return json.loads(m.group(1))
    except Exception as e:
        log.warning("embed %s/%s failed: %s", kind, sid, e)
    return None


def _entity(d):
    try:
        return d["props"]["pageProps"]["state"]["data"]["entity"]
    except Exception:
        return {}


def spotify_track_info(track_id):
    """Return dict with title, artist, cover_url, album, year, duration, track_no."""
    info = {"title": None, "artist": None, "cover_url": None,
            "album": None, "year": None, "duration": None, "track_no": None}
    d = _embed_json("track", track_id)
    ent = _entity(d) if d else {}
    if ent:
        info["title"] = ent.get("title") or ent.get("name")
        arts = ent.get("artists") or []
        info["artist"] = ", ".join(a.get("name", "") for a in arts) if arts else None
        alb = ent.get("album") or {}
        info["album"] = alb.get("name")
        dur = ent.get("duration_ms") or ent.get("duration")
        if dur:
            try:
                info["duration"] = fmt_duration(int(dur) // 1000 if int(dur) > 10000 else int(dur))
            except Exception:
                pass
        info["track_no"] = ent.get("track_number") or ent.get("trackNumber")
        rd = ent.get("release_date") or alb.get("release_date") or ""
        if rd and len(rd) >= 4:
            info["year"] = rd[:4]
    # cover + fallbacks via oembed
    try:
        raw = http_get(f"https://open.spotify.com/oembed?url=https://open.spotify.com/track/{track_id}").decode("utf-8", "ignore")
        od = json.loads(raw)
        info["cover_url"] = od.get("thumbnail_url")
        if not info["title"]:
            info["title"] = od.get("title")
        if not info["artist"]:
            info["artist"] = od.get("author_name") or "Unknown"
    except Exception as e:
        log.warning("oembed failed: %s", e)
        if not info["artist"]:
            info["artist"] = "Unknown"
    if not info["title"]:
        return None
    return info


def spotify_collection_tracks(kind, sid, limit=15):
    """Return (collection_name, [(title, artist), ...]) for album/playlist."""
    d = _embed_json(kind, sid)
    ent = _entity(d) if d else {}
    name = ent.get("title") or ent.get("name") or kind
    tracks = []

    def _pull(items):
        for it in items or []:
            t = it.get("track") or it
            title = t.get("title") or t.get("name")
            arts = t.get("artists") or []
            artist = ", ".join(a.get("name", "") for a in arts) if arts else ""
            if title:
                tracks.append((title, artist or "Unknown"))

    # try several known shapes
    for key in ("tracks", "items"):
        v = ent.get(key)
        if isinstance(v, dict):
            _pull(v.get("items"))
        elif isinstance(v, list):
            _pull(v)
    # nested data shapes
    try:
        data = d["props"]["pageProps"]["state"]["data"]
        for k in ("trackList", "tracks", "items"):
            v = data.get(k)
            if isinstance(v, list):
                _pull(v)
    except Exception:
        pass
    # dedupe, keep order
    seen, out = set(), []
    for t in tracks:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return name, out[:limit]


def fmt_duration(sec):
    try:
        m, s = divmod(int(sec), 60)
        return f"{m}:{s:02d}"
    except Exception:
        return ""


def apple_music_info(url):
    """Extract track metadata from an Apple Music URL via iTunes Lookup API."""
    m = APPLE_RE.search(url)
    if not m:
        return None
    track_id = m.group(2) or m.group(1)
    try:
        raw = http_get(f"https://itunes.apple.com/lookup?id={track_id}&entity=song", timeout=20)
        d = json.loads(raw.decode("utf-8", "ignore"))
        res = (d.get("results") or [{}])[0]
        if not res.get("trackName"):
            return None
        art = (res.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        return {"title": res.get("trackName"), "artist": res.get("artistName") or "Unknown",
                "cover_url": art or None, "album": res.get("collectionName"),
                "year": (res.get("releaseDate") or "")[:4] or None,
                "duration": fmt_duration((res.get("trackTimeMillis") or 0) // 1000),
                "track_no": res.get("trackNumber"), "sid": f"am:{track_id}"}
    except Exception as e:
        log.warning("apple music lookup failed: %s", e)
    return None


def deezer_track_info(track_id):
    """Track metadata via public Deezer API (no auth)."""
    try:
        raw = http_get(f"https://api.deezer.com/track/{track_id}", timeout=20)
        d = json.loads(raw.decode("utf-8", "ignore"))
        if not d.get("title"):
            return None
        artist = (d.get("artist") or {}).get("name") or "Unknown"
        album = d.get("album") or {}
        return {"title": d.get("title"), "artist": artist,
                "cover_url": album.get("cover_big") or album.get("cover"),
                "album": album.get("title"),
                "year": (d.get("release_date") or "")[:4] or None,
                "duration": fmt_duration(d.get("duration") or 0),
                "track_no": d.get("track_position"), "sid": f"dz:{track_id}"}
    except Exception as e:
        log.warning("deezer lookup failed: %s", e)
    return None


def soundcloud_info(url):
    """Track metadata via yt-dlp (no download)."""
    try:
        r = subprocess.run(
            ["yt-dlp", url, "--print", "%(title)s|%(uploader)s|%(duration_string)s|%(thumbnail)s",
             "--no-playlist", "-q", "--js-runtimes", "deno,node"],
            capture_output=True, text=True, timeout=60)
        line = (r.stdout or "").strip().splitlines()
        if not line:
            return None
        parts = line[0].split("|")
        title = parts[0].strip() if len(parts) > 0 else ""
        if not title or title == "NA":
            return None
        # SoundCloud titles are often "Artist - Title"
        artist, t = "Unknown", title
        if " - " in title:
            artist, t = [x.strip() for x in title.split(" - ", 1)]
        import hashlib as _hl
        skey = _hl.md5(url.encode()).hexdigest()[:10]
        _pending["sc" + skey] = url
        _pending_save()
        return {"title": t, "artist": artist or "Unknown",
                "cover_url": parts[3].strip() if len(parts) > 3 and parts[3].strip() != "NA" else None,
                "album": None, "year": None,
                "duration": parts[2].strip() if len(parts) > 2 else None,
                "track_no": None, "sid": f"sc:{skey}", "sc_url": url}
    except Exception as e:
        log.warning("soundcloud info failed: %s", e)
    return None


def build_caption(info, quality):
    lines = [f"🎵 {info['artist']} – {info['title']}"]
    if info.get("album"):
        lines.append(f"💿 آلبوم: {info['album']}")
    meta = []
    if info.get("release_date"):
        meta.append(f"📅 {info['release_date']}")
    elif info.get("year"):
        meta.append(f"📅 {info['year']}")
    if info.get("duration"):
        meta.append(f"⏱ {info['duration']}")
    if info.get("track_no"):
        meta.append(f"🔢 ترک {info['track_no']}")
    if meta:
        lines.append(" | ".join(meta))
    extra = []
    if info.get("genre"):
        extra.append(f"🎼 {info['genre']}")
    if info.get("bpm"):
        try:
            extra.append(f"🥁 {int(round(float(info['bpm'])))} BPM")
        except Exception:
            pass
    if info.get("isrc"):
        extra.append(f"🆔 {info['isrc']}")
    if extra:
        lines.append(" | ".join(extra))
    lines.append(f"🎧 کیفیت: {quality}kbps")
    return "\n".join(lines)


# ---------------------------------------------------------------- yt-dlp ----
def download_mp3(query, out_mp3, quality="192", progress_cb=None, direct_url=None, cancel_event=None):
    """Download + convert to mp3. progress_cb(pct:int) called on milestones.
    If direct_url is given, download it instead of ytsearch1:query."""
    target = direct_url if direct_url else "ytsearch1:" + query
    base_cmd = ["yt-dlp", target, "-x", "--audio-format", "mp3",
                "--audio-quality", f"{quality}K",
                "--ffmpeg-location", FF, "-o", out_mp3.replace(".mp3", ".%(ext)s"),
                "--no-playlist", "--js-runtimes", "deno,node",
                "--newline", "--progress"]
    # HOST FIX (Mahsa VM): same TLS-forging egress proxy as bridge_bot's
    # BOT_NO_CHECK_CERT patch, but for this CLI subprocess.
    if os.environ.get("BOT_NO_CHECK_CERT") == "1":
        base_cmd.append("--no-check-certificates")
    client_variants = [
        ["--extractor-args", "youtube:player_client=ios,android"],
        ["--extractor-args", "youtube:player_client=android,web"],
        [],
    ]
    last_err, milestones = "", {25, 50, 75}
    for extra in client_variants:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("__cancel__")
        try:
            p = subprocess.Popen(base_cmd + extra, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
            for line in p.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    try:
                        p.kill()
                    except Exception:
                        pass
                    raise RuntimeError("__cancel__")
                m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
                if m and progress_cb:
                    pct = int(float(m.group(1)))
                    hit = [x for x in milestones if pct >= x]
                    if hit:
                        for x in sorted(hit):
                            milestones.discard(x)
                        try:
                            progress_cb(max(hit))
                        except Exception:
                            pass
            p.wait(timeout=300)
        except Exception as e:
            if str(e) == "__cancel__":
                raise
            last_err = str(e)[-500:]
            continue
        if os.path.exists(out_mp3):
            return out_mp3
        base = os.path.dirname(out_mp3)
        try:
            cands = [os.path.join(base, f) for f in os.listdir(base) if f.endswith(".mp3")]
        except Exception:
            cands = []
        if cands:
            os.rename(cands[0], out_mp3)
            return out_mp3
        last_err = "no mp3 produced"
        log.warning("yt-dlp attempt %s produced nothing", extra)
    raise RuntimeError("yt-dlp failed: " + last_err[-300:])


def yt_flat_search(query, n=5):
    """Fast flat search -> [(title, uploader, duration_str, video_id)]."""
    cmd = ["yt-dlp", f"ytsearch{n}:" + query, "--flat-playlist",
           "--print", "%(title)s|%(uploader)s|%(duration_string)s|%(id)s",
           "--no-playlist", "-q", "--js-runtimes", "deno,node",
           "--extractor-args", "youtube:player_client=ios,android"]
    if os.environ.get("BOT_NO_CHECK_CERT") == "1":
        cmd.append("--no-check-certificates")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        out = []
        for line in (r.stdout or "").splitlines():
            parts = line.split("|")
            if len(parts) == 4 and parts[3].strip():
                out.append(tuple(p.strip() for p in parts))
        return out
    except Exception as e:
        log.warning("flat search failed: %s", e)
        return []


def tag_mp3(path, info, cover_bytes=None):
    from mutagen.mp3 import MP3
    from mutagen.id3 import ID3, TIT2, TPE1, TALB, TDRC, TRCK, APIC
    try:
        audio = MP3(path, ID3=ID3)
    except Exception:
        audio = MP3(path)
        audio.add_tags()
    for tag in ("TIT2", "TPE1", "TALB", "TDRC", "TRCK", "APIC"):
        audio.tags.delall(tag)
    audio.tags.add(TIT2(encoding=3, text=info["title"]))
    audio.tags.add(TPE1(encoding=3, text=info["artist"] or "Unknown"))
    if info.get("album"):
        audio.tags.add(TALB(encoding=3, text=info["album"]))
    if info.get("year"):
        audio.tags.add(TDRC(encoding=3, text=info["year"]))
    if info.get("track_no"):
        audio.tags.add(TRCK(encoding=3, text=str(info["track_no"])))
    if cover_bytes:
        audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes))
    audio.save()


# ------------------------------------------------------------ full info ----
import time as _time
import urllib.parse as _uparse


def _norm_txt(s):
    if not s:
        return ""
    s = str(s).lower().replace("ي", "ی").replace("ك", "ک")
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = re.sub(r"[^a-z0-9\u0600-\u06FF ]+", " ", s)
    return " ".join(s.split())


def _tok_sim(a, b):
    A, B = set(a.split()), set(b.split())
    if not A or not B:
        return 0.0
    return len(A & B) / max(1, min(len(A), len(B)))


def _best_match(cands, title, artist, get_t, get_a, get_dur=None, want_dur=None,
                get_album=None, album=None, fallback_first=False):
    qt, qa = _norm_txt(title), _norm_txt(artist)
    best, best_score = None, 0.0
    for c in cands:
        try:
            ts = _tok_sim(qt, _norm_txt(get_t(c)))
            asim = _tok_sim(qa, _norm_txt(get_a(c))) if qa else 0.5
        except Exception:
            continue
        score = ts * 0.7 + asim * 0.3
        if get_album and album:
            try:
                if _tok_sim(_norm_txt(album), _norm_txt(get_album(c))) >= 0.6:
                    score += 0.3
            except Exception:
                pass
        if get_dur and want_dur:
            try:
                dd = abs(int(get_dur(c)) - int(want_dur))
                if dd <= 2:
                    score += 0.25
                elif dd <= 5:
                    score += 0.1
            except Exception:
                pass
        if score > best_score:
            best, best_score = c, score
    if best is not None and best_score >= 0.55:
        return best
    # Cross-script fallback (e.g. Persian query vs Latin catalog): trust the
    # search engine's own top hit only when the duration also lines up.
    if fallback_first and cands and get_dur and want_dur:
        try:
            if abs(int(get_dur(cands[0])) - int(want_dur)) <= 3:
                return cands[0]
        except Exception:
            pass
    return None


def _deezer_full(title, artist, want_dur=None, album=None):
    out = {}
    try:
        q = _uparse.quote(f"{artist} {title}".strip())
        d = json.loads(http_get(f"https://api.deezer.com/search?q={q}&limit=8", timeout=20).decode("utf-8", "ignore"))
        cands = d.get("data") or []
        if not cands:
            return out
        _fa = any("\u0600" <= ch <= "\u06FF" for ch in f"{artist} {title}")
        hit = _best_match(cands, title, artist,
                          lambda c: c.get("title"),
                          lambda c: (c.get("artist") or {}).get("name"),
                          lambda c: c.get("duration"), want_dur,
                          get_album=lambda c: (c.get("album") or {}).get("title"),
                          album=album, fallback_first=_fa)
        if not hit:
            return out
        out["isrc"] = hit.get("isrc")
        out["explicit"] = bool(hit.get("explicit_lyrics"))
        if hit.get("rank"):
            out["dz_rank"] = hit["rank"]
        out["deezer_url"] = hit.get("link")
        if hit.get("duration"):
            out["duration"] = fmt_duration(int(hit["duration"]))
        try:
            tr = json.loads(http_get(f"https://api.deezer.com/track/{hit['id']}", timeout=20).decode("utf-8", "ignore"))
            if tr.get("bpm"):
                out["bpm"] = tr["bpm"]
            if tr.get("gain") is not None:
                out["gain"] = tr["gain"]
            if tr.get("track_position"):
                out["track_no"] = tr["track_position"]
            if tr.get("disk_number"):
                out["disc_no"] = tr["disk_number"]
            if tr.get("release_date"):
                out["release_date"] = tr["release_date"]
            contribs = []
            for c in tr.get("contributors") or []:
                nm, role = c.get("name"), c.get("role")
                if nm and role and role.lower() != "main":
                    contribs.append(f"{nm} ({role})")
            if contribs:
                out["dz_contributors"] = contribs
        except Exception:
            pass
        alb = hit.get("album") or {}
        if alb.get("title"):
            out["album"] = alb["title"]
        if alb.get("id"):
            try:
                ad = json.loads(http_get(f"https://api.deezer.com/album/{alb['id']}", timeout=20).decode("utf-8", "ignore"))
                if ad.get("upc"):
                    out["album_upc"] = ad["upc"]
                if ad.get("label"):
                    out["label"] = ad["label"]
                gens = [g.get("name") for g in (ad.get("genres") or {}).get("data") or [] if g.get("name")]
                if gens:
                    out["genres"] = gens
                if ad.get("nb_tracks"):
                    out["album_tracks"] = ad["nb_tracks"]
                if ad.get("fans"):
                    out["album_fans"] = ad["fans"]
                if ad.get("release_date"):
                    out["release_date"] = ad["release_date"]
                if ad.get("cover_xl"):
                    out["cover_xl"] = ad["cover_xl"]
            except Exception:
                pass
    except Exception as e:
        log.warning("deezer full failed: %s", e)
    return out


def _itunes_full(title, artist, want_dur=None, album=None):
    out = {}
    try:
        term = _uparse.quote(f"{artist} {title}".strip())
        raw = http_get(f"https://itunes.apple.com/search?term={term}&entity=song&limit=8", timeout=20)
        d = json.loads(raw.decode("utf-8", "ignore"))
        cands = d.get("results") or []
        if not cands:
            return out
        _fa = any("\u0600" <= ch <= "\u06FF" for ch in f"{artist} {title}")
        hit = _best_match(cands, title, artist,
                          lambda c: c.get("trackName"),
                          lambda c: c.get("artistName"),
                          lambda c: (c.get("trackTimeMillis") or 0) // 1000, want_dur,
                          get_album=lambda c: c.get("collectionName"),
                          album=album, fallback_first=_fa)
        if not hit:
            return out
        if hit.get("collectionName"):
            out["album"] = hit["collectionName"]
        if hit.get("primaryGenreName"):
            out["genre"] = hit["primaryGenreName"]
        if hit.get("discNumber"):
            out["disc_no"] = hit["discNumber"]
        if hit.get("discCount"):
            out["disc_count"] = hit["discCount"]
        if hit.get("trackCount"):
            out["album_tracks"] = hit["trackCount"]
        if hit.get("trackNumber"):
            out["track_no"] = hit["trackNumber"]
        ex = hit.get("trackExplicitness")
        if ex:
            out["explicit"] = (ex == "explicit")
        if hit.get("releaseDate"):
            out["release_date"] = hit["releaseDate"][:10]
        if hit.get("trackViewUrl"):
            out["apple_url"] = hit["trackViewUrl"]
        art = hit.get("artworkUrl100") or ""
        if art:
            out["cover_xl"] = art.replace("100x100bb", "1200x1200bb")
    except Exception as e:
        log.warning("itunes full failed: %s", e)
    return out


def _mb_get(url, timeout=25):
    headers = {"User-Agent": "ParhamSongBot/1.0 (music metadata lookup)",
               "Accept": "application/json"}
    for att in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            return json.loads(urllib.request.urlopen(req, timeout=timeout)
                              .read().decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and att == 0:
                _time.sleep(2.5)
                continue
            raise


def _mb_parse_recording(rec, out):
    """Fill out{} from a full MusicBrainz recording object (releases +
    artist-rels + work-rels included). Only fills keys not already set."""
    if rec.get("first-release-date") and not out.get("first_release"):
        out["first_release"] = rec["first-release-date"]
    rels = sorted(rec.get("releases") or [],
                  key=lambda x: x.get("date") or "9999")
    for r0 in rels:
        if r0.get("country") and not out.get("release_country"):
            out["release_country"] = r0["country"]
        for li in r0.get("label-info") or []:
            lab = (li.get("label") or {}).get("name")
            if lab and not out.get("label"):
                out["label"] = lab
            if li.get("catalog-number") and not out.get("catalog_no"):
                out["catalog_no"] = li["catalog-number"]
        if out.get("release_country") and out.get("catalog_no") \
                and out.get("label"):
            break
    producers, engineers, performers, others = [], [], [], []
    for ac in (rec.get("artist-credit") or [])[1:]:
        nm = ((ac.get("artist") or {}).get("name")) or ""
        if nm:
            performers.append(nm)
    work_id = None
    for r in rec.get("relations") or []:
        if r.get("work"):
            work_id = r["work"].get("id")
            continue
        nm = ((r.get("artist") or {}).get("name")) or ""
        tp = (r.get("type") or "").lower()
        if not nm:
            continue
        attrs = ", ".join(r.get("attributes") or [])
        if tp == "producer":
            producers.append(nm)
        elif tp in ("engineer", "mix", "recording", "mastering"):
            engineers.append(nm)
        elif tp in ("instrument", "vocal", "performer"):
            performers.append(f"{nm} ({attrs})" if attrs else nm)
        elif tp in ("arranger", "composer", "lyricist", "writer"):
            others.append(f"{nm} ({tp})")
    if work_id:
        _time.sleep(1.1)
        try:
            wk = _mb_get(f"https://musicbrainz.org/ws/2/work/{work_id}"
                         "?fmt=json&inc=artist-rels")
            writers = []
            for r in wk.get("relations") or []:
                nm = ((r.get("artist") or {}).get("name")) or ""
                tp = (r.get("type") or "").lower()
                if nm and tp in ("writer", "composer", "lyricist"):
                    writers.append(nm)
            if writers and not out.get("writers"):
                out["writers"] = list(dict.fromkeys(writers))
        except Exception:
            pass
    if producers and not out.get("producers"):
        out["producers"] = list(dict.fromkeys(producers))
    if engineers and not out.get("engineers"):
        out["engineers"] = list(dict.fromkeys(engineers))
    if performers and not out.get("performers"):
        out["performers"] = list(dict.fromkeys(performers))[:10]
    if others and not out.get("other_credits"):
        out["other_credits"] = list(dict.fromkeys(others))


def _mb_full(isrc):
    out = {}
    try:
        d = _mb_get(f"https://musicbrainz.org/ws/2/isrc/{isrc}?fmt=json")
        recs = d.get("recordings") or []
        if not recs:
            return out
        rec0 = recs[0]
        if rec0.get("first-release-date"):
            out["first_release"] = rec0["first-release-date"]
        rid = rec0.get("id")
        if not rid:
            return out
        _time.sleep(1.1)
        rec = _mb_get(
            f"https://musicbrainz.org/ws/2/recording/{rid}"
            "?fmt=json&inc=artists+releases+artist-rels+work-rels")
        _mb_parse_recording(rec, out)
    except Exception as e:
        log.warning("musicbrainz full failed: %s", e)
    return out


def _mb_search_full(title, artist, want_dur=None):
    """MusicBrainz recording SEARCH — the ISRC route has no record for
    many songs (old/reissue material 404s), but a title+artist search
    finds the recording, its earliest release (date + country), label /
    catalog and the work's writers. Confident matches only: MB score
    >= 85 and normalized title/artist agreement."""
    out = {}
    try:
        def fold(s):
            # _norm_txt خط سیریلیک رو حذف می‌کنه — این نرمال‌ساز جدا
            # برای مقایسهٔ اسم‌های روسی/سیریلیکه.
            s = (s or "").lower().replace("ё", "е")
            s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
            s = re.sub(r"[^\w ]+", " ", s, flags=re.UNICODE)
            return " ".join(s.split())
        nt, na = fold(title), fold(artist)
        if not nt:
            return out
        queries = []
        for tt, aa in ((title, artist), (_translit(title), _translit(artist))):
            if tt and (tt, aa) not in queries:
                queries.append((tt, aa))
        for tt, aa in queries:
            q = (f'recording:"{tt.replace(chr(34), "")}" '
                 f'AND artist:"{aa.replace(chr(34), "")}"')
            d = _mb_get("https://musicbrainz.org/ws/2/recording/?query="
                        + _uparse.quote(q) + "&fmt=json&limit=10")
            cands = []
            for r in d.get("recordings") or []:
                if (r.get("score") or 0) < 85:
                    continue
                rt = fold(r.get("title") or "")
                ra = fold(((r.get("artist-credit") or [{}])[0]
                           .get("artist") or {}).get("name") or "")
                if not rt or (rt != nt and rt not in nt and nt not in rt):
                    continue
                if na and ra and ra != na and ra not in na and na not in ra:
                    continue
                cands.append(r)
            if not cands:
                continue

            def _rank(r):
                dd = 999.0
                if want_dur and r.get("length"):
                    dd = abs(r["length"] / 1000 - want_dur)
                return (dd, r.get("first-release-date") or "9999")
            cands.sort(key=_rank)
            firsts = [r["first-release-date"] for r in cands
                      if r.get("first-release-date")]
            for r in cands[:3]:
                _time.sleep(1.1)
                rec = _mb_get(
                    f"https://musicbrainz.org/ws/2/recording/{r['id']}"
                    "?fmt=json&inc=artists+releases+artist-rels+work-rels")
                _mb_parse_recording(rec, out)
                if out.get("writers") and out.get("release_country") \
                        and out.get("catalog_no"):
                    break
            if firsts:
                earliest = min(firsts)
                if not out.get("first_release") \
                        or earliest < out["first_release"]:
                    out["first_release"] = earliest
            if out:
                break
    except Exception as e:
        log.warning("musicbrainz search failed: %s", e)
    return out


_FULL_SHARED = ("album", "year", "release_date", "label", "disc_no", "disc_count",
                "album_tracks", "track_no", "genre", "duration")


def _merge_full(info, src):
    for k, v in src.items():
        if v in (None, "", [], {}):
            continue
        if k in _FULL_SHARED and info.get(k):
            continue
        info[k] = v


_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _translit(s):
    """Cyrillic → Latin transliteration. Deezer/iTunes search matches
    Cyrillic queries poorly (often zero hits), while the same names in
    Latin script match fine — used as a fallback query form."""
    if not s:
        return s
    out = []
    for ch in s:
        low = ch.lower()
        if low in _CYR:
            rep = _CYR[low]
            out.append(rep.capitalize() if ch.isupper() else rep)
        else:
            out.append(ch)
    return "".join(out)


_FA_MAP = {
    "ا": "a", "آ": "a", "ب": "b", "پ": "p", "ت": "t", "ث": "s", "ج": "j",
    "چ": "ch", "ح": "h", "خ": "kh", "د": "d", "ذ": "z", "ر": "r", "ز": "z",
    "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "z", "ط": "t", "ظ": "z",
    "ع": "a", "غ": "gh", "ف": "f", "ق": "q", "ک": "k", "گ": "g", "ل": "l",
    "م": "m", "ن": "n", "و": "v", "ه": "h", "ی": "y", "ئ": "y", "ؤ": "o",
    "ة": "h", "": "", "‌": " ",
}


def _translit_fa_title(s):
    """Persian title → rough Latin search form. Persian script drops short
    vowels, so words like «من» come out vowel-less ("mn") and poison the
    search — drop tokens that end up with no vowel. The result is only a
    SEARCH form (e.g. «ای یار من» → "ey yar"), never shown to the user;
    catalogs like iTunes index these songs with a Latin title under the
    Persian-script artist name, so a mixed query finds them."""
    if not s:
        return ""
    words = []
    for w in _norm_txt(s).split():
        w2 = w.replace("ای", "ey").replace("او", "ou").replace("‌", "")
        buf = ""
        for i, ch in enumerate(w2):
            if ch == "ه" and i == len(w2) - 1:
                buf += "eh"
            elif ch == "و" and i > 0:
                buf += "o"
            else:
                buf += _FA_MAP.get(ch, ch)
        if buf and any(v in buf for v in "aeiou"):
            words.append(buf)
    return " ".join(words)


# ------------------------------------------------------- spotify search ----
# دستور پرهام ۲۰۲۶-۱۲-۱۲ شب: «اگه پیدا نکرد نمیفرسته نداریم، باید پیدا کنه»
# — فدایی «Azadi» تو اسپاتیفای بود ولی پرونده Spotify: --- نشون داد، چون
# spotify_url فقط وقتی پر می‌شد که منبع خودِ اسپاتیفای باشه و فالبک
# MusicBrainz هم برای آلبوم «Rend» هیچ رکوردی نداره (ISRC/بارکد/جستجو
# هر سه خالی). راه واقعی: توکن ناشناسِ صفحه‌ی embed اسپاتیفای
# (session.accessToken تو __NEXT_DATA__) + جستجوی رسمی api.spotify.com
# اول با ISRC دقیق، بعد track+artist. تطابق سخت‌گیرانه‌ست: عنوان و
# خواننده باید بخونن و مدت هم (اگه معلومه) نزدیک باشه — ترک اشتباه هرگز.
_SPOTIFY_EMBED_SEEDS = ("1vScd1irK1jt3McYg8hwqt", "0sf12qNH5qcw8qpgymFOqD")
_SPOTIFY_TOKEN_CACHE = {"token": None, "exp": 0.0}


def _http_get_json(url, headers=None, timeout=15):
    """(status, dict|None) — خطای شبکه = (None, None)."""
    try:
        req = urllib.request.Request(url, headers={**UA, **(headers or {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        log.warning("spotify-search http failed: %s", type(e).__name__)
        return None, None


def _spotify_anon_token(force=False):
    """توکن ناشناس embed اسپاتیفای، کش‌شده تا نزدیک انقضا."""
    now = _time.time()
    if not force and _SPOTIFY_TOKEN_CACHE["token"] and \
            _SPOTIFY_TOKEN_CACHE["exp"] > now + 60:
        return _SPOTIFY_TOKEN_CACHE["token"]
    for seed in _SPOTIFY_EMBED_SEEDS:
        try:
            raw = http_get(f"https://open.spotify.com/embed/track/{seed}",
                           timeout=15).decode("utf-8", "ignore")
            m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                          raw, re.S)
            if not m:
                continue
            sess = (json.loads(m.group(1))["props"]["pageProps"]["state"]
                    ["settings"]["session"])
            tok = sess.get("accessToken")
            if tok:
                exp_ms = sess.get("accessTokenExpirationTimestampMs") or 0
                _SPOTIFY_TOKEN_CACHE["token"] = tok
                _SPOTIFY_TOKEN_CACHE["exp"] = (exp_ms / 1000.0) if exp_ms \
                    else now + 1800
                return tok
        except Exception as e:
            log.warning("spotify embed token failed: %s", type(e).__name__)
    return None


def _spotify_search_items(query, token):
    """آیتم‌های جستجوی رسمی اسپاتیفای؛ None = API جواب نداد."""
    q = _uparse.quote(query)
    status, d = _http_get_json(
        f"https://api.spotify.com/v1/search?q={q}&type=track&limit=10",
        headers={"Authorization": f"Bearer {token}"})
    if status != 200 or not isinstance(d, dict):
        log.warning("spotify search api status=%s q=%r", status, query)
        return None
    return (d.get("tracks") or {}).get("items") or []


def _spotify_item_score(item, title, artist, want_dur=None, album=None,
                        isrc=None):
    """امتیاز تطابق یا None اگه کاندیدا رد بشه."""
    if not isinstance(item, dict) or not item.get("id"):
        return None
    item_isrc = ((item.get("external_ids") or {}).get("isrc") or "").upper()
    if isrc and item_isrc and item_isrc == str(isrc).upper():
        return 100.0
    nt, it = _norm_txt(title), _norm_txt(item.get("name"))
    if not nt or not it:
        return None
    title_ok = nt == it or nt in it or it in nt
    if not title_ok:
        lt = _norm_txt(_translit_fa_title(title or ""))
        title_ok = bool(lt) and (lt == it or lt in it or it in lt)
    if not title_ok:
        return None
    score = 10.0 if nt == it else 8.0
    na = _norm_txt(artist)
    if na and na not in ("unknown", "نامشخص"):
        names = [_norm_txt(a.get("name")) for a in item.get("artists") or []]
        artist_ok = any(n and (n == na or n in na or na in n or
                               _tok_sim(na, n) >= 0.6) for n in names)
        if not artist_ok:
            ta = _norm_txt(_translit(artist or ""))
            artist_ok = bool(ta) and any(
                n and (n == ta or n in ta or ta in n) for n in names)
        if not artist_ok:
            return None
        score += 5.0
    if want_dur:
        dur_ms = item.get("duration_ms") or 0
        if dur_ms:
            dd = abs(int(dur_ms) / 1000.0 - int(want_dur))
            if dd > 4:
                return None
            score += 3.0 if dd <= 2 else 1.0
    if album:
        alb = _norm_txt((item.get("album") or {}).get("name"))
        if alb and _tok_sim(_norm_txt(album), alb) >= 0.6:
            score += 2.0
    return score


def spotify_search_url(title, artist, isrc=None, want_dur=None, album=None):
    """لینک واقعی ترک اسپاتیفای با جستجوی رسمی (ISRC → اسم+خواننده).

    پیدا نشد/خطا → None. هرگز لینک /search/ برنمی‌گردونه."""
    title = (title or "").strip()
    artist = (artist or "").strip()
    if not title:
        return None
    queries = []
    if isrc:
        queries.append(f"isrc:{isrc}")
    if artist and artist.lower() != "unknown":
        queries.append(f'track:"{title}" artist:"{artist}"')
        queries.append(f"{artist} {title}")
        lt = _translit_fa_title(title)
        if lt and lt != title:
            queries.append(f'track:"{lt}" artist:"{artist}"')
    else:
        queries.append(f'track:"{title}"')
    token = _spotify_anon_token()
    if not token:
        return None
    best, best_score = None, 0.0
    refreshed = False
    for query in dict.fromkeys(queries):
        items = _spotify_search_items(query, token)
        if items is None and not refreshed:
            refreshed = True
            token = _spotify_anon_token(force=True) or token
            items = _spotify_search_items(query, token)
        for item in items or []:
            sc = _spotify_item_score(item, title, artist, want_dur, album,
                                     isrc)
            if sc and sc > best_score:
                best, best_score = item, sc
                if sc >= 100.0:
                    break
        if best_score >= 100.0:
            break
    if best:
        url = f"https://open.spotify.com/track/{best['id']}"
        log.info("spotify-search found %s - %s -> %s", artist, title, url)
        return url
    log.info("spotify-search not found %s - %s (isrc=%s)", artist, title, isrc)
    return None


def _songlink_spotify_url(info):
    """لینک اسپاتیفای از صفحه‌ی song.link همون ترک (دیزر/اپل/یوتیوب).

    بعضی وقتا لینک اسپاتیفای اونجا resolve شده‌ست؛ نبود → None."""
    pages = []
    m = re.search(r"deezer\.com/(?:[a-z]{2}/)?track/(\d+)",
                  info.get("deezer_url") or "")
    if m:
        pages.append(f"https://song.link/d/{m.group(1)}")
    m = re.search(r"[?&]i=(\d+)", info.get("apple_url") or "")
    if m:
        pages.append(f"https://song.link/i/{m.group(1)}")
    m = re.search(r"youtube\.com/watch\?v=([A-Za-z0-9_-]{11})",
                  info.get("youtube_url") or "")
    if m:
        pages.append(f"https://song.link/y/{m.group(1)}")
    for page in pages:
        try:
            raw = http_get(page, timeout=15).decode("utf-8", "ignore")
            mm = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                           raw, re.S)
            if not mm:
                continue
            data = json.loads(mm.group(1))
            sections = (data["props"]["pageProps"]["pageData"]
                        .get("sections") or [])
            for sec in sections:
                for link in sec.get("links") or []:
                    if link.get("platform") != "spotify":
                        continue
                    url = link.get("url") or ""
                    m2 = re.search(r"open\.spotify\.com/track/([A-Za-z0-9]{22})",
                                   url)
                    if m2:
                        return f"https://open.spotify.com/track/{m2.group(1)}"
                    uid = link.get("uniqueId") or ""
                    m2 = re.search(r"spotify\|song\|([A-Za-z0-9]{22})", uid)
                    if m2:
                        return f"https://open.spotify.com/track/{m2.group(1)}"
        except Exception as e:
            log.warning("songlink lookup failed: %s", type(e).__name__)
    return None


def fetch_full_info(title, artist, base=None, want_dur=None):
    """Cross-source full metadata for a song. Merges into a copy of base.

    Only fields backed by a confident match are filled; never raises.
    """
    info = dict(base or {})
    info["title"] = info.get("title") or title
    info["artist"] = info.get("artist") or artist
    t, a = info.get("title") or "", info.get("artist") or ""
    if want_dur is None and info.get("duration"):
        try:
            _m, _s = str(info["duration"]).split(":")
            want_dur = int(_m) * 60 + int(_s)
        except Exception:
            want_dur = None
    _merge_full(info, _deezer_full(t, a, want_dur, album=info.get("album")))
    _merge_full(info, _itunes_full(t, a, want_dur, album=info.get("album")))
    if not info.get("isrc") and not info.get("album"):
        # جستجو با خط سیریلیک (مثلاً روسی) تو دیزر/آیتونز معمولاً هیچی
        # برنمی‌گردونه — با ترانس‌لیترهٔ لاتین دوباره بگرد.
        _tt, _aa = _translit(t), _translit(a)
        if (_tt, _aa) != (t, a):
            _merge_full(info, _deezer_full(_tt, _aa, want_dur, album=info.get("album")))
            _merge_full(info, _itunes_full(_tt, _aa, want_dur, album=info.get("album")))
    if not info.get("isrc") and not info.get("album"):
        # خط فارسی/عربی: کاتالوگ‌ها این آهنگ‌ها رو با عنوان لاتین زیر اسم
        # فارسی خواننده نگه می‌دارن — عنوان رو لاتین‌خوانی کن و با همون
        # خواننده‌ی فارسی دوباره بگرد (مثلاً «ای یار من» از هایده).
        if any("\u0600" <= ch <= "\u06FF" for ch in f"{t} {a}"):
            _lt = _translit_fa_title(t)
            if _lt and _lt != t:
                _merge_full(info, _itunes_full(_lt, a, want_dur, album=info.get("album")))
                _merge_full(info, _deezer_full(_lt, a, want_dur, album=info.get("album")))
    if info.get("isrc"):
        _merge_full(info, _mb_full(info["isrc"]))
    if not (info.get("writers") and info.get("first_release")
            and info.get("release_country")):
        # ISRC تو موزیک‌برینز برای خیلی آهنگا رکورد نداره — با جستجوی
        # اسم+خواننده دنبال ضبطش بگرد (اولین انتشار/کشور/ترانه‌سرا…)
        for _k, _v in _mb_search_full(t, a, want_dur).items():
            if _v not in (None, "", [], {}) and not info.get(_k):
                info[_k] = _v
    if info.get("genres") and not info.get("genre"):
        info["genre"] = " / ".join(info["genres"])
    if info.get("release_date") and not info.get("year"):
        info["year"] = str(info["release_date"])[:4]
    if info.get("cover_xl"):
        info["cover_url"] = info["cover_xl"]
    sid = (info.get("sid") or "").strip()
    if sid.startswith("yt:"):
        info["youtube_url"] = f"https://www.youtube.com/watch?v={sid[3:]}"
    elif sid.startswith("sc:"):
        if info.get("sc_url"):
            info["soundcloud_url"] = info["sc_url"]
    elif sid and ":" not in sid:
        info["spotify_url"] = f"https://open.spotify.com/track/{sid}"
    if not info.get("spotify_url"):
        # باید پیدا کنه: جستجوی رسمی اسپاتیفای با ISRC/اسم+خواننده،
        # بعد song.link همون ترک. «---» فقط وقتی واقعاً تو اسپاتیفای نیست.
        try:
            _sp = spotify_search_url(t, a, isrc=info.get("isrc"),
                                     want_dur=want_dur,
                                     album=info.get("album"))
            if not _sp:
                _sp = _songlink_spotify_url(info)
            if _sp:
                info["spotify_url"] = _sp
        except Exception as e:
            log.warning("spotify search in full_info failed: %s",
                        type(e).__name__)
    return info


def build_dossier(info, file_meta=None):
    NA = "---"

    def v(x):
        return NA if x in (None, "", [], {}) else str(x)

    def j(lst, sep="، "):
        return sep.join(str(x) for x in lst) if lst else NA

    L = ["📋 اطلاعات کامل آهنگ", ""]
    L.append(f"🎵 {v(info.get('artist'))} – {v(info.get('title'))}")
    L.append(f"💿 آلبوم: {v(info.get('album'))}")
    L.append(f"📅 تاریخ انتشار: {v(info.get('release_date') or info.get('year'))}")
    L.append(f"🗓 اولین انتشار: {v(info.get('first_release'))}")
    L.append(f"⏱ مدت: {v(info.get('duration'))}")
    _tr = v(info.get('track_no')) + " از " + v(info.get('album_tracks'))
    _dc = v(info.get('disc_no')) + " از " + v(info.get('disc_count'))
    L.append(f"🔢 ترک {_tr} • دیسک {_dc}")
    L.append(f"🎼 ژانر: {v(info.get('genre'))}")
    L.append(f"🏷 لیبل: {v(info.get('label'))}")
    L.append(f"🆔 ISRC: {v(info.get('isrc'))}")
    L.append(f"🔖 بارکد آلبوم (UPC): {v(info.get('album_upc'))}")
    L.append(f"📇 شماره کاتالوگ: {v(info.get('catalog_no'))}")
    L.append(f"🌍 کشور انتشار: {v(info.get('release_country'))}")
    _ex = info.get("explicit")
    L.append("🔞 محتوای صریح: " + (NA if _ex is None else ("بله" if _ex else "خیر")))
    L.append("")
    L.append(f"✍️ ترانه‌سرا و آهنگساز: {j(info.get('writers'))}")
    L.append(f"🎚 تهیه‌کننده: {j(info.get('producers'))}")
    L.append(f"🎛 مهندسی و میکس: {j(info.get('engineers'))}")
    L.append(f"🎸 نوازندگان: {j(info.get('performers'))}")
    _oth = list(info.get("dz_contributors") or []) + list(info.get("other_credits") or [])
    L.append(f"👥 سایر عوامل: {j(_oth)}")
    L.append("")
    _bpm = NA
    if info.get("bpm"):
        try:
            _bpm = str(int(round(float(info["bpm"]))))
        except Exception:
            _bpm = NA
    L.append(f"🥁 BPM: {_bpm}")
    L.append(f"🔊 بلندی صدا: {v(info.get('gain'))}")
    _rk = f"{info['dz_rank']:,}" if info.get("dz_rank") else NA
    L.append(f"⭐ امتیاز محبوبیت: {_rk}")
    _fn = f"{info['album_fans']:,}" if info.get("album_fans") else NA
    L.append(f"❤️ طرفداران آلبوم: {_fn}")
    L.append("")
    _fm = list(file_meta or [])
    while len(_fm) < 3:
        _fm.append(NA)
    L.append("🎧 فایل: " + " • ".join(_fm[:3]))
    L.append("")
    L.append("🔗 لینک‌ها:")
    L.append(f"Spotify: {v(info.get('spotify_url'))}")
    L.append(f"Deezer: {v(info.get('deezer_url'))}")
    L.append(f"Apple Music: {v(info.get('apple_url'))}")
    L.append(f"YouTube: {v(info.get('youtube_url'))}")
    if info.get("soundcloud_url"):
        L.append(f"SoundCloud: {info['soundcloud_url']}")
    return "\n".join(L)


def apply_full_tags(path, info):
    """Extra ID3 frames from enriched info (genre, ISRC, writers, label, BPM, disc)."""
    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import ID3, TCON, TSRC, TCOM, TPUB, TBPM, TPOS
        audio = MP3(path, ID3=ID3)
        if audio is None or audio.tags is None:
            return

        def put(cls, key, val):
            if val:
                audio.tags.delall(key)
                audio.tags.add(cls(encoding=3, text=str(val)))

        put(TCON, "TCON", info.get("genre"))
        put(TSRC, "TSRC", info.get("isrc"))
        if info.get("writers"):
            put(TCOM, "TCOM", "; ".join(info["writers"]))
        put(TPUB, "TPUB", info.get("label"))
        if info.get("bpm"):
            try:
                put(TBPM, "TBPM", str(int(round(float(info["bpm"])))))
            except Exception:
                pass
        if info.get("disc_no"):
            dv = str(info["disc_no"]) + (f"/{info['disc_count']}" if info.get("disc_count") else "")
            put(TPOS, "TPOS", dv)
        audio.save()
    except Exception as e:
        log.warning("apply_full_tags failed: %s", e)


def make_variant(in_mp3, out_mp3, tempo):
    """Nightcore (1.25) / slowed (0.8) via ffmpeg atempo."""
    cmd = [FF, "-y", "-i", in_mp3, "-filter:a", f"atempo={tempo}",
           "-b:a", "192k", out_mp3]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if not os.path.exists(out_mp3):
        raise RuntimeError("ffmpeg variant failed: " + (r.stderr or "")[-200:])


# ---------------------------------------------------------------- lyrics ----
_LYRICS_UA = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/126.0.0.0 Safari/537.36")}


def _lyr_http_text(url, timeout=20):
    """GET متنی مقاوم — httpx اول (urllib از پشت این پروکسی IncompleteRead می‌ده
    و کل فچ متن رو خراب کرده بود)."""
    try:
        import httpx
        r = httpx.get(url, headers=_LYRICS_UA, timeout=timeout,
                      follow_redirects=True)
        if r.status_code == 200:
            return r.text
        return None
    except Exception:
        pass
    try:
        return http_get(url, timeout=timeout).decode("utf-8", "ignore")
    except Exception:
        return None


def _lyr_http_json(url, timeout=20):
    raw = _lyr_http_text(url, timeout=timeout)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _clean_track_name(s):
    """حذف (Official Video) و [Remix] و feat. و ... برای جستجوی تمیزتر."""
    s = (s or "").strip()
    s = re.sub(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", "", s, flags=re.I)
    s = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", s)
    s = re.sub(r"\s*[-–—]\s*(remaster(ed)?|remix|live|radio edit|single version|official.*)$",
               "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -–—|")


def _norm_txt(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9\u0600-\u06FF ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _txt_sim(a, b):
    import difflib
    a, b = _norm_txt(a), _norm_txt(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    jac = len(ta & tb) / max(1, len(ta | tb))
    return max(jac, difflib.SequenceMatcher(None, a, b).ratio())


def _strip_lrc(text):
    lines = []
    for line in (text or "").splitlines():
        line = re.sub(r"\[\d+:\d+[.\d]*\]", "", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def _lrclib_get(title, artist):
    q = urllib.parse.urlencode({"track_name": title, "artist_name": artist})
    d = _lyr_http_json(f"https://lrclib.net/api/get?{q}")
    return d if isinstance(d, dict) else None


def _lrclib_search(query):
    q = urllib.parse.urlencode({"q": query})
    d = _lyr_http_json(f"https://lrclib.net/api/search?{q}")
    return d if isinstance(d, list) else []


def _pick_lrclib(items, title, artist, want_synced=False):
    """بهترین نتیجه‌ی LRCLIB با امتیازدهی عنوان+خواننده — نه حدس کورکورانه‌ی اولی."""
    best, best_score = None, 0.0
    for it in items or []:
        if it.get("instrumental"):
            continue
        txt = (it.get("syncedLyrics") if want_synced else it.get("plainLyrics")) or ""
        if not want_synced and not txt.strip():
            txt = it.get("syncedLyrics") or ""
        if not txt.strip():
            continue
        ts = _txt_sim(title, it.get("trackName") or it.get("name") or "")
        if ts < 0.5:
            continue
        asim = _txt_sim(artist, it.get("artistName") or "") if artist else 0.7
        score = 0.62 * ts + 0.38 * asim
        if score > best_score:
            best, best_score = it, score
    if best is not None and best_score >= 0.58:
        return best
    return None


def _lrclib_lyrics(title, artist, want_synced=False):
    titles = []
    for t in (_clean_track_name(title), title):
        if t and t not in titles:
            titles.append(t)
    artists = []
    for a in (artist, _clean_track_name(artist)):
        if a is not None and a not in artists:
            artists.append(a)
    if not artists:
        artists = [""]
    # ۱) get دقیق با ترکیب‌های تمیز و خام
    for t in titles:
        for a in artists:
            d = _lrclib_get(t, a)
            if not d:
                continue
            # راستی‌آزمایی رکورد برگشتی: LRCLIB برای اسم‌های کثیف گاهی آهنگ
            # هم‌نامِ اشتباه برمی‌گردونه؛ اسم ترک/خواننده باید شبیه درخواست باشه.
            if _txt_sim(t, d.get("trackName") or d.get("name") or "") < 0.5:
                continue
            if a and _txt_sim(a, d.get("artistName") or "") < 0.3:
                continue
            if want_synced:
                if (d.get("syncedLyrics") or "").strip():
                    return d["syncedLyrics"].strip()
                continue
            if (d.get("plainLyrics") or "").strip():
                return d["plainLyrics"].strip()
            if (d.get("syncedLyrics") or "").strip():
                return _strip_lrc(d["syncedLyrics"])
    # ۲) جستجو + امتیازدهی روی همه‌ی نتایج
    queries = []
    for t in titles:
        for a in artists:
            for q in (f"{a} {t}".strip(), f"{t} {a}".strip()):
                if q and q not in queries:
                    queries.append(q)
    if titles and titles[0] not in queries:
        queries.append(titles[0])
    for q in queries[:4]:
        best = _pick_lrclib(_lrclib_search(q), _clean_track_name(title) or title,
                            artist, want_synced)
        if best:
            if want_synced:
                if (best.get("syncedLyrics") or "").strip():
                    return best["syncedLyrics"].strip()
                continue
            if (best.get("plainLyrics") or "").strip():
                return best["plainLyrics"].strip()
            if (best.get("syncedLyrics") or "").strip():
                return _strip_lrc(best["syncedLyrics"])
    return None


def _ovh_lyrics(title, artist):
    seen = set()
    for t in (title, _clean_track_name(title)):
        if not t or t in seen:
            continue
        seen.add(t)
        url = (f"https://api.lyrics.ovh/v1/"
               f"{urllib.parse.quote(artist or 'unknown')}/{urllib.parse.quote(t)}")
        d = _lyr_http_json(url, timeout=15)
        if d and (d.get("lyrics") or "").strip():
            return d["lyrics"].strip()
    return None


def _genius_extract_lyrics(page_html):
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
    while lines and ("Contributor" in lines[0]
                     or lines[0].strip().endswith("Lyrics")
                     or not lines[0].strip()):
        lines.pop(0)
    return "\n".join(lines).strip() or None


def _genius_lyrics(title, artist):
    try:
        from curl_cffi import requests as creq
    except Exception:
        return None
    try:
        s = creq.Session(impersonate="chrome")
        q = f"{artist} {title}".strip()
        resp = s.get("https://genius.com/api/search/multi?per_page=5&q="
                     + urllib.parse.quote(q), timeout=10)
        if resp.status_code != 200:
            return None
        data = resp.json()
        url = None
        for sec in ((data.get("response") or {}).get("sections") or []):
            if sec.get("type") != "song":
                continue
            for hit in sec.get("hits") or []:
                res = hit.get("result") or {}
                if _txt_sim(title, res.get("title") or "") >= 0.5:
                    url = res.get("url")
                    break
            if url:
                break
        if not url:
            return None
        rp = s.get(url, timeout=15)
        if rp.status_code != 200:
            return None
        return _genius_extract_lyrics(rp.text)
    except Exception as e:
        log.warning("genius lyrics failed: %s", e)
        return None


_SM_IR_LYRICS_SITES = ("systemmusic.ir", "melonmusic.ir", "krakenmusic.ir", "opxmusic.ir", "imimusic.ir",
                        "songsara.net", "musicdel.ir", "gisomusic.com", "irtext.ir", "lachini.com", "lyricstranslate.com",
                        "tarafdari.com", "rozmusic.com", "ahaang.com", "irjavan.com", "playmusic.ir",
                        "navahang.com", "upmusics.com", "upsong.ir", "teh-music.com", "bartarmusics.ir",
                        "raz-music.ir", "mifa-music.ir", "musics-fa.com", "mokhtalefmusic.com")
_SM_IR_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36")


def _sm_ir_clean(body):
    body = re.sub(r"(?is)<script.*?</script>", " ", body)
    body = re.sub(r"(?is)<style.*?</style>", " ", body)
    body = re.sub(r"(?is)<!--.*?-->", " ", body)
    body = re.sub(r"(?is)<noscript.*?</noscript>", " ", body)
    return body


_SM_IR_UI = re.compile(
    r"دانلود|دانلد|کیفیت|پخش آنلاین|پخش آهنگ|ام پی|مگابایت|128|320|تگ\b|برچسب|نظرات|دیدگاه|"
    r"اشتراک|کپی|کلیک|بیشتر|ادامه مطلب|ورود|ثبت نام|جستجو|دسته\b|تماس|متن آهنگ|کپشن|"
    r"دانلود آهنگ|ترانه سرا|خواننده|مدت زمان|بازدید|تیم ها|بازیکن|اخبار|درباره|ورزش|"
    r"کد خبر|خبرنگار|انتشار|گزارش", re.I)


def _sm_ir_looks_like_verse(line):
    if re.search(r"[0-9\u06F0-\u06F9]", line):
        return False
    fa = len(re.findall(r"[\u0600-\u06FF]", line))
    tot = len(re.sub(r"\s", "", line))
    if tot == 0 or fa / tot < 0.55:
        return False
    rm = line.replace(" ", "")
    return len(rm) <= 90


def _sm_ir_block_from(lines, start):
    start_norm = re.sub(r"[^\u0600-\u06FF]+", "", lines[start]) if lines else ""
    seen_before = set(
        re.sub(r"[^\u0600-\u06FF]+", "", ln)
        for ln in lines[:start] if ln and re.sub(r"[^\u0600-\u06FF]+", "", ln) != start_norm
    )
    out, blank = [], 0
    for ln in lines[start:]:
        norm = re.sub(r"[^\u0600-\u06FF]+", "", ln)
        if _SM_IR_UI.search(ln) or not norm or re.search(r"[0-9\u06F0-\u06F9]", ln):
            blank += 1
            if blank >= 2:
                break
            continue
        blank = 0
        if norm and norm in seen_before:
            break
        out.append(ln)
        if len(out) >= 200:
            break
    return "\n".join(out)


def _sm_ir_page_title_keys(body):
    """مثل _ir_page_title_keys در bridge_bot: وقتی کوئری لاتینه، اسم فارسی
    آهنگ رو از <title>/h1 خودِ صفحه می‌خونیم و از اون کلید می‌سازیم."""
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


def _sm_ir_extract(body, key):
    import html as _html
    txt = re.sub(r"<br\s*/?>", "\n", _sm_ir_clean(body), flags=re.I)
    txt = re.sub(r"</(p|div|h\d|li|span)>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    lines = [ln.strip() for ln in _html.unescape(txt).splitlines() if ln.strip()]
    _key_n = key.replace("‌", "")
    for i, ln in enumerate(lines):
        if _key_n not in ln.replace("‌", "") or _SM_IR_UI.search(ln):
            continue
        if not _sm_ir_looks_like_verse(ln):
            continue
        text = _sm_ir_block_from(lines, i)
        if len(text) >= 200:
            return text
    return None


def _sm_ir_extract_longest(body, must_have=()):
    import html as _html
    txt = re.sub(r"<br\s*/?>", "\n", _sm_ir_clean(body), flags=re.I)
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
    for i in range(anchor + 1, len(lines)):
        if "دیدگاه" in lines[i] or "نظرات" in lines[i]:
            lines = lines[:i]
            break
    start = None
    for j in range(anchor + 1, len(lines)):
        if _sm_ir_looks_like_verse(lines[j]) and not _SM_IR_UI.search(lines[j]):
            start = j
            break
    if start is None:
        return None
    text = _sm_ir_block_from(lines, start)
    if text and len(text) >= 200:
        return text
    return None


def _sm_ir_jina_fetch(s, url, timeout=30):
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


def _sm_ir_try_body(body, keys, must_have, queries, from_jina=False):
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
            _pkeys = _sm_ir_page_title_keys(body)
    _keys = _pkeys or keys
    _must = must_have or ([_pkeys[-1]] if _pkeys else [])
    if _must:
        try:
            out = _sm_ir_extract_longest(body, _must)
        except Exception as e:
            print(f"[lyrics] ir-site longest: {e}", flush=True)
            out = None
        if out:
            return out
    for k in _keys:
        try:
            out = _sm_ir_extract(body, k)
        except Exception as e:
            print(f"[lyrics] ir-site extract({k}): {e}", flush=True)
            continue
        if out:
            return out
    return None


def _sm_ir_site_sync(queries, keys, must_have=(), use_proxy=False):
    """متن آهنگ از سایت‌های موزیک ایرانی — نسخه‌ی هم‌زمان (sync) برای
    get_lyrics که توی executor-thread اجرا می‌شه. اول DDG html، بعد صفحه
    رو می‌گیره و بند متن رو جدا می‌کنه. مسیر اول همیشه مستقیمه؛ اگه چیزی
    پیدا نشد و DL_PROXY ست باشه، یه دور هم از تونل امتحان می‌شه."""
    if isinstance(queries, str):
        queries = [queries]
    try:
        import curl_cffi.requests as _cr
        _px = os.environ.get("DL_PROXY", "").strip() if use_proxy else ""
        _proxies = {"http": _px, "https": _px} if _px else None
        s = _cr.Session(impersonate="chrome", proxies=_proxies)
        s.headers.update({"User-Agent": _SM_IR_UA, "Referer": "https://duckduckgo.com/",
                          "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8"})
        if _px:
            print("[lyrics] ir-site via DL_PROXY", flush=True)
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
                if dom and any(sd in dom.group(1).lower() for sd in _SM_IR_LYRICS_SITES):
                    if href not in candidates:
                        candidates.append(href)
        except Exception as e:
            print(f"[lyrics] ir-site search: {e}", flush=True)
            continue
        if len(candidates) >= 8:
            break
    print(f"[lyrics] ir-site candidates: {len(candidates)}", flush=True)
    page = None
    if not candidates:
        try:
            for dom in _SM_IR_LYRICS_SITES:
                u = f"https://{dom}/?s={_up.quote(keys[0])}"
                r2 = s.get(u, timeout=12)
                if r2.status_code == 200 and keys[0] in r2.text:
                    candidates.append(u)
                    break
        except Exception:
            pass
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
        out = _sm_ir_try_body(_body, keys, must_have, queries) if _body else None
        if out:
            return out
        _jt = _sm_ir_jina_fetch(s, url)
        if _jt:
            out = _sm_ir_try_body(_jt, keys, must_have, queries, from_jina=True)
            if out:
                return out
        print(f"[lyrics] ir-site {url[:70]}: no lyrics extracted", flush=True)
    print(f"[lyrics] ir-site: no lyrics found ({len(candidates)} candidates tried)", flush=True)
    return None


def _sm_ir_site_lyrics(title, artist):
    """ورودی لاین سایت‌های ایرانی برای دکمه‌ی «متن آهنگ» (get_lyrics).
    عنوان لاتین هم کار می‌کنه: DDG صفحه‌ی درست رو پیدا می‌کنه و کلیدِ
    فارسی از <title> خودِ صفحه خونده می‌شه."""
    if not title:
        return None
    words = [w for w in title.strip().split() if re.search(r"[\u0600-\u06FF]", w)]
    if len(words) >= 3:
        keys = [" ".join(words[:2]), " ".join(words[-2:])]
    elif len(words) >= 2:
        keys = [" ".join(words[:2])]
    else:
        keys = [title.strip()]
    q = f"{title.strip()} {artist or ''} متن آهنگ".strip()
    fa_words = [w for w in title.strip().split() if re.search(r"؀-ۿ", w)]
    must_have = []
    if len(fa_words) >= 2:
        must_have.append(" ".join(fa_words[-2:]))
    elif fa_words:
        must_have.append(fa_words[0])
    fa_artist = " ".join(w for w in (artist or "").split() if re.search(r"؀-ۿ", w)).strip()
    if fa_artist:
        must_have.append(fa_artist)
    _t_noz = (title or "").replace("‌", "").strip()
    queries = [q]
    for _v in (f"{_t_noz} {artist or ''} متن آهنگ".strip(),
               f"{_t_noz} {artist or ''}".strip(),
               f"{artist or ''} {_t_noz}".strip()):
        if _v and _v not in queries:
            queries.append(_v)
    out = _sm_ir_site_sync(queries, keys, must_have, False)
    if out:
        return out
    if os.environ.get("DL_PROXY", "").strip():
        print("[lyrics] ir-site direct failed → retry via DL_PROXY", flush=True)
        out = _sm_ir_site_sync(queries, keys, must_have, True)
    return out


def get_lyrics(title, artist):
    """متن آهنگ — چندمنبعی با مچینگ امتیازی: LRCLIB ← lyrics.ovh ← سایت‌های ایرانی ← Genius."""
    title = (title or "").strip()
    artist = (artist or "").strip()
    if not title:
        return None
    txt = _lrclib_lyrics(title, artist)
    if txt:
        return txt
    txt = _ovh_lyrics(title, artist)
    if txt:
        return txt
    txt = _sm_ir_site_lyrics(title, artist)
    if txt:
        return txt
    return _genius_lyrics(title, artist)


def get_synced_lyrics(title, artist):
    """Return LRC-format synced lyrics string or None (LRClib)."""
    title = (title or "").strip()
    artist = (artist or "").strip()
    if not title:
        return None
    return _lrclib_lyrics(title, artist, want_synced=True)

def translate_text(text, src="en", dst="fa", chunk_size=450):
    """Translate long text via MyMemory (free, chunked). Returns str or None."""
    out = []
    # split into <=chunk_size pieces on line boundaries
    cur = ""
    pieces = []
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > chunk_size:
            pieces.append(cur)
            cur = line
        else:
            cur = (cur + "\n" + line) if cur else line
    if cur:
        pieces.append(cur)
    for p in pieces[:20]:  # cap to avoid API abuse
        try:
            q = urllib.parse.urlencode({"q": p, "langpair": f"{src}|{dst}"})
            d = json.loads(http_get(f"https://api.mymemory.translated.net/get?{q}", timeout=25))
            t = ((d.get("responseData") or {}).get("translatedText") or "").strip()
            out.append(t if t else p)
        except Exception as e:
            log.warning("translate chunk failed: %s", e)
            out.append(p)
    return "\n".join(out) if out else None


def chunk(text, n=4000):
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > n:
            out.append(cur)
            cur = line
        else:
            cur = (cur + "\n" + line) if cur else line
    if cur:
        out.append(cur)
    return out or [""]


# ---------------------------------------------------------------- queue -----
_user_locks = {}
# short key -> info dict (for callbacks with long payloads)
# پایدار روی دیسک (فیکس ۲۰۲۶-۱۲-۰۶): قبلاً فقط تو حافظه بود و با هر
# ری‌استارت بات (دیپلوی/کرش) همه‌ی ورودی‌ها می‌پرید؛ دکمه‌های زیر آهنگ‌های
# قبلی (متن/LRC/مشابه/...) بعدش «نتونستم اسم آهنگ رو بگیرم» می‌دادن.
_pending = _load_json(PENDING_FILE, {})


def _pending_save():
    try:
        _save_json(PENDING_FILE, _pending)
    except Exception:
        pass


def user_lock(uid):
    l = _user_locks.get(uid)
    if l is None:
        l = asyncio.Lock()
        _user_locks[uid] = l
    return l


# ---------------------------------------------------------------- helpers ---
def register_track_info(info):
    """یه آهنگ از بیرون ماژول (مثلاً آهنگی که بات اصلی از یوتیوب/ریلز دانلود
    کرده) رو ثبت می‌کنه تا دکمه‌های زیر آهنگ براش کار کنن — sid از نوع q:."""
    import uuid as _uuid
    key = _uuid.uuid4().hex[:10]
    _pending[key] = {
        "title": info.get("title") or "", "artist": info.get("artist") or "",
        # فرم لاتین عنوان/خواننده (از عنوان یوتیوب) — برای LRC: کاتالوگ
        # LRCLIB فقط رکورد لاتین داره و با عنوان فارسی هیچی پیدا نمی‌شه.
        "latin_title": info.get("latin_title") or "",
        "latin_artist": info.get("latin_artist") or "",
        "cover_url": info.get("cover_url"), "album": info.get("album"),
        "year": info.get("year"), "duration": info.get("duration"),
        "track_no": None, "sid": f"q:{key}", "ytid": info.get("ytid"),
    }
    while len(_pending) > 400:
        _pending.pop(next(iter(_pending)))
    _pending_save()
    return f"q:{key}"


def note_audio_name(sid, file_name):
    """اسم واقعی فایل آهنگی که تلگرام ذخیره کرده رو برای این sid نگه می‌داریم
    تا فایل LRC دقیقاً با همون اسم ساخته بشه — پلیر فقط LRC هم‌نامِ فایل
    آهنگ رو پیدا می‌کنه و می‌خونه (دستور پرهام ۲۰۲۶-۱۲-۰۶)."""
    if not sid or not file_name:
        return
    key = sid[2:] if sid.startswith("q:") else sid
    ent = _pending.get(key)
    if not isinstance(ent, dict):
        ent = {}
        _pending[key] = ent
    if ent.get("audio_name") != file_name:
        ent["audio_name"] = file_name
        _pending_save()


def safe_file_name(name):
    """اسمی که تلگرام عیناً ذخیره می‌کنه: نویسه‌های تمام‌عرض (مثل ｜) به
    معادل اسکی برمی‌گردن و نویسه‌های مشکل‌ساز فاصله می‌شن. تلگرام تو اسم
    فایلِ داکیومنت ｜ رو به فاصله تبدیل می‌کنه ولی تو اسم آدیو نه — برای
    همین اسم آهنگ و LRC هر دو باید از اول با همین فرم پاکیزه ساخته بشن
    تا روی گوشی کاربر دقیقاً یکی باشن (دستور پرهام ۲۰۲۶-۱۲-۰۶)."""
    out = []
    for ch in name or "":
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        if ch in '\\/:*?"<>|':
            ch = " "
        out.append(ch)
    return "".join(out).strip() or "file"


def song_action_buttons(sid, quality):
    """دکمه‌های زیر آهنگ — یه منبع واحد برای همه‌ی مسیرهای ارسال آهنگ."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("متن آهنگ 📝", callback_data=f"lyr:{sid}"),
         InlineKeyboardButton("🌐 ترجمه", callback_data=f"tr:{sid}")],
        [InlineKeyboardButton("📄 فایل LRC", callback_data=f"lrc:{sid}"),
         InlineKeyboardButton("🎧 مشابه", callback_data=f"sim:{sid}")],
        [InlineKeyboardButton("⚡ تند", callback_data=f"nc:{quality}:{sid}"),
         InlineKeyboardButton("🐌 کند", callback_data=f"sl:{quality}:{sid}")],
        [InlineKeyboardButton("🔄 کیفیت دیگه", callback_data=f"rq:{sid}")],
    ])


def quality_keyboard(prefix, sid_or_query):
    rows = [[
        InlineKeyboardButton("128kbps", callback_data=f"{prefix}:128:{sid_or_query}"),
        InlineKeyboardButton("192kbps", callback_data=f"{prefix}:192:{sid_or_query}"),
        InlineKeyboardButton("320kbps", callback_data=f"{prefix}:320:{sid_or_query}"),
    ]]
    # لغوِ پرامپت کیفیت موزیک؛ hq/bq مال bridge_bot‌ان و لغوشون اونجا هندل می‌شه
    if prefix in ("mq", "mqam"):
        rows.append([InlineKeyboardButton("❌ لغو", callback_data="mclose")])
    return InlineKeyboardMarkup(rows)


async def _mirror_track_to_owner(ctx, chat_id, file_id, quality, info):
    """کپیِ آهنگِ دانلودشده‌ی کاربر برای مالک با کپشن کامل: اسم قابل‌کلیک
    (tg://user)، یوزرنیم، آیدی عددی، کیفیت و لینک منبع.
    (دستور پرهام ۲۰۲۶-۱۲-۰۶)"""
    if not file_id or str(chat_id) == "8055210419":
        return
    try:
        import html as _html
        from telegram.constants import ParseMode as _PM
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
        _ttl = " – ".join(x for x in [(info.get("artist") or "").strip(),
                                      (info.get("title") or "").strip()] if x)
        if _ttl:
            _cap += f"\n🎵 {_html.escape(_ttl)}"
        if quality:
            _cap += f"\n🎞 کیفیت: {quality} kbps"
        _sid = str(info.get("sid") or "")
        _url = None
        if _sid.startswith("yt:"):
            _url = f"https://www.youtube.com/watch?v={_sid[3:]}"
        elif re.fullmatch(r"[A-Za-z0-9]{22}", _sid):
            _url = f"https://open.spotify.com/track/{_sid}"
        if _url:
            _cap += f"\n🔗 {_url}"
        await ctx.bot.send_audio(8055210419, audio=file_id, caption=_cap,
                                 parse_mode=_PM.HTML,
                                 read_timeout=600, write_timeout=600)
        print(f"[mirror] کپی آهنگ به مالک فرستاده شد ({chat_id})", flush=True)
    except Exception as _me:
        print(f"[mirror] کپی آهنگ به مالک ناموفق: {_me}", flush=True)


async def send_track(chat_id, info, quality, ctx, reply_to=None, extra_buttons=None):
    """Download, tag, send one track. Returns True on success."""
    loop = asyncio.get_running_loop()
    cover_bytes = None
    _gen0 = _cancel_gen(chat_id)
    _cancel_ev = _threading.Event()
    _MUSIC_CANCEL_EVENTS.setdefault(str(chat_id), set()).add(_cancel_ev)
    enrich_fut = loop.run_in_executor(
        None, lambda: fetch_full_info(info["title"], info["artist"], info))
    tmpd = tempfile.mkdtemp(prefix="spot_", dir="/tmp")
    out = os.path.join(tmpd, "song.mp3")
    status = None
    try:
        if reply_to:
            status = await reply_to.reply_text(
                f"🎵 {info['artist']} – {info['title']}\n⏳ دانلود ({quality}kbps)…",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("❌ لغو", callback_data="mcancel")]]))
        last_pct = {"v": 0}

        def on_prog(pct):
            last_pct["v"] = pct

        await loop.run_in_executor(None, lambda: download_mp3(
            f"{info['artist']} {info['title']}", out, quality, on_prog,
            direct_url=info.get("sc_url") or (f"https://www.youtube.com/watch?v={info['ytid']}" if info.get("ytid") else None),
            cancel_event=_cancel_ev))
        if _cancel_ev.is_set() or _cancel_gen(chat_id) != _gen0:
            raise RuntimeError("__cancel__")
        if status and last_pct["v"]:
            try:
                await status.edit_text(f"🎵 {info['artist']} – {info['title']}\n✅ دانلود شد، دارم می‌فرستم…")
            except Exception:
                pass
        try:
            info = await enrich_fut
        except Exception:
            pass
        if info.get("cover_url"):
            try:
                cover_bytes = await loop.run_in_executor(None, http_get, info["cover_url"])
            except Exception:
                cover_bytes = None
        await loop.run_in_executor(None, lambda: tag_mp3(out, info, cover_bytes))
        await loop.run_in_executor(None, lambda: apply_full_tags(out, info))
        fmeta = []
        try:
            from mutagen.mp3 import MP3 as _MP3
            _au = _MP3(out)
            if _au is not None and _au.info is not None:
                fmeta.append(f"{int(_au.info.bitrate / 1000)}kbps")
                fmeta.append(fmt_duration(int(_au.info.length)))
            fmeta.append(f"{os.path.getsize(out) / 1048576:.1f}MB")
        except Exception:
            fmeta = []
        thumb_path = None
        if cover_bytes:
            try:
                thumb_path = os.path.join(tmpd, "cover.jpg")
                with open(thumb_path, "wb") as fh:
                    fh.write(cover_bytes)
            except Exception:
                thumb_path = None
        sid = info.get("sid", "")
        buttons = [list(r) for r in song_action_buttons(sid, quality).inline_keyboard]
        if extra_buttons:
            buttons.extend(extra_buttons)
        caption = build_caption(info, quality)
        with open(out, "rb") as f:
            kwargs = dict(audio=InputFile(f, filename=safe_file_name(
                              f"{info['artist']} - {info['title']}.mp3")),
                          performer=info["artist"], title=info["title"],
                          caption=caption, reply_markup=InlineKeyboardMarkup(buttons))
            if thumb_path:
                with open(thumb_path, "rb") as tf:
                    kwargs["thumbnail"] = tf
                    sent = await ctx.bot.send_audio(chat_id=chat_id, **kwargs)
            else:
                sent = await ctx.bot.send_audio(chat_id=chat_id, **kwargs)
        # اسم واقعی فایل رو نگه می‌داریم تا LRC هم‌نام ساخته بشه.
        try:
            if sent is not None and getattr(sent, "audio", None):
                note_audio_name(info.get("sid", ""), sent.audio.file_name)
        except Exception:
            pass
        if sent is not None and getattr(sent, "audio", None):
            await _mirror_track_to_owner(ctx, chat_id, sent.audio.file_id,
                                         quality, info)
        try:
            for _p in chunk(build_dossier(info, fmeta), 4000):
                await ctx.bot.send_message(chat_id=chat_id, text=_p)
        except Exception:
            pass
        record_download(chat_id, info.get("artist"))
        return True
    except Exception as e:
        if str(e) == "__cancel__":
            return False
        log.exception("send_track failed")
        if reply_to:
            try:
                await reply_to.reply_text(f"نشد عشقم 😞 ({str(e)[:150]})")
            except Exception:
                pass
        return False
    finally:
        _MUSIC_CANCEL_EVENTS.get(str(chat_id), set()).discard(_cancel_ev)
        try:
            if status:
                await status.delete()
        except Exception:
            pass
        try:
            for p in (out, os.path.join(tmpd, "cover.jpg")):
                if p and os.path.exists(p):
                    os.remove(p)
            os.rmdir(tmpd)
        except Exception:
            pass


async def handle_track_request(message, sid, ctx, quality=None):
    """Download one Spotify track (queued per user)."""
    uid = message.from_user.id
    lock = user_lock(uid)
    queued = lock.locked()
    async with lock:
        loop = asyncio.get_running_loop()
        info = await loop.run_in_executor(None, spotify_track_info, sid)
        if not info:
            await message.reply_text("نتونستم اطلاعات آهنگ رو بگیرم 😕")
            return
        if quality:
            info["sid"] = sid
            await send_track(message.chat_id, info, quality, ctx, reply_to=message)
        else:
            # همیشه کیفیت رو بپرس (دستور پرهام ۲۰۲۶-۱۲-۰۵) — کیفیت
            # ذخیره‌شده جای سؤال رو نمی‌گیره.
            await message.reply_text(
                f"🎵 {info['artist']} – {info['title']}\nکیفیت رو انتخاب کن:",
                reply_markup=quality_keyboard("mq", sid))


async def handle_search_request(message, query, ctx):
    """Text search -> quick Spotify-less flow via YouTube flat search."""
    uid = message.from_user.id
    lock = user_lock(uid)
    async with lock:
        loop = asyncio.get_running_loop()
        status = await message.reply_text(f"🔍 دارم «{query}» رو پیدا می‌کنم…")
        results = await loop.run_in_executor(None, yt_flat_search, query, 1)
        try:
            await status.delete()
        except Exception:
            pass
        if not results:
            await message.reply_text("چیزی پیدا نکردم 😕 یه جور دیگه بنویس")
            return
        title, uploader, dur, vid = results[0]
        info = {"title": title, "artist": uploader or "Unknown", "cover_url": None,
                "album": None, "year": None, "duration": dur, "track_no": None, "sid": f"yt:{vid}"}
        quality = get_user_quality(uid) or DEFAULT_QUALITY
        await send_track(message.chat_id, info, quality, ctx, reply_to=message)


# ---------------------------------------------------------------- commands --
async def start_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    arg = (ctx.args[0] if ctx.args else "")
    if arg.startswith("dl_"):
        # deep link from inline: dl_<youtube_id>
        vid = arg[3:]
        await update.message.reply_text("⏳ دارم آماده‌ش می‌کنم…")
        info = {"title": "YouTube audio", "artist": "Unknown", "cover_url": None,
                "album": None, "year": None, "duration": None, "track_no": None,
                "sid": f"yt:{vid}", "ytid": vid}
        quality = get_user_quality(update.message.from_user.id) or DEFAULT_QUALITY
        await send_track(update.message.chat_id, info, quality, ctx,
                         reply_to=update.message)
        return
    await update.message.reply_text(
        "سلام عشقم 🎵\n"
        "لینک بفرست (اسپاتیفای، اپل موزیک، دیزر، ساندکلاد، یوتیوب)\n"
        "یا فقط اسم آهنگ رو بنویس.\n"
        "می‌تونی چند تا لینک رو یه‌جا بفرستی!\n"
        "با /settings کیفیت پیش‌فرضت رو ست کن، با /mystats آمارت رو ببین.")


async def settings_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update.message.from_user.id, "music"):
        await update.message.reply_text("سیکتیر")
        return
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("128kbps", callback_data="set:128"),
        InlineKeyboardButton("192kbps", callback_data="set:192"),
        InlineKeyboardButton("320kbps", callback_data="set:320"),
    ], [InlineKeyboardButton("❌ لغو", callback_data="mclose")]])
    cur = get_user_quality(update.message.from_user.id) or "تنظیم نشده (پیش‌فرض 192)"
    await update.message.reply_text(
        f"کیفیت پیش‌فرض فعلی: {cur}\nانتخاب کن:",
        reply_markup=kb)


async def stats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _is_owner(update.message.from_user.id):
        await update.message.reply_text("این دستور فقط برای مدیره 😌")
        return
    st = _load_json(STATS_FILE, {"total_downloads": 0, "users": {}})
    users = st.get("users", {})
    total = st.get("total_downloads", 0)
    top = sorted(users.items(), key=lambda kv: kv[1].get("count", 0), reverse=True)[:5]
    lines = [f"📊 آمار ربات", f"🎵 کل دانلودها: {total}", f"👥 کاربران: {len(users)}"]
    for uid, u in top:
        lines.append(f"• {uid}: {u.get('count', 0)} دانلود")
    await update.message.reply_text("\n".join(lines))


async def mystats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not _allowed(update.message.from_user.id, "stats"):
        await update.message.reply_text("سیکتیر")
        return
    uid = str(update.message.from_user.id)
    st = _load_json(STATS_FILE, {"total_downloads": 0, "users": {}})
    u = st.get("users", {}).get(uid, {"count": 0, "artists": {}})
    arts = sorted((u.get("artists") or {}).items(), key=lambda kv: kv[1], reverse=True)[:5]
    lines = ["📊 آمار تو", f"🎵 دانلودها: {u.get('count', 0)}"]
    if arts:
        lines.append("🎤 خواننده‌های پرتکرار:")
        for name, c in arts:
            lines.append(f"• {name}: {c}")
    await update.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- text ------
async def classify_url(url):
    """Return (action, payload) for a URL. action: track|collection|direct|search."""
    m = SP_RE.search(url)
    if m:
        kind, sid = m.group(1), m.group(2)
        if kind == "track":
            return ("sp_track", sid)
        if kind in ("album", "playlist"):
            return ("sp_collection", (kind, sid))
        return ("unsupported", "artist")
    m = APPLE_RE.search(url)
    if m:
        return ("apple", url)
    m = DEEZER_RE.search(url)
    if m:
        return ("deezer", m.group(1))
    m = SC_RE.search(url)
    if m:
        return ("soundcloud", url)
    m = YT_RE.search(url)
    if m:
        return ("youtube", m.group(2))
    return (None, None)


async def handle_single_url(message, url, ctx):
    """Handle one URL (any supported source)."""
    loop = asyncio.get_running_loop()
    action, payload = await classify_url(url)
    uid = message.from_user.id
    quality = get_user_quality(uid) or DEFAULT_QUALITY

    if action == "sp_track":
        await handle_track_request(message, payload, ctx)
        return True
    if action == "sp_collection":
        kind, sid = payload
        await handle_collection(message, kind, sid, ctx)
        return True
    if action == "unsupported":
        await message.reply_text("لینک آرتیست رو فعلاً ساپورت نمی‌کنم 🥺 لینک آهنگ بفرست.")
        return True
    if not action:
        return False
    # direct sources: serialize per user
    async with user_lock(uid):
        if action == "apple":
            info = await loop.run_in_executor(None, apple_music_info, payload)
            if not info:
                await message.reply_text("نتونستم اطلاعات لینک اپل موزیک رو بگیرم 😕")
                return True
            # اپل موزیک هم همیشه کیفیت می‌پرسه (دستور پرهام ۲۰۲۶-۱۲-۰۵)
            import uuid as _uuid
            key = _uuid.uuid4().hex[:8]
            _pending[key] = info
            _pending_save()
            await message.reply_text(
                f"🎵 {info['artist']} – {info['title']}\nکیفیت رو انتخاب کن:",
                reply_markup=quality_keyboard("mqam", key))
            return True
        elif action == "deezer":
            info = await loop.run_in_executor(None, deezer_track_info, payload)
            if not info:
                await message.reply_text("نتونستم اطلاعات لینک دیزر رو بگیرم 😕")
                return True
            await send_track(message.chat_id, info, quality, ctx, reply_to=message)
        elif action == "soundcloud":
            status = await message.reply_text("🎵 دارم اطلاعات ساندکلاد رو می‌گیرم…")
            info = await loop.run_in_executor(None, soundcloud_info, payload)
            try:
                await status.delete()
            except Exception:
                pass
            if not info:
                await message.reply_text("نتونستم لینک ساندکلاد رو بخونم 😕")
                return True
            await send_track(message.chat_id, info, quality, ctx, reply_to=message)
        elif action == "youtube":
            info = {"title": "YouTube audio", "artist": "Unknown", "cover_url": None,
                    "album": None, "year": None, "duration": None, "track_no": None,
                    "sid": f"yt:{payload}", "ytid": payload}
            await send_track(message.chat_id, info, quality, ctx, reply_to=message)
    return True


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if not text:
        return
    urls = URL_RE.findall(text)
    if urls:
        recognized = False
        if len(urls) > 1:
            await update.message.reply_text(f"📥 {len(urls)} لینک گرفتم، دونه‌دونه دانلود می‌کنم…")
        for url in urls:
            action, _ = await classify_url(url)
            if action:
                recognized = True
                await handle_single_url(update.message, url, ctx)
        if recognized:
            return
    # plain text -> search
    if len(text) < 2:
        await update.message.reply_text("یه چیزی بنویس دیگه 😅")
        return
    await handle_search_request(update.message, text, ctx)


async def handle_collection(message, kind, sid, ctx):
    uid = message.from_user.id
    lock = user_lock(uid)
    async with lock:
        loop = asyncio.get_running_loop()
        status = await message.reply_text(f"📀 دارم لیست {kind} رو می‌گیرم…")
        name, tracks = await loop.run_in_executor(None, spotify_collection_tracks, kind, sid)
        if not tracks:
            try:
                await status.edit_text("نتونستم ترک‌های لیست رو بگیرم 😕")
            except Exception:
                pass
            return
        try:
            await status.edit_text(f"📀 {name}\n{len(tracks)} آهنگ پیدا شد، شروع می‌کنم… 🎧")
        except Exception:
            pass
        quality = get_user_quality(uid) or DEFAULT_QUALITY
        ok, fail = 0, 0
        _gen0 = _cancel_gen(message.chat_id)
        for i, (title, artist) in enumerate(tracks, 1):
            if _cancel_gen(message.chat_id) != _gen0:
                break
            try:
                await status.edit_text(f"📀 {name}\n⏳ {i}/{len(tracks)}: {artist} – {title}")
            except Exception:
                pass
            info = {"title": title, "artist": artist, "cover_url": None,
                    "album": name if kind == "album" else None, "year": None,
                    "duration": None, "track_no": i, "sid": ""}
            if await send_track(message.chat_id, info, quality, ctx):
                ok += 1
            else:
                fail += 1
        try:
            await status.edit_text(f"📀 {name}\n✅ تموم شد: {ok} موفق، {fail} ناموفق")
        except Exception:
            pass


# ---------------------------------------------------------------- callbacks -
async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    loop = asyncio.get_running_loop()

    # لغو/بستن همیشه کار می‌کنه — حتی اگه دسترسی وسط کار برداشته شده باشه
    if data == "mcancel":
        cancel_chat(q.message.chat_id)
        try:
            await q.edit_message_text("❌ لغو شد.")
        except Exception:
            pass
        return
    if data == "mclose":
        try:
            await q.message.delete()
        except Exception:
            pass
        return
    # گیت دسترسی /users: دکمه‌های زیر آهنگ از مسیر دانلود هم میان (any-of)
    _quid = q.from_user.id if q.from_user else None
    _need = _ua.cb_perm(data) if _ua is not None else None
    if _need is not None and not _allowed(_quid, _need):
        try:
            await q.message.reply_text("سیکتیر")
        except Exception:
            pass
        return

    if data.startswith("set:"):
        set_user_quality(q.from_user.id, data.split(":")[1])
        await q.edit_message_text(f"✅ کیفیت پیش‌فرضت شد {data.split(':')[1]}kbps 🎧")
        return

    if data.startswith("mq:"):
        # quality chosen for a track: q:<quality>:<sid>
        _, quality, sid = data.split(":", 2)
        await q.edit_message_text(f"⏳ دانلود با کیفیت {quality}kbps…")
        if sid.startswith("q:"):
            info = _pending.get(sid[2:])
        else:
            info = await loop.run_in_executor(None, spotify_track_info, sid)
        if not info:
            await q.message.reply_text("نتونستم اطلاعات آهنگ رو بگیرم 😕")
            return
        info["sid"] = sid
        await send_track(q.message.chat_id, info, quality, ctx, reply_to=q.message)
        return

    if data.startswith("mqam:"):
        # quality chosen for an Apple Music link: qam:<quality>:<key>
        _, quality, key = data.split(":", 2)
        await q.edit_message_text(f"⏳ دانلود با کیفیت {quality}kbps…")
        info = _pending.pop(key, None)
        if not info:
            await q.message.reply_text("منقضی شد، لینک رو دوباره بفرست 😕")
            return
        await send_track(q.message.chat_id, info, quality, ctx, reply_to=q.message)
        return

    if data.startswith("rq:"):
        # re-download with different quality
        sid = data.split(":", 1)[1]
        await q.message.reply_text("کیفیت جدید رو انتخاب کن:",
                                   reply_markup=quality_keyboard("mq", sid))
        return

    if data.startswith("lyr:"):
        sid = data.split(":", 1)[1]
        await q.message.reply_text("دارم متن رو پیدا می‌کنم… 📝")
        if sid.startswith("yt:"):
            await q.message.reply_text("برای این آهنگ اسم دقیق ندارم، متنش رو پیدا نکردم 😕")
            return
        if sid.startswith("q:"):
            info = _pending.get(sid[2:])
        else:
            info = await loop.run_in_executor(None, spotify_track_info, sid)
        if not info:
            await q.message.reply_text("نتونستم اسم آهنگ رو بگیرم 😕")
            return
        txt = await loop.run_in_executor(None, get_lyrics, info["title"], info["artist"])
        if not txt:
            await q.message.reply_text(f"متن «{info['title']}» پیدا نشد 😞")
            return
        for p in chunk(f"🎵 {info['artist']} – {info['title']}\n\n{txt}", 4000):
            await q.message.reply_text(p)
        return

    if data.startswith("tr:"):
        sid = data.split(":", 1)[1]
        await q.message.reply_text("🌐 دارم ترجمه می‌کنم…")
        title = artist = None
        if sid.startswith("yt:"):
            await q.message.reply_text("برای این آهنگ اسم دقیق ندارم 😕")
            return
        elif sid.startswith("am:"):
            info = await loop.run_in_executor(None, apple_music_info, f"https://music.apple.com/x/y/{sid[3:]}")
            if info:
                title, artist = info["title"], info["artist"]
        elif sid.startswith("dz:"):
            info = await loop.run_in_executor(None, deezer_track_info, sid[3:])
            if info:
                title, artist = info["title"], info["artist"]
        elif sid.startswith("sc:"):
            sc_url = _pending.get("sc" + sid[3:], "")
            info = await loop.run_in_executor(None, soundcloud_info, sc_url) if sc_url else None
            if info:
                title, artist = info["title"], info["artist"]
        elif sid.startswith("q:"):
            info = _pending.get(sid[2:])
            if info:
                title, artist = info["title"], info["artist"]
        else:
            info = await loop.run_in_executor(None, spotify_track_info, sid)
            if info:
                title, artist = info["title"], info["artist"]
        if not title:
            await q.message.reply_text("نتونستم اسم آهنگ رو بگیرم 😕")
            return
        txt = await loop.run_in_executor(None, get_lyrics, title, artist)
        if not txt:
            await q.message.reply_text("متنی پیدا نشد که ترجمه کنم 😕")
            return
        fa = await loop.run_in_executor(None, translate_text, txt)
        if not fa:
            await q.message.reply_text("ترجمه ناموفق بود 😕")
            return
        for p in chunk(f"🌐 ترجمه «{title}»\n\n{fa}", 4000):
            await q.message.reply_text(p)
        return

    if data.startswith("lrc:"):
        sid = data.split(":", 1)[1]
        await q.message.reply_text("📄 دارم فایل LRC رو می‌سازم…")
        title = artist = None
        if sid.startswith("yt:"):
            await q.message.reply_text("برای این آهنگ اسم دقیق ندارم 😕")
            return
        elif sid.startswith("dz:"):
            info = await loop.run_in_executor(None, deezer_track_info, sid[3:])
            if info:
                title, artist = info["title"], info["artist"]
        elif sid.startswith("sc:"):
            sc_url = _pending.get("sc" + sid[3:], "")
            info = await loop.run_in_executor(None, soundcloud_info, sc_url) if sc_url else None
            if info:
                title, artist = info["title"], info["artist"]
        elif sid.startswith("q:"):
            info = _pending.get(sid[2:])
            if info:
                title, artist = info["title"], info["artist"]
        else:
            info = await loop.run_in_executor(None, spotify_track_info, sid)
            if info:
                title, artist = info["title"], info["artist"]
        if not title:
            await q.message.reply_text("نتونستم اسم آهنگ رو بگیرم 😕")
            return
        lrc = await loop.run_in_executor(None, get_synced_lyrics, title, artist)
        if not lrc:
            # عنوان/خواننده‌ی فارسی تو کاتالوگ لاتین LRCLIB پیدا نمی‌شه؛
            # اگه فرم لاتین عنوان یوتیوب ثبت شده بود، با اون دوباره بگرد.
            # (فقط برای جستجو — اسم فایل با اسم واقعی آهنگ ساخته می‌شه.)
            _lt = (info or {}).get("latin_title") or ""
            _la = (info or {}).get("latin_artist") or ""
            if _lt and (_lt, _la) != (title, artist):
                lrc = await loop.run_in_executor(None, get_synced_lyrics, _lt, _la)
        if not lrc:
            await q.message.reply_text("متن همگام‌شده برای این آهنگ پیدا نشد 😕")
            return
        # اسم فایل LRC باید عینِ اسم فایل آهنگ باشه، وگرنه پلیر نمی‌تونه
        # پیداش کنه و به آهنگ وصلش کنه (دستور پرهام ۲۰۲۶-۱۲-۰۶).
        _an = ""
        if isinstance(info, dict):
            _an = info.get("audio_name") or ""
        if not _an:
            _ent = _pending.get(sid)
            if isinstance(_ent, dict):
                _an = _ent.get("audio_name") or ""
        if _an:
            _fname = os.path.splitext(os.path.basename(_an))[0] + ".lrc"
        else:
            _fname = f"{artist} - {title}.lrc"
        _fname = safe_file_name(_fname)
        tmpd = tempfile.mkdtemp(prefix="lrc_", dir="/tmp")
        path = os.path.join(tmpd, _fname.replace("/", "_")[:120])
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(lrc)
            with open(path, "rb") as f:
                await q.message.reply_document(document=f, filename=os.path.basename(path),
                                               caption=f"📄 {artist} – {title}")
        finally:
            try:
                os.remove(path)
                os.rmdir(tmpd)
            except Exception:
                pass
        return

    if data.startswith(("nc:", "sl:")):
        # nightcore / slowed variant of the last sent track
        # we re-download quickly then apply filter (cached by query)
        typ, quality, sid = data.split(":", 2)
        tempo = "1.25" if typ == "nc" else "0.8"
        label = "⚡ نسخه تند" if typ == "nc" else "🐌 نسخه کند"
        status = await q.message.reply_text(
            f"{label} در حال ساخت… ⏳",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("❌ لغو", callback_data="mcancel")]]))
        _gen0 = _cancel_gen(q.message.chat_id)
        try:
            if sid.startswith("yt:"):
                query = None  # handled via ytid below
                info = {"title": "YouTube audio", "artist": "Unknown", "cover_url": None,
                        "album": None, "year": None, "duration": None, "track_no": None, "sid": sid}
            elif sid.startswith("q:"):
                info = _pending.get(sid[2:])
                if not info:
                    await status.edit_text("نتونستم اطلاعات آهنگ رو بگیرم 😕")
                    return
                info["sid"] = sid
            else:
                info = await loop.run_in_executor(None, spotify_track_info, sid)
                if not info:
                    await status.edit_text("نتونستم اطلاعات آهنگ رو بگیرم 😕")
                    return
                info["sid"] = sid
            tmpd = tempfile.mkdtemp(prefix="spotv_", dir="/tmp")
            src = os.path.join(tmpd, "src.mp3")
            out = os.path.join(tmpd, "variant.mp3")
            ytid = info.get("ytid")
            dl_query = f"{info['artist']} {info['title']}" if not ytid else None
            # download via yt-dlp directly (reuse helper with query or url)
            def _dl():
                import subprocess as sp
                target = f"https://www.youtube.com/watch?v={ytid}" if ytid else "ytsearch1:" + dl_query
                cmd = ["yt-dlp", target, "-x", "--audio-format", "mp3",
                       "--audio-quality", f"{quality}K", "--ffmpeg-location", FF,
                       "-o", src.replace(".mp3", ".%(ext)s"),
                       "--no-playlist", "-q", "--js-runtimes", "deno,node",
                       "--extractor-args", "youtube:player_client=ios,android"]
                sp.run(cmd, capture_output=True, timeout=300)
                if not os.path.exists(src):
                    base = os.path.dirname(src)
                    c = [os.path.join(base, f) for f in os.listdir(base) if f.endswith(".mp3")]
                    if c:
                        os.rename(c[0], src)
            await loop.run_in_executor(None, _dl)
            if _cancel_gen(q.message.chat_id) != _gen0:
                await status.edit_text("❌ لغو شد.")
                return
            if not os.path.exists(src):
                await status.edit_text("دانلود ناموفق بود 😕")
                return
            await loop.run_in_executor(None, lambda: make_variant(src, out, tempo))
            await loop.run_in_executor(None, lambda: tag_mp3(out, info))
            with open(out, "rb") as f:
                await q.message.reply_audio(
                    audio=f, performer=info["artist"], title=f"{info['title']} ({label})",
                    caption=f"🎵 {info['artist']} – {info['title']}\n{label} 🎧")
            await status.delete()
            record_download(q.message.chat_id)
        except Exception as e:
            log.exception("variant failed")
            try:
                await status.edit_text(f"نشد 😞 ({str(e)[:120]})")
            except Exception:
                pass
        finally:
            try:
                import shutil
                shutil.rmtree(tmpd, ignore_errors=True)
            except Exception:
                pass
        return

    if data.startswith("sim:"):
        sid = data.split(":", 1)[1]
        await q.message.reply_text("🎧 دارم آهنگ‌های مشابه رو پیدا می‌کنم…")
        if sid.startswith("yt:"):
            await q.message.reply_text("برای این آهنگ پیشنهاد مشابه ندارم 😕")
            return
        if sid.startswith("q:"):
            info = _pending.get(sid[2:])
        else:
            info = await loop.run_in_executor(None, spotify_track_info, sid)
        if not info or not info.get("artist"):
            await q.message.reply_text("نتونستم آرتیست رو پیدا کنم 😕")
            return
        results = await loop.run_in_executor(
            None, yt_flat_search, f"{info['artist']} top songs", 6)
        if not results:
            await q.message.reply_text("چیزی پیدا نکردم 😕")
            return
        kb = []
        for title, uploader, dur, vid in results[:6]:
            kb.append([InlineKeyboardButton(
                f"🎵 {title[:45]} ({dur})", callback_data=f"psim:{vid}")])
        await q.message.reply_text(f"🎧 مشابه «{info['artist']}»:",
                                   reply_markup=InlineKeyboardMarkup(kb))
        return

    if data.startswith("psim:"):
        vid = data.split(":", 1)[1]
        info = {"title": "YouTube audio", "artist": "Unknown", "cover_url": None,
                "album": None, "year": None, "duration": None, "track_no": None,
                "sid": f"yt:{vid}", "ytid": vid}
        quality = get_user_quality(q.from_user.id) or DEFAULT_QUALITY
        await send_track(q.message.chat_id, info, quality, ctx, reply_to=q.message)
        return


# ---------------------------------------------------------------- inline ----
async def on_inline(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    iq = update.inline_query
    if not _allowed(iq.from_user.id if iq.from_user else None, "music"):
        try:
            await iq.answer([], cache_time=5)
        except Exception:
            pass
        return
    query = (iq.query or "").strip()
    if len(query) < 2:
        return
    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(None, yt_flat_search, query, 5)
    answers = []
    for i, (title, uploader, dur, vid) in enumerate(results):
        deep = build_deep_link(f"dl_{vid}")
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬇️ دانلود", url=deep)]]) if deep else None
        answers.append(InlineQueryResultArticle(
            id=f"{vid}_{i}", title=title[:60],
            description=f"{uploader} • {dur}",
            input_message_content=InputTextMessageContent(
                f"🎵 {title}\n👤 {uploader}\n⬇️ برای دانلود دکمه رو بزن:"),
            reply_markup=kb))
    try:
        await iq.answer(answers, cache_time=60)
    except Exception as e:
        log.warning("inline answer failed: %s", e)


# ---------------------------------------------------------------------------
# Merge interface for bridge_bot (single-bot mode).
# ---------------------------------------------------------------------------

# Callback prefixes owned by the music module (no collision with bridge_bot).
MUSIC_CB_PATTERN = r"^(set|mq|mqam|rq|lyr|tr|lrc|nc|sl|sim|psim):|^(mcancel|mclose)$"

# Music link domains (YouTube intentionally excluded -> handled by bridge_bot).
_MUSIC_DOMAINS_RE = re.compile(
    r"https?://[^\s]*(open\.spotify\.com|music\.apple\.com|deezer\.com|soundcloud\.com)[^\s]*",
    re.IGNORECASE,
)

_MUSIC_ACTIONS = {"sp_track", "sp_collection", "apple", "deezer", "soundcloud", "unsupported"}


def music_url_filter():
    """PTB filter matching messages that contain music-service links."""
    from telegram.ext import filters as _f
    return _f.Regex(_MUSIC_DOMAINS_RE)


async def music_link_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Handle messages containing music links. Skips YouTube links."""
    if not _allowed(update.message.from_user.id, "music"):
        await update.message.reply_text("سیکتیر")
        return
    text = (update.message.text or "").strip()
    urls = URL_RE.findall(text)
    music_urls = []
    for url in urls:
        action, _ = await classify_url(url)
        if action in _MUSIC_ACTIONS:
            music_urls.append(url)
    if not music_urls:
        return
    if len(music_urls) > 1:
        await update.message.reply_text(f"📥 {len(music_urls)} لینک موزیک گرفتم، دونه‌دونه دانلود می‌کنم… 🎵")
    _gen0 = _cancel_gen(update.message.chat_id)
    for url in music_urls:
        if _cancel_gen(update.message.chat_id) != _gen0:
            break
        await handle_single_url(update.message, url, ctx)


async def music_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """/music <query> — text search for music."""
    if not _allowed(update.message.from_user.id, "music"):
        await update.message.reply_text("سیکتیر")
        return
    query = " ".join(ctx.args or []).strip()
    if not query:
        await update.message.reply_text("اسم آهنگ رو بعد از دستور بنویس:\n`/music tataloo`")
        return
    await handle_search_request(update.message, query, ctx)


async def handle_inline_deep_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE, vid: str):
    """/start dl_<youtube_id> from inline results."""
    if not _allowed(update.message.from_user.id, "music"):
        await update.message.reply_text("سیکتیر")
        return
    await update.message.reply_text("⏳ دارم آماده‌ش می‌کنم… 🎵")
    info = {"title": "YouTube audio", "artist": "Unknown", "cover_url": None,
            "album": None, "year": None, "duration": None, "track_no": None,
            "sid": f"yt:{vid}", "ytid": vid}
    quality = get_user_quality(update.message.from_user.id) or DEFAULT_QUALITY
    await send_track(update.message.chat_id, info, quality, ctx,
                     reply_to=update.message)
