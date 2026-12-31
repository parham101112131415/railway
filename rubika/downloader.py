#!/usr/bin/env python3
"""YOUTUBE / INSTAGRAM DOWNLOADER — VPS (Ubuntu) version"""
import os
import sys
import time
import re
import json
import shutil
import subprocess
import threading

try:
    import yt_dlp
except ImportError:
    print("yt-dlp نصب نیست. نصب کن:\npip install yt-dlp")
    sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.environ.get(
    "DOWNLOAD_DIR",
    os.path.join(SCRIPT_DIR, "downloads"),
)
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

COOKIES = os.path.join(SCRIPT_DIR, "cookies.txt")
INSTA_COOKIES = os.path.join(SCRIPT_DIR, "instagram_cookies.txt")
QUEUE_FILE = os.path.join(SCRIPT_DIR, ".dl_queue.json")
CACHE_FILE = os.path.join(SCRIPT_DIR, ".dl_cache.json")

URL_RE = re.compile(
    r"^(https?://|www\.|youtu\.be/|m\.youtu|t\.co/|"
    r"(?:[a-z0-9-]+\.)+(?:com|net|org|ir|tv|io|co|be|me|gg|ru|gov|edu)/)",
    re.I,
)

# پروکسی اختیاری (برای سرور داخل ایران)
PROXY = os.environ.get("DL_PROXY", "").strip()  # مثال: socks5://127.0.0.1:10810

_cache = {}


def human_size(b):
    if not b:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024:
            return f"{b:.1f}{unit}"
        b /= 1024
    return f"{b:.1f}TB"


def head_size(url, timeout=8):
    """حجم دقیق فایل بدون دانلودش: اول HEAD، اگه نشد (گوگل‌ویدیو به HEAD
    ساده خیلی وقتا جواب نمی‌ده) یه GET تک‌بایتی با Range و خوندن حجم کل
    از Content-Range. None اگه هیچ‌کدوم نشد. (برای حجم درست منوی
    کیفیت — درخواست پرهام ۲۰۲۶-۱۱-۳۰: حجم واقعی، نه تخمینی.)"""
    if not url:
        return None
    import requests
    _ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    try:
        r = requests.head(url, timeout=timeout, allow_redirects=True, headers=_ua)
        if r.status_code == 200:
            cl = (r.headers.get("Content-Length") or "").strip()
            if cl.isdigit() and int(cl) > 0:
                return int(cl)
    except Exception:
        pass
    try:
        r = requests.get(url, timeout=timeout, allow_redirects=True, stream=True,
                         headers={**_ua, "Range": "bytes=0-0"})
        try:
            cr = (r.headers.get("Content-Range") or "").strip()
            if "/" in cr:
                total = cr.rsplit("/", 1)[-1].strip()
                if total.isdigit() and int(total) > 0:
                    return int(total)
            if r.status_code == 200:
                cl = (r.headers.get("Content-Length") or "").strip()
                if cl.isdigit() and int(cl) > 0:
                    return int(cl)
        finally:
            r.close()
    except Exception:
        pass
    return None


def tunnel_up():
    if not PROXY:
        return False
    try:
        host_port = PROXY.split("://", 1)[-1]
        host, port = host_port.rsplit(":", 1)
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.5)
        try:
            s.connect((host, int(port)))
            return True
        except OSError:
            return False
        finally:
            s.close()
    except Exception:
        return False


# توکن PO (Proof-of-Origin) از سرور bgutil محلی — start.sh بالا میاردش.
# یوتیوب از آی‌پی دیتاسنتر بدون PO لیست فرمت رو نصفه می‌ده (لاگ زندهٔ
# ۲۰۲۶-۱۱-۳۰: کمبو فقط ۷ فرمت تا سقف 1080 داد، ios/android_vr خالی یا
# تک‌فرمت برگشتن). پلاگین bgutil-ytdlp-pot-provider موقع نیاز از این
# آدرس توکن می‌گیره؛ اگه سرور پایین باشه yt-dlp هشدار می‌ده و بدون
# توکن ادامه می‌ده.
# VM copy: bgutil PO server cannot reach Google through this egress proxy
# (get_pot hangs, 20s timeout per client) and poisons every YouTube try.
# Disabled here only; Railway copy keeps POT_ARGS. tv+cookies works (2026-12-15).
POT_ARGS = {"youtubepot-bgutilhttp": {"base_url": ["http://127.0.0.1:4416"]}}


