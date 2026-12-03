#!/bin/bash
# Start script: optional local Telegram Bot API server + bridge bot.
#
# برای ارسال یک‌جای فایل‌های بالای ۵۰ مگ، این وریبل‌ها رو توی Railway ست کن:
#   TELEGRAM_LOCAL_API=1
#   TELEGRAM_API_ID=<از https://my.telegram.org بگیر>
#   TELEGRAM_API_HASH=<از https://my.telegram.org بگیر>
#
# یا اگه نمی‌خوای وریبل ست کنی، مقادیر ثابتت رو جای XXX بذار:
TELEGRAM_API_ID="${TELEGRAM_API_ID:-}"
TELEGRAM_API_HASH="${TELEGRAM_API_HASH:-}"
export HARVEST_PROXY="${HARVEST_PROXY:-none}"
# فایل‌های حساس از متغیرهای محیطی ساخته می‌شن (داخل ریپو نیستن):
APP_DIR="$(cd "$(dirname "$0")" && pwd)"
[ -n "$IG_COOKIES_TEXT" ] && printf '%s' "$IG_COOKIES_TEXT" > "$APP_DIR/instagram_cookies.txt"
[ -n "$MOVIE_IG_COOKIES_TEXT" ] && printf '%s' "$MOVIE_IG_COOKIES_TEXT" > "$APP_DIR/movie_bot/instagram_cookies.txt"
[ -n "$YT_COOKIES_TEXT" ] && printf '%s' "$YT_COOKIES_TEXT" > "$APP_DIR/cookies.txt"
[ -n "$XRAY_CLIENT_JSON" ] && printf '%s' "$XRAY_CLIENT_JSON" > "$APP_DIR/xray-client.json"


if [ "${TELEGRAM_LOCAL_API:-1}" = "1" ]; then
    if [ -z "$TELEGRAM_API_ID" ] || [ -z "$TELEGRAM_API_HASH" ]; then
        echo "[start] خطا: TELEGRAM_LOCAL_API=1 ولی TELEGRAM_API_ID یا TELEGRAM_API_HASH ست نشده!" >&2
        echo "[start] از https://my.telegram.org بگیر و توی Variables ست کن." >&2
        exit 1
    fi
    mkdir -p /var/lib/telegram-bot-api
    if (echo > /dev/tcp/127.0.0.1/8081) 2>/dev/null; then
        echo "[start] سرور Bot API روی 8081 از قبل بالاست — از همون استفاده می‌شه ✅"
    else
    echo "[start] راه‌اندازی سرور محلی Bot API روی 127.0.0.1:8081 ..."
    telegram-bot-api \
        --api-id="$TELEGRAM_API_ID" \
        --api-hash="$TELEGRAM_API_HASH" \
        --local \
        --http-port=8081 \
        --dir=/var/lib/telegram-bot-api \
        >>/tmp/botapi.log 2>&1 &
    fi
    # صبر کن تا سرور بالا بیاد (حداکثر ۶۰ ثانیه)
    for i in $(seq 1 60); do
        if (echo > /dev/tcp/127.0.0.1/8081) 2>/dev/null; then
            echo "[start] سرور Bot API بالا اومد ✅"
            break
        fi
        if [ "$i" = "60" ]; then
            echo "[start] خطا: سرور Bot API بالا نیومد! لاگ:" >&2
            tail -20 /tmp/botapi.log >&2 || true
            exit 1
        fi
        sleep 1
    done
else
    echo "[start] حالت عادی (API ابری تلگرام — سقف ۵۰ مگ)"
fi

# تونل خروجی Xray برای دانلودر (فقط اینستا/تیک‌تاک ازش رد می‌شن — توی
# downloader.py اسکوپ شده). خرابی تونل نباید بات رو نگه داره: بدون پروکسی
# ادامه می‌ده.
if [ -f /app/xray-client.json ] && command -v xray >/dev/null 2>&1; then
    echo "[start] راه‌اندازی تونل Xray روی 127.0.0.1:10810 ..."
    # سوپرویژن: اگه Xray وسط کار بمیره، خودش برمی‌گرده (قبلاً یه بار بالا
    # می‌اومد و مرگش تا ریدیپلوی بعدی بی‌صدا می‌موند).
    ( while true; do
        xray run -c /app/xray-client.json >>/tmp/xray.log 2>&1
        echo "[start] Xray خارج شد — ۳ ثانیه دیگه ری‌استارت" >>/tmp/xray.log
        sleep 3
      done ) &
    for i in $(seq 1 15); do
        if (echo > /dev/tcp/127.0.0.1/10810) 2>/dev/null; then
            export DL_PROXY="socks5://127.0.0.1:10810"
            echo "[start] تونل Xray بالا اومد ✅ (DL_PROXY ست شد)"
            break
        fi
        if [ "$i" = "15" ]; then
            echo "[start] تونل Xray بالا نیومد — بات بدون پروکسی ادامه می‌ده (لاگ: /tmp/xray.log)"
        fi
        sleep 1
    done
    # تست واقعی تونل: پورتِ باز یعنی Xray زنده‌ست، نه اینکه ترافیک رد
    # می‌شه (درس ۲۰۲۶-۱۲-۰۳: پورت باز بود ولی دانلود اینستا reset می‌شد).
    if [ -n "$DL_PROXY" ]; then
        for i in $(seq 1 6); do
            _exit_ip=$(curl -s --max-time 10 --socks5-hostname 127.0.0.1:10810 https://api.ipify.org 2>/dev/null)
            if [ -n "$_exit_ip" ]; then
                echo "[start] تست واقعی تونل OK ✅ — آی‌پی خروجی: $_exit_ip"
                break
            fi
            if [ "$i" = "6" ]; then
                echo "[start] ⚠️ تست واقعی تونل FAIL شد — پورت بازه ولی ترافیک رد نمی‌شه. دم لاگ Xray:"
                tail -5 /tmp/xray.log || true
            fi
            sleep 5
        done
    fi
fi

# سرور توکن PO (bgutil 2.0.2، Node) برای yt-dlp روی 127.0.0.1:4416 —
# یوتیوب بدون PO از آی‌پی دیتاسنتر لیست فرمت رو نصفه می‌ده. خرابیش
# نباید بات رو نگه داره؛ بدون اون هم ادامه می‌ده (فقط سقف کیفیت
# برمی‌گرده). سرور باید هم‌نسخهٔ پلاگین pip باشه (2.0.2).
if [ -f /opt/bgutil/server/build/main.js ]; then
    echo "[start] راه‌اندازی سرور توکن PO روی 127.0.0.1:4416 ... (node: $(command -v node))"
    node /opt/bgutil/server/build/main.js --port 4416 >>/tmp/pot.log 2>&1 &
    for i in $(seq 1 10); do
        if (echo > /dev/tcp/127.0.0.1/4416) 2>/dev/null; then
            echo "[start] سرور توکن PO بالا اومد ✅"
            break
        fi
        if [ "$i" = "10" ]; then
            echo "[start] سرور توکن PO بالا نیومد — بات بدون PO ادامه می‌ده (لاگ: /tmp/pot.log)"
        fi
        sleep 1
    done
else
    echo "[start] ⚠️ سرور PO توی ایمیج نیست — سرور توکن PO اجرا نشد"
fi

echo "[start] اجرای بریج‌بات ..."
exec python bridge_bot.py
