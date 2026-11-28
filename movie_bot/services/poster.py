"""ماژول دانلود پوستر فیلم.

دانلود پوستر از OMDB (یا TMDb) و ذخیره در پوشه posters برای ارسال
سپس به تلگرام. اگر فایل از قبل موجود باشد از کاش استفاده می‌شود.
"""

from __future__ import annotations

import aiohttp
from pathlib import Path

from config import POSTERS_DIR
from utils.helpers import safe_filename
from utils.logger import logger


def _verify():
    """مسیر CA برای requests: باندل egress این VM، وگرنه بدون وریفای."""
    import os

    for cand in (os.environ.get("SSL_CERT_FILE"), "/run/hatch/egress-tls/ca-bundle.pem"):
        if cand and os.path.exists(cand):
            return cand
    return False


async def download_poster(
    session: aiohttp.ClientSession, poster_url: str, title: str, imdb_id: str | None = None
) -> Path | None:
    """دریافت پوستر و بازگرداندن مسیر فایل ذخیره‌شده."""
    if not poster_url or poster_url.lower() == "n/a":
        return None

    POSTERS_DIR.mkdir(parents=True, exist_ok=True)
    # نام فایل بر اساس imdb یا عنوان
    key = safe_filename(imdb_id or title, 40)
    out_path = POSTERS_DIR / f"{key}.jpg"

    # اگر قبلاً دانلود شده همین فایل را برمی‌گردانیم
    if out_path.exists():
        return out_path

    # درخواست زمان‌بندی با هدر مرورگر
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    }
    import asyncio

    import requests

    try:
        resp = await asyncio.to_thread(
            lambda: requests.get(poster_url, headers=headers, timeout=20, verify=_verify())
        )
        if resp.status_code != 200:
            logger.warning("دانلود پوستر ناموفق: %s", resp.status_code)
            return None
        out_path.write_bytes(resp.content)
        return out_path
    except Exception as exc:  # noqa: BLE001
        logger.error("خطا در دانلود پوستر %s: %s", poster_url[:60], exc)
        return None