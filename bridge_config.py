# تنظیمات ربات بریج دانلودر — نسخه Railway
# همه‌ی توکن‌ها و کلیدها فقط از Environment Variables خوانده می‌شن
# (روی Railway ست شدن). هیچ مقدار حساسی داخل این فایل نیست.

import os

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# پلتفرم اجرا: telegram (پیش‌فرض) | rubika | bale — آداپتر هر پلتفرم ست می‌کنه.
# روی لینک اشتراک (t.me / rubika.ir / ble.ir) و نوع آیدی کاربر اثر داره.
PLATFORM = (os.environ.get("PLATFORM", "telegram") or "telegram").strip().lower()
# اورراید دستیِ پایه‌ی لینک اشتراک، مثلاً https://example.com یا با جای‌نگهدار:
# https://example.com/{username}?start={share_id}
SHARE_LINK_BASE = os.environ.get("SHARE_LINK_BASE", "").strip()


def _parse_ids(env_value, default):
    """آیدی‌ها با کاما جدا می‌شن. تلگرام: عدد (int مثل قبل).
    روبیکا/بله: آیدی رشته‌ای/GUIDه، پس رشته نگه داشته می‌شه؛
    آیدی غیرعددی روی تلگرام هم کرش نمی‌کنه و رشته می‌مونه."""
    if not (env_value or "").strip():
        return set(default)
    out = set()
    for x in env_value.split(","):
        x = x.strip()
        if not x:
            continue
        if PLATFORM == "telegram" and x.lstrip("-").isdigit():
            out.add(int(x))
        else:
            out.add(x)
    return out


# فقط این آیدی‌ها مجازند (می‌تونی با کاما جدا و در Variables عوض کنی، مثل: 111,222)
OWNER_ID = _parse_ids(os.environ.get("OWNER_ID", ""), {8055210419, 8905260615})

# دسترسی محدود: فقط ریلز اینستا → دانلود مستقیم + دکمه «پیدا کردن آهنگ».
# بقیه‌ی فیچرها (کیفیت، فیلم‌یاب، لینک‌سازی، ...) براشون قفله.
# (8905260615 موقتاً اضافه شده که پرهام ببینه راکی چی می‌بینه — بعد تست بردار!)
LIMITED_USERS = _parse_ids(
    os.environ.get("LIMITED_USER_IDS", ""), {5341492953, 8905260615})

# مسیرها روی کانتینر Railway — پیش‌فرض داخل خود پروژه، همیشه قابل‌نوشتنه
BASE_DIR = os.environ.get("BOT_BASE", "/app")
DOWNLOADER_PATH = os.path.join(BASE_DIR, "downloader.py")
DOWNLOAD_DIR = os.environ.get("DOWNLOAD_DIR", os.path.join(BASE_DIR, "downloads"))
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# روی Railway (خارج از ایران) معمولاً پروکسی لازم نیست.
PROXY_URL = os.environ.get("PROXY_URL", "")

# کلیدهای سرویس‌های جانبی (اختیاری) — هرکدوم رو نداری خالی بذار، فیچر مربوطه خاموش می‌مونه
AUDD_API_TOKEN = os.environ.get("AUDD_API_TOKEN", "")  # فقط از env (Railway Variables) — توکن داخل کد نیست
ACR_HOST = os.environ.get("ACR_HOST", "identify-eu-west-1.acrcloud.com")
ACR_ACCESS_KEY = os.environ.get("ACR_ACCESS_KEY", "")
ACR_ACCESS_SECRET = os.environ.get("ACR_ACCESS_SECRET", "")
# موتور کاور/ملودی ACR File Scanning (acr_fs.py) — توکن کنسول ACR، ساخته‌شده
# در https://console.acrcloud.com/account#/developer (نه کلید/سکرت identify).
# ACR_FS_CONTAINER_ID اختیاریه: اگه خالی باشه کد خودش کانتینر رو پیدا/می‌سازه.
ACR_CONSOLE_TOKEN = os.environ.get("ACR_CONSOLE_TOKEN", "")
ACR_FS_CONTAINER_ID = os.environ.get("ACR_FS_CONTAINER_ID", "")
APIFY_API_TOKEN = os.environ.get("APIFY_API_TOKEN", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "") or os.environ.get("MOVIE_GROQ_API_KEY", "")
YOUTUBE_DATA_API_KEY = os.environ.get("YOUTUBE_DATA_API_KEY", "")
YOUTUBE_SEARCH_API_KEY = os.environ.get("YOUTUBE_SEARCH_API_KEY", "")

# محدودیت تلگرام برای ربات: ۵۰ مگ — تکه‌ها را حدود ۴۵ مگ می‌فرستیم.
# اگه TELEGRAM_LOCAL_API=1 باشه (سرور محلی Bot API)، سقف میره تا ~۱۹۰۰ مگ و
# فایل‌ها یک‌جا و کامل ارسال می‌شن (مثل NextSaverBot) — بدون تکه‌تکه.
TELEGRAM_LOCAL_API = os.environ.get("TELEGRAM_LOCAL_API", "1") == "1"
LOCAL_API_URL = os.environ.get("LOCAL_API_URL", "http://127.0.0.1:8081").rstrip("/")
_LOCAL_MAX = 1900 * 1024 * 1024
TELEGRAM_MAX_BYTES = int(os.environ.get(
    "TELEGRAM_MAX_BYTES", _LOCAL_MAX if TELEGRAM_LOCAL_API else 50 * 1024 * 1024))
SPLIT_CHUNK_BYTES = int(os.environ.get(
    "SPLIT_CHUNK_BYTES", _LOCAL_MAX if TELEGRAM_LOCAL_API else 45 * 1024 * 1024))

# بعد از ارسال موفق، فایل لوکال پاک شود تا دیسک پر نشود
DELETE_AFTER_SEND = os.environ.get("DELETE_AFTER_SEND", "1") != "0"

# جاروی خودکار دیسک: فایل‌های دانلود قدیمی‌تر از این ساعت در شروع ربات پاک
# می‌شن (به‌جز فایل‌های کاتالوگ اینستا که برای لینک‌های اشتراک نگه داشته می‌شن).
# یوتیوب و بقیه بعد از ارسال هم پاک می‌شن، پس volume پر نمی‌شه.
CLEANUP_AFTER_HOURS = float(os.environ.get("CLEANUP_AFTER_HOURS", "6"))