def ydl_base(cookiefile=None, use_cookies=True):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 90,
        "retries": 30,
        "fragment_retries": 30,
        "retry_sleep": 5,
        "buffersize": 1024 * 1024,
        "continuedl": True,
        "nopart": False,
        "legacy_ssl": True,
        # یوتیوب این اواخر بدون حل یه چالش JS خیلی وقتا هیچ فرمتی
        # برنمی‌گردونه («Requested format is not available»). deno رو
        # توی Dockerfile نصب کردیم؛ اینجا صریح می‌گیم ازش استفاده کنه.
        "js_runtimes": {"deno": {}},
        "extractor_args": {
            "youtube": {
                "player_client": ["tv_embedded", "web_embedded", "tv", "web"]
            },
            **POT_ARGS,
        },
    }
    if use_cookies:
        cf = COOKIES if cookiefile is None else cookiefile
        if cf and os.path.isfile(cf) and os.path.getsize(cf) > 10:
            opts["cookiefile"] = cf
    if PROXY and tunnel_up():
        opts["proxy"] = PROXY
    return opts


def _ig_route_bases(url, cap_retries=False):
    """مسیرهای دانلود اینستا/تیک‌تاک به ترتیب اولویت — هر مسیر یه ترکیب
    کوکی/پروکسیه و اگه یکی مُرد، بعدی امتحان می‌شه.

    درس ۲۰۲۶-۱۲-۰۳ (لاگ زندهٔ ریلوی): تشخیص آهنگ ریلز Dgc5tPkoMK9 مرد چون
    دانلود صدا با «Connection reset by peer» (curl 35) fail شد و بات
    بی‌جهت پیام «از هر سه منبع نتونستم تشخیص بدم» نشون داد — درحالی‌که
    همون ریلز بدون کوکی از تونل سالم دانلود شد. یه ترکیب (کوکی کهنه یا
    یه مسیر شبکهٔ خاص) نباید کل دانلود رو گروگان بگیره."""
    def _mk(cookiefile, use_cookies, proxy):
        b = ydl_base(cookiefile=cookiefile, use_cookies=use_cookies)
        if not proxy:
            b.pop("proxy", None)
        if cap_retries:
            b["socket_timeout"] = 20
            b["retries"] = 2
            b["fragment_retries"] = 2
            b["retry_sleep"] = 2
        return b

    if is_tiktok_url(url):
        return [
            _mk(None, False, False),   # بدون کوکی، مستقیم
            _mk(None, False, True),    # بدون کوکی + پروکسی
        ]
    # ترتیب بر اساس مدرک زندهٔ ۲۰۲۶-۱۲-۰۵: تونل تعمیر شد (کانفیگش به دامنهٔ
    # مُرده وصل بود) و حالا ترافیک رد می‌کنه، ولی مسیرهای مستقیم آی‌پی
    # دیتاسنتر ریلوی از اینستا ۴۲۹ و دیوار لاگین می‌خورن. پس پروکسی اول،
    # مستقیم فالبک آخر. (ترتیب قبلی مال دوران تونلِ مُرده بود — ۲۰۲۶-۱۲-۰۳.)
    return [
        _mk(INSTA_COOKIES, True, True),    # کوکی + پروکسی (برندهٔ فعلی)
        _mk(None, False, True),            # بدون کوکی + پروکسی
        _mk(INSTA_COOKIES, True, False),   # کوکی، مستقیم (فالبک)
        _mk(None, False, False),           # بدون کوکی، مستقیم
    ]


def cached_path(url):
    return _cache.get(url)


def cache_set(url, path):
    _cache[url] = path


def is_instagram_url(url):
    if not url:
        return False
    return bool(
        re.search(
            r"(?:instagram\.com|instagr\.am)/(?:reel|reels|p|tv|stories|s/|highlights|share)",
            url,
            re.I,
        )
    ) or bool(
        re.search(
            r"(?:instagram\.com|instagr\.am)/[\w.]+/(?:reel|p)/",
            url,
            re.I,
        )
    )


def is_tiktok_url(url):
    """لینک تیک‌تاک (vt.tiktok.com / vm.tiktok.com / www.tiktok.com / tiktok.com)."""
    if not url:
        return False
    return bool(re.search(r"(?:^|//|\.)tiktok\.com/", url, re.I))


def is_reel_url(url):
    """ویدیوهای کوتاه شبیه ریلز: اینستاگرام یا تیک‌تاک (منوی «استخراج آهنگ» + نگه‌داشتن فایل برای لینک‌سازی)."""
    return is_instagram_url(url) or is_tiktok_url(url)


def info(url, playlist=False):
    if is_instagram_url(url):
        opts = ydl_base(cookiefile=INSTA_COOKIES)
        # اینستا از آی‌پی دیتاسنتر زود ۴۲۹ می‌ده؛ retries=30 و تلاش‌های پشت‌سرهم
        # هم rate limit رو بدتر می‌کنه هم کاربر رو دقیقه‌ها معطل — سریع خطا بده.
        opts["socket_timeout"] = 20
        opts["retries"] = 2
        opts["fragment_retries"] = 2
        opts["retry_sleep"] = 2
    elif is_tiktok_url(url):
        # کوکی یوتیوب به درد تیک‌تاک نمی‌خوره
        opts = ydl_base(use_cookies=False)
    else:
        opts = ydl_base(cookiefile=None)

    if playlist:
        opts["noplaylist"] = False
        opts["extract_flat"] = True

    # پروکسی تونل (DL_PROXY) فقط برای اینستا/تیک‌تاکه — یوتیوب باید مستقیم
    # بره (مسیر مستقیم ریلوی بود که کیفیت 720p رو باز کرد).
    if not (is_instagram_url(url) or is_tiktok_url(url)):
        opts.pop("proxy", None)

    # اینستا/تیک‌تاک: تلاش‌ها = مسیرهای کوکی/پروکسی (درس ۲۰۲۶-۱۲-۰۳ —
    # یه مسیر مُرده نباید کل info رو بکشه پایین).
    if is_instagram_url(url) or is_tiktok_url(url):
        tries = _ig_route_bases(url, cap_retries=True)
        # روی هر مسیر همون سقف‌های سریع اینستا اعمال شده (توی _ig_route_bases
        # با cap_retries)؛ اینجا فقط مطمئن می‌شیم opts اولی هم توی لیسته.
    # ترتیب تلاش‌ها: اول حالت عادی (با کوکی)، بعد کلاینت‌های بدون کوکی.
    # نکتهٔ مهم (گزارش پرهام ۲۰۲۶-۱۱-۳۰): ترکیب tv/web روی خیلی از ویدیوها
    # فقط تا 1080 فرمت می‌ده (سقف یوتیوب برای کلاینت‌های بدون PO توکن) و
    # کیفیت‌های 2K/4K فقط از کلاینت‌های ios و android_vr میان. پس برای
    # یوتیوبِ تکی، همهٔ ترکیب‌ها رو می‌پرسیم و فرمت‌هاشون رو با هم ادغام
    # می‌کنیم — منوی کیفیت از روی لیست ادغام‌شده ساخته می‌شه، نه اولین جواب.
    if not (is_instagram_url(url) or is_tiktok_url(url)):
        tries = [opts]
    if not (is_instagram_url(url) or is_tiktok_url(url)):
        for _cl in (["ios"], ["android_vr"], ["android"]):
            _a = ydl_base(use_cookies=False)
            _a.pop("proxy", None)
            _a["extractor_args"] = {"youtube": {"player_client": _cl}, **POT_ARGS}
            _a["retries"] = 2
            _a["fragment_retries"] = 2
            _a["socket_timeout"] = 30
            if playlist:
                _a["noplaylist"] = False
                _a["extract_flat"] = True
            tries.append(_a)

    last_err = None
    if not (is_instagram_url(url) or is_tiktok_url(url)) and not playlist:
        # مسیر ادغام فرمت‌ها (فقط یوتیوبِ تکی): هر ترکیبی که جواب بده،
        # فرمت‌های واقعی‌اش (نه استوری‌بورد) به لیست مشترک اضافه می‌شه و
        # متادیتا از کامل‌ترین جواب میاد. ios و android_vr هم با کوکی هم
        # بی‌کوکی امتحان می‌شن — از آی‌پی دیتاسنتر رفتار یوتیوب با این دو
        # حالت فرق می‌کنه. هر تلاش یه خط لاگ می‌ده که معلوم باشه هر
        # کلاینت دقیقاً چی برگردونده (عیب‌یابی سقف 1080 — ۲۰۲۶-۱۱-۳۰).
        probe_sets = [opts]
        for _cl in (["ios"], ["android_vr"]):
            for _wc in (True, False):
                _p = ydl_base(cookiefile=None) if _wc else ydl_base(use_cookies=False)
                _p.pop("proxy", None)
                _p["extractor_args"] = {"youtube": {"player_client": _cl}, **POT_ARGS}
                _p["retries"] = 1
                _p["fragment_retries"] = 1
                _p["socket_timeout"] = 20
                probe_sets.append(_p)
        # دور زدن SABR (لاگ زندهٔ ۲۰۲۶-۱۱-۳۰): اکانت پرهام روی آزمایش
        # «SABR-only» یوتیوبه — فرمت‌های web/web_embedded بدون URL میان
        # و yt-dlp ردشون می‌کنه، حتی با توکن PO سالم. طبق راهنمای خود
        # yt-dlp، مسیر دور زدن SABR توی نسخهٔ پایدار این کلاینت‌هاست:
        # tv_samsung و visionos (و ios_producer که تازه اضافه شده).
        for _cl, _wc in ((["tv_samsung"], True), (["visionos"], False),
                         (["ios_producer"], True)):
            _p = ydl_base(cookiefile=None) if _wc else ydl_base(use_cookies=False)
            _p.pop("proxy", None)
            _p["extractor_args"] = {"youtube": {"player_client": _cl}, **POT_ARGS}
            _p["retries"] = 1
            _p["fragment_retries"] = 1
            _p["socket_timeout"] = 20
            probe_sets.append(_p)
        _pa = ydl_base(use_cookies=False)
        _pa.pop("proxy", None)
        _pa["extractor_args"] = {"youtube": {"player_client": ["android"]}, **POT_ARGS}
        _pa["retries"] = 1
        _pa["fragment_retries"] = 1
        _pa["socket_timeout"] = 20
        probe_sets.append(_pa)

        merged = {}
        best_inf = None
        best_count = -1
        maxh = 0
        succeeded = False
        _t0 = time.time()
        for _idx, o in enumerate(probe_sets):
            # android فقط نجاتِ آخره: اگه یه ترکیب دیگه حداقل 1080 داده،
            # android چیزی اضافه نمی‌کنه — ردش کن که منو معطل نشه.
            if _idx == len(probe_sets) - 1 and succeeded and maxh >= 1080:
                break
            # بودجهٔ زمانی: صدا زننده (bridge) فقط ۴۰ ثانیه صبر می‌کنه؛
            # بعد از ۳۰ ثانیه دیگه پروب تازه شروع نکن.
            if _idx > 0 and time.time() - _t0 > 30:
                print("[downloader] probe budget over — stop", flush=True)
                break
            _cl = (o.get("extractor_args", {}).get("youtube", {})
                   .get("player_client") or ["default"])
            _tag = "+".join(_cl) + ("/cookie" if "cookiefile" in o else "/nocookie")
            try:
                with yt_dlp.YoutubeDL(o) as ydl:
                    inf = ydl.extract_info(url, download=False)
            except Exception as e:
                last_err = e
                print(f"[downloader] probe {_tag} FAILED: {type(e).__name__}: {str(e)[:110]}", flush=True)
                continue
            if not inf:
                print(f"[downloader] probe {_tag}: empty", flush=True)
                continue
            _real = [f for f in (inf.get("formats") or [])
                     if not str(f.get("format_id", "")).startswith("sb")]
            if not _real:
                print(f"[downloader] probe {_tag}: storyboard only — skipped", flush=True)
                continue
            succeeded = True
            for f in _real:
                fid = f.get("format_id")
                if fid and fid not in merged:
                    merged[fid] = f
            if len(_real) > best_count:
                best_count = len(_real)
                best_inf = inf
            maxh = max((f.get("height") or 0) for f in merged.values())
            print(f"[downloader] probe {_tag}: formats={len(_real)} merged={len(merged)} maxh={maxh}", flush=True)
            if maxh >= 2160:
                break
        print(f"[downloader] info merged: formats={len(merged)} maxh={maxh}", flush=True)
        if best_inf is not None:
            best_inf = dict(best_inf)
            best_inf["formats"] = list(merged.values())
            return best_inf
        if last_err:
            raise last_err

    _max_att = len(tries) if (is_instagram_url(url) or is_tiktok_url(url)) else 5
    for attempt in range(_max_att):
        o = tries[attempt] if attempt < len(tries) else tries[-1]
        if is_instagram_url(url) or is_tiktok_url(url):
            print(f"[downloader] info مسیر {attempt + 1}/{_max_att}: کوکی={'دارد' if 'cookiefile' in o else 'ندارد'}، پروکسی={'دارد' if 'proxy' in o else 'ندارد'}", flush=True)
        try:
            with yt_dlp.YoutubeDL(o) as ydl:
                inf = ydl.extract_info(url, download=False)
            # کوکی خراب یوتیوب: فقط استوری‌بورد برمی‌گرده، فرمت واقعی نیست
            _fmts = (inf or {}).get("formats") or []
            if (inf and "cookiefile" in o and _fmts
                    and all(str(f.get("format_id", "")).startswith("sb") for f in _fmts)
                    and attempt < len(tries) - 1):
                print("[downloader] کوکی فقط استوری‌بورد داد — تلاش بعدی بدون کوکی", flush=True)
                continue
            return inf
        except Exception as e:
            last_err = e
            if is_instagram_url(url) and "cookiefile" in o and ("http error 400" in str(e).lower() or "http error 401" in str(e).lower()):
                o.pop("cookiefile", None)
                print("[downloader] کوکی کهنه اینستا — بدون کوکی ادامه", flush=True)
                continue
            if attempt < _max_att - 1:
                time.sleep(2 if (is_instagram_url(url) or is_tiktok_url(url)) else 4 + attempt * 4)
                continue
            raise
    if last_err:
        raise last_err


