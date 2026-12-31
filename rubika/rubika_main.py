#!/usr/bin/env python3
"""
rubika_main.py — اجرای همان bridge_bot.py کامل تلگرام روی روبیکا.
آداپتور (rubika_adapter.py) سطح Bot API تلگرام را روی API رسمی روبیکا شبیه‌سازی
می‌کند؛ منطق/منو/متن ربات عیناً همان فایل تلگرامی است.
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)
sys.path.insert(0, BASE)

# .env (توکن روبیکا + کلیدها) — هرگز چاپ نمی‌شود
for line in open(os.path.join(BASE, ".env"), encoding="utf-8") if os.path.exists(os.path.join(BASE, ".env")) else []:
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

PORT = int(os.environ.get("RUBIKA_ADAPTER_PORT", "18099"))
os.environ.update({
    "PLATFORM": "rubika",
    "BOT_BASE": BASE,
    "DOWNLOAD_DIR": os.path.join(BASE, "downloads"),
    "MOVIE_BOT_DIR": os.path.join(BASE, "movie_bot"),
    "DATA_DIR": os.path.join(BASE, "data"),
    # آداپتور محلی به‌جای سرور محلی Bot API تلگرام؛ سقف روبیکا ۵۰ مگ
    "TELEGRAM_LOCAL_API": "1",
    "LOCAL_API_URL": f"http://127.0.0.1:{PORT}",
    "TELEGRAM_MAX_BYTES": str(20 * 1024 * 1024),
    "SPLIT_CHUNK_BYTES": str(18 * 1024 * 1024),
    "BOT_KEEP_PROXY": "1",
    "BOT_NO_CHECK_CERT": "1",
    "BOT_TOKEN": "1000000000:rubika-adapter",  # توکن واقعی روبیکا جدا می‌ماند
    "LIMITED_USER_IDS": os.environ.get("LIMITED_USER_IDS", "0"),
    "no_proxy": "localhost,127.0.0.1",
    "NO_PROXY": "localhost,127.0.0.1",
})
os.makedirs(os.path.join(BASE, "downloads"), exist_ok=True)
os.makedirs(os.path.join(BASE, "data"), exist_ok=True)

from rubika_adapter import Adapter, start_server, OWNER_TG_ID

adapter = Adapter(os.environ["RUBIKA_TOKEN"])

# مالک: آیدی ثابت تلگرامی (آینه) + آیدی عددی نگاشت‌شده‌ی مالک روبیکا اگر ثبت شده
_owner_ids = [str(OWNER_TG_ID)]
if adapter.st.get("owner_chat"):
    _owner_ids.append(str(adapter.to_int(adapter.st["owner_chat"])))
if adapter.st.get("owner_user"):
    _owner_ids.append(str(adapter.to_int(adapter.st["owner_user"])))
os.environ["OWNER_ID"] = ",".join(_owner_ids)

start_server(adapter, PORT)

import bridge_bot  # noqa: E402  (همان فایل کامل ربات تلگرام)


def _on_claim(owner_int):
    # مالک تازه ثبت شد: بدون ری‌استارت در همه‌ی گیت‌ها مالک شود
    # هم آیدی کاربر و هم آیدی چت، چون گیت با effective_user چک می‌کند
    _ints = {owner_int}
    if adapter.st.get("owner_chat"):
        _ints.add(adapter.to_int(adapter.st["owner_chat"]))
    for _i in _ints:
        bridge_bot.cfg.OWNER_ID.add(_i)
        bridge_bot.ua.OWNER_IDS.add(_i)
        try:
            bridge_bot._music.OWNER_IDS.add(_i)
        except Exception:
            pass


adapter.on_claim = _on_claim

if __name__ == "__main__":
    print("[rubika] bridge_bot روی روبیکا بالا می‌آید "
          f"(owner set: {bool(adapter.st.get('owner_chat'))}, "
          f"claim pending: {bool(adapter.st.get('claim_code'))})", flush=True)
    bridge_bot.main()
