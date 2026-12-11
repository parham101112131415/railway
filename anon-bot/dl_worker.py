#!/usr/bin/env python3
"""Isolated download worker for the anonymous-message bot.

Runs as its own systemd service (anon-dl-worker) in a mount namespace where
the bot's files (code, .env/token, database) are InaccessiblePaths. The bot
sends {kind, url} over a unix socket; this worker re-validates the URL
against the same host allowlist, runs yt_dlp here — never in the bot's
process — and returns the path of the downloaded file inside out/.

Protocol: one newline-terminated JSON object per connection, one reply.
  -> {"kind": "media"|"soundcloud", "url": "https://..."}
  <- {"ok": true, "path": "/.../out/<job>/<file>"}
  <- {"ok": false, "error": "<message>"}   (messages mirror the bot's own
     RuntimeError texts so its user-facing error mapping keeps working)
"""
import glob
import json
import os
import shutil
import socketserver
import sys
import threading
import time
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SOCK_PATH = os.getenv("DL_WORKER_SOCK", "/tmp/dl-worker.sock")
OUT_DIR = os.getenv("DL_OUT_DIR", "/tmp/dl-out")
DOWNLOAD_MAX_BYTES = 49 * 1024 * 1024
DOWNLOAD_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
    "instagram.com", "www.instagram.com",
    "soundcloud.com", "www.soundcloud.com", "m.soundcloud.com",
}
SOUNDCLOUD_HOSTS = {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}
SWEEP_AGE = 1200  # seconds; finished job dirs older than this are deleted
_sem = threading.BoundedSemaphore(2)


def log(*a):
    print("[anon-dl-worker]", *a, file=sys.stderr, flush=True)


def valid_url(value, hosts):
    try:
        parsed = urlparse((value or "").strip())
        host = (parsed.hostname or "").lower()
        return (parsed.scheme in ("http", "https") and host in hosts
                and not parsed.username and not parsed.password
                and parsed.port in (None, 80, 443))
    except Exception:
        return False


def sweep():
    now = time.time()
    try:
        for name in os.listdir(OUT_DIR):
            p = os.path.join(OUT_DIR, name)
            try:
                if os.path.isdir(p) and now - os.path.getmtime(p) > SWEEP_AGE:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
    except OSError:
        pass


def pick_media(folder):
    files = [f for f in glob.glob(os.path.join(folder, "*")) if os.path.isfile(f)]
    if not files:
        return None
    media = max(files, key=os.path.getsize)
    if os.path.getsize(media) > DOWNLOAD_MAX_BYTES:
        raise RuntimeError("حجم فایل بیشتر از محدودیت ارسال تلگرام (حدود ۴۹ مگابایت) است.")
    return media


def do_media(url, folder):
    import yt_dlp
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "best[filesize<49000000]/best[filesize_approx<49000000]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 20,
        "retries": 1,
        "extractor_retries": 1,
        "max_filesize": DOWNLOAD_MAX_BYTES,
        "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    media = pick_media(folder)
    if media is None:
        raise RuntimeError("فایل دانلودشده پیدا نشد؛ ممکنه لینک پشتیبانی نشه.")
    return media


def do_soundcloud(url, folder):
    import yt_dlp
    inspect_opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "skip_download": True, "socket_timeout": 20,
        "extractor_retries": 1, "retries": 1,
    }
    with yt_dlp.YoutubeDL(inspect_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    formats = info.get("formats") or []
    if not any(f.get("format_id") == "download" for f in formats):
        raise RuntimeError("این آهنگ در ساندکلاد توسط صاحب اثر برای دانلود مستقیم فعال نشده است.")
    opts = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "format": "download", "noplaylist": True,
        "quiet": True, "no_warnings": True, "socket_timeout": 20,
        "retries": 1, "extractor_retries": 1,
        "max_filesize": DOWNLOAD_MAX_BYTES, "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    media = pick_media(folder)
    if media is None:
        raise RuntimeError("فایل قابل دانلود پیدا نشد.")
    return media


def handle(req):
    kind = req.get("kind")
    url = req.get("url") or ""
    if kind not in ("media", "soundcloud"):
        return {"ok": False, "error": "yt-dlp worker: bad kind"}
    if not valid_url(url, DOWNLOAD_HOSTS):
        return {"ok": False, "error": "yt-dlp worker: url rejected"}
    if kind == "soundcloud" and not valid_url(url, SOUNDCLOUD_HOSTS):
        return {"ok": False, "error": "yt-dlp worker: url rejected"}
    sweep()
    job = os.path.join(OUT_DIR, f"{int(time.time())}-{threading.get_ident()}")
    os.makedirs(job, exist_ok=True)
    try:
        with _sem:
            media = do_soundcloud(url, job) if kind == "soundcloud" else do_media(url, job)
        return {"ok": True, "path": media}
    except Exception as exc:  # mirror the error text back to the bot
        shutil.rmtree(job, ignore_errors=True)
        return {"ok": False, "error": str(exc)}


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            line = self.rfile.readline(1 << 20)
            req = json.loads(line.decode("utf-8"))
            resp = handle(req)
        except Exception as exc:
            resp = {"ok": False, "error": f"yt-dlp worker: {exc}"}
        try:
            self.wfile.write(json.dumps(resp).encode() + b"\n")
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    sweep()
    if os.path.exists(SOCK_PATH):
        os.remove(SOCK_PATH)
    srv = Server(SOCK_PATH, Handler)
    os.chmod(SOCK_PATH, 0o600)
    log("listening on", SOCK_PATH)
    srv.serve_forever()


if __name__ == "__main__":
    main()