def scan_gallery(path):
    # روی VPS گالری اندروید نداریم — عمداً خالی
    return


def fetch_thumbnail(inf):
    thumb = inf.get("thumbnail")
    if not thumb:
        return None
    try:
        import urllib.request

        os.makedirs(DOWNLOAD_DIR, exist_ok=True)
        title = (inf.get("title") or "thumb")[:50].replace("/", "_")
        out = os.path.join(DOWNLOAD_DIR, f"{title}.jpg")
        urllib.request.urlretrieve(thumb, out)
        return out
    except Exception:
        return None


def save_queue(urls):
    try:
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            json.dump(urls, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ ذخیره صف رد شد: {e}")


def load_queue():
    if os.path.exists(QUEUE_FILE):
        try:
            with open(QUEUE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def _progress_hook(d):
    if d.get("status") == "downloading":
        _progress_hook.state.update(
            {
                "downloaded": d.get("downloaded_bytes", 0),
                "total": d.get("total_bytes") or d.get("total_bytes_estimate"),
                "speed": d.get("speed"),
                "active": True,
            }
        )
        total = _progress_hook.state["total"]
        downloaded = _progress_hook.state["downloaded"]
        speed = _progress_hook.state["speed"]
        if total:
            pct = downloaded / total * 100
            mb = downloaded / (1024 * 1024)
            tmb = total / (1024 * 1024)
            spd = f" | {speed/1024/1024:.1f} MB/s" if speed else ""
            eta = (total - downloaded) / speed if speed else 0
            em, es = divmod(int(eta), 60)
            eta_str = f" | باقی‌مانده: {em}:{es:02d}" if speed else ""
            print(f"\r⬇️ {pct:5.1f}%  ({mb:.1f}/{tmb:.1f} MB){spd}{eta_str}", end="", flush=True)
    elif d.get("status") == "finished":
        print("\n⚙️ در حال پردازش فایل...")


def _pick_format(fmt_code, is_audio, audio_idx=None):
    if is_audio:
        return "bestaudio/best"
    if audio_idx is not None:
        h = int(audio_idx)
        return f"bestvideo[height<={h}]+bestaudio/best[height<={h}]"
    if fmt_code and str(fmt_code).isdigit():
        return f"{fmt_code}+bestaudio/{fmt_code}"
    if fmt_code and "height" in str(fmt_code):
        return f"{fmt_code}"
    if fmt_code:
        return f"{fmt_code}/best"
    return "bestvideo+bestaudio/best"


# توجه: دنبالهٔ «/best» از انتخاب‌های دقیق/سقف‌دار حذف شده. قبلاً
# «{fid}+bestaudio/{fid}/best» باعث می‌شد اگه کلاینت اول فرمت دقیق
# رو نداشت، همون تلاش اول با «best» عمومی موفق بشه و یه فایل
# پایین‌تر (مثلاً 1080 به‌جای 1440) بی‌سروصدا تحویل داده بشه —
# درحالی‌که کلاینت بعدی (tv_samsung و…) همون فرمت دقیق رو داشت.
# (گزارش پرهام ۲۰۲۶-۱۱-۳۰.) فالبک عمومی هنوز جدا توی format_tries
# هست و فقط بعد از اینکه فرمت دقیق روی همهٔ کلاینت‌ها نشد میاد.
def _probe_height(path):
    """ارتفاع واقعی ویدیو رو با ffprobe می‌خونه؛ اگه نشد None."""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=height",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=30)
        lines = (r.stdout or "").strip().splitlines()
        if lines and lines[0].strip().isdigit():
            return int(lines[0].strip())
    except Exception as e:
        print(f"[downloader] ffprobe نشد: {e}", flush=True)
    return None


def download_subtitles_only(url, sub_lang=None):
    """فقط فایل زیرنویس رو می‌گیره — بدون دانلود ویدیو (skip_download).
    برمی‌گردونه: مسیر فایل زیرنویس (.srt/.vtt) یا None."""
    if is_instagram_url(url) or is_tiktok_url(url):
        return None
    base = ydl_base(cookiefile=None)
    base.pop("proxy", None)
    outtmpl = os.path.join(DOWNLOAD_DIR, "%(title).80s.%(ext)s")
    lang = sub_lang or "en"
    langs = [lang]
    if lang.startswith("fa"):
        for extra in ("fa", "fa-IR", "fa-AF"):
            if extra not in langs:
                langs.append(extra)
    client_tries = [None, ["tv_samsung"], ["web"], ["ios"], ["android_vr"]]
    t0 = time.time() - 2
    for clients in client_tries:
        opts = dict(base)
        opts.update({
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "outtmpl": outtmpl,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": langs,
            "subtitlesformat": "srt/vtt/best",
        })
        if clients:
            opts["extractor_args"] = {"youtube": {"player_client": clients}, **POT_ARGS}
            if clients in (["android"], ["ios"], ["android_vr"]):
                opts.pop("cookiefile", None)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(url, download=True)
        except Exception as e:
            print(f"[subs-only] تلاش {clients} ناموفق: {type(e).__name__}", flush=True)
            continue
        cands = []
        try:
            for f in os.listdir(DOWNLOAD_DIR):
                if f.rsplit(".", 1)[-1].lower() in ("srt", "vtt", "ass"):
                    p = os.path.join(DOWNLOAD_DIR, f)
                    if os.path.getmtime(p) >= t0:
                        cands.append(p)
        except Exception:
            pass
        if cands:
            cands.sort(key=os.path.getmtime, reverse=True)
            print(f"[subs-only] زیرنویس گرفته شد: {os.path.basename(cands[0])}", flush=True)
            return cands[0]
    print("[subs-only] هیچ زیرنویسی پیدا نشد", flush=True)
    return None


def download(url, fmt_code, is_audio=False, sub_lang=None, audio_idx=None, progress_hook=None, section=None, exact_cut=True, audio_quality=None, requested_height=None):
    if is_instagram_url(url):
        base = ydl_base(cookiefile=INSTA_COOKIES)
        client_tries = [None]
    elif is_tiktok_url(url):
        base = ydl_base(use_cookies=False)
        client_tries = [None]
    else:
        base = ydl_base(cookiefile=None)
        client_tries = [
            # اول ترکیب پیش‌فرض ydl_base (tv_embedded/web_embedded/tv/web +
            # کوکی + deno) — همون ترکیبی که منوی کیفیت از روش ساخته می‌شه و
            # لیست کامل فرمت‌ها رو می‌ده. android عمداً آخره: لیست فرمتش
            # محدوده و اغلب فقط itag 18 (360p) داره؛ وقتی اول بود، دانلود
            # «720p» بی‌سروصدا همون فایل 160MBای 360p می‌شد، درحالی‌که منو
            # 1.6GB نشون می‌داد. (گزارش پرهام ۲۰۲۶-۱۱-۲۸)
            None,
            # دور زدن SABR: فرمت‌های بالای منو ممکنه از tv_samsung یا
            # visionos یا ios_producer اومده باشن — دانلود باید با همون
            # کلاینت‌ها هم بتونه پیداشون کنه (۲۰۲۶-۱۱-۳۰).
            ["tv_samsung"],
            ["visionos"],
            ["ios_producer"],
            # ios و android_vr تنها کلاینت‌هایی‌ان که فرمت‌های 2K/4K رو
            # بدون PO توکن می‌دن (گزارش پرهام ۲۰۲۶-۱۱-۳۰) — فرمت دقیقی که
            # کاربر از منو انتخاب کرده ممکنه فقط روی اینا پیدا بشه.
            ["ios"],
            ["android_vr"],
            ["tv_embedded", "web_embedded"],
            ["web"],
            ["tv"],
            ["web_safari"],
            ["tv_music"],
            # android بدون کوکی: از آی‌پی‌های دیتاسنتری بدون لاگین فقط
            # itag 18 می‌ده — آخرین راه‌حل. کوکی روش نذار، خراب می‌شه.
            ["android"],
        ]

    # پروب سریع کوکی یوتیوب: کوکی کهنه/خراب باعث می‌شه یوتیوب فقط
    # استوری‌بورد (sb0..sb3) برگردونه و هیچ فرمت واقعی‌ای نده — در این
    # حالت همهٔ ترکیب‌های client×format با «Requested format is not
    # available» می‌ترکن. اگه پروب فقط استوری‌بورد دید، کوکی رو بنداز دور.
    if not (is_instagram_url(url) or is_tiktok_url(url)) and "cookiefile" in base:
        _bad_cookie = False
        try:
            _probe_opts = dict(base)
            _probe_opts.update({"skip_download": True, "quiet": True, "no_warnings": True})
            with yt_dlp.YoutubeDL(_probe_opts) as _ydl:
                _inf = _ydl.extract_info(url, download=False)
            _fmts = (_inf or {}).get("formats") or []
            if _fmts and all(str(f.get("format_id", "")).startswith("sb") for f in _fmts):
                _bad_cookie = True
        except Exception as _pe:
            # با کوکی، extract خودش با «فرمت نیست» می‌ترکه (فقط استوری‌بورد
            # برمی‌گرده و سلکشن فرمت خالی می‌مونه) — یعنی کوکی خرابه.
            if "format is not available" in str(_pe).lower() or "requested format" in str(_pe).lower():
                _bad_cookie = True
        if _bad_cookie:
            print("[downloader] کوکی فقط استوری‌بورد می‌ده — بدون کوکی دانلود می‌کنم", flush=True)
            base = ydl_base(use_cookies=False)

    if not (is_instagram_url(url) or is_tiktok_url(url)):
        base.pop("proxy", None)

    outtmpl = os.path.join(DOWNLOAD_DIR, "%(title).80s.%(ext)s")
    format_tries = [
        _pick_format(fmt_code, is_audio, audio_idx),
        "bestaudio/best" if is_audio else "bestvideo+bestaudio/best",
        "best",
    ]
    seen = set()
    format_tries = [f for f in format_tries if not (f in seen or seen.add(f))]

    _progress_hook.state = {"downloaded": 0, "total": 0, "speed": 0, "active": False}
    state = {"done": False}

    def _tick():
        while not state["done"]:
            time.sleep(1)
            if state["done"]:
                break
            s = _progress_hook.state
            if not s["active"] or not s["total"]:
                continue
            downloaded, total, speed = s["downloaded"], s["total"], s["speed"]
            pct = downloaded / total * 100
            mb, tmb = downloaded / (1024 * 1024), total / (1024 * 1024)
            spd = f" | {speed/1024/1024:.1f} MB/s" if speed else ""
            eta = (total - downloaded) / speed if speed else 0
            em, es = divmod(int(eta), 60)
            eta_str = f" | باقی‌مانده: {em}:{es:02d}" if speed else ""
            print(f"\r⬇️ {pct:5.1f}%  ({mb:.1f}/{tmb:.1f} MB){spd}{eta_str}", end="", flush=True)

    t = threading.Thread(target=_tick, daemon=True)
    t.start()

    # ترتیب تلاش‌ها: وقتی کاربر یه فرمت مشخص (format_id) انتخاب کرده،
    # اول همون فرمت دقیق روی همهٔ کلاینت‌ها امتحان می‌شه و فقط اگه هیچ‌جا
    # نشد، فرمت‌های عمومی میان. قبلاً ترتیب کلاینت‌محور بود: کلاینت android
    # که لیست فرمتش محدوده، با «bestvideo+bestaudio» عمومی موفق می‌شد و یه
    # انکود سبک‌تر از انتخاب منو دانلود می‌شد (۱۶۰MB به‌جای ۲۰۰MB —
    # گزارش پرهام ۲۰۲۶-۱۱-۲۸، مقایسه با @instadowbot).
    _is_exact = bool(fmt_code) and str(fmt_code).isdigit() and not is_audio
    if _is_exact and len(format_tries) > 1:
        attempts = [(c, format_tries[0]) for c in client_tries]
        attempts += [(c, f) for c in client_tries for f in format_tries[1:]]
    else:
        attempts = [(c, f) for c in client_tries for f in format_tries]

    def _checked(p):
        """فایل دانلودشده رو فقط اگه ارتفاعش با انتخاب کاربر بخونه قبول
        می‌کنه؛ اگه کمتر بود حذفش می‌کنه و None برمی‌گردونه تا حلقه
        سراغ تلاش بعدی (کلاینت بعدی) بره. اگه ارتفاع خواسته نشده بود
        یا ffprobe نتونست بخونتش، فایل همون‌طور قبول می‌شه."""
        if not p or not os.path.exists(p):
            return p
        if _is_exact and requested_height:
            h = _probe_height(p)
            if h is not None and h < requested_height:
                print(f"[downloader] فایل {h}p اومد ولی {requested_height}p خواسته شده بود — تلاش بعدی",
                      flush=True)
                try:
                    os.remove(p)
                except Exception:
                    pass
                return None
            if h is not None:
                print(f"[downloader] ارتفاع تحویلی {h}p ✅", flush=True)
        return p

    last_err = None
    # اینستا/تیک‌تاک: تلاش‌ها روی مسیرهای کوکی/پروکسی ضرب می‌شن تا یه مسیر
    # مُرده (کوکی کهنه، تونل خوابیده، آی‌پی بلاک) کل دانلود رو نکشه پایین
    # (درس ۲۰۲۶-۱۲-۰۳). بقیهٔ سایت‌ها همون یه مسیر همیشگی.
    _route_attempts = [(base, c, f) for c, f in attempts]
    if is_instagram_url(url) or is_tiktok_url(url):
        _route_attempts = [(_b, c, f) for _b in _ig_route_bases(url) for c, f in attempts]
    _last_route = None
    for base, clients, fmt in _route_attempts:
        if base is not _last_route:
            _last_route = base
            print(f"[downloader] مسیر دانلود: کوکی={'دارد' if 'cookiefile' in base else 'ندارد'}، پروکسی={'دارد' if 'proxy' in base else 'ندارد'}", flush=True)
        opts = dict(base)
        opts.update(
            {
                "progress_hooks": [progress_hook] if progress_hook else [_progress_hook],
                "quiet": True,
                "no_warnings": True,
                "outtmpl": outtmpl,
                "format": fmt,
            }
        )
        if not is_audio:
            # مرتب‌سازی yt-dlp رو از «کدک مدرن‌تر» به «پُربیت‌ریت‌ترین/چاق‌ترین
            # انکود» برمی‌گردونیم؛ پیش‌فرض خودش VP9/AV1 کم‌حجم رو به AVC
            # پُربیت‌ریت ترجیح می‌ده و خروجی سبک‌تر از دانلودرهای بزرگ
            # می‌شد (۱۶۰MB در برابر ۲۰۰MB). (گزارش پرهام ۲۰۲۶-۱۱-۲۸)
            opts["format_sort"] = ["br", "size", "res", "fps"]
        if clients:
            opts["extractor_args"] = {"youtube": {"player_client": clients}, **POT_ARGS}
        if clients in (["android"], ["ios"], ["android_vr"]):
            # این کلاینت‌ها باید بدون کوکی برن؛ با کوکی یا استوری‌بورد
            # می‌دن یا اصلاً جواب نمی‌دن
            opts.pop("cookiefile", None)
        if is_audio:
            _pp = {"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}
            if audio_quality:
                # بالای ۱۰ یعنی بیت‌ریت ثابت kbps (رفتار خود yt-dlp)
                _pp["preferredquality"] = str(audio_quality)
            opts["postprocessors"] = [_pp]
        else:
            opts["merge_output_format"] = "mp4"
        if sub_lang:
            langs = [sub_lang]
            if sub_lang.startswith("fa"):
                for extra in ("fa", "fa-IR", "fa-AF"):
                    if extra not in langs:
                        langs.append(extra)
            opts["writesubtitles"] = True
            opts["writeautomaticsub"] = True
            opts["subtitleslangs"] = langs
            opts["subtitlesformat"] = "srt/vtt/best"
        if section and len(section) == 2:
            start_t, end_t = float(section[0]), float(section[1])

            def _ranges(info_dict, ydl, _s=start_t, _e=end_t):
                return [{"start_time": _s, "end_time": _e}]

            opts["download_ranges"] = _ranges
            opts["force_keyframes_at_cuts"] = bool(exact_cut)

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                state["done"] = True
                if not info:
                    continue
                if "requested_downloads" in info and info["requested_downloads"]:
                    p = info["requested_downloads"][0].get("filepath")
                    if p:
                        _ok = _checked(p)
                        if _ok:
                            return _ok
                        continue
                path = ydl.prepare_filename(info)
                if is_audio:
                    base_p = os.path.splitext(path)[0]
                    for ext in (".mp3", ".m4a", ".opus", ".ogg"):
                        if os.path.exists(base_p + ext):
                            return base_p + ext
                if path and os.path.exists(path):
                    _ok = _checked(path)
                    if _ok:
                        return _ok
                    continue
                return path
        except Exception as e:
            last_err = e
            err = str(e).lower()
            print(f"\n⚠️ فرمت «{fmt}» (client={clients}) نشد: {e}", flush=True)
            if is_instagram_url(url) and ("http error 400" in err or "http error 401" in err) and "cookiefile" in opts:
                opts.pop("cookiefile", None)
                base = ydl_base(cookiefile=None, use_cookies=False)
                print("🔄 بدون کوکی ادامه", flush=True)
                continue
            if "format is not available" in err or "requested format" in err:
                continue
            if "sign in" in err or "bot" in err:
                continue
            try:
                time.sleep(2)
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                    state["done"] = True
                    path = ydl.prepare_filename(info) if info else None
                    if path:
                        _ok = _checked(path)
                        if _ok:
                            return _ok
                        continue
            except Exception as e2:
                last_err = e2
                continue

    state["done"] = True
    if last_err:
        raise last_err
    raise RuntimeError("دانلود ناموفق بود")


def run_job(url, job):
    try:
        path = download(
            url,
            job["fmt"],
            is_audio=job["is_audio"],
            sub_lang=job.get("sub_lang"),
            audio_idx=job.get("audio_idx"),
            section=job.get("section"),
        )
        return path
    except Exception as e:
        print(f"❌ خطا در دانلود: {e}")
        return None
