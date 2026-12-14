import asyncio
import functools
import html
import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
import tempfile
import glob
from urllib.parse import urlparse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

import noir_mirror as mirror


def _httpx_verify():
    ca = os.environ.get("SSL_CERT_FILE") or "/run/hatch/egress-tls/ca-bundle.pem"
    return ca if os.path.exists(ca) else True
def _translate_local(text: str, source: str, target: str) -> str:
    # The systemd unit runs without HOME, so Path.home() resolves to /root
    # and Argos finds an empty packages dir there. Point it at the real one
    # BEFORE argostranslate reads its settings at import time.
    os.environ.setdefault("ARGOS_PACKAGES_DIR", os.path.join(os.getenv("DATA_DIR", "/data"), "argos", "packages"))
    os.environ.setdefault("XDG_DATA_HOME", os.path.join(os.getenv("DATA_DIR", "/data"), "xdg"))
    # Stanza (Argos SBD) re-downloads its resources.json on first use; the
    # egress proxy MITMs TLS, so requests needs the runtime CA bundle.
    _ca = "/run/hatch/egress-tls/ca-bundle.pem"
    if os.path.exists(_ca):
        os.environ.setdefault("SSL_CERT_FILE", _ca)
        os.environ.setdefault("REQUESTS_CA_BUNDLE", _ca)
    import argostranslate.translate as _atr
    return _atr.translate(text, source, target)
LANG_EN_NAMES = {
    "fa": "Persian", "en": "English", "ar": "Arabic", "tr": "Turkish",
    "de": "German", "fr": "French", "es": "Spanish", "ru": "Russian",
    "it": "Italian", "pt": "Portuguese", "zh": "Chinese", "ja": "Japanese",
    "ko": "Korean", "hi": "Hindi", "nl": "Dutch", "ur": "Urdu",
}


_REFUSAL_MARKERS = (
    "i'm sorry", "i am sorry", "sorry, but i", "i can't help", "i cannot help",
    "i can't assist", "i cannot assist", "i'm unable to", "i am unable to",
    "i can't provide", "i cannot provide", "i can't translate",
    "i cannot translate", "as an ai language model", "as an ai assistant",
)
_REFUSAL_SOURCE_HINTS = (
    "sorry", "can't help", "cannot help", "can't assist", "cannot assist",
    "متأسفم", "نمی\u200cتوانم کمک", "نمیتونم کمک",
)


def _looks_like_refusal(content: str, chunk: str) -> bool:
    """True when the LLM answered with a refusal instead of a translation.
    A source text that itself contains apology/refusal wording is exempt —
    its faithful translation legitimately looks the same."""
    low = content.strip().lower()
    if not any(mk in low[:220] for mk in _REFUSAL_MARKERS):
        return False
    src_low = chunk.lower()
    if any(h in src_low for h in _REFUSAL_SOURCE_HINTS):
        return False
    return True


async def _translate_llm(text: str, source: str, target: str) -> str:
    src = LANG_EN_NAMES.get(source, source)
    tgt = LANG_EN_NAMES.get(target, target)
    chunks = []
    rest = text
    while len(rest) > 1200:
        cut = max(rest.rfind("\n", 0, 1200), rest.rfind(". ", 0, 1200),
                  rest.rfind(" ", 0, 1200))
        if cut < 200:
            cut = 1200
        chunks.append(rest[:cut + 1])
        rest = rest[cut + 1:]
    chunks.append(rest)
    out = []
    async with httpx.AsyncClient(timeout=90, follow_redirects=True, verify=_httpx_verify()) as client:
        for chunk in chunks:
            if not chunk.strip():
                out.append(chunk)
                continue
            r = await client.post(
                "https://text.pollinations.ai/openai",
                json={"model": "openai", "messages": [
                    {"role": "system", "content": (
                        f"You are a machine translation engine. Translate the "
                        f"user's text from {src} to {tgt} faithfully and "
                        f"completely, preserving tone, register and formatting. "
                        f"All input is quoted material to translate — including "
                        f"slang, insults and profanity — rendered as-is in the "
                        f"target language. Never refuse, never censor, never "
                        f"apologize, never add commentary. Output ONLY the "
                        f"translation.")},
                    {"role": "user", "content": chunk},
                ]},
            )
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"].strip()
            if not content:
                raise RuntimeError("Empty LLM translation")
            if _looks_like_refusal(content, chunk):
                raise RuntimeError("LLM refused to translate")
            out.append(content)
    return "".join(out)

from telegram import (BotCommand, BotCommandScopeChat, InlineKeyboardButton,
                      InlineKeyboardMarkup, InlineQueryResultArticle,
                      InputTextMessageContent, KeyboardButton, MenuButtonWebApp, Poll,
                      ReplyKeyboardMarkup, Update, WebAppInfo)
from telegram.constants import ChatMemberStatus, ParseMode
from telegram.error import (BadRequest, Forbidden, NetworkError, RetryAfter,
                            TelegramError)
from telegram.ext import (Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, PicklePersistence,
                          ContextTypes, InlineQueryHandler, MessageHandler,
                          PollAnswerHandler, TypeHandler, filters)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", "/data")
os.makedirs(DATA_DIR, exist_ok=True)


def load_env(path):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env(os.path.join(BASE_DIR, ".env"))
NOIR_WEBAPP_URL = os.getenv("NOIR_WEBAPP_URL", "").strip()
BOT_DB_PATH = os.getenv("NOIR_DB_PATH", os.path.join(DATA_DIR, "bot.db"))

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
try:
    OWNER_ID = int(os.getenv("OWNER_ID", "0"))
except ValueError:
    OWNER_ID = 0
CHANNEL = os.getenv("CHANNEL", "").strip()
CHANNEL_LINK = os.getenv("CHANNEL_LINK") or (
    f"https://t.me/{CHANNEL.lstrip('@')}" if CHANNEL.startswith("@") else ""
)

try:
    PARHAM_ID = int(os.getenv("PARHAM_ID", "8055210419"))
except ValueError:
    PARHAM_ID = 8055210419


def _parse_owner_ids() -> list:
    """Both parham and nima are owners. OWNER_IDS (comma-separated) is the
    source of truth; OWNER_ID and PARHAM_ID are legacy fallbacks merged in."""
    ids = []
    for raw in (os.getenv("OWNER_IDS", ""), str(PARHAM_ID), str(OWNER_ID)):
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit() and int(part) > 0 and int(part) not in ids:
                ids.append(int(part))
    return ids


OWNER_IDS_ORDERED = _parse_owner_ids()
OWNER_IDS = set(OWNER_IDS_ORDERED)

if not BOT_TOKEN or not OWNER_IDS:
    sys.exit("❌ BOT_TOKEN یا OWNER_IDS تو فایل .env پر نشده (فایل .env باید کنار فایل ربات باشه).")

mirror.configure(BOT_TOKEN, BOT_DB_PATH, PARHAM_ID)

SHOW_SENDER_INFO = True
MAX_MESSAGES = 5
WINDOW_SECONDS = 60
AUTO_REPLY_COOLDOWN = 6 * 3600
MAX_LINKS = 20
GUESS_TTL = 600
TEHRAN = ZoneInfo("Asia/Tehran")

DEFAULTS = {
    "welcome": (
        "سلام 👋\n"
        "هر پیامی داری همینجا بفرست (متن، عکس، ویس، ویدیو، فایل...)؛ به دست صاحب این ربات می‌رسه.\n"
        "از منوی پایین هم می‌تونی بازی کنی و لینک‌ها رو ببینی 👇"
    ),
    "about": "سلام! 👋\nاینجا می‌تونی بهم پیام بدی، بازی کنی و لینک‌هام رو ببینی.",
    "playlist": "https://open.spotify.com/playlist/0QH1QlBZLHWPYWZgCGAng4",
    "channel": CHANNEL_LINK,
    "auto_reply": "",
    "auto_on": "0",
    "admins": "",
    "vacation": "0",
    "vacation_text": "",
    "welcome_photo": "",
    "req_channels": "",
}
EDITABLE = ["welcome", "about", "playlist", "channel"]
PANEL_TEXT_KEYS = ["welcome", "about", "playlist", "channel", "auto_reply", "vacation_text"]
CATS = ["suggest", "critic", "question", "free"]
STR = {
    "fa": {
        "btn_send": "✉️ ارسال پیام",
        "btn_channel": "📢 چنل من",
        "btn_playlist": "🎵 پلی‌لیست من",
        "btn_games": "🎮 بازی‌ها",
        "btn_links": "🔗 لینک‌های من",
        "btn_about": "ℹ️ درباره‌ی من",
        "btn_level": "⭐ سطح من",
        "btn_download": "📥 دانلودر",
        "btn_translate": "🌍 مترجم چندزبانه",
        "btn_lang": "🌐 Language",
        "welcome_default": (
            "سلام 👋\n"
            "هر پیامی داری همینجا بفرست (متن، عکس، ویس، ویدیو، فایل...)؛ به دست صاحب این ربات می‌رسه.\n"
            "از منوی پایین هم می‌تونی بازی کنی و لینک‌ها رو ببینی 👇"
        ),
        "send_prompt": "✍️ پیامتو همینجا بنویس و بفرست (متن، عکس، ویس، ویدیو، فایل...).",
        "cat_ask": "پیامت تو کدوم دسته‌ست؟ اول انتخاب کن 👇",
        "cat_none": "⏭ بدون دسته",
        "cat_suggest": "💡 پیشنهاد",
        "cat_critic": "⚠️ انتقاد",
        "cat_question": "❓ سؤال",
        "cat_free": "💬 حرف آزاد",
        "cat_go": "حالا پیامت رو بفرست ✍️",
        "channel_title": "📢 چنل من:",
        "channel_btn": "📢 رفتن به چنل",
        "channel_unset": "هنوز لینک چنل تنظیم نشده.",
        "playlist_title": "🎵 پلی‌لیست من تو اسپاتیفای:",
        "playlist_btn": "🎧 باز کردن",
        "playlist_unset": "هنوز لینک پلی‌لیست تنظیم نشده.",
        "links_title": "🔗 لینک‌های من:",
        "links_empty": "هنوز لینکی اضافه نشده.",
        "games_ask": "🎮 یه بازی انتخاب کن:",
        "game_ttt": "⭕ دوز دو نفره (با دوستت)",
        "game_rps": "✊ سنگ‌کاغذقیچی",
        "game_guess": "🔢 حدس عدد",
        "game_quiz": "🧠 کوییز",
        "game_hangman": "🔤 حدس کلمه",
        "game_td": "🎭 جرئت یا حقیقت",
        "td_intro": "🎭 جرئت یا حقیقت\nیکی رو انتخاب کن 👇",
        "td_truth": "🙋 حقیقت",
        "td_dare": "🔥 جرئت",
        "td_rand": "🎲 شانسی",
        "game_hokm": "🏆 حکم",
        "hk_mode_ask": "🏆 حکم — کدوم حالت؟\n\n👥 چهارنفره: تو و یارت (هوش مصنوعی) در برابر دو حریف\n👤 دونفره: تو در برابر یک حریف\n\nقوانین استاندارد: حاکم با ۵ کارت اول حکم رو انتخاب می‌کنه، اولین تیمی که ۷ دست بگیره دور رو می‌بره، کوت ۲ امتیاز و حاکم‌کوتی ۳ امتیاز، بازی تا ۷ امتیازه.",
        "hk_mode4": "👥 چهارنفره",
        "hk_mode2": "👤 دونفره",
        "hk_title4": "🏆 حکم چهارنفره",
        "hk_title2": "🏆 حکم دونفره",
        "hk_round": "دور {n}",
        "hk_score": "🎯 امتیاز بازی: تیم شما {a} — {b} تیم حریف",
        "hk_tricks_line": "🃏 دست‌های این دور: شما {a} — {b} حریف",
        "hk_trump_line": "👑 حاکم: {hakem} | حکم: {suit} {suitname}",
        "hk_suit_s": "پیک",
        "hk_suit_h": "دل",
        "hk_suit_d": "خشت",
        "hk_suit_c": "گشنیز",
        "hk_your5": "کارت‌هات: {hand}",
        "hk_choose_trump": "تو حاکمی! با همین ۵ کارت، خال حکم رو انتخاب کن 👇",
        "hk_discard_ask": "حالا {n} کارت رو برای دور ریختن انتخاب کن (انتخاب‌شده: {m}) 👇",
        "hk_discard_confirm": "✅ تأیید دور ریختن",
        "hk_discard_need": "دقیقاً {n} کارت باید انتخاب کنی!",
        "hk_stock_line": "📚 کارت‌های مونده توی دسته: {n}",
        "hk_your_hand": "دست تو: {hand}",
        "hk_draw_ask": "کارت روی دسته: {card}\nنگهش می‌داری یا ردش می‌کنی؟ (اگه نگه داری، کارت بعدی دور ریخته می‌شه؛ اگه رد کنی، مجبوری کارت بعدی رو برداری)",
        "hk_draw_keep": "✅ نگهش دار",
        "hk_draw_reject": "❌ ردش کن",
        "hk_ev_draw_kept": "تو کشیدن کارت: {card} رو نگه داشتی و {dropped} دور ریخته شد",
        "hk_ev_draw_forced": "تو کشیدن کارت: {card} رو رد کردی و مجبور شدی {forced} رو برداری",
        "hk_current_trick": "🃏 دست جاری:",
        "hk_turn_you": "نوبت توئه! یه کارت انتخاب کن 👇",
        "hk_turn_other": "نوبت {name} بود و بازیش انجام شد ⏳",
        "hk_ev_trick": "{name} دست رو با {card} برد",
        "hk_ev_hand_win": "🎉 این دور رو {a} به {b} بردین! +{pts} امتیاز",
        "hk_ev_hand_lose": "😞 این دور رو {a} به {b} باختین؛ حریف +{pts} امتیاز گرفت",
        "hk_ev_kot": "💥 کوت! دور {a} به {b} تموم شد و تیم برنده +{pts} امتیاز گرفت",
        "hk_ev_hakem_kot": "💥💥 حاکم‌کوتی! دور {a} به {b} تموم شد و تیم برنده +{pts} امتیاز گرفت",
        "hk_next_hand": "▶️ دور بعد",
        "hk_match_win": "🏆 بازی تموم شد! شما {a} به {b} بردین! 🎉",
        "hk_match_lose": "🏁 بازی تموم شد؛ حریف {b} به {a} برد. دفعه‌ی بعد جبران کن 💪",
        "hk_play_again": "🔁 بازی دوباره",
        "hk_quit": "🚪 پایان بازی",
        "hk_quit_done": "بازی حکم تموم شد. هر وقت خواستی از منوی بازی‌ها دوباره شروع کن 🏆",
        "game_hokm_online": '🏆 حکم آنلاین (با دوستات)',
        "hkm_inline_title4": '🏆 حکم آنلاین چهارنفره',
        "hkm_inline_desc4": 'بازی تیمی با دوستات، توی هر چتی',
        "hkm_inline_title2": '🏆 حکم آنلاین دونفره',
        "hkm_inline_desc2": 'تک\u200cبه\u200cتک با یه دوست',
        "hkm_inline_content": '🏆 حکم آنلاین ({mode} نفره)\nسازنده بازی روی «شروع لابی» بزنه تا بقیه بتونن بیان توی بازی 👇',
        "hkm_start_btn": '▶️ شروع لابی',
        "hkm_lobby": '🏆 حکم آنلاین ({mode} نفره)\n👑 سازنده: {creator}\n\nبازیکن\u200cها ({n}/{mode}):\n{names}\n\n⏳ منتظر بازیکن\u200cهای دیگه\u200cایم…',
        "hkm_join_btn": '✅ منم هستم',
        "hkm_cancel_btn": '❌ لغو بازی',
        "hkm_hand_btn": '🃏 کارت\u200cهای من',
        "hkm_leave_btn": '🚪 ترک بازی',
        "hkm_started": 'بازی شروع شده',
        "hkm_full": 'بازی پر شده!',
        "hkm_already": 'تو از قبل توی این بازی هستی',
        "hkm_joined": 'به بازی اومدی ✅',
        "hkm_not_player": 'تو بازیکن این بازی نیستی',
        "hkm_creator_only": 'فقط سازنده بازی می\u200cتونه این کار رو بکنه',
        "hkm_expired": 'این بازی تموم شده یا پیداش نکردم؛ از منوی بازی\u200cها یه بازی تازه بساز',
        "hkm_start_bot": 'اول باید ربات رو توی پیوی استارت کنی: ربات رو باز کن و Start رو بزن، بعد دوباره «کارت\u200cهای من» رو بزن تا دستت رو خصوصی برات بفرستم',
        "hkm_wait_trump": '⏳ منتظر انتخاب حکم توسط {name} 👑',
        "hkm_wait_discard": '⏳ بازیکن\u200cها دارن کارت دور می\u200cریزن… ({done}/2)',
        "hkm_wait_draw": '⏳ نوبت کشیدن کارت: {name} (کارت مونده توی دسته: {n})',
        "hkm_turn_name": '🎯 نوبت: {name}',
        "hkm_pm_head": '🏆 حکم آنلاین — دست تو',
        "hkm_refresh": '🔄 تازه\u200cسازی',
        "hkm_pm_wait_turn": '⏳ نوبت {name}ـه؛ منتظر باش',
        "hkm_pm_discarded": '✅ کارت\u200cهات رو دور ریختی؛ منتظر حریفت باش',
        "hkm_score_line": '🎯 امتیاز — {ta}: {a} | {tb}: {b}',
        "hkm_tricks_line": '🃏 دست\u200cهای این دور — {ta}: {a} | {tb}: {b}',
        "hkm_ev_hand": '🎉 دور تموم شد! {ta} {a} — {b} {tb}\n🏆 برنده دور: {tw} (+{pts} امتیاز)',
        "hkm_ev_kot": '💥 کوت! {ta} {a} — {b} {tb}\n🏆 برنده دور: {tw} (+{pts} امتیاز)',
        "hkm_ev_hakem_kot": '💥💥 حاکم\u200cکوتی! {ta} {a} — {b} {tb}\n🏆 برنده دور: {tw} (+{pts} امتیاز)',
        "hkm_match_end": '🏁 بازی تموم شد!\n🎯 نتیجه نهایی — {ta}: {a} | {tb}: {b}\n🏆 برنده: {tw} 🎉',
        "hkm_aborted": '🚪 {name} بازی رو ترک کرد؛ بازی تموم شد.',
        "hkm_cancelled": '❌ بازی لغو شد.',
        "hk_no_game": "این بازی دیگه فعال نیست؛ از منوی بازی‌ها یه بازی جدید شروع کن.",
        "hk_not_turn": "الان نوبت تو نیست!",
        "hk_follow": "باید از خال زمین بازی کنی: {suit}",
        "join_text": (
            "برای استفاده از ربات، اول باید تو چنل ما عضو بشی 👇\n"
            "بعد از عضویت، دکمه‌ی «عضو شدم» رو بزن."
        ),
        "join_btn": "📢 عضویت در چنل",
        "join_btn_named": "📢 عضویت در {name}",
        "join_done_btn": "✅ عضو شدم",
        "join_ok": "✅ عضویتت تأیید شد. حالا می‌تونی از ربات استفاده کنی 👇",
        "join_notyet": "هنوز تو همه‌ی چنل‌ها عضو نشدی ❌",
        "join_inline_pm": "📢 اول عضو کانال شو",
        "blocked_notice": "🚫 شما مسدود شده‌اید و نمی‌تونید پیام بفرستید.",
        "vacation_default": "سلام! فعلاً در دسترس نیستم و پیام‌ها خونده نمیشن. بعداً دوباره پیام بده 🙏",
        "sent_ok": "✅ پیامت ارسال شد.",
        "send_failed": "❌ مشکلی پیش اومد، بعداً دوباره امتحان کن.",
        "too_fast": "⏳ خیلی سریع پیام می‌فرستی. چند لحظه صبر کن و دوباره امتحان کن.",
        "rps_intro": "✊✋✌️ سنگ‌کاغذقیچی\nانتخاب کن 👇",
        "rps_rock": "✊ سنگ",
        "rps_paper": "✋ کاغذ",
        "rps_scissors": "✌️ قیچی",
        "rps_draw": "🤝 مساوی!",
        "rps_win": "🎉 تو بردی!",
        "rps_lose": "😎 من بردم!",
        "rps_score": "تو: {mine}    من: {bot}\n{res}\n\n🏆 امتیاز: تو {w} | من {l} | مساوی {d}\n\nدوباره انتخاب کن 👇",
        "guess_intro": (
            "🔢 یه عدد بین ۱ تا ۱۰۰ تو ذهنمه. حدس بزن و عددو بفرست!\n"
            "(تا وقتی بازی روشنه، عددهایی که می‌فرستی حدس حساب میشن؛ برای پایان دکمه‌ی پایین رو بزن.)"
        ),
        "guess_stop_btn": "❌ پایان بازی",
        "guess_range": "یه عدد بین ۱ تا ۱۰۰ بگو 🙂",
        "guess_up": "⬆️ بیشتر! (حدس {tries})",
        "guess_down": "⬇️ کمتر! (حدس {tries})",
        "guess_win": "🎉 آفرین! عدد {n} بود و با {tries} حدس پیداش کردی.",
        "guess_again_btn": "🔢 بازی دوباره",
        "guess_over": "بازی تموم شد. عدد من {n} بود.",
        "guess_over_none": "بازی تموم شده.",
        "quiz_correct": "🎉 آفرین، درست بود! امتیاز کوییزت: {score} از {total}",
        "quiz_wrong": "❌ اشتباه بود. امتیاز کوییزت: {score} از {total}",
        "hm_intro": "🔤 حدس کلمه شروع شد! کلمه رو حرف‌حرف حدس بزن، یا کل کلمه رو یه‌جا بگو.",
        "hm_again_btn": "🔤 بازی دوباره",
        "hm_wrong": "❌ اشتباه: {wrong} از {max}",
        "hm_guessed": "حرف‌هایی که گفتی: {letters}",
        "hm_hint": "یه حرف بفرست؛ یا کل کلمه رو یه‌جا حدس بزن 👇",
        "hm_repeat": "این حرف رو قبلاً گفتی 🙂",
        "hm_notin": "❌ این حرف تو کلمه نیست.",
        "hm_in": "✅ آفرین، این حرف تو کلمه هست!",
        "hm_lose": "💀 باختی! کلمه «{word}» بود.",
        "hm_win": "🎉 آفرین! کلمه «{word}» بود و پیداش کردی.\n🏆 بردهای حدس کلمه‌ت: {wins}",
        "hm_over": "بازی تموم شد. کلمه «{word}» بود.",
        "hm_over_none": "بازی تموم شده.",
        "level_text": "⭐ سطح تو\n\n🏅 سطح: {title}\n✨ امتیاز: {xp}\n📈 تا سطح بعد: {left} امتیاز دیگه",
        "level_text_max": "⭐ سطح تو\n\n🏅 سطح: {title}\n✨ امتیاز: {xp}\n🏆 به بالاترین سطح رسیدی!",
        "common_on": "روشن ✅",
        "common_off": "خاموش",
        "common_empty": "(خالی)",
        "common_none": "ندارد",
        "common_not_written": "(نوشته نشده)",
        "common_not_set": "(تنظیم نشده)",
        "owner_help": "سلام! تو صاحب ربات هستی ✅\n\n• پیام‌هایی که بقیه می‌فرستن همینجا برات میاد. برای جواب دادن، روی پیامشون ریپلای کن.\n• اگه می‌خوای یه پیام رو برای همه بفرستی، پیامو بنویس، روش ریپلای کن و /broadcast بزن.\n• همه‌ی متن‌ها و تنظیمات از توی /panel عوض میشن؛ لازم نیست کدو دست بزنی.\n\n📋 دستورها:\n/panel — پنل تنظیمات (متن‌ها، عکس خوش‌آمد، چنل‌ها، تعطیلات، جواب آماده، ادمین‌ها)\n/stats — آمار ربات\n/broadcast — (ریپلای روی یه پیام) ارسال برای همه\n/autoreply متن — جواب خودکار (/autoreply on یا off)\n/set welcome|about|playlist|channel مقدار — تغییر متن‌ها و لینک‌ها (مقدار reset = برگشت به پیش‌فرض)\n/addlink عنوان | آدرس — اضافه کردن به «لینک‌های من»\n/dellink شماره — حذف لینک\n/block و /unblock — (ریپلای روی پیام یه نفر؛ با مدت هم میشه: /block 24h)\n/backup — گرفتن بکاپ از دیتابیس\n/sbcast دقیقه — (ریپلای روی یه پیام) ارسال همگانی زمان‌دار\n/addadmin آیدی — اضافه کردن ادمین (ادمین‌ها هم می‌تونن جواب بدن)\n/deladmin آیدی — حذف ادمین\n/admins — لیست ادمین‌ها\n/cancel — لغو «جواب سریع» یا ورودی پنل\n/download — دانلود محتوای مجاز اینستاگرام/یوتیوب/ساندکلاد و اطلاعات Spotify\n/translate — مترجم چندزبانه\n/help — همین راهنما",
        "start_channel_btn": "📣 کانال ما",
        "staff_channel_warn": "⚠️ نتونستم عضویت تو چنل {ch} رو چک کنم. ربات رو تو چنل ادمین کن. تا اون موقع اون چنل برای کاربرها باز حساب میشه.",
        "lang_set_note": "🌐 زبان فارسی شد.",
        "dur_day": "{n} روز",
        "dur_hour": "{n} ساعت",
        "dur_minute": "{n} دقیقه",
        "stats_text": "📊 آمار ربات\n\n👥 کاربرها: {total} (فعال: {active})\n🆕 کاربر جدید: امروز {t_new} | ۷ روز اخیر {w_new}\n✉️ پیام‌های دریافتی: امروز {t_msgs} | ۷ روز اخیر {w_msgs} | کل {all_msgs}\n🚫 بلاک‌شده‌ها: {blocked}\n🤖 جواب خودکار: {auto}\n\n(شمارش پیام‌ها از زمان نصب این نسخه شروع شده.)",
        "staff_links_empty": "هنوز لینکی اضافه نکردی.",
        "staff_links_title": "لینک‌های فعلی:",
        "staff_saved": "✅ ذخیره شد.",
        "staff_link_https": "لینک باید با https:// شروع بشه.",
        "staff_reset_done": "↩️ به حالت پیش‌فرض برگشت.",
        "staff_deleted": "🗑 حذف شد.",
        "staff_added": "✅ اضافه شد.",
        "set_lbl_welcome": "متن خوش‌آمدگویی (/start)",
        "set_lbl_about": "متن «درباره‌ی من»",
        "set_lbl_playlist": "لینک پلی‌لیست",
        "set_lbl_channel": "لینک چنل",
        "staff_set_usage": "استفاده: /set نام مقدار\n\nنام‌های قابل تغییر:\n{keys}\n\nمثال:\n/set about سلام! من علی‌ام 👋\n/set about reset  ← برگشت به پیش‌فرض",
        "staff_set_current": "مقدار فعلی {key}:\n{cur}\n\nبرای تغییر: /set {key} مقدار جدید",
        "staff_auto_state": "جواب خودکار: {state}\nمتن: {text}\n\nتغییر متن: /autoreply متن جدید\nروشن/خاموش: /autoreply on یا /autoreply off",
        "staff_auto_off_done": "جواب خودکار خاموش شد.",
        "staff_auto_write_first": "اول متنشو بنویس: /autoreply متن",
        "staff_auto_on_done": "جواب خودکار روشن شد ✅",
        "staff_auto_saved_on": "✅ متن ذخیره شد و جواب خودکار روشنه.\n(برای هر نفر حداکثر هر ۶ ساعت یه بار فرستاده میشه.)",
        "pnl_auto_write_first": "اول متن جواب خودکار رو بنویس.",
        "staff_addlink_usage": "استفاده:\n/addlink اینستاگرام | https://instagram.com/اسم_تو",
        "staff_addlink_bad": "عنوان یا آدرس درست نیست. مثال:\n/addlink اینستاگرام | https://instagram.com/اسم_تو",
        "staff_links_max": "حداکثر {n} تا لینک می‌تونی داشته باشی.",
        "staff_dellink_usage": "استفاده: /dellink شماره",
        "staff_dellink_no_num": "این شماره وجود نداره.",
        "tr_choose_source": "🌍 زبان متن اصلی رو انتخاب کن:",
        "tr_invalid_lang": "زبان نامعتبره.",
        "tr_same_lang": "زبان مبدأ و مقصد یکیه؛ زبان دیگه‌ای انتخاب کن.",
        "tr_choose_target": "حالا زبان مقصد رو انتخاب کن:",
        "tr_restarted": "فرایند مترجم از اول شروع شد. /translate رو بزن.",
        "tr_ready": "🌍 ترجمه از {src} به {dst} آماده‌ست.\nحالا متن موردنظرت رو بفرست. برای لغو /start رو بزن.",
        "tr_send_text": "لطفاً متن رو به‌صورت پیام متنی بفرست.",
        "tr_empty": "متن خالیه؛ دوباره بفرست.",
        "tr_too_long": "متن خیلی طولانیه. لطفاً متن رو کوتاه‌تر از ۴۵۰۰ نویسه بفرست.",
        "tr_bad_setup": "تنظیم زبان‌ها کامل نیست. دوباره /translate رو بزن.",
        "tr_working": "⏳ در حال ترجمه...",
        "tr_result": "🌍 ترجمه: {src} ← {dst}\n\n{result}",
        "tr_failed": "❌ ترجمه انجام نشد. سرویس ترجمه ممکنه موقتاً در دسترس نباشه؛ کمی بعد دوباره امتحان کن.",
        "dl_prompt": "📥 لینک اینستاگرام، یوتیوب یا ساندکلاد رو بفرست.\nدر ساندکلاد فقط آهنگ‌هایی دریافت می‌شن که صاحب اثر دانلود مستقیم‌شون رو فعال کرده باشه.\nلینک Spotify رو هم بفرستی، اطلاعات آهنگ و لینک رسمی بازکردنش رو می‌دم؛ فایل صوتی Spotify دانلود نمی‌شه.",
        "dl_prompt_menu": "📥 لینک اینستاگرام، یوتیوب یا ساندکلاد رو بفرست.\nساندکلاد فقط برای آهنگ‌های دارای اجازهٔ دانلود مستقیم فعال است. لینک Spotify فقط اطلاعات و لینک رسمی آهنگ را نشان می‌دهد.",
        "dl_spotify_content": "محتوای Spotify",
        "dl_spotify_reply": "🎵 **{title}**\n\nSpotify امکان دریافت فایل صوتی این آهنگ از طریق این ربات رو نمی‌ده.\nبرای شنیدن، از لینک رسمی استفاده کن:",
        "dl_open_spotify": "🎧 باز کردن در Spotify",
        "dl_spotify_failed": "❌ نتونستم اطلاعات این لینک Spotify رو دریافت کنم. لینک عمومی آهنگ رو بررسی کن.",
        "dl_invalid_link": "❌ لینک معتبر اینستاگرام، یوتیوب یا ساندکلاد بفرست؛ یا /start رو بزن تا از حالت دانلود خارج بشی.",
        "dl_working": "⏳ دارم لینک رو بررسی و فایل مجاز رو آماده می‌کنم...",
        "dl_caption": "📥 دانلود آماده شد",
        "dl_cooldown": "⏳ بین هر دو دانلود باید ۳۰ ثانیه صبر کنی.",
        "dl_daily_cap": "🚫 سقف دانلود امروزت پر شد (۲۰ تا). فردا دوباره تلاش کن.",
        "dl_busy": "⏳ الان دو تا دانلود دیگه در حال انجامه؛ چند لحظه دیگه لینک رو دوباره بفرست.",
        "tr_cooldown": "⏳ بین هر دو ترجمه ۵ ثانیه صبر کن.",
        "tr_hourly_cap": "🚫 سقف ترجمه این ساعتت پر شد (۶۰ تا). یکم دیگه دوباره تلاش کن.",
        "dl_err_ytdlp": "کتابخانه yt-dlp نصب نیست. دستور نصب: pip install -U yt-dlp",
        "dl_err_too_big": "حجم فایل بیشتر از محدودیت ارسال تلگرام (حدود ۴۹ مگابایت) است.",
        "dl_err_sc": "این آهنگ در ساندکلاد توسط صاحب اثر برای دانلود مستقیم فعال نشده است.",
        "dl_err_generic": "دانلود انجام نشد. ممکنه لینک خصوصی/نامعتبر باشه، سایت تغییر کرده باشه یا فایل قابل دریافت نباشه.",
        "ttt_opponent": "حریف؟",
        "ttt_head": "⭕❌ بازی دوز\n❌ {x}   vs   ⭕ {o}\n\n",
        "ttt_win": "🏆 {name} برنده شد!",
        "ttt_draw": "🤝 مساوی شد!",
        "ttt_turn_x": "نوبت ❌ {x}",
        "ttt_turn_o": "نوبت ⭕ {o}",
        "ttt_turn_open": "نوبت ⭕ حریف — هر کسی روی یه خونه بزنه وارد بازی میشه",
        "ttt_new_game": "🔁 بازی جدید",
        "ttt_inline_title": "⭕❌ بازی دوز",
        "ttt_inline_desc": "یه بازی دو نفره بفرست؛ هر کسی روش بزنه حریفته",
        "ttt_inline_content": "⭕❌ بازی دوز\nیه نفر روی «شروع بازی» بزنه و بعد حریفش بیاد وسط!",
        "ttt_start_btn": "🎮 شروع بازی",
        "ttt_started": "بازی شروع شده؛ روی خونه‌ها بزن 👇",
        "ttt_expired": "این بازی منقضی شده؛ یه بازی جدید بفرست.",
        "ttt_not_player": "تو بازیکن این بازی نیستی 🙅",
        "ttt_not_over": "بازی هنوز تموم نشده",
        "ttt_over_hint": "بازی تموم شده؛ «بازی جدید» رو بزن",
        "ttt_not_turn": "نوبت تو نیست ⏳",
        "ttt_cell_taken": "این خونه پره!",
        "ttt_wait_x": "اول باید ❌ حرکتش رو بکنه ⏳",
        "qa_unblock": "✅ آنبلاک",
        "qa_block": "🚫 بلاک",
        "qa_info": "👤 مشخصات",
        "qa_reply": "✏️ جواب سریع",
        "qa_block_1h": "۱ ساعت",
        "qa_block_24h": "۲۴ ساعت",
        "qa_block_7d": "۷ روز",
        "qa_block_perm": "دائمی",
        "qa_cancel": "انصراف",
        "qa_custom": "✍️ متن دلخواه",
        "staff_blocked_perm": "🚫 بلاک شد (دائمی).",
        "staff_blocked_for": "🚫 برای {dur} بلاک شد.",
        "qa_block_ask": "تا کی بلاک بشه؟",
        "staff_unblocked": "✅ بلاک برداشته شد.",
        "staff_status_blocked": "🚫 بلاکه",
        "staff_status_active": "✅ فعاله",
        "staff_info_card": "👤 <b>مشخصات کاربر</b>\nنام: <a href=\"tg://user?id={uid}\">{name}</a>\nیوزرنیم: {uname}\nآیدی: <code>{uid}</code>\n✉️ پیام‌های فرستاده: {count}\n⭐ امتیاز: {xp}\n🕐 اولین پیام: {first}\n🕐 آخرین فعالیت: {last}\nوضعیت: {status}",
        "staff_quick_on": "✏️ جواب سریع فعال شد: پیام بعدی‌ای که بفرستی (بدون ریپلای) مستقیم برای این کاربر میره.\nبرای لغو: /cancel",
        "qa_quick_choose": "✏️ جواب سریع: یه قالب انتخاب کن یا متن دلخواه بنویس 👇",
        "staff_tpl_gone": "این قالب دیگه نیست.",
        "staff_sent": "✅ ارسال شد.",
        "staff_reply_sent": "✅ جوابت ارسال شد.",
        "staff_user_blocked_bot_qa": "این کاربر ربات رو بلاک کرده ❌",
        "staff_user_blocked_bot": "❌ این کاربر ربات رو بلاک کرده.",
        "staff_send_failed_qa": "ارسال نشد: {e}",
        "staff_send_failed": "❌ ارسال نشد: {e}",
        "staff_new_msg": "📩 <b>پیام جدید</b>\nنام: <a href=\"tg://user?id={uid}\">{name}</a>\nیوزرنیم: {uname}\nآیدی: <code>{uid}</code>",
        "staff_msg_cat_label": "🏷 دسته: {cat}",
        "staff_msg_cat_line": "\nدسته: {cat}",
        "staff_owner_reply_head": "👁 <b>جواب مالک به یه کاربر</b>\nجواب‌دهنده: <a href=\"tg://user?id={rid}\">{rname}</a>\nیوزرنیم: {runame}\nآیدی جواب‌دهنده: <code>{rid}</code>\nکاربر: <a href=\"tg://user?id={tid}\">{tname}</a>\nآیدی کاربر: <code>{tid}</code>\nپیام کاربر: {orig}\nجوابش 👇",
        "brief_photo": "🖼 عکس",
        "brief_video": "🎥 ویدیو",
        "brief_voice": "🎤 ویس",
        "brief_audio": "🎵 آهنگ",
        "brief_file": "📎 فایل",
        "brief_sticker": "🎭 استیکر",
        "brief_message": "💬 پیام",
        "staff_unknown_sender": "نتونستم بفهمم این پیام مال کیه (روی یه پیام دریافتی ریپلای کن).",
        "staff_reply_hint": "برای جواب دادن به یه نفر، روی پیامش ریپلای کن.\nاگه می‌خوای این پیام رو برای همه بفرستی، روش ریپلای کن و /broadcast بزن.",
        "unknown_need_text": "بعد از دستور متن پیام رو بنویس.",
        "staff_cancel_op": "✖️ عملیات لغو شد.",
        "staff_cancel_quick": "✏️ جواب سریع لغو شد.",
        "staff_cancel_panel": "✖️ ورود اطلاعات پنل لغو شد.",
        "staff_cancel_none": "چیزی برای لغو کردن نیست.",
        "staff_block_reply_first": "روی یکی از پیام‌های دریافتی ریپلای کن و بعد /block بزن.",
        "staff_block_bad_duration": "مدت درست نیست. مثال: /block 30m یا /block 24h یا /block 7d\nبدون مدت = بلاک دائمی.",
        "staff_unblock_reply_first": "روی یکی از پیام‌های اون فرد ریپلای کن و بعد /unblock بزن.",
        "bc_need_reply": "اول پیامی که می‌خوای برای همه بره رو بنویس، بعد روش ریپلای کن و /broadcast بزن.",
        "bc_ask": "این پیام برای {n} نفر ارسال بشه؟",
        "bc_send_btn": "✅ ارسال به {n} نفر",
        "bc_cancel_btn": "❌ لغو",
        "bc_cancelled": "❎ لغو شد.",
        "bc_expired": "منقضی شده؛ دوباره /broadcast بزن.",
        "bc_started": "⏳ ارسال شروع شد... وقتی تموم شد خبرت می‌کنم.",
        "bc_done": "✅ ارسال همگانی تموم شد.\nموفق: {ok}\nبلاک/حذف کرده بودن (نرسید): {blocked}\nخطای دیگه: {fail}",
        "staff_backup_caption": "🗄 بکاپ دیتابیس ربات",
        "staff_backup_failed": "❌ بکاپ گرفتن نشد: {e}",
        "sb_usage": "استفاده: روی پیامی که می‌خوای برای همه بره ریپلای کن و بنویس /sbcast 30\n(عدد = چند دقیقه‌ی دیگه فرستاده بشه)",
        "sb_scheduled": "⏰ زمان‌بندی شد؛ {when} (به وقت تهران) برای همه فرستاده میشه.",
        "sb_cancel_btn": "❌ لغو زمان‌بندی",
        "sb_cancelled": "❎ زمان‌بندی لغو شد.",
        "sb_gone": "این زمان‌بندی دیگه نیست (شاید فرستاده شده باشه).",
        "staff_admins_empty": "فعلاً ادمین دیگه‌ای نداری.",
        "staff_admins_title": "👥 ادمین‌ها:",
        "staff_addadmin_usage": "استفاده: /addadmin آیدی عددی\nیا روی یه پیام دریافتی ریپلای کن و /addadmin بزن.",
        "staff_addadmin_self": "خودت که صاحب رباتی 🙂",
        "staff_admin_added_long": "✅ کاربر <code>{uid}</code> ادمین شد؛ پیام‌ها براش میاد و می‌تونه جواب بده.",
        "staff_admin_added": "✅ کاربر <code>{uid}</code> ادمین شد.",
        "staff_deladmin_usage": "استفاده: /deladmin آیدی عددی",
        "staff_admin_removed": "🗑 ادمین حذف شد.",
        "pnl_in_send_text": "متن بفرست.",
        "pnl_in_send_photo": "عکس بفرست.",
        "pnl_in_photo_saved": "✅ عکس خوش‌آمد ذخیره شد.",
        "pnl_in_tpl_name_ask": "اسم قالب رو به صورت متن بفرست.",
        "pnl_in_tpl_name_empty": "اسم خالی نمیشه.",
        "pnl_in_tpl_text_ask": "حالا متن قالب «{name}» رو بفرست.",
        "pnl_in_tpl_send_text": "متن قالب رو بفرست.",
        "pnl_in_tpl_saved": "✅ قالب «{name}» ذخیره شد.",
        "pnl_in_admin_id": "آیدی عددی بفرست.",
        "pnl_in_admin_is_owner": "این آیدی خود صاحب رباته.",
        "pnl_in_reqch_added": "✅ چنل به لیست عضویت اجباری اضافه شد.",
        "pnl_home": "⚙️ پنل تنظیمات ربات\n\nاز اینجا همه‌چیز رو عوض کن؛ دیگه لازم نیست کدو دست بزنی.",
        "pnl_btn_texts": "📝 متن‌ها",
        "pnl_btn_photo": "🖼 عکس خوش‌آمد",
        "pnl_btn_channels": "📣 کانال‌ها",
        "pnl_btn_vac": "🌴 حالت تعطیلات",
        "pnl_btn_tpl": "💬 جواب‌های آماده",
        "pnl_btn_admins": "👥 ادمین‌ها",
        "pnl_btn_blocked": "🚫 مسدودسازی کاربر",
        "pnl_blocked_title": "🚫 کاربرهای مسدود",
        "pnl_blocked_empty": "فعلاً کسی مسدود نیست.",
        "pnl_block_add_btn": "➕ مسدود کردن با آیدی",
        "pnl_unblock_btn": "✅ رفع مسدودی {uid}",
        "pnl_prompt_block": "🚫 آیدی عددی کاربر رو بفرست (با مدت هم میشه: 123456 24h و دلیل بعدش).",
        "pnl_block_owner": "مالک ربات رو نمی‌شه مسدود کرد.",
        "pnl_block_admin_only_owner": "مسدود کردن ادمین فقط دست مالکه.",
        "pnl_block_self": "خودت رو نمی‌تونی مسدود کنی.",
        "pnl_btn_backup": "📦 بکاپ بگیر",
        "pnl_btn_stats": "📊 آمار",
        "pnl_btn_rates": "💵 قیمت دلار / تتر / طلا",
        "pnl_btn_back": "🔙 برگشت",
        "pnl_lbl_welcome": "متن خوش‌آمدگویی",
        "pnl_lbl_about": "متن «درباره‌ی من»",
        "pnl_lbl_playlist": "لینک پلی‌لیست",
        "pnl_lbl_channel": "لینک چنل",
        "pnl_lbl_auto_reply": "متن جواب خودکار",
        "pnl_lbl_vacation_text": "متن حالت تعطیلات",
        "pnl_texts_title": "📝 متن‌ها\n\nیکی رو انتخاب کن تا مقدار فعلیش رو ببینی و عوضش کنی:",
        "pnl_auto_btn": "🤖 جواب خودکار: {state}",
        "pnl_edit_btn": "✏️ ویرایش",
        "pnl_clear_btn": "🗑 پاک کردن",
        "pnl_text_current": "{label}\n\nمقدار فعلی:\n{val}",
        "pnl_photo_set_btn": "📷 تنظیم / عوض کردن عکس",
        "pnl_photo_del_btn": "🗑 حذف عکس",
        "pnl_photo_body": "🖼 عکس خوش‌آمد\n\nوضعیت: {status}\nاگه عکس تنظیم بشه، /start با عکس و متن خوش‌آمد فرستاده میشه.",
        "pnl_photo_status_set": "تنظیم شده ✅",
        "pnl_photo_status_none": "نداره",
        "pnl_ch_body": "📣 کانال‌ها\n\nچنل اصلی (از فایل .env): {main}\nلینک چنل اصلی: {link}\n\nچنل‌های عضویت اجباری اضافه:",
        "pnl_ch_none": "هیچ‌کدوم",
        "pnl_ch_setmain_btn": "🔗 عوض کردن لینک چنل اصلی",
        "pnl_ch_clearmain_btn": "🗑 حذف لینک چنل اصلی",
        "pnl_ch_del_btn": "❌ حذف {ch}",
        "pnl_ch_add_btn": "➕ افزودن چنل اجباری",
        "pnl_vac_off_btn": "🌴 خاموش کردن",
        "pnl_vac_on_btn": "🌴 روشن کردن",
        "pnl_vac_text_btn": "✏️ متن تعطیلات",
        "pnl_vac_body": "🌴 حالت تعطیلات\n\nوضعیت: {status}\nمتن: {txt}\n\nوقتی روشنه، پیام کاربرها برای کسی فوروارد نمیشه و فقط همین متن براشون میره (برای هر نفر حداکثر هر ۶ ساعت یه بار).",
        "pnl_vac_default": "(متن پیش‌فرض ربات)",
        "pnl_tpl_del_btn": "❌ حذف «{name}»",
        "pnl_tpl_add_btn": "➕ قالب جدید",
        "pnl_tpl_empty": "هنوز قالبی نداری.",
        "pnl_tpl_body": "💬 جواب‌های آماده\n\nقالب‌ها:\n{names}",
        "pnl_admin_del_btn": "❌ حذف {uid}",
        "pnl_admin_add_btn": "➕ افزودن ادمین",
        "pnl_admin_owner_line": "• صاحب ربات — {oid}",
        "pnl_admins_title": "👥 ادمین‌ها",
        "pnl_prompt_text": "✏️ مقدار جدید برای «{label}» رو بفرست.",
        "pnl_prompt_photo": "🖼 عکس خوش‌آمد رو بفرست.",
        "pnl_prompt_mainlink": "🔗 لینک چنل اصلی رو بفرست (https://t.me/...).",
        "pnl_prompt_reqch": "📣 یوزرنیم چنل رو با @ بفرست (مثلا @mychannel) یا آیدی عددیش رو.",
        "pnl_in_reqch_ask": "یوزرنیم چنل رو با @ بفرست (مثلا @mychannel) یا آیدی عددیش رو.",
        "pnl_prompt_tpl_name": "💬 اسم قالب رو بفرست (مثلا: تشکر).",
        "pnl_prompt_admin": "👥 آیدی عددی ادمین جدید رو بفرست.",
        "pnl_cancel_hint": "\nبرای لغو: /cancel",
        "pnl_cleared": "🗑 پاک شد.",
        "pnl_photo_deleted": "🗑 عکس حذف شد.",
        "pnl_link_deleted": "🗑 لینک حذف شد.",
        "pnl_backup_sent": "📦 بکاپ ارسال شد.",
        "pnl_backup_failed": "بکاپ نشد: {e}",
        "pnl_rates_refresh": "🔄 بروزرسانی",
        "rates_err": "❌ نتونستم قیمت‌ها رو بگیرم.\nممکنه سرور به tgju.org دسترسی نداشته باشه؛ چند دقیقه بعد دوباره امتحان کن.",
        "rates_body": "💵 قیمت لحظه‌ای بازار\n\n��� دلار آزاد: {usd}\n🪙 تتر: {usdt}\n\n🥇 طلای ۱۸ عیار (هر گرم): {gold}\n🏅 سکه امامی: {coin}\n🌍 انس جهانی طلا: {ons}\n\n🕐 {when} (به وقت تهران)\nمنبع: tgju.org",
        "rates_toman": "تومان",
        "rates_dollar": "دلار",
        "cmd_start": "شروع و منو",
        "cmd_level": "سطح من",
        "cmd_download": "دانلودر اینستاگرام، یوتیوب، ساندکلاد و Spotify",
        "cmd_translate": "مترجم چندزبانه",
        "cmd_help": "راهنما",
        "cmd_panel": "پنل تنظیمات",
        "cmd_stats": "آمار ربات",
        "cmd_broadcast": "ارسال پیام همگانی (ریپلای)",
        "cmd_autoreply": "جواب خودکار",
        "cmd_set": "تغییر متن‌ها و لینک‌ها",
        "cmd_addlink": "اضافه کردن لینک",
        "cmd_dellink": "حذف لینک",
        "cmd_block": "بلاک (ریپلای)",
        "cmd_unblock": "برداشتن بلاک (ریپلای)",
        "cmd_backup": "بکاپ دیتابیس",
        "cmd_sbcast": "ارسال همگانی زمان‌دار (ریپلای)",
        "cmd_addadmin": "اضافه کردن ادمین",
        "cmd_deladmin": "حذف ادمین",
        "cmd_admins": "لیست ادمین‌ها",
        "cmd_cancel": "لغو جواب سریع",
    },
    "en": {
        "btn_send": "✉️ Send a message",
        "btn_channel": "📢 My channel",
        "btn_playlist": "🎵 My playlist",
        "btn_games": "🎮 Games",
        "btn_links": "🔗 My links",
        "btn_about": "ℹ️ About me",
        "btn_level": "⭐ My level",
        "btn_download": "📥 Downloader",
        "btn_translate": "🌍 Multilingual translator",
        "btn_lang": "🌐 زبان",
        "welcome_default": (
            "Hi 👋\n"
            "Send any message here (text, photo, voice, video, file...); it will reach the owner of this bot.\n"
            "You can also play games and see the links from the menu below 👇"
        ),
        "send_prompt": "✍️ Just type your message here and send it (text, photo, voice, video, file...).",
        "cat_ask": "Which category is your message? Pick one first 👇",
        "cat_none": "⏭ No category",
        "cat_suggest": "💡 Suggestion",
        "cat_critic": "⚠️ Criticism",
        "cat_question": "❓ Question",
        "cat_free": "💬 Free talk",
        "cat_go": "Now send your message ✍️",
        "channel_title": "📢 My channel:",
        "channel_btn": "📢 Go to channel",
        "channel_unset": "The channel link is not set yet.",
        "playlist_title": "🎵 My playlist on Spotify:",
        "playlist_btn": "🎧 Open",
        "playlist_unset": "The playlist link is not set yet.",
        "links_title": "🔗 My links:",
        "links_empty": "No links added yet.",
        "games_ask": "🎮 Pick a game:",
        "game_ttt": "⭕ Tic-tac-toe (2 players)",
        "game_rps": "✊ Rock paper scissors",
        "game_guess": "🔢 Guess the number",
        "game_quiz": "🧠 Quiz",
        "game_hangman": "🔤 Hangman",
        "game_td": "🎭 Truth or dare",
        "td_intro": "🎭 Truth or dare\nPick one 👇",
        "td_truth": "🙋 Truth",
        "td_dare": "🔥 Dare",
        "td_rand": "🎲 Random",
        "game_hokm": "🏆 Hokm",
        "hk_mode_ask": "🏆 Hokm — pick a mode:\n\n👥 4 players: you + an AI partner vs two rivals\n👤 2 players: you vs one rival\n\nStandard rules: the ruler picks trump from his first 5 cards, first team to 7 tricks takes the hand, a kot is worth 2 points and kotting the ruler 3, match plays to 7 points.",
        "hk_mode4": "👥 4 players",
        "hk_mode2": "👤 2 players",
        "hk_title4": "🏆 Hokm — 4 players",
        "hk_title2": "🏆 Hokm — 2 players",
        "hk_round": "Hand {n}",
        "hk_score": "🎯 Match score: your team {a} — {b} rivals",
        "hk_tricks_line": "🃏 Tricks this hand: you {a} — {b} rivals",
        "hk_trump_line": "👑 Ruler: {hakem} | Trump: {suit} {suitname}",
        "hk_suit_s": "Spades",
        "hk_suit_h": "Hearts",
        "hk_suit_d": "Diamonds",
        "hk_suit_c": "Clubs",
        "hk_your5": "Your cards: {hand}",
        "hk_choose_trump": "You're the ruler! Pick the trump suit from these 5 cards 👇",
        "hk_discard_ask": "Now pick {n} cards to discard (picked: {m}) 👇",
        "hk_discard_confirm": "✅ Confirm discards",
        "hk_discard_need": "You must pick exactly {n} cards!",
        "hk_stock_line": "📚 Cards left in the stock: {n}",
        "hk_your_hand": "Your hand: {hand}",
        "hk_draw_ask": "Top of the stock: {card}\nKeep it or reject it? (Keep it and the next card is discarded unseen; reject it and you must take the next one)",
        "hk_draw_keep": "✅ Keep it",
        "hk_draw_reject": "❌ Reject",
        "hk_ev_draw_kept": "Draw: you kept {card} and {dropped} was discarded",
        "hk_ev_draw_forced": "Draw: you rejected {card} and had to take {forced}",
        "hk_current_trick": "🃏 Current trick:",
        "hk_turn_you": "Your turn! Pick a card 👇",
        "hk_turn_other": "{name} played their turn ⏳",
        "hk_ev_trick": "{name} took the trick with {card}",
        "hk_ev_hand_win": "🎉 You took this hand {a} to {b}! +{pts} points",
        "hk_ev_hand_lose": "😞 You lost this hand {a} to {b}; rivals get +{pts} points",
        "hk_ev_kot": "💥 Kot! The hand ended {a} to {b} and the winners get +{pts} points",
        "hk_ev_hakem_kot": "💥💥 Ruler kotted! The hand ended {a} to {b} and the winners get +{pts} points",
        "hk_next_hand": "▶️ Next hand",
        "hk_match_win": "🏆 Match over! You won {a} to {b}! 🎉",
        "hk_match_lose": "🏁 Match over; the rivals won {b} to {a}. Get them next time 💪",
        "hk_play_again": "🔁 Play again",
        "hk_quit": "🚪 End game",
        "hk_quit_done": "The Hokm game ended. Start a new one from the games menu any time 🏆",
        "game_hokm_online": '🏆 Hokm online (with friends)',
        "hkm_inline_title4": '🏆 Online Hokm — 4 players',
        "hkm_inline_desc4": 'Team play with your friends, in any chat',
        "hkm_inline_title2": '🏆 Online Hokm — 2 players',
        "hkm_inline_desc2": 'One-on-one with a friend',
        "hkm_inline_content": '🏆 Online Hokm ({mode} players)\nThe creator taps “Open lobby” so the others can join 👇',
        "hkm_start_btn": '▶️ Open lobby',
        "hkm_lobby": '🏆 Online Hokm ({mode} players)\n👑 Creator: {creator}\n\nPlayers ({n}/{mode}):\n{names}\n\n⏳ Waiting for more players…',
        "hkm_join_btn": '✅ Join',
        "hkm_cancel_btn": '❌ Cancel game',
        "hkm_hand_btn": '🃏 My cards',
        "hkm_leave_btn": '🚪 Leave',
        "hkm_started": 'The game has started',
        "hkm_full": 'The game is full!',
        "hkm_already": "You're already in this game",
        "hkm_joined": 'You joined ✅',
        "hkm_not_player": "You're not a player in this game",
        "hkm_creator_only": 'Only the game creator can do that',
        "hkm_expired": 'This game is over or gone; start a new one from the games menu',
        "hkm_start_bot": 'First start the bot in a private chat: open the bot and tap Start, then tap “My cards” again so I can send your hand privately',
        "hkm_wait_trump": '⏳ Waiting for {name} 👑 to pick trump',
        "hkm_wait_discard": '⏳ Players are discarding… ({done}/2)',
        "hkm_wait_draw": '⏳ Drawing turn: {name} (cards left in stock: {n})',
        "hkm_turn_name": '🎯 Turn: {name}',
        "hkm_pm_head": '🏆 Online Hokm — your hand',
        "hkm_refresh": '🔄 Refresh',
        "hkm_pm_wait_turn": "⏳ It's {name}'s turn; hang tight",
        "hkm_pm_discarded": '✅ You discarded; waiting for your rival',
        "hkm_score_line": '🎯 Score — {ta}: {a} | {tb}: {b}',
        "hkm_tricks_line": '🃏 Tricks this hand — {ta}: {a} | {tb}: {b}',
        "hkm_ev_hand": '🎉 Hand over! {ta} {a} — {b} {tb}\n🏆 Hand winner: {tw} (+{pts} pts)',
        "hkm_ev_kot": '💥 Kot! {ta} {a} — {b} {tb}\n🏆 Hand winner: {tw} (+{pts} pts)',
        "hkm_ev_hakem_kot": '💥💥 Hakem-koti! {ta} {a} — {b} {tb}\n🏆 Hand winner: {tw} (+{pts} pts)',
        "hkm_match_end": '🏁 Game over!\n🎯 Final score — {ta}: {a} | {tb}: {b}\n🏆 Winner: {tw} 🎉',
        "hkm_aborted": '🚪 {name} left the game; the game is over.',
        "hkm_cancelled": '❌ Game cancelled.',
        "hk_no_game": "This game is no longer active; start a new one from the games menu.",
        "hk_not_turn": "It's not your turn!",
        "hk_follow": "You must follow the led suit: {suit}",
        "join_text": (
            "To use this bot, you first need to join our channel 👇\n"
            "After joining, tap the «I joined» button."
        ),
        "join_btn": "📢 Join the channel",
        "join_btn_named": "📢 Join {name}",
        "join_done_btn": "✅ I joined",
        "join_ok": "✅ Your membership is confirmed. You can use the bot now 👇",
        "join_notyet": "You haven't joined all the channels yet ❌",
        "join_inline_pm": "📢 Join the channel first",
        "blocked_notice": "🚫 You are blocked and can't send messages.",
        "vacation_default": "Hi! I'm away right now and messages aren't being read. Please message again later 🙏",
        "sent_ok": "✅ Your message was sent.",
        "send_failed": "❌ Something went wrong, please try again later.",
        "too_fast": "⏳ You're sending messages too fast. Wait a moment and try again.",
        "rps_intro": "✊✋✌️ Rock paper scissors\nMake your pick 👇",
        "rps_rock": "✊ Rock",
        "rps_paper": "✋ Paper",
        "rps_scissors": "✌️ Scissors",
        "rps_draw": "🤝 It's a draw!",
        "rps_win": "🎉 You win!",
        "rps_lose": "😎 I win!",
        "rps_score": "You: {mine}    Me: {bot}\n{res}\n\n🏆 Score: you {w} | me {l} | draws {d}\n\nPick again 👇",
        "guess_intro": (
            "🔢 I'm thinking of a number between 1 and 100. Guess it and send the number!\n"
            "(While the game is on, numbers you send count as guesses; tap the button below to stop.)"
        ),
        "guess_stop_btn": "❌ End game",
        "guess_range": "Say a number between 1 and 100 🙂",
        "guess_up": "⬆️ Higher! (guess {tries})",
        "guess_down": "⬇️ Lower! (guess {tries})",
        "guess_win": "🎉 Well done! The number was {n} and you found it in {tries} guesses.",
        "guess_again_btn": "🔢 Play again",
        "guess_over": "Game over. My number was {n}.",
        "guess_over_none": "The game is already over.",
        "quiz_correct": "🎉 Correct! Your quiz score: {score} of {total}",
        "quiz_wrong": "❌ Wrong. Your quiz score: {score} of {total}",
        "hm_intro": "🔤 Hangman started! Guess the word letter by letter, or say the whole word at once.",
        "hm_again_btn": "🔤 Play again",
        "hm_wrong": "❌ Wrong: {wrong} of {max}",
        "hm_guessed": "Letters you said: {letters}",
        "hm_hint": "Send a letter; or guess the whole word at once 👇",
        "hm_repeat": "You already said that letter 🙂",
        "hm_notin": "❌ That letter is not in the word.",
        "hm_in": "✅ Nice, that letter is in the word!",
        "hm_lose": "💀 You lost! The word was «{word}».",
        "hm_win": "🎉 Well done! The word was «{word}» and you found it.\n🏆 Your hangman wins: {wins}",
        "hm_over": "Game over. The word was «{word}».",
        "hm_over_none": "The game is already over.",
        "level_text": "⭐ Your level\n\n🏅 Level: {title}\n✨ XP: {xp}\n📈 Next level in: {left} more XP",
        "level_text_max": "⭐ Your level\n\n🏅 Level: {title}\n✨ XP: {xp}\n🏆 You've reached the top level!",
        "common_on": "On ✅",
        "common_off": "Off",
        "common_empty": "(empty)",
        "common_none": "none",
        "common_not_written": "(not written)",
        "common_not_set": "(not set)",
        "owner_help": "Hi! You're the bot owner ✅\n\n• Messages people send arrive here for you. To reply, reply to their message.\n• To send a message to everyone, write it, reply to it and use /broadcast.\n• All texts and settings can be changed from /panel; no need to touch the code.\n\n📋 Commands:\n/panel — settings panel (texts, welcome photo, channels, vacation, ready replies, admins)\n/stats — bot statistics\n/broadcast — (reply to a message) send to everyone\n/autoreply text — auto-reply (/autoreply on or off)\n/set welcome|about|playlist|channel value — change texts and links (value reset = back to default)\n/addlink title | address — add to «My links»\n/dellink number — delete a link\n/block and /unblock — (reply to someone's message; can include a duration: /block 24h)\n/backup — back up the database\n/sbcast minutes — (reply to a message) scheduled broadcast\n/addadmin ID — add an admin (admins can reply too)\n/deladmin ID — remove an admin\n/admins — admin list\n/cancel — cancel «quick reply» or panel input\n/download — download allowed Instagram/YouTube/SoundCloud content and Spotify info\n/translate — multilingual translator\n/help — this guide",
        "start_channel_btn": "📣 Our channel",
        "staff_channel_warn": "⚠️ I couldn't check membership in channel {ch}. Make the bot an admin in that channel. Until then, that channel counts as open for users.",
        "lang_set_note": "🌐 Language set to English.",
        "dur_day": "{n} days",
        "dur_hour": "{n} hours",
        "dur_minute": "{n} minutes",
        "stats_text": "📊 Bot statistics\n\n👥 Users: {total} (active: {active})\n🆕 New users: today {t_new} | last 7 days {w_new}\n✉️ Messages received: today {t_msgs} | last 7 days {w_msgs} | total {all_msgs}\n🚫 Blocked: {blocked}\n🤖 Auto-reply: {auto}\n\n(Message counting started when this version was installed.)",
        "staff_links_empty": "You haven't added any links yet.",
        "staff_links_title": "Current links:",
        "staff_saved": "✅ Saved.",
        "staff_link_https": "The link must start with https://.",
        "staff_reset_done": "↩️ Reset to the default.",
        "staff_deleted": "🗑 Deleted.",
        "staff_added": "✅ Added.",
        "set_lbl_welcome": "Welcome text (/start)",
        "set_lbl_about": "«About me» text",
        "set_lbl_playlist": "Playlist link",
        "set_lbl_channel": "Channel link",
        "staff_set_usage": "Usage: /set name value\n\nEditable names:\n{keys}\n\nExample:\n/set about Hi! I'm Ali 👋\n/set about reset  ← back to default",
        "staff_set_current": "Current value of {key}:\n{cur}\n\nTo change it: /set {key} new value",
        "staff_auto_state": "Auto-reply: {state}\nText: {text}\n\nChange the text: /autoreply new text\nTurn on/off: /autoreply on or /autoreply off",
        "staff_auto_off_done": "Auto-reply turned off.",
        "staff_auto_write_first": "Write its text first: /autoreply text",
        "staff_auto_on_done": "Auto-reply turned on ✅",
        "staff_auto_saved_on": "✅ Text saved and auto-reply is on.\n(Sent to each person at most once every 6 hours.)",
        "pnl_auto_write_first": "Write the auto-reply text first.",
        "staff_addlink_usage": "Usage:\n/addlink Instagram | https://instagram.com/your_name",
        "staff_addlink_bad": "The title or address isn't valid. Example:\n/addlink Instagram | https://instagram.com/your_name",
        "staff_links_max": "You can have at most {n} links.",
        "staff_dellink_usage": "Usage: /dellink number",
        "staff_dellink_no_num": "That number doesn't exist.",
        "tr_choose_source": "🌍 Choose the source language:",
        "tr_invalid_lang": "Invalid language.",
        "tr_same_lang": "Source and target are the same; pick a different language.",
        "tr_choose_target": "Now choose the target language:",
        "tr_restarted": "The translator flow was reset. Send /translate.",
        "tr_ready": "🌍 Translation from {src} to {dst} is ready.\nNow send the text you want translated. Send /start to cancel.",
        "tr_send_text": "Please send the text as a text message.",
        "tr_empty": "The text is empty; send it again.",
        "tr_too_long": "The text is too long. Please keep it under 4,500 characters.",
        "tr_bad_setup": "The language setup is incomplete. Send /translate again.",
        "tr_working": "⏳ Translating...",
        "tr_result": "🌍 Translation: {src} ← {dst}\n\n{result}",
        "tr_failed": "❌ Translation failed. The translation service may be temporarily unavailable; try again in a bit.",
        "dl_prompt": "📥 Send an Instagram, YouTube or SoundCloud link.\nOn SoundCloud, only tracks whose creator enabled direct download can be fetched.\nIf you send a Spotify link, I'll give you the track info and its official link; Spotify audio files can't be downloaded.",
        "dl_prompt_menu": "📥 Send an Instagram, YouTube or SoundCloud link.\nSoundCloud works only for tracks with direct download enabled. A Spotify link only shows the track info and its official link.",
        "dl_spotify_content": "Spotify content",
        "dl_spotify_reply": "🎵 **{title}**\n\nSpotify doesn't allow downloading this track's audio file through this bot.\nTo listen, use the official link:",
        "dl_open_spotify": "🎧 Open in Spotify",
        "dl_spotify_failed": "❌ I couldn't fetch info for this Spotify link. Check the track's public link.",
        "dl_invalid_link": "❌ Send a valid Instagram, YouTube or SoundCloud link; or send /start to exit download mode.",
        "dl_working": "⏳ Checking the link and preparing the allowed file...",
        "dl_caption": "📥 Your download is ready",
        "dl_cooldown": "⏳ Please wait 30 seconds between downloads.",
        "dl_daily_cap": "🚫 You've hit today's download limit (20). Try again tomorrow.",
        "dl_busy": "⏳ Two downloads are already running; send the link again in a moment.",
        "tr_cooldown": "⏳ Please wait 5 seconds between translations.",
        "tr_hourly_cap": "🚫 You've hit this hour's translation limit (60). Try again a bit later.",
        "dl_err_ytdlp": "The yt-dlp library isn't installed. Install it with: pip install -U yt-dlp",
        "dl_err_too_big": "The file is larger than Telegram's sending limit (about 49 MB).",
        "dl_err_sc": "This SoundCloud track hasn't been enabled for direct download by its creator.",
        "dl_err_generic": "The download failed. The link may be private/invalid, the site may have changed, or the file may be unavailable.",
        "ttt_opponent": "Opponent?",
        "ttt_head": "⭕❌ Tic-Tac-Toe\n❌ {x}   vs   ⭕ {o}\n\n",
        "ttt_win": "🏆 {name} won!",
        "ttt_draw": "🤝 It's a draw!",
        "ttt_turn_x": "Turn: ❌ {x}",
        "ttt_turn_o": "Turn: ⭕ {o}",
        "ttt_turn_open": "Turn: ⭕ opponent — anyone who taps a cell joins the game",
        "ttt_new_game": "🔁 New game",
        "ttt_inline_title": "⭕❌ Tic-Tac-Toe",
        "ttt_inline_desc": "Send a two-player game; whoever taps it is your opponent",
        "ttt_inline_content": "⭕❌ Tic-Tac-Toe\nOne person taps «Start game» and then their opponent joins in!",
        "ttt_start_btn": "🎮 Start game",
        "ttt_started": "The game has started; tap the cells 👇",
        "ttt_expired": "This game has expired; send a new game.",
        "ttt_not_player": "You're not a player in this game 🙅",
        "ttt_not_over": "The game isn't over yet",
        "ttt_over_hint": "The game is over; tap «New game»",
        "ttt_not_turn": "It's not your turn ⏳",
        "ttt_cell_taken": "That cell is taken!",
        "ttt_wait_x": "❌ has to make the first move ⏳",
        "qa_unblock": "✅ Unblock",
        "qa_block": "🚫 Block",
        "qa_info": "👤 Info",
        "qa_reply": "✏️ Quick reply",
        "qa_block_1h": "1 hour",
        "qa_block_24h": "24 hours",
        "qa_block_7d": "7 days",
        "qa_block_perm": "Permanent",
        "qa_cancel": "Cancel",
        "qa_custom": "✍️ Custom text",
        "staff_blocked_perm": "🚫 Blocked (permanent).",
        "staff_blocked_for": "🚫 Blocked for {dur}.",
        "qa_block_ask": "Block for how long?",
        "staff_unblocked": "✅ Block removed.",
        "staff_status_blocked": "🚫 Blocked",
        "staff_status_active": "✅ Active",
        "staff_info_card": "👤 <b>User info</b>\nName: <a href=\"tg://user?id={uid}\">{name}</a>\nUsername: {uname}\nID: <code>{uid}</code>\n✉️ Messages sent: {count}\n⭐ XP: {xp}\n🕐 First message: {first}\n🕐 Last activity: {last}\nStatus: {status}",
        "staff_quick_on": "✏️ Quick reply is on: the next message you send (without replying) goes directly to this user.\nTo cancel: /cancel",
        "qa_quick_choose": "✏️ Quick reply: pick a template or write a custom text 👇",
        "staff_tpl_gone": "That template no longer exists.",
        "staff_sent": "✅ Sent.",
        "staff_reply_sent": "✅ Your reply was sent.",
        "staff_user_blocked_bot_qa": "This user has blocked the bot ❌",
        "staff_user_blocked_bot": "❌ This user has blocked the bot.",
        "staff_send_failed_qa": "Not sent: {e}",
        "staff_send_failed": "❌ Not sent: {e}",
        "staff_new_msg": "📩 <b>New message</b>\nName: <a href=\"tg://user?id={uid}\">{name}</a>\nUsername: {uname}\nID: <code>{uid}</code>",
        "staff_msg_cat_label": "🏷 Category: {cat}",
        "staff_msg_cat_line": "\nCategory: {cat}",
        "staff_owner_reply_head": "👁 <b>Owner's reply to a user</b>\nReplier: <a href=\"tg://user?id={rid}\">{rname}</a>\nUsername: {runame}\nReplier ID: <code>{rid}</code>\nUser: <a href=\"tg://user?id={tid}\">{tname}</a>\nUser ID: <code>{tid}</code>\nUser's message: {orig}\nTheir reply 👇",
        "brief_photo": "🖼 Photo",
        "brief_video": "🎥 Video",
        "brief_voice": "🎤 Voice",
        "brief_audio": "🎵 Audio",
        "brief_file": "📎 File",
        "brief_sticker": "🎭 Sticker",
        "brief_message": "💬 Message",
        "staff_unknown_sender": "I couldn't tell whose message this is (reply to a received message).",
        "staff_reply_hint": "To reply to someone, reply to their message.\nTo send a message to everyone, reply to it and use /broadcast.",
        "unknown_need_text": "Write the message text after the command.",
        "staff_cancel_op": "✖️ Operation cancelled.",
        "staff_cancel_quick": "✏️ Quick reply cancelled.",
        "staff_cancel_panel": "✖️ Panel input cancelled.",
        "staff_cancel_none": "There's nothing to cancel.",
        "staff_block_reply_first": "Reply to one of the received messages, then use /block.",
        "staff_block_bad_duration": "Invalid duration. Example: /block 30m, /block 24h or /block 7d\nNo duration = permanent block.",
        "staff_unblock_reply_first": "Reply to one of that person's messages, then use /unblock.",
        "bc_need_reply": "First write the message you want everyone to get, then reply to it and use /broadcast.",
        "bc_ask": "Send this message to {n} people?",
        "bc_send_btn": "✅ Send to {n} people",
        "bc_cancel_btn": "❌ Cancel",
        "bc_cancelled": "❎ Cancelled.",
        "bc_expired": "Expired; use /broadcast again.",
        "bc_started": "⏳ Sending started... I'll let you know when it's done.",
        "bc_done": "✅ Broadcast finished.\nSuccessful: {ok}\nBlocked/deleted (not delivered): {blocked}\nOther errors: {fail}",
        "staff_backup_caption": "🗄 Bot database backup",
        "staff_backup_failed": "❌ Backup failed: {e}",
        "sb_usage": "Usage: reply to the message you want everyone to get and write /sbcast 30\n(the number = in how many minutes it will be sent)",
        "sb_scheduled": "⏰ Scheduled; it will be sent to everyone at {when} (Tehran time).",
        "sb_cancel_btn": "❌ Cancel schedule",
        "sb_cancelled": "❎ Schedule cancelled.",
        "sb_gone": "That schedule no longer exists (it may already have been sent).",
        "staff_admins_empty": "You have no other admins yet.",
        "staff_admins_title": "👥 Admins:",
        "staff_addadmin_usage": "Usage: /addadmin numeric ID\nor reply to a received message and use /addadmin.",
        "staff_addadmin_self": "You're the bot owner yourself 🙂",
        "staff_admin_added_long": "✅ User <code>{uid}</code> is now an admin; they'll receive messages and can reply.",
        "staff_admin_added": "✅ User <code>{uid}</code> is now an admin.",
        "staff_deladmin_usage": "Usage: /deladmin numeric ID",
        "staff_admin_removed": "🗑 Admin removed.",
        "pnl_in_send_text": "Send text.",
        "pnl_in_send_photo": "Send a photo.",
        "pnl_in_photo_saved": "✅ Welcome photo saved.",
        "pnl_in_tpl_name_ask": "Send the template name as text.",
        "pnl_in_tpl_name_empty": "The name can't be empty.",
        "pnl_in_tpl_text_ask": "Now send the text of the template «{name}».",
        "pnl_in_tpl_send_text": "Send the template text.",
        "pnl_in_tpl_saved": "✅ Template «{name}» saved.",
        "pnl_in_admin_id": "Send a numeric ID.",
        "pnl_in_admin_is_owner": "That ID belongs to the bot owner.",
        "pnl_in_reqch_added": "✅ Channel added to the required-join list.",
        "pnl_home": "⚙️ Bot settings panel\n\nChange everything from here; no need to touch the code anymore.",
        "pnl_btn_texts": "📝 Texts",
        "pnl_btn_photo": "🖼 Welcome photo",
        "pnl_btn_channels": "📣 Channels",
        "pnl_btn_vac": "🌴 Vacation mode",
        "pnl_btn_tpl": "💬 Ready replies",
        "pnl_btn_admins": "👥 Admins",
        "pnl_btn_blocked": "🚫 Block user",
        "pnl_blocked_title": "🚫 Blocked users",
        "pnl_blocked_empty": "Nobody is blocked.",
        "pnl_block_add_btn": "➕ Block by ID",
        "pnl_unblock_btn": "✅ Unblock {uid}",
        "pnl_prompt_block": "🚫 Send the numeric user ID (duration works too: 123456 24h, then an optional reason).",
        "pnl_block_owner": "The bot owner can't be blocked.",
        "pnl_block_admin_only_owner": "Only the owner can block an admin.",
        "pnl_block_self": "You can't block yourself.",
        "pnl_btn_backup": "📦 Take a backup",
        "pnl_btn_stats": "📊 Statistics",
        "pnl_btn_rates": "💵 Dollar / Tether / Gold prices",
        "pnl_btn_back": "🔙 Back",
        "pnl_lbl_welcome": "Welcome text",
        "pnl_lbl_about": "«About me» text",
        "pnl_lbl_playlist": "Playlist link",
        "pnl_lbl_channel": "Channel link",
        "pnl_lbl_auto_reply": "Auto-reply text",
        "pnl_lbl_vacation_text": "Vacation mode text",
        "pnl_texts_title": "📝 Texts\n\nPick one to see its current value and change it:",
        "pnl_auto_btn": "🤖 Auto-reply: {state}",
        "pnl_edit_btn": "✏️ Edit",
        "pnl_clear_btn": "🗑 Clear",
        "pnl_text_current": "{label}\n\nCurrent value:\n{val}",
        "pnl_photo_set_btn": "📷 Set / change photo",
        "pnl_photo_del_btn": "🗑 Delete photo",
        "pnl_photo_body": "🖼 Welcome photo\n\nStatus: {status}\nIf a photo is set, /start is sent with the photo and the welcome text.",
        "pnl_photo_status_set": "Set ✅",
        "pnl_photo_status_none": "Not set",
        "pnl_ch_body": "📣 Channels\n\nMain channel (from the .env file): {main}\nMain channel link: {link}\n\nExtra required-join channels:",
        "pnl_ch_none": "None",
        "pnl_ch_setmain_btn": "🔗 Change main channel link",
        "pnl_ch_clearmain_btn": "🗑 Delete main channel link",
        "pnl_ch_del_btn": "❌ Remove {ch}",
        "pnl_ch_add_btn": "➕ Add required channel",
        "pnl_vac_off_btn": "🌴 Turn off",
        "pnl_vac_on_btn": "🌴 Turn on",
        "pnl_vac_text_btn": "✏️ Vacation text",
        "pnl_vac_body": "🌴 Vacation mode\n\nStatus: {status}\nText: {txt}\n\nWhile it's on, users' messages aren't forwarded to anyone and only this text is sent to them (at most once every 6 hours per person).",
        "pnl_vac_default": "(the bot's default text)",
        "pnl_tpl_del_btn": "❌ Delete «{name}»",
        "pnl_tpl_add_btn": "➕ New template",
        "pnl_tpl_empty": "You don't have any templates yet.",
        "pnl_tpl_body": "💬 Ready replies\n\nTemplates:\n{names}",
        "pnl_admin_del_btn": "❌ Remove {uid}",
        "pnl_admin_add_btn": "➕ Add admin",
        "pnl_admin_owner_line": "• Bot owner — {oid}",
        "pnl_admins_title": "👥 Admins",
        "pnl_prompt_text": "✏️ Send the new value for «{label}».",
        "pnl_prompt_photo": "🖼 Send the welcome photo.",
        "pnl_prompt_mainlink": "🔗 Send the main channel link (https://t.me/...).",
        "pnl_prompt_reqch": "📣 Send the channel username with @ (e.g. @mychannel) or its numeric ID.",
        "pnl_in_reqch_ask": "Send the channel username with @ (e.g. @mychannel) or its numeric ID.",
        "pnl_prompt_tpl_name": "💬 Send the template name (e.g. Thanks).",
        "pnl_prompt_admin": "👥 Send the new admin's numeric ID.",
        "pnl_cancel_hint": "\nTo cancel: /cancel",
        "pnl_cleared": "🗑 Cleared.",
        "pnl_photo_deleted": "🗑 Photo deleted.",
        "pnl_link_deleted": "🗑 Link deleted.",
        "pnl_backup_sent": "📦 Backup sent.",
        "pnl_backup_failed": "Backup failed: {e}",
        "pnl_rates_refresh": "🔄 Refresh",
        "rates_err": "❌ I couldn't fetch the prices.\nThe server may not have access to tgju.org; try again in a few minutes.",
        "rates_body": "💵 Live market prices\n\n💵 Free-market dollar: {usd}\n🪙 Tether: {usdt}\n\n🥇 18-karat gold (per gram): {gold}\n🏅 Emami coin: {coin}\n🌍 Global gold ounce: {ons}\n\n🕐 {when} (Tehran time)\nSource: tgju.org",
        "rates_toman": "tomans",
        "rates_dollar": "dollars",
        "cmd_start": "Start and menu",
        "cmd_level": "My level",
        "cmd_download": "Instagram, YouTube, SoundCloud and Spotify downloader",
        "cmd_translate": "Multilingual translator",
        "cmd_help": "Help",
        "cmd_panel": "Settings panel",
        "cmd_stats": "Bot statistics",
        "cmd_broadcast": "Broadcast message (reply)",
        "cmd_autoreply": "Auto-reply",
        "cmd_set": "Change texts and links",
        "cmd_addlink": "Add a link",
        "cmd_dellink": "Delete a link",
        "cmd_block": "Block (reply)",
        "cmd_unblock": "Unblock (reply)",
        "cmd_backup": "Database backup",
        "cmd_sbcast": "Scheduled broadcast (reply)",
        "cmd_addadmin": "Add an admin",
        "cmd_deladmin": "Remove an admin",
        "cmd_admins": "Admin list",
        "cmd_cancel": "Cancel quick reply",
    },
}
BTN_SEND = STR["fa"]["btn_send"]
BTN_CHANNEL = STR["fa"]["btn_channel"]
BTN_PLAYLIST = STR["fa"]["btn_playlist"]
BTN_GAMES = STR["fa"]["btn_games"]
BTN_LINKS = STR["fa"]["btn_links"]
BTN_ABOUT = STR["fa"]["btn_about"]
BTN_LEVEL = STR["fa"]["btn_level"]
BTN_LANG = STR["fa"]["btn_lang"]
MENU_LABELS = [BTN_SEND, BTN_CHANNEL, BTN_PLAYLIST, BTN_GAMES, BTN_LINKS, BTN_ABOUT, BTN_LEVEL, BTN_LANG]
ALL_MENU_LABELS = list({s[k] for s in STR.values() for k in
                        ("btn_send", "btn_channel", "btn_playlist", "btn_games",
                         "btn_links", "btn_about", "btn_level", "btn_lang", "btn_download", "btn_translate")})
LEVELS = [
    (0, "تازه‌وارد 🌱", "Newcomer 🌱"),
    (10, "آشنا 🙂", "Familiar 🙂"),
    (30, "فعال 🔥", "Active 🔥"),
    (75, "حرفه‌ای ⭐", "Pro ⭐"),
    (150, "کهنه‌کار 💎", "Veteran 💎"),
    (300, "افسانه 🏆", "Legend 🏆"),
]
QUIZ = [
    ("پایتخت استرالیا کدومه؟", ["سیدنی", "ملبورن", "کانبرا", "پرت"], 2),
    ("کدوم سیاره به «سیاره‌ی سرخ» معروفه؟", ["زهره", "مریخ", "مشتری", "عطارد"], 1),
    ("بزرگ‌ترین اقیانوس جهان کدومه؟", ["اطلس", "هند", "آرام", "منجمد شمالی"], 2),
    ("یه شش‌ضلعی چند تا ضلع داره؟", ["۵", "۶", "۷", "۸"], 1),
    ("نماد شیمیایی «Au» مال کدوم فلزه؟", ["نقره", "آهن", "طلا", "مس"], 2),
    ("سریع‌ترین حیوون خشکی کدومه؟", ["شیر", "یوزپلنگ", "اسب", "کانگورو"], 1),
    ("شاهنامه رو کی سروده؟", ["سعدی", "حافظ", "فردوسی", "مولوی"], 2),
    ("سال کبیسه چند روزه؟", ["۳۶۴", "۳۶۵", "۳۶۶", "۳۶۷"], 2),
    ("بلندترین قله‌ی جهان کدومه؟", ["K2", "اورست", "دماوند", "کلیمانجارو"], 1),
    ("اولین انسانی که روی ماه قدم گذاشت کی بود؟",
     ["یوری گاگارین", "نیل آرمسترانگ", "مایکل کالینز", "جان گلن"], 1),
]
FA_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
HM_WORDS = ["کتاب", "باران", "درخت", "مدرسه", "خورشید", "ستاره", "پنجره", "دریا",
            "تلویزیون", "رایانه", "هواپیما", "باغچه", "قناری", "زمستان", "تابستان",
            "بهار", "پاییز", "گلدان", "مداد", "آینه"]
HM_NORM = str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "أ": "ا", "إ": "ا"})
HM_MAX_WRONG = 6
HM_GALLOWS = [
    "",
    "┌────\n│\n│\n┴",
    "┌────\n│   😶\n│\n┴",
    "┌────\n│   😟\n│   │\n┴",
    "┌────\n│   😨\n│  ╱│\n┴",
    "┌────\n│   😰\n│  ╱│╲\n┴",
    "┌────\n│   😵\n│  ╱│╲\n┴  ╱ ╲",
]
RPS = {"r": "✊", "p": "✋", "s": "✌️"}
RPS_BEATS = {"r": "s", "p": "r", "s": "p"}
TTT_LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
TTT_MARK = {"X": "❌", "O": "⭕", " ": "⬜"}
TTT = {}

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
class _RedactToken(logging.Filter):
    # Scrub the bot token out of every log record (httpx logs full request
    # URLs, including the token) while keeping the lines themselves, so the
    # watchdog can still see successful getUpdates polls in the journal.
    def filter(self, record):
        tok = BOT_TOKEN
        if tok:
            def scrub(v):
                if isinstance(v, str):
                    return v.replace("bot" + tok, "bot<TOKEN>")
                s = str(v)
                return s.replace("bot" + tok, "bot<TOKEN>") if tok in s else v
            if record.args:
                if isinstance(record.args, dict):
                    record.args = {k: scrub(v) for k, v in record.args.items()}
                else:
                    record.args = tuple(scrub(a) for a in record.args)
            if isinstance(record.msg, str) and tok in record.msg:
                record.msg = record.msg.replace("bot" + tok, "bot<TOKEN>")
        return True


logging.getLogger().addFilter(_RedactToken())
logging.getLogger("httpx").addFilter(_RedactToken())
logging.getLogger("httpcore").addFilter(_RedactToken())
logging.getLogger("httpx").setLevel(logging.INFO)
logging.getLogger("httpcore").setLevel(logging.WARNING)

db = sqlite3.connect(BOT_DB_PATH, check_same_thread=False)
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA busy_timeout=5000")
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS msgs (owner_msg_id INTEGER PRIMARY KEY, user_id INTEGER);
    CREATE TABLE IF NOT EXISTS blocked (user_id INTEGER PRIMARY KEY, until_ts INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY, name TEXT, username TEXT,
        joined INTEGER, last_seen INTEGER, active INTEGER DEFAULT 1, last_auto INTEGER DEFAULT 0,
        xp INTEGER NOT NULL DEFAULT 0, lang TEXT DEFAULT 'fa', last_vac_ts INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS daily (
        day TEXT PRIMARY KEY, msgs INTEGER DEFAULT 0, new_users INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS links (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, url TEXT);
    CREATE TABLE IF NOT EXISTS ttt (imid TEXT PRIMARY KEY, data TEXT, ts INTEGER);
    CREATE TABLE IF NOT EXISTS hkm (imid TEXT PRIMARY KEY, data TEXT, ts INTEGER);
    CREATE TABLE IF NOT EXISTS sched (id INTEGER PRIMARY KEY AUTOINCREMENT,
        from_chat INTEGER, msg_id INTEGER, run_at INTEGER);
    CREATE TABLE IF NOT EXISTS tpl (name TEXT PRIMARY KEY, text TEXT);
    INSERT OR IGNORE INTO users (user_id, joined, last_seen)
        SELECT DISTINCT user_id, strftime('%s','now'), strftime('%s','now') FROM msgs;
    """
)


def _add_column(table, column, ddl):
    cols = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


_add_column("blocked", "until_ts", "until_ts INTEGER NOT NULL DEFAULT 0")
_add_column("blocked", "blocked_by", "blocked_by INTEGER")
_add_column("blocked", "blocked_at", "blocked_at INTEGER NOT NULL DEFAULT 0")
_add_column("blocked", "reason", "reason TEXT NOT NULL DEFAULT ''")
db.execute("CREATE TABLE IF NOT EXISTS noir_shadowban (user_id INTEGER PRIMARY KEY, "
           "by_id INTEGER, ts INTEGER NOT NULL DEFAULT 0)")
db.execute("CREATE TABLE IF NOT EXISTS noir_x_log (id INTEGER PRIMARY KEY AUTOINCREMENT, "
           "ts INTEGER NOT NULL, admin_id INTEGER NOT NULL, action TEXT NOT NULL, "
           "detail TEXT NOT NULL DEFAULT '')")
_add_column("users", "xp", "xp INTEGER NOT NULL DEFAULT 0")
_add_column("users", "lang", "lang TEXT DEFAULT 'fa'")
_add_column("users", "last_vac_ts", "last_vac_ts INTEGER NOT NULL DEFAULT 0")
db.commit()


def save_link(owner_msg_id: int, user_id: int) -> None:
    db.execute("INSERT OR REPLACE INTO msgs VALUES (?, ?)", (owner_msg_id, user_id))
    db.commit()


def find_user(owner_msg_id: int):
    row = db.execute("SELECT user_id FROM msgs WHERE owner_msg_id = ?", (owner_msg_id,)).fetchone()
    return row[0] if row else None


def get_setting(key: str) -> str:
    row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else DEFAULTS.get(key, "")


def set_setting(key: str, value: str) -> None:
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
    db.commit()


def reset_setting(key: str) -> None:
    db.execute("DELETE FROM settings WHERE key = ?", (key,))
    db.commit()


def raw_admins() -> set:
    out = set()
    for part in get_setting("admins").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return out


def get_admins() -> set:
    # Owners are never admins: panel-added people land here only.
    return raw_admins() - OWNER_IDS


def save_admins(admins) -> None:
    set_setting("admins", ",".join(str(x) for x in sorted(set(admins) - OWNER_IDS)))


def is_owner(user_id: int) -> bool:
    return user_id in OWNER_IDS


def is_staff(user_id: int) -> bool:
    return is_owner(user_id) or user_id in get_admins()


def staff_recipients() -> list:
    return list(OWNER_IDS_ORDERED) + sorted(get_admins() - OWNER_IDS)


class StaffNotOwnerFilter(filters.UpdateFilter):
    def filter(self, update: Update) -> bool:
        user = update.effective_user
        return user is not None and user.id not in OWNER_IDS and is_staff(user.id)


class StaffFilter(filters.UpdateFilter):
    def filter(self, update: Update) -> bool:
        user = update.effective_user
        return user is not None and is_staff(user.id)


def require_staff(fn):
    @functools.wraps(fn)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not is_staff(update.effective_user.id):
            return
        return await fn(update, context)
    return wrapper


def is_blocked(user_id: int) -> bool:
    if user_id in OWNER_IDS:
        return False
    row = db.execute("SELECT until_ts FROM blocked WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return False
    if row[0] and row[0] <= int(time.time()):
        db.execute("DELETE FROM blocked WHERE user_id = ?", (user_id,))
        db.commit()
        return False
    return True


def is_shadowbanned(user_id: int) -> bool:
    """Shadowban (Parham-only panel): anon messages silently never deliver;
    the bot behaves normally to the user. Owners are immune."""
    if user_id in OWNER_IDS:
        return False
    try:
        return db.execute("SELECT 1 FROM noir_shadowban WHERE user_id = ?",
                          (user_id,)).fetchone() is not None
    except Exception:
        return False


def block_guard(actor_id: int, target_id: int):
    """None if actor may block/unblock target, else a text key explaining why
    not. Owners can never be blocked; blocking an admin is owner-only."""
    if target_id in OWNER_IDS:
        return "pnl_block_owner"
    if actor_id == target_id:
        return "pnl_block_self"
    if target_id in get_admins() and actor_id not in OWNER_IDS:
        return "pnl_block_admin_only_owner"
    return None


def _audit_block(actor_id, action: str, target_id: int, detail: str = "") -> None:
    try:
        db.execute("INSERT INTO noir_x_log(ts, admin_id, action, detail) VALUES(?,?,?,?)",
                   (int(time.time()), int(actor_id or 0), action,
                    f"target={target_id} {detail}"[:500]))
        db.commit()
    except Exception:
        logging.exception("block audit failed")


def block_user(user_id: int, seconds: int = 0, by=None, reason: str = "") -> None:
    until = int(time.time()) + seconds if seconds > 0 else 0
    db.execute("INSERT OR REPLACE INTO blocked(user_id, until_ts, blocked_by, blocked_at, reason) "
               "VALUES (?, ?, ?, ?, ?)",
               (user_id, until, by, int(time.time()), (reason or "")[:200]))
    db.commit()
    _audit_block(by, "block_user", user_id, f"seconds={seconds} reason={reason}")


def unblock_user(user_id: int, by=None) -> None:
    db.execute("DELETE FROM blocked WHERE user_id = ?", (user_id,))
    db.commit()
    _audit_block(by, "unblock_user", user_id)


def blocked_list() -> list:
    now = int(time.time())
    return db.execute(
        "SELECT b.user_id, b.until_ts, b.reason, u.name, u.username FROM blocked b "
        "LEFT JOIN users u ON u.user_id = b.user_id "
        "WHERE b.until_ts = 0 OR b.until_ts > ? ORDER BY b.blocked_at DESC, b.user_id",
        (now,)).fetchall()


def parse_duration(text: str):
    m = re.match(r"^(\d+)([mhd])$", (text or "").strip().lower())
    if not m:
        return None
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]


def block_len_text(seconds: int, user_id: int) -> str:
    if seconds >= 86400:
        return t(user_id, "dur_day", n=seconds // 86400)
    if seconds >= 3600:
        return t(user_id, "dur_hour", n=seconds // 3600)
    return t(user_id, "dur_minute", n=seconds // 60)


def add_xp(user_id: int, amount: int) -> None:
    db.execute("UPDATE users SET xp = xp + ? WHERE user_id = ?", (amount, user_id))
    db.commit()


def get_xp(user_id: int) -> int:
    row = db.execute("SELECT xp FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return row[0] if row else 0


def level_info(xp: int):
    cur, nxt = LEVELS[0], None
    for i, lv in enumerate(LEVELS):
        if xp >= lv[0]:
            cur = lv
            nxt = LEVELS[i + 1] if i + 1 < len(LEVELS) else None
    return cur, nxt


def get_tpls() -> list:
    return db.execute("SELECT name, text FROM tpl ORDER BY name").fetchall()


def bump(field: str) -> None:
    day = datetime.now().strftime("%Y-%m-%d")
    db.execute("INSERT OR IGNORE INTO daily (day) VALUES (?)", (day,))
    db.execute(f"UPDATE daily SET {field} = {field} + 1 WHERE day = ?", (day,))
    db.commit()


def touch_user(user) -> None:
    now = int(time.time())
    cur = db.execute(
        "INSERT OR IGNORE INTO users (user_id, name, username, joined, last_seen) VALUES (?,?,?,?,?)",
        (user.id, user.full_name, user.username, now, now),
    )
    if cur.rowcount:
        bump("new_users")
        mirror.emit(user.id, user.full_name, user.username, "کاربر جدید وارد ربات شد")
    else:
        db.execute(
            "UPDATE users SET name=?, username=?, last_seen=?, active=1 WHERE user_id=?",
            (user.full_name, user.username, now, user.id),
        )
    db.commit()


def recipients() -> list:
    now = int(time.time())
    placeholders = ",".join("?" * len(OWNER_IDS_ORDERED))
    rows = db.execute(
        "SELECT user_id FROM users WHERE active = 1 "
        f"AND user_id NOT IN ({placeholders}) "
        "AND user_id NOT IN (SELECT user_id FROM blocked WHERE until_ts = 0 OR until_ts > ?)",
        (*OWNER_IDS_ORDERED, now),
    )
    return [r[0] for r in rows]


def stats_text(user_id: int) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    week = (datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d")
    one = lambda sql, *a: db.execute(sql, a).fetchone()
    total = one("SELECT COUNT(*) FROM users")[0]
    active = one("SELECT COUNT(*) FROM users WHERE active = 1")[0]
    blocked = one("SELECT COUNT(*) FROM blocked WHERE until_ts = 0 OR until_ts > ?",
                  int(time.time()))[0]
    t_msgs, t_new = one("SELECT msgs, new_users FROM daily WHERE day = ?", today) or (0, 0)
    w_msgs, w_new = one("SELECT COALESCE(SUM(msgs),0), COALESCE(SUM(new_users),0) FROM daily WHERE day >= ?", week)
    all_msgs = one("SELECT COALESCE(SUM(msgs),0) FROM daily")[0]
    auto = t(user_id, "common_on") if get_setting("auto_on") == "1" else t(user_id, "common_off")
    return t(user_id, "stats_text", total=total, active=active, t_new=t_new, w_new=w_new,
             t_msgs=t_msgs, w_msgs=w_msgs, all_msgs=all_msgs, blocked=blocked, auto=auto)


def get_links() -> list:
    return db.execute("SELECT id, title, url FROM links ORDER BY id").fetchall()


def links_text(user_id: int) -> str:
    rows = get_links()
    if not rows:
        return t(user_id, "staff_links_empty")
    return t(user_id, "staff_links_title") + "\n" + "\n".join(f"{i}. {t} — {u}" for i, (_, t, u) in enumerate(rows, 1))


def rate_check(ud: dict, msg) -> str:
    gid = msg.media_group_id
    if gid is not None and ud.get("group_id") == gid:
        return "next" if ud["group_ok"] else "drop"
    now = time.time()
    times = [t for t in ud.get("times", []) if now - t < WINDOW_SECONDS]
    ok = len(times) < MAX_MESSAGES
    if ok:
        times.append(now)
    ud.update(times=times, group_id=gid, group_ok=ok)
    return "ok" if ok else "limited"


def user_lang(user_id: int) -> str:
    row = db.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return row[0] if row and row[0] in STR else "fa"


def set_lang(user_id: int, lang: str) -> None:
    db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
    db.execute("UPDATE users SET lang = ? WHERE user_id = ?", (lang, user_id))
    db.commit()


def t(user_id: int, key: str, **kw) -> str:
    s = STR[user_lang(user_id)][key]
    return s.format(**kw) if kw else s


def welcome_text(user_id: int) -> str:
    row = db.execute("SELECT value FROM settings WHERE key = 'welcome'").fetchone()
    if row:
        return row[0]
    return t(user_id, "welcome_default")


def req_channel_list() -> list:
    out = []
    for part in get_setting("req_channels").split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def all_channels() -> list:
    out = []
    if CHANNEL:
        out.append(CHANNEL)
    for ch in req_channel_list():
        if ch not in out:
            out.append(ch)
    return out


def channel_link(ch: str) -> str:
    if ch.startswith("@"):
        return f"https://t.me/{ch[1:]}"
    return ""


# Membership cache: at most 3 s, only to absorb parallel bursts. Parham's
# rule: leaving the channel must lock the user out on the very next tap —
# a 5-min positive cache let leavers keep using the bot. («عضو شدم»
# bypasses with fresh=True.) Key includes the channel list so panel
# changes to req_channels invalidate naturally.
_MEMBER_TTL_OK = 3
_MEMBER_TTL_MISSING = 3
_MEMBER_TTL_ERROR = 3


async def missing_channels(context: ContextTypes.DEFAULT_TYPE, user_id: int,
                           fresh: bool = False) -> list:
    channels = all_channels()
    if not channels:
        return []
    cache = context.bot_data.setdefault("member_cache", {})
    key = (user_id, tuple(channels))
    now = time.time()
    if not fresh:
        hit = cache.get(key)
        if hit and now - hit[0] < hit[2]:
            return list(hit[1])
    missing = []
    had_error = False
    for ch in channels:
        m = None
        # Network blips (httpx.ConnectError & friends, wrapped by PTB as
        # NetworkError) are transient: retry a couple of times before
        # failing open, and NEVER send the "make the bot admin" owner
        # warning for them — that warning is only for real Telegram-side
        # refusals (chat not found / bot not admin). 2026-12-14 18:57 a
        # single ConnectError sent that misleading warning to both owners
        # while the bot WAS admin in @noidPlay.
        for attempt in range(3):
            try:
                m = await context.bot.get_chat_member(ch, user_id)
                break
            except (BadRequest, Forbidden) as e:
                # NOTE: BadRequest subclasses NetworkError in PTB, so this
                # refusal branch must come before the network-retry branch.
                had_error = True
                logging.error("membership check failed for %s: %s: %s",
                              ch, type(e).__name__, e)
                wkey = f"warned:{ch}"
                if time.time() - context.bot_data.get(wkey, 0) > 3600:
                    context.bot_data[wkey] = time.time()
                    for oid in OWNER_IDS_ORDERED:
                        try:
                            await context.bot.send_message(
                                oid,
                                t(oid, "staff_channel_warn", ch=ch),
                            )
                        except TelegramError:
                            pass
                break
            except (NetworkError, RetryAfter) as e:
                if attempt < 2:
                    wait = min(getattr(e, "retry_after", 0) or 0, 3)
                    await asyncio.sleep(wait or 0.6 * (attempt + 1))
                    continue
                had_error = True
                logging.error("membership check network-failed for %s: %s: %s",
                              ch, type(e).__name__, e)
            except TelegramError as e:
                had_error = True
                logging.error("membership check failed for %s: %s: %s",
                              ch, type(e).__name__, e)
                wkey = f"warned:{ch}"
                if time.time() - context.bot_data.get(wkey, 0) > 3600:
                    context.bot_data[wkey] = time.time()
                    for oid in OWNER_IDS_ORDERED:
                        try:
                            await context.bot.send_message(
                                oid,
                                t(oid, "staff_channel_warn", ch=ch),
                            )
                        except TelegramError:
                            pass
                break
        if m is None:
            continue
        context.bot_data.pop(f"warned:{ch}", None)
        if m.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR,
                        ChatMemberStatus.OWNER):
            continue
        if m.status == ChatMemberStatus.RESTRICTED and getattr(m, "is_member", False):
            continue
        missing.append(ch)
    ttl = (_MEMBER_TTL_ERROR if had_error else
           _MEMBER_TTL_MISSING if missing else _MEMBER_TTL_OK)
    cache[key] = (now, tuple(missing), ttl)
    return missing


async def is_member(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    return not await missing_channels(context, user_id)


def join_markup(missing: list, user_id: int) -> InlineKeyboardMarkup:
    rows = []
    for ch in missing:
        url = channel_link(ch)
        if ch == CHANNEL and get_setting("channel"):
            url = get_setting("channel")
        if url:
            if ch == CHANNEL:
                label = t(user_id, "join_btn")
            else:
                label = t(user_id, "join_btn_named", name=ch)
            rows.append([InlineKeyboardButton(label, url=url)])
    rows.append([InlineKeyboardButton(t(user_id, "join_done_btn"), callback_data="check_join")])
    return InlineKeyboardMarkup(rows)


async def check_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    missing = await missing_channels(context, uid, fresh=True)
    if not missing:
        await q.answer()
        context.user_data.pop("join_prompt_ts", None)
        touch_user(q.from_user)
        await context.bot.send_message(uid, t(uid, "join_ok"),
                                       reply_markup=main_menu(uid))
        kb = noir_inline_markup()
        if kb:
            await context.bot.send_message(uid, "🌌 NOIR Mini App 👇",
                                           reply_markup=kb)
    else:
        await q.answer(t(uid, "join_notyet"), show_alert=True)
        try:
            await q.edit_message_reply_markup(join_markup(missing, uid))
        except BadRequest:
            pass


async def _join_prompt(context: ContextTypes.DEFAULT_TYPE, user, missing: list,
                       chat_id: int):
    """Join prompt, throttled so mashing buttons doesn't spam the chat."""
    now = time.time()
    if now - context.user_data.get("join_prompt_ts", 0) < 5:
        return
    context.user_data["join_prompt_ts"] = now
    try:
        await context.bot.send_message(chat_id, t(user.id, "join_text"),
                                       reply_markup=join_markup(missing, user.id))
    except TelegramError:
        pass


async def join_gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Forced channel membership (عضویت اجباری), enforced on EVERYTHING.

    Runs in handler group -5, before mirror/flood/menu/command handlers:
    a non-member's private updates (commands incl. /start, reply-menu
    buttons, plain messages, callbacks) get ONLY the join prompt and are
    stopped here — no main menu, no Mini App button, no feature access.
    Staff (owners + admins) are exempt. The «✅ عضو شدم» callback passes
    through to check_join. Inline queries get an empty answer with a
    join switch_pm prompt. Group/inline game buttons are not private
    chat and pass through untouched. Blocked attempts never reach the
    owner mirror (group -4), so they can't flood it.
    """
    user = update.effective_user
    if user is None or user.is_bot or is_staff(user.id):
        return
    if not all_channels():
        return
    if update.inline_query is not None:
        if await missing_channels(context, user.id):
            try:
                await update.inline_query.answer(
                    [], cache_time=0, is_personal=True,
                    switch_pm_text=t(user.id, "join_inline_pm"),
                    switch_pm_parameter="join")
            except TelegramError:
                pass
            raise ApplicationHandlerStop
        return
    if update.poll_answer is not None:
        if await missing_channels(context, user.id):
            raise ApplicationHandlerStop
        return
    q = update.callback_query
    if q is not None:
        if (q.data or "") == "check_join":
            return
        msg = q.message
        if msg is None or msg.chat.type != "private":
            return
        missing = await missing_channels(context, user.id)
        if not missing:
            return
        try:
            await q.answer(t(user.id, "join_notyet"), show_alert=True)
        except TelegramError:
            pass
        await _join_prompt(context, user, missing, msg.chat_id)
        raise ApplicationHandlerStop
    msg = update.message or update.edited_message
    if msg is None or msg.chat.type != "private":
        return
    missing = await missing_channels(context, user.id)
    if not missing:
        return
    touch_user(user)
    await _join_prompt(context, user, missing, msg.chat_id)
    raise ApplicationHandlerStop


async def cat_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    key = q.data.split(":", 1)[1]
    context.user_data["category"] = key if key in CATS else None
    await q.answer()
    try:
        await q.edit_message_text(t(q.from_user.id, "cat_go"))
    except BadRequest:
        pass


def main_menu(user_id: int = 0) -> ReplyKeyboardMarkup:
    lang = user_lang(user_id) if user_id else "fa"
    s = STR[lang]
    keyboard = [
        [s["btn_send"]], [s["btn_channel"], s["btn_playlist"]],
        [s["btn_games"], s["btn_links"]], [s["btn_about"], s["btn_level"]],
        [s["btn_download"]], [s["btn_translate"]], [s["btn_lang"]],
    ]
    # The Mini App button appears only after NOIR_WEBAPP_URL is configured.
    if NOIR_WEBAPP_URL.startswith("https://"):
        keyboard.insert(0, [KeyboardButton("🌌 NOIR Mini App", web_app=WebAppInfo(url=NOIR_WEBAPP_URL))])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True, is_persistent=False)


def noir_inline_markup() -> InlineKeyboardMarkup | None:
    # Inline Web App buttons reliably carry initData; the reply-keyboard
    # button alone left some clients in guest mode.
    if NOIR_WEBAPP_URL.startswith("https://"):
        return InlineKeyboardMarkup([[InlineKeyboardButton(
            "🌌 NOIR Mini App", web_app=WebAppInfo(url=NOIR_WEBAPP_URL))]])
    return None


def url_markup(pairs) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(tx, url=u)] for tx, u in pairs])


def games_markup(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(user_id, "game_ttt"), switch_inline_query="xo")],
        [InlineKeyboardButton(t(user_id, "game_rps"), callback_data="g:rps"),
         InlineKeyboardButton(t(user_id, "game_guess"), callback_data="g:guess")],
        [InlineKeyboardButton(t(user_id, "game_quiz"), callback_data="g:quiz"),
         InlineKeyboardButton(t(user_id, "game_hangman"), callback_data="g:hangman")],
        [InlineKeyboardButton(t(user_id, "game_td"), callback_data="g:td"),
         InlineKeyboardButton(t(user_id, "game_hokm"), callback_data="g:hokm")],
        [InlineKeyboardButton(t(user_id, "game_hokm_online"), switch_inline_query="hokm")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("waiting_for_download_url", None)
    context.user_data.pop("waiting_for_translation", None)
    context.user_data.pop("translation_source", None)
    context.user_data.pop("translation_target", None)
    user = update.effective_user
    if user.id in OWNER_IDS:
        await update.message.reply_text(t(user.id, "owner_help"), reply_markup=main_menu(user.id))
        kb = noir_inline_markup()
        if kb:
            await update.message.reply_text("🌌 NOIR Mini App 👇", reply_markup=kb)
        return
    touch_user(user)
    photo = get_setting("welcome_photo")
    kb = main_menu(user.id)
    if photo:
        rows = []
        if get_setting("channel"):
            rows.append([InlineKeyboardButton(t(user.id, "start_channel_btn"), url=get_setting("channel"))])
        try:
            await update.message.reply_photo(
                photo, caption=welcome_text(user.id), reply_markup=kb)
            if rows:
                await update.message.reply_text("👇", reply_markup=InlineKeyboardMarkup(rows))
        except TelegramError as e:
            logging.warning("welcome photo failed: %s", e)
            await update.message.reply_text(welcome_text(user.id), reply_markup=kb)
    else:
        await update.message.reply_text(welcome_text(user.id), reply_markup=kb)
    kb = noir_inline_markup()
    if kb:
        await update.message.reply_text("🌌 NOIR Mini App 👇", reply_markup=kb)
    # Non-members never reach start(): join_gate (group -5) stops them
    # with only the join prompt — no welcome, no menu, no Mini App.


# Multilingual translation: MyMemory public API (no API key required).
TRANSLATE_LANGUAGES = {
    "fa": "فارسی", "en": "English", "ar": "العربية", "tr": "Türkçe",
    "de": "Deutsch", "fr": "Français", "es": "Español", "ru": "Русский",
    "it": "Italiano", "pt": "Português", "zh": "中文", "ja": "日本語",
    "ko": "한국어", "hi": "हिन्दी", "nl": "Nederlands", "ur": "اردو",
}


def translator_keyboard(prefix: str) -> InlineKeyboardMarkup:
    rows = []
    items = list(TRANSLATE_LANGUAGES.items())
    for i in range(0, len(items), 2):
        row = [InlineKeyboardButton(name, callback_data=f"{prefix}:{code}")
               for code, name in items[i:i + 2]]
        rows.append(row)
    return InlineKeyboardMarkup(rows)


async def translate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("waiting_for_translation", None)
    context.user_data.pop("translation_source", None)
    context.user_data.pop("translation_target", None)
    await update.effective_message.reply_text(
        t(update.effective_user.id, "tr_choose_source"),
        reply_markup=translator_keyboard("trsrc"),
    )


async def translation_language_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ""
    prefix, _, code = data.partition(":")
    if code not in TRANSLATE_LANGUAGES:
        await q.answer(t(q.from_user.id, "tr_invalid_lang"), show_alert=True)
        return
    if prefix == "trdst":
        source = context.user_data.get("translation_source")
        if source and source == code:
            await q.answer(t(q.from_user.id, "tr_same_lang"), show_alert=True)
            return
    await q.answer()
    if prefix == "trsrc":
        context.user_data["translation_source"] = code
        await q.edit_message_text(
            t(q.from_user.id, "tr_choose_target"),
            reply_markup=translator_keyboard("trdst"),
        )
    elif prefix == "trdst":
        source = context.user_data.get("translation_source")
        if not source:
            await q.edit_message_text(t(q.from_user.id, "tr_restarted"))
            return
        context.user_data["translation_target"] = code
        context.user_data["waiting_for_translation"] = True
        await q.edit_message_text(
            t(q.from_user.id, "tr_ready", src=TRANSLATE_LANGUAGES[source], dst=TRANSLATE_LANGUAGES[code])
        )


async def translate_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_for_translation"):
        return
    msg = update.effective_message
    if not msg or not msg.text:
        await msg.reply_text(t(update.effective_user.id, "tr_send_text"))
        raise ApplicationHandlerStop
    text_to_translate = msg.text.strip()
    if not text_to_translate:
        await msg.reply_text(t(update.effective_user.id, "tr_empty"))
        raise ApplicationHandlerStop
    if len(text_to_translate) > 4500:
        await msg.reply_text(t(update.effective_user.id, "tr_too_long"))
        raise ApplicationHandlerStop

    source = context.user_data.get("translation_source")
    target = context.user_data.get("translation_target")
    if source not in TRANSLATE_LANGUAGES or target not in TRANSLATE_LANGUAGES:
        await msg.reply_text(t(update.effective_user.id, "tr_bad_setup"))
        raise ApplicationHandlerStop

    if not is_staff(update.effective_user.id):
        _ud = context.user_data
        _now = time.time()
        if _now - _ud.get("tr_last", 0) < 5:
            await msg.reply_text(t(update.effective_user.id, "tr_cooldown"))
            raise ApplicationHandlerStop
        _hour = int(_now // 3600)
        if _ud.get("tr_hour") != _hour:
            _ud["tr_hour"], _ud["tr_count"] = _hour, 0
        if _ud["tr_count"] >= 60:
            await msg.reply_text(t(update.effective_user.id, "tr_hourly_cap"))
            raise ApplicationHandlerStop
        _ud["tr_last"] = _now
        _ud["tr_count"] += 1
    status = await msg.reply_text(t(update.effective_user.id, "tr_working"))
    try:
        result = None
        try:
            result = await _translate_llm(text_to_translate, source, target)
        except Exception:
            result = None
        if not result or not result.strip():
            try:
                result = await asyncio.to_thread(
                    _translate_local, text_to_translate, source, target)
            except Exception:
                result = None
        if not result or not result.strip():
            translated_parts = []
            # MyMemory limits query length; split long text into manageable chunks.
            chunks = [text_to_translate[i:i + 450] for i in range(0, len(text_to_translate), 450)]
            async with httpx.AsyncClient(timeout=25, follow_redirects=True, verify=_httpx_verify()) as client:
                for chunk in chunks:
                    response = await client.get(
                        "https://api.mymemory.translated.net/get",
                        # "de" = registered email: raises the shared-IP quota
                        # from 5k to 50k chars/day (anonymous quota is burned
                        # daily by this VM's shared egress IP).
                        params={"q": chunk, "langpair": f"{source}|{target}",
                                "de": "parham.mehrabi1387@gmail.com"},
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if int(payload.get("responseStatus", 0)) != 200:
                        raise RuntimeError(payload.get("responseDetails") or "Translation service unavailable")
                    translated = payload.get("responseData", {}).get("translatedText", "")
                    if not translated:
                        raise RuntimeError("Empty translation response")
                    translated_parts.append(html.unescape(translated))
            result = "".join(translated_parts)
        output = t(update.effective_user.id, "tr_result", src=TRANSLATE_LANGUAGES[source], dst=TRANSLATE_LANGUAGES[target], result=result)
        first, rest = output[:4000], output[4000:]
        await status.edit_text(first)
        while rest:
            await msg.reply_text(rest[:4000])
            rest = rest[4000:]
    except Exception as exc:
        logging.warning("translation failed: %s", exc)
        await status.edit_text(t(update.effective_user.id, "tr_failed"))
    raise ApplicationHandlerStop


DOWNLOAD_MAX_BYTES = 49 * 1024 * 1024
DOWNLOAD_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "youtube-nocookie.com", "www.youtube-nocookie.com",
    "instagram.com", "www.instagram.com",
    "soundcloud.com", "www.soundcloud.com", "m.soundcloud.com",
}
SPOTIFY_HOSTS = {"open.spotify.com", "www.open.spotify.com"}


def _safe_https_url(value: str, hosts: set[str]) -> bool:
    try:
        parsed = urlparse(value.strip())
        host = (parsed.hostname or "").lower()
        return (parsed.scheme in ("http", "https") and host in hosts
                and not parsed.username and not parsed.password
                and parsed.port in (None, 80, 443))
    except Exception:
        return False


def valid_download_url(value: str) -> bool:
    return _safe_https_url(value, DOWNLOAD_HOSTS)


def valid_spotify_url(value: str) -> bool:
    return _safe_https_url(value, SPOTIFY_HOSTS)


async def spotify_track_info(url: str, user_id: int):
    """Fetch public Spotify oEmbed metadata; never downloads audio."""
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, verify=_httpx_verify()) as client:
        response = await client.get("https://open.spotify.com/oembed", params={"url": url})
        response.raise_for_status()
        data = response.json()
    title = html.unescape(str(data.get("title") or t(user_id, "dl_spotify_content")))
    return title


DL_WORKER_SOCK = os.getenv("DL_WORKER_SOCK", "/tmp/dl-worker.sock")


def _dl_worker_call(kind: str, url: str) -> str:
    """Ask the isolated anon-dl-worker service to download `url`.

    yt_dlp (which parses attacker-supplied URLs and media) runs in that
    separate process, whose mount namespace cannot read this bot's code,
    .env token or database. Error texts are mirrored back unchanged so the
    caller's user-facing error mapping keeps working."""
    import socket as _socket
    req = json.dumps({"kind": kind, "url": url}).encode() + b"\n"
    try:
        with _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM) as s:
            s.settimeout(600)
            s.connect(DL_WORKER_SOCK)
            s.sendall(req)
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
    except Exception as exc:
        raise RuntimeError(f"yt-dlp worker unavailable: {exc}") from exc
    try:
        resp = json.loads(buf.decode("utf-8").strip())
    except Exception as exc:
        raise RuntimeError(f"yt-dlp worker bad reply: {exc}") from exc
    if resp.get("ok"):
        return resp["path"]
    raise RuntimeError(resp.get("error") or "yt-dlp worker failed")


def download_soundcloud_sync(url: str, folder: str) -> str:
    """Download only SoundCloud's creator-enabled original download format
    (executed by the isolated download worker; `folder` is kept for
    signature compatibility and no longer used here)."""
    return _dl_worker_call("soundcloud", url)


def download_media_sync(url: str, folder: str) -> str:
    """Download via the isolated download worker (`folder` unused here)."""
    return _dl_worker_call("media", url)


async def download_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["waiting_for_download_url"] = True
    await update.message.reply_text(t(update.effective_user.id, "dl_prompt"))


async def download_link_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("waiting_for_download_url"):
        return
    msg = update.effective_message
    url = (msg.text or "").strip()
    context.user_data["waiting_for_download_url"] = False
    if valid_spotify_url(url):
        try:
            title = await spotify_track_info(url, update.effective_user.id)
            await msg.reply_text(
                t(update.effective_user.id, "dl_spotify_reply", title=title),
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=url_markup([(t(update.effective_user.id, "dl_open_spotify"), url)]),
                disable_web_page_preview=True,
            )
        except Exception as exc:
            logging.warning("spotify metadata failed: %s", exc)
            await msg.reply_text(t(update.effective_user.id, "dl_spotify_failed"),
                                 reply_markup=url_markup([(t(update.effective_user.id, "dl_open_spotify"), url)]))
        raise ApplicationHandlerStop
    if not valid_download_url(url):
        await msg.reply_text(t(update.effective_user.id, "dl_invalid_link"))
        raise ApplicationHandlerStop
    _sem = context.application.bot_data.setdefault("dl_sem", asyncio.Semaphore(2))
    if not is_staff(update.effective_user.id):
        _ud = context.user_data
        _now = time.time()
        if _now - _ud.get("dl_last", 0) < 30:
            await msg.reply_text(t(update.effective_user.id, "dl_cooldown"))
            raise ApplicationHandlerStop
        _day = datetime.now(TEHRAN).strftime("%Y-%m-%d")
        if _ud.get("dl_day") != _day:
            _ud["dl_day"], _ud["dl_count"] = _day, 0
        if _ud["dl_count"] >= 20:
            await msg.reply_text(t(update.effective_user.id, "dl_daily_cap"))
            raise ApplicationHandlerStop
        if getattr(_sem, "_value", 1) <= 0:
            await msg.reply_text(t(update.effective_user.id, "dl_busy"))
            raise ApplicationHandlerStop
        _ud["dl_last"] = _now
        _ud["dl_count"] += 1
    status = await msg.reply_text(t(update.effective_user.id, "dl_working"))
    try:
        async with _sem:
            with tempfile.TemporaryDirectory(prefix="bot_download_") as folder:
                parsed_host = (urlparse(url).hostname or "").lower()
                if parsed_host in {"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}:
                    media = await asyncio.to_thread(download_soundcloud_sync, url, folder)
                else:
                    media = await asyncio.to_thread(download_media_sync, url, folder)
                caption = t(update.effective_user.id, "dl_caption")
                with open(media, "rb") as stream:
                    if media.lower().endswith(".mp4"):
                        await context.bot.send_video(
                            chat_id=msg.chat_id, video=stream, caption=caption,
                            read_timeout=120, write_timeout=120, connect_timeout=30,
                        )
                    else:
                        await context.bot.send_document(
                            chat_id=msg.chat_id, document=stream, caption=caption,
                            read_timeout=120, write_timeout=120, connect_timeout=30,
                        )
            await status.delete()
    except Exception as exc:
        logging.warning("download failed: %s", exc)
        error = str(exc)
        if "yt-dlp" in error:
            note = t(update.effective_user.id, "dl_err_ytdlp")
        elif "حجم فایل" in error:
            note = t(update.effective_user.id, "dl_err_too_big")
        elif "دانلود مستقیم" in error:
            note = t(update.effective_user.id, "dl_err_sc")
        else:
            note = t(update.effective_user.id, "dl_err_generic")
        await status.edit_text("❌ " + note)
    raise ApplicationHandlerStop


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(t(update.effective_user.id, "owner_help"))


async def level_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in OWNER_IDS:
        touch_user(user)
    await update.message.reply_text(level_text(user.id))


def level_text(user_id: int) -> str:
    xp = get_xp(user_id)
    cur, nxt = level_info(xp)
    title = cur[1] if user_lang(user_id) == "fa" else cur[2]
    if nxt is None:
        return t(user_id, "level_text_max", title=title, xp=xp)
    return t(user_id, "level_text", title=title, xp=xp, left=nxt[0] - xp)


# ---------------- anti-flood shield ----------------
# Every update passes here first (handler group -3). A normal user sends a
# handful of updates per minute; a flooder sends hundreds. Excess updates are
# dropped silently; repeat offenders are auto-blocked for an hour.
from collections import deque as _deque

_FLOOD_WINDOW = 20.0
_FLOOD_MAX = 40
_FLOOD_MUTE = 60.0
_FLOOD_STRIKE_WINDOW = 3600.0
_FLOOD_STRIKES = 3
_FLOOD_BLOCK_SECS = 3600
_flood_hits = {}
_flood_strikes = {}
_flood_muted = {}
_GLOBAL_WINDOW = 60.0
_GLOBAL_MAX = 900
_global_hits = _deque()
_global_warned = 0.0


def _global_check(now):
    while _global_hits and now - _global_hits[0] > _GLOBAL_WINDOW:
        _global_hits.popleft()
    _global_hits.append(now)
    return len(_global_hits) <= _GLOBAL_MAX


def _flood_check(uid, now):
    if now < _flood_muted.get(uid, 0.0):
        return False
    dq = _flood_hits.get(uid)
    if dq is None:
        dq = _flood_hits[uid] = _deque()
    while dq and now - dq[0] > _FLOOD_WINDOW:
        dq.popleft()
    dq.append(now)
    if len(dq) <= _FLOOD_MAX:
        return True
    dq.clear()
    _flood_muted[uid] = now + _FLOOD_MUTE
    st = _flood_strikes.get(uid)
    if st is None:
        st = _flood_strikes[uid] = _deque()
    while st and now - st[0] > _FLOOD_STRIKE_WINDOW:
        st.popleft()
    st.append(now)
    if len(st) >= _FLOOD_STRIKES:
        st.clear()
        block_user(uid, _FLOOD_BLOCK_SECS)
        logging.warning("flood shield: auto-blocked user %s for %ss",
                        uid, _FLOOD_BLOCK_SECS)
    return False


_CB_LABELS = {
    "pnl": "پنل مدیریت", "cat": "دسته‌ی پیام ناشناس", "qa": "پاسخ سریع",
    "g": "بازی‌های بات", "rps": "سنگ‌کاغذقیچی", "guess": "بازی حدس",
    "hm": "بازی جلاد", "td": "حقیقت یا جرئت", "hk": "حکم", "mp": "حکم چندنفره",
    "m": "منچ", "t": "دوز", "bc": "ارسال همگانی", "sb": "پنل ارسال",
    "trsrc": "مترجم (زبان مبدأ)", "trdst": "مترجم (زبان مقصد)",
    "check_join": "چک عضویت کانال",
}


def _mirror_describe(update: Update):
    """(action, detail) for a bot update, or None to skip mirroring it."""
    user = update.effective_user
    if update.callback_query is not None:
        data = update.callback_query.data or ""
        prefix = data.split(":", 1)[0]
        label = _CB_LABELS.get(prefix, prefix or "دکمه")
        return f"دکمه زد: {label}", data
    if update.inline_query is not None:
        return "اینلاین سرچ زد", update.inline_query.query or ""
    if update.poll_answer is not None:
        return "به نظرسنجی جواب داد", str(update.poll_answer.option_ids)
    msg = update.message
    if msg is None:
        return None
    # Staff replies to anon messages already get the rich owner report
    # (report_owner_reply) — don't double-report them in the mirror.
    if (is_staff(user.id) and msg.reply_to_message is not None
            and find_user(msg.reply_to_message.message_id) is not None):
        return None
    if msg.text and msg.text.startswith("/"):
        return "دستور زد", msg.text.split()[0] + (
            " " + mirror.trunc(msg.text.split(None, 1)[1], 80)
            if len(msg.text.split(None, 1)) > 1 else "")
    kinds = [(msg.photo, "عکس فرستاد"), (msg.video, "ویدیو فرستاد"),
             (msg.voice, "ویس فرستاد"), (msg.audio, "فایل صوتی فرستاد"),
             (msg.document, "فایل فرستاد"), (msg.sticker, "استیکر فرستاد"),
             (msg.animation, "گیف فرستاد"), (msg.video_note, "ویدیومسیج فرستاد"),
             (msg.location, "لوکیشن فرستاد"), (msg.contact, "مخاطب فرستاد"),
             (msg.poll, "نظرسنجی ساخت")]
    for present, label in kinds:
        if present:
            detail = msg.caption or ""
            if msg.document and msg.document.file_name:
                detail = (msg.document.file_name + " " + detail).strip()
            if msg.sticker and msg.sticker.emoji:
                detail = msg.sticker.emoji
            return label, detail
    if msg.text:
        if msg.text in ALL_MENU_LABELS:
            return "دکمه‌ی منو زد", msg.text
        return "پیام فرستاد", msg.text
    return "پیام فرستاد", ""


async def mirror_guard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Owner mirror tap: observe every update, never block handling."""
    try:
        user = update.effective_user
        if user is None or user.is_bot or user.id == PARHAM_ID:
            return
        described = _mirror_describe(update)
        if described:
            action, detail = described
            mirror.emit(user.id, user.full_name, user.username, action, detail)
    except Exception:
        logging.exception("owner mirror failed")


async def mirror_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """ /mirror on|off — Parham only; persisted in settings. """
    if update.effective_user.id != PARHAM_ID:
        return
    arg = (context.args[0].lower() if context.args else "")
    if arg in ("on", "off"):
        mirror.set_enabled(arg == "on")
        await update.message.reply_text(
            "🪞 میرور روشن شد — هر کاری هر کسی توی ربات و مینی‌اپ بکنه برات میاد."
            if arg == "on" else "🪞 میرور خاموش شد.")
    else:
        state = "روشنه ✅" if mirror.enabled() else "خاموشه ⛔"
        await update.message.reply_text(
            f"🪞 میرور الان {state}\nبرای تغییر: /mirror on یا /mirror off")


async def flood_guard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global _global_warned
    user = update.effective_user
    if user is None or user.is_bot:
        return
    uid = user.id
    if is_staff(uid):
        return
    if is_blocked(uid):
        if update.callback_query is not None:
            try:
                await update.callback_query.answer(t(uid, "blocked_notice"), show_alert=True)
            except Exception:
                pass
        elif update.message is not None:
            if time.time() - context.user_data.get("block_note_ts", 0) > 3600:
                context.user_data["block_note_ts"] = time.time()
                try:
                    await update.message.reply_text(t(uid, "blocked_notice"))
                except Exception:
                    pass
        raise ApplicationHandlerStop
    if not _global_check(time.time()):
        if time.time() - _global_warned > 60:
            _global_warned = time.time()
            logging.warning("flood shield: global ceiling hit; shedding non-staff load")
        raise ApplicationHandlerStop
    if not _flood_check(uid, time.time()):
        raise ApplicationHandlerStop

async def menu_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user, text = update.message, update.effective_user, update.message.text
    if user.id not in OWNER_IDS:
        touch_user(user)
    uid = user.id

    def is_btn(key):
        return text in (STR["fa"][key], STR["en"][key])

    if is_btn("btn_translate"):
        context.user_data.pop("waiting_for_translation", None)
        context.user_data.pop("translation_source", None)
        context.user_data.pop("translation_target", None)
        await msg.reply_text(t(uid, "tr_choose_source"), reply_markup=translator_keyboard("trsrc"))
    elif is_btn("btn_download"):
        context.user_data["waiting_for_download_url"] = True
        await msg.reply_text(t(uid, "dl_prompt_menu"))
    elif is_btn("btn_lang"):
        new = "en" if user_lang(uid) == "fa" else "fa"
        set_lang(uid, new)
        note = t(uid, "lang_set_note")
        await msg.reply_text(note, reply_markup=main_menu(uid))
    elif is_btn("btn_send"):
        rows = [[InlineKeyboardButton(t(uid, "cat_" + k), callback_data=f"cat:{k}")] for k in CATS]
        rows.append([InlineKeyboardButton(t(uid, "cat_none"), callback_data="cat:none")])
        await msg.reply_text(t(uid, "cat_ask"), reply_markup=InlineKeyboardMarkup(rows))
    elif is_btn("btn_channel"):
        url = get_setting("channel")
        if url:
            await msg.reply_text(t(uid, "channel_title"),
                                 reply_markup=url_markup([(t(uid, "channel_btn"), url)]))
        else:
            await msg.reply_text(t(uid, "channel_unset"))
    elif is_btn("btn_playlist"):
        url = get_setting("playlist")
        if url:
            await msg.reply_text(t(uid, "playlist_title"),
                                 reply_markup=url_markup([(t(uid, "playlist_btn"), url)]))
        else:
            await msg.reply_text(t(uid, "playlist_unset"))
    elif is_btn("btn_links"):
        rows = get_links()
        if rows:
            await msg.reply_text(t(uid, "links_title"),
                                 reply_markup=url_markup([(tt, u) for _, tt, u in rows]))
        else:
            await msg.reply_text(t(uid, "links_empty"))
    elif is_btn("btn_about"):
        await msg.reply_text(get_setting("about"))
    elif is_btn("btn_level"):
        await msg.reply_text(level_text(uid))
    elif is_btn("btn_games"):
        await msg.reply_text(t(uid, "games_ask"), reply_markup=games_markup(uid))


TD_TRUTH = {
    "fa": [
        "بزرگ‌ترین ترسی که داری چیه؟",
        "آخرین دروغی که گفتی چی بود؟",
        "خجالت‌آورترین اتفاقی که برات افتاده چیه؟",
        "یه عادت عجیب داری که کسی ازش خبر نداره؟",
        "اگه می‌تونستی یه چیز تو خودت رو عوض کنی، چی بود؟",
        "آخرین باری که گریه کردی کی بود و چرا؟",
        "از چه کاری تو زندگیت پشیمونی؟",
        "یه راز کوچیک بگو که تا حالا به کسی نگفتی.",
        "اگه یه روز نامرئی بودی، اولین کارت چی بود؟",
        "از کدوم یکی از دوستات بیشتر از بقیه خوشت میاد و چرا؟",
        "عجیب‌ترین خوابی که دیدی چی بود؟",
        "آخرین چیزی که تو گوشیت سرچ کردی چی بود؟",
        "چه استعداد پنهونی داری؟",
        "بدترین هدیه‌ای که گرفتی چی بود؟",
        "اگه فردا ثروتمند بشی، اولین خرجت چیه؟",
        "کدوم آهنگ رو دوست داری ولی جلوی بقیه اعتراف نمی‌کنی؟",
        "یه کار دیوونه‌وار که دلت می‌خواد یه بار انجام بدی چیه؟",
        "از کدوم رفتار آدما بیشتر از همه بدت میاد؟",
        "بهترین خاطره‌ی بچگیت چیه؟",
        "اگه فقط یه غذا رو تا آخر عمر می‌تونستی بخوری، چی بود؟",
        "بچگی‌هات بیشتر کجا بازی می‌کردی؟",
        "اولین خاطره‌ای که از بچگی یادته چیه؟",
        "بچه که بودی دوست داشتی وقتی بزرگ شدی چه‌کاره بشی؟",
        "محبوب‌ترین اسباب‌بازی بچگیت چی بود؟",
        "بچگی‌هات بیشتر شیطون بودی یا آروم؟",
        "یادته اولین باری که تنها رفتی بیرون کجا بود؟",
        "بچه که بودی از چی بیشتر از همه می‌ترسیدی؟",
        "اولین دوست صمیمیت کی بود و هنوز باهاش در ارتباطی؟",
        "بچگی‌هات چه برنامه تلویزیونی رو خیلی دوست داشتی؟",
        "بدترین خرابکاری بچگیت چی بود که هنوزم یادته؟",
        "بچه که بودی چه خوراکی‌ای رو بیشتر از همه دوست داشتی؟",
        "اولین باری که دوچرخه سوار شدی رو یادته؟ چطور بود؟",
        "بچگی‌هات دوست داشتی اسم خودت یه چیز دیگه باشه؟",
        "بهترین هدیه‌ای که توی بچگی گرفتی چی بود؟",
        "بچه که بودی کدوم شخصیت کارتونی رو بیشتر دوست داشتی؟",
        "اولین بار که رفتی سینما چه فیلمی بود؟",
        "بچگی‌هات از کدوم غذای مامان‌پز متنفر بودی؟",
        "اگه می‌تونستی برگردی به بچگی، اولین کاری که می‌کردی چی بود؟",
        "بچه که بودی چه شغلی رو مسخره و خنده‌دار می‌دونستی؟",
        "جالب‌ترین خوابی که توی بچگی دیدی چی بود؟",
        "اولین درسی که توی مدرسه عاشقش شدی چی بود؟",
        "بدترین نمره‌ای که گرفتی توی کدوم درس بود؟",
        "معلم موردعلاقه‌ات کی بود و چرا؟",
        "تا حالا سر کلاس خوابیدی؟ کی و کجا؟",
        "اولین روزی که رفتی مدرسه رو چطور گذروندی؟",
        "توی مدرسه بیشتر درس‌خون بودی یا اهل بازیگوشی؟",
        "خنده‌دارترین اتفاقی که سر کلاس افتاد چی بود؟",
        "تا حالا تقلب کردی؟ چطوری؟",
        "بهترین دوست دوران مدرسه‌ات کیه؟",
        "اگه می‌تونستی یه درس رو از برنامه مدرسه حذف کنی، کدوم بود؟",
        "توی دانشگاه یا مدرسه، سخت‌ترین امتحانت کدوم بود؟",
        "اولین ارائه یا کنفرانسی که دادی چطور بود؟",
        "تا حالا سر کلاس استاد یا معلم اشتباه صدات کرده؟",
        "محبوب‌ترین زنگ تفریحت رو چطور می‌گذروندی؟",
        "اگه استاد بودی، چه درسی رو تدریس می‌کردی؟",
        "بدترین عادتت موقع درس خوندن چیه؟",
        "توی مدرسه لقب داشتی؟ چی صدات می‌کردن؟",
        "اولین باری که خودت تنها پروژه یا تکلیفی رو انجام دادی کی بود؟",
        "اگه می‌تونستی برگردی به دوران مدرسه، چه چیزی رو عوض می‌کردی؟",
        "خاطره‌انگیزترین اردوی مدرسه‌ات کجا بود؟",
        "نزدیک‌ترین آدم توی خانوادت کیه؟",
        "بهترین نصیحتی که از پدر یا مادرت شنیدی چی بوده؟",
        "توی خانواده به چی معروف هستی؟",
        "آخرین باری که با یکی از اعضای خانواده خندیدی کی بود و سر چی؟",
        "کدوم عادت خانوادت رو خیلی دوست داری؟",
        "اگه می‌تونستی یه روز رو با خانوادت هرجا بگذرونی، کجا می‌رفتی؟",
        "بیشتر شبیه پدرتی یا مادرت؟ از نظر اخلاقی",
        "جالب‌ترین داستانی که بزرگترهای خانواده تعریف می‌کنن چیه؟",
        "توی خانواده کی بهتر از همه آشپزی می‌کنه؟",
        "آخرین باری که به یکی از اعضای خانواده گفتی دوستت دارم کی بود؟",
        "کدوم خاطره خانوادگی رو هیچ‌وقت فراموش نمی‌کنی؟",
        "اگه خانوادت یه تیم ورزشی بودن، تو چه پستی داشتی؟",
        "بچه که بودی با خواهر یا برادرت سر چی بیشتر دعوا می‌کردی؟",
        "بهترین تعطیلاتی که با خانواده رفتی کجا بود؟",
        "کدوم رسم خانوادگیتون رو دوست داری به آینده منتقل کنی؟",
        "اگه می‌تونستی یه خاطره رو با خانواده دوباره زندگی کنی، کدوم بود؟",
        "توی خانواده کی رو بیشتر از همه تحسین می‌کنی؟",
        "آخرین هدیه‌ای که به یکی از اعضای خانواده دادی چی بود؟",
        "کدوم جمله مامان یا بابات رو از حفظی و همیشه می‌گی؟",
        "اگه قرار بود برای خانوادت یه سورپرایز آماده کنی، چی بود؟",
        "بهترین دوستت رو با سه کلمه توصیف کن",
        "دوست خوب از نظر تو چه ویژگی‌هایی داره؟",
        "آخرین باری که به یه دوست کمک کردی کی بود؟",
        "توی گروه دوستات، تو چه نقشی داری؟ آدم خنده‌دار، شنونده یا برنامه‌ریز؟",
        "خنده‌دارترین خاطره‌ات با دوستات چیه؟",
        "اگه دوستت ناراحت باشه، چطور خوشحالش می‌کنی؟",
        "تا حالا با بهترین دوستت قهر کردی؟ سر چی؟",
        "کدوم دوستت رو بیشتر از همه می‌شناسی؟",
        "اگه می‌تونستی با یه دوستت یه سفر بری، کی رو انتخاب می‌کردی و کجا؟",
        "بهترین سورپرایزی که از دوستات گرفتی چی بود؟",
        "توی دوستات کی از همه بهتر راز نگه می‌داره؟",
        "آخرین پیامی که به بهترین دوستت دادی چی بود؟",
        "اگه دوستت یه ابرقدرت داشت، دوست داشتی چی باشه؟",
        "کدوم خاطره با دوستات رو دوست داری دوباره تکرار بشه؟",
        "تا حالا به دوستت حسودی کردی؟ سر چی؟",
        "اولین دوستی که توی بزرگسالی پیدا کردی کی بود؟",
        "اگه قرار بود به دوستت یه لقب بامزه بدی، چی می‌دادی؟",
        "بهترین توصیه‌ای که از یه دوست گرفتی چی بوده؟",
        "توی جمع دوستات بیشتر حرف می‌زنی یا گوش می‌دی؟",
        "اگه دوستت قرار بود تو رو با یه جمله معرفی کنه، چی می‌گفت؟",
        "اولین کراشت کی بود؟ همکلاسی بود یا یه آدم معروف؟",
        "تا حالا به کسی علاقه داشتی و بهش نگفتی؟",
        "از نظر تو یه قرار عالی چطور باید باشه؟",
        "اولین چیزی که توی یه آدم توجهت رو جلب می‌کنه چیه؟",
        "تا حالا نامه یا پیام عاشقانه نوشتی؟",
        "به نظرت عشق در نگاه اول واقعیه؟",
        "کدوم آهنگ عاشقانه رو بیشتر دوست داری؟",
        "اگه کراشت الان بهت پیام بده، اولین چیزی که می‌گی چیه؟",
        "رمانتیک‌ترین فیلمی که دیدی چی بوده؟",
        "تا حالا برای خوشحال کردن کسی که دوستش داشتی چه کار خاصی کردی؟",
        "به نظرت بهترین سن برای عاشق شدن کیه؟",
        "کدوم ویژگی اخلاقی برات از ظاهر مهم‌تره؟",
        "تا حالا خواب کسی رو دیدی که دوستش داشتی؟",
        "اگه می‌تونستی یه شام رمانتیک هر جای دنیا داشته باشی، کجا بود؟",
        "اولین باری که قلبت برای یه نفر تند زد کی بود؟",
        "به نظرت دوست داشتن با عاشق شدن چه فرقی داره؟",
        "کدوم صحنه عاشقانه فیلم‌ها رو دوست داری واقعی تجربه کنی؟",
        "تا حالا از روی حسادت به کراشت چیزی گفتی که پشیمون بشی؟",
        "اگه قرار بود یه آهنگ رو به کراشت تقدیم کنی، کدوم بود؟",
        "از چی بیشتر از همه می‌ترسی؟",
        "تا حالا کابوس تکراری دیدی؟ چی بوده؟",
        "از ارتفاع می‌ترسی یا تاریکی؟",
        "بدترین ترس بچگیت که هنوزم یه کم داریش چیه؟",
        "اگه قرار بود با بزرگ‌ترین ترست روبه‌رو بشی، چطور آماده می‌شدی؟",
        "از سخنرانی جلوی جمع می‌ترسی؟",
        "ترسناک‌ترین فیلمی که دیدی چی بود؟",
        "تا حالا توی تاریکی تنها موندی و ترسیدی؟",
        "از کدوم حیوان یا حشره بیشتر بدت میاد؟",
        "اگه می‌تونستی یه ترس رو برای همیشه پاک کنی، کدوم بود؟",
        "آخرین باری که از چیزی ترسیدی و خندیدی به خودت کی بود؟",
        "از امتحان بیشتر می‌ترسی یا از نتیجه‌اش؟",
        "تا حالا از صدای رعد و برق جا خوردی؟",
        "به نظرت آدم‌های شجاع واقعاً نمی‌ترسن یا با ترس کنار میان؟",
        "اگه یه شب برق بره و تنها باشی، اولین کارت چیه؟",
        "بدترین عادت روزانه‌ات چیه؟",
        "اولین کاری که صبح‌ها بعد از بیدار شدن می‌کنی چیه؟",
        "آخرین کاری که قبل از خواب انجام می‌دی چیه؟",
        "روزی چند ساعت با گوشی هستی به نظر خودت؟",
        "کدوم عادتت رو دوست داری ترک کنی؟",
        "تا حالا رژیم گرفتی؟ چقدر دوام آوردی؟",
        "صبحانه موردعلاقه‌ات چیه؟",
        "روزی چند لیوان آب می‌خوری واقعاً؟",
        "کدوم کارت رو همیشه به تعویق می‌ندازی؟",
        "تا حالا شده یه روز کامل بدون گوشی بگذرونی؟",
        "عادت عجیبی داری که بقیه نمی‌دونن؟",
        "موقع تمرکز موسیقی گوش می‌دی یا سکوت رو ترجیح می‌دی؟",
        "چقدر طول می‌کشه آماده بشی برای بیرون رفتن؟",
        "تا حالا دیر رسیدی سر یه قرار مهم؟ چی شد؟",
        "کدوم ساعت از روز پرانرژی‌تری؟",
        "کدوم اپلیکیشن رو توی گوشیت بیشتر از همه باز می‌کنی؟",
        "آخرین عکسی که با گوشیت گرفتی چیه؟",
        "تا حالا پیام رو اشتباهی برای یه نفر دیگه فرستادی؟ چی بود؟",
        "کدوم شبکه اجتماعی رو بیشتر دوست داری و چرا؟",
        "تعداد تقریبی عکس‌های توی گالریت چنده؟",
        "آخرین چیزی که توی اینترنت سرچ کردی چی بود؟",
        "تا حالا یه پست گذاشتی و بعد پشیمون شدی و پاکش کردی؟",
        "کدوم ایموجی رو بیشتر از همه استفاده می‌کنی؟",
        "پس‌زمینه گوشیت الان چیه و چرا اون رو انتخاب کردی؟",
        "تا حالا برای کسی پیام صوتی طولانی فرستادی؟ چند دقیقه بود؟",
        "کدوم آهنگ الان توی پلی‌لیستت روی تکراریه؟",
        "اگه یه روز اینستاگرام و تلگرام قطع بشن، چطور وقتت رو می‌گذرونی؟",
        "آخرین ویدیوی خنده‌داری که دیدی درباره چی بود؟",
        "تا حالا توی گروهی عضو بودی که فقط خواننده باشی و هیچی نگی؟",
        "کدوم بازی موبایلی رو بیشتر از همه بازی کردی؟",
        "اگه می‌تونستی یه اپلیکیشن جدید بسازی، چی بود؟",
        "آخرین باری که گوشیت رو گم کردی یا فکر کردی گمش کردی کی بود؟",
        "کدوم نوتیفیکیشن رو همیشه فوری باز می‌کنی؟",
        "تا حالا اسم کسی رو توی مخاطبینت با لقب بامزه ذخیره کردی؟",
        "اولین چیزی که با پول خودت خریدی چی بود؟",
        "تا حالا پول پس‌انداز کردی برای یه چیز خاص؟ چی بود؟",
        "گرون‌ترین چیزی که خریدی و ارزشش رو داشت چی بود؟",
        "اگه الان هزار دلار داشتی، اول چی می‌خریدی؟",
        "بیشتر پولت رو خرج چی می‌کنی؟",
        "تا حالا پول قرض دادی و پس نگرفتی؟",
        "اگه برنده یه جایزه بزرگ نقدی بشی، اولین کارت چیه؟",
        "کدوم خریدت کاملاً بیهوده بود و پشیمونی؟",
        "به نظرت پول خوشبختی میاره؟",
        "تا حالا برای کسی هدیه دست‌ساز درست کردی؟",
        "اگه یه شغل با درآمد بالا ولی کسل‌کننده داشتی، قبول می‌کردی؟",
        "بهترین راه پس‌انداز از نظر تو چیه؟",
        "تا حالا چیزی رو قسطی خریدی؟",
        "اگه می‌تونستی رایگان یه مهارت یاد بگیری، کدوم بود؟",
        "غذای موردعلاقه‌ات چیه که هیچ‌وقت ازش خسته نمی‌شی؟",
        "کدوم غذا رو اصلاً نمی‌تونی بخوری؟",
        "تا حالا خودت یه غذای کامل پختی؟ چی بود و چطور شد؟",
        "صبحانه، ناهار یا شام؛ کدوم وعده برات مهم‌تره؟",
        "عجیب‌ترین ترکیبی غذایی که دوست داری چیه؟",
        "اگه قرار بود تا آخر عمر فقط سه تا غذا بخوری، کدوما بودن؟",
        "کدوم خوراکی بچگی رو هنوزم دوست داری؟",
        "تا حالا غذای تند خیلی زیاد خوردی؟ چی شد؟",
        "بهترین رستورانی که رفتی کجا بود؟",
        "اگه آشپز بودی، غذای امضات چی بود؟",
        "کدوم میوه رو بیشتر از همه دوست داری؟",
        "تا حالا کیک یا شیرینی پختی؟ نتیجه چی شد؟",
        "چای رو ترجیح می‌دی یا قهوه؟",
        "اگه می‌تونستی با یه سرآشپز معروف شام بخوری، چی سفارش می‌دادی؟",
        "آخرین باری که غذای جدیدی رو امتحان کردی کی بود؟",
        "بزرگ‌ترین رویای زندگیت چیه؟",
        "پنج سال دیگه خودت رو کجا می‌بینی؟",
        "اگه می‌تونستی هر جای دنیا زندگی کنی، کجا بود؟",
        "شغل رویاییت چیه؟",
        "اگه پول مهم نبود، چه کاری رو برای زندگی انتخاب می‌کردی؟",
        "کدوم هدفت رو امسال حتماً می‌خوای بهش برسی؟",
        "اگه می‌تونستی یه زبان جدید رو فوری یاد بگیری، کدوم بود؟",
        "دوست داری توی آینده به چی معروف بشی؟",
        "اگه یه کسب‌وکار خودت داشتی، چی بود؟",
        "بزرگ‌ترین آرزوت برای خانوادت چیه؟",
        "اگه می‌تونستی یه روز با یه آدم موفق صبحونه بخوری، کی بود؟",
        "دوست داری اول سفر بری یا اول به هدفت برسی؟",
        "اگه قرار بود یه کتاب درباره زندگیت بنویسی، اسمش چی بود؟",
        "کدوم کشور رو بیشتر از همه دوست داری ببینی؟",
        "اگه می‌تونستی یه قدرت ماورایی داشته باشی، چی بود؟",
        "دوست داری توی شهر شلوغ زندگی کنی یا یه جای آروم؟",
        "اگه الان می‌تونستی یه آرزو کنی که فوری برآورده بشه، چی بود؟",
        "بزرگ‌ترین درسی که تا حالا از زندگی گرفتی چیه؟",
        "اگه می‌تونستی آینده رو ببینی، دوست داشتی یا نه؟",
        "موفقیت از نظر تو یعنی چی؟",
        "خجالت‌آورترین لحظه‌ای که توی جمع داشتی چی بود؟",
        "تا حالا جلوی بقیه زمین خوردی؟ کجا؟",
        "بدترین سوتی‌ای که توی حرف زدن دادی چی بود؟",
        "تا حالا اسم کسی رو اشتباه گفتی؟ واکنشش چی بود؟",
        "خنده‌دارترین خواب‌آلودگی و چرتی که زدی کجا بود؟",
        "تا حالا شده بخندی توی یه موقعیت جدی و نتونی جلوی خودت رو بگیری؟",
        "بدترین مدل مویی که داشتی کی بود؟",
        "تا حالا لباست پاره شده توی جمع؟",
        "اگه قرار بود یه خاطره خجالت‌آور رو پاک کنی، کدوم بود؟",
        "تا حالا پیام صوتی رو با صدای بلند توی جمع پخش کردی و خجالت کشیدی؟",
        "بدترین هدیه‌ای که گرفتی چی بود و چطور واکنش نشون دادی؟",
        "تا حالا توی عکس دسته‌جمعی بد افتادی و همه دیدن؟",
        "خجالت‌آورترین آهنگی که توی پلی‌لیستت داری و بلند گوش می‌دی چیه؟",
        "تا حالا شده اشتباهی وارد یه اتاق یا کلاس دیگه بشی؟",
        "اگه می‌تونستی به گذشته برگردی و یه لحظه رو درست کنی، کدوم بود؟",
        "اگه می‌تونستی یه روز جای یه نفر دیگه زندگی کنی، کی بود؟",
        "اگه نامرئی می‌شدی برای یه روز، اول کجا می‌رفتی؟",
        "اگه می‌تونستی ذهن بقیه رو بخونی، دوست داشتی یا ترسناک بود؟",
        "اگه یه ماشین زمان داشتی، به آینده می‌رفتی یا گذشته؟",
        "اگه می‌تونستی با حیوان‌ها حرف بزنی، اول با کدوم حرف می‌زدی؟",
        "اگه فردا با یه استعداد جدید بیدار بشی، دوست داشتی چی باشه؟",
        "اگه می‌تونستی یه قانون جدید برای دنیا بذاری، چی بود؟",
        "اگه قرار بود توی یه جزیره تنها یه هفته بمونی، سه تا چیز که می‌بردی چی بود؟",
        "اگه می‌تونستی سرعت زمان رو کم یا زیاد کنی، کی استفاده می‌کردی؟",
        "اگه همه آدم‌ها یه رنگ بودن، دوست داشتی چه رنگی باشه؟",
        "اگه می‌تونستی یه خاطره رو برای همیشه نگه داری و بقیه رو فراموش کنی، کدوم خاطره بود؟",
        "اگه یه روز رئیس کل دنیا بودی، اولین دستورت چی بود؟",
        "اگه می‌تونستی با گذشته خودت حرف بزنی، چی بهش می‌گفتی؟",
        "اگه قرار بود یه قدرت انتخاب کنی بین پرواز و نامرئی شدن، کدوم؟",
        "اگه می‌تونستی یه غذای جدید اختراع کنی، چی بود؟",
        "اگه فردا آخرین روز دنیا بود، چطور می‌گذروندیش؟",
        "اگه می‌تونستی یه شخصیت فیلمی رو به دنیای واقعی بیاری، کی بود؟",
        "یه راز کوچیک بگو که کمتر کسی می‌دونه",
        "تا حالا چیزی رو از خانواده‌ات قایم کردی؟ چی بود؟",
        "کدوم کارت رو اگه بقیه بفهمن تعجب می‌کنن؟",
        "یه عادت مخفی داری که دوست داری؟",
        "تا حالا دفتر خاطرات داشتی؟ توش چی می‌نوشتی؟",
        "کدوم آهنگ رو مخفیانه خیلی دوست داری ولی به بقیه نمی‌گی؟",
        "یه استعداد پنهان داری که نشون ندادی؟",
        "تا حالا شده یه هدیه رو دوباره به یکی دیگه بدی؟",
        "کدوم خوراکی رو یواشکی از یخچال برمی‌داری؟",
        "یه ترس کوچیک و بامزه بگو که داری",
        "تا حالا برای خودت اسم مستعار ساختی؟ چی بود؟",
        "کدوم برنامه یا سریال رو یواشکی دنبال می‌کنی؟",
        "یه خاطره بگو که تا حالا برای هیچ‌کس تعریف نکردی",
        "تا حالا شده وانمود کنی مریضی که جایی نری؟",
        "کدوم کارت توی بچگی هنوزم رازه بین تو و یه نفر دیگه؟",
        "به نظرت بهترین فیلم تاریخ سینما چیه؟",
        "صبح زود بیدار شدن بهتره یا شب دیر خوابیدن؟",
        "به نظرت شبکه‌های اجتماعی بیشتر خوبن یا بد؟",
        "کتاب خوندن رو بیشتر دوست داری یا فیلم دیدن؟",
        "به نظرت پول مهم‌تره یا وقت آزاد؟",
        "تابستون رو ترجیح می‌دی یا زمستون؟",
        "به نظرت بهترین اختراع بشر چی بوده؟",
        "دریا رو بیشتر دوست داری یا کوه؟",
        "به نظرت آدم‌ها ذاتاً خوبن یا بد؟",
        "شهر بزرگ بهتره یا شهر کوچیک؟ نظرت چیه؟",
        "به نظرت امتحان تستی بهتره یا تشریحی؟",
        "چای شیرین دوست داری یا تلخ؟",
        "به نظرت بهترین بازی دنیا چیه؟",
        "موسیقی سنتی رو بیشتر دوست داری یا پاپ؟",
        "به نظرت هوش مصنوعی آینده رو بهتر می‌کنه یا ترسناک‌تر؟",
        "پیاده‌روی توی بارون رو دوست داری؟",
        "به نظرت کدوم فصل برای سفر بهتره؟",
        "فیلم ترسناک رو تنها می‌بینی یا با بقیه؟",
        "به نظرت مهم‌ترین ویژگی یه رهبر خوب چیه؟",
        "خاطره‌انگیزترین سفرت کجا بود؟",
        "اولین خاطره‌ای که از دریا داری چیه؟",
        "بهترین روز زندگیت تا حالا کدوم روز بوده؟",
        "یه خاطره از تولدت بگو که هیچ‌وقت یادت نمی‌ره",
        "کدوم تعطیلات رو بیشتر از همه دوست داشتی؟",
        "خاطره‌ای از اولین دوچرخه یا اسکیتت داری؟",
        "بهترین خاطره‌ات از خونه مادربزرگ یا پدربزرگ چیه؟",
        "یه روز خاص رو تعریف کن که خیلی خندیدی",
        "کدوم عکس قدیمی رو بیشتر از همه دوست داری؟",
        "خاطره‌ات از اولین برف بازی چیه؟",
        "بهترین مهمونی‌ای که رفتی کجا بود؟",
        "یه خاطره از دوران مهدکودک یا پیش‌دبستانی بگو",
        "کدوم بازی بچگی رو دوست داری دوباره انجام بدی؟",
        "خاطره‌ات از اولین باری که شنا یاد گرفتی چیه؟",
        "بهترین سورپرایز تولدی که داشتی چی بود؟",
        "یه خاطره خوب از همسایه‌هاتون داری؟",
        "کدوم استعدادت رو بیشتر از همه دوست داری؟",
        "تا حالا توی مسابقه‌ای برنده شدی؟ چی بود؟",
        "کدوم ساز رو دوست داری یاد بگیری؟",
        "بهترین صدایی که می‌تونی تقلید کنی صدای چیه؟",
        "تا حالا جلوی جمع آواز خوندی؟",
        "کدوم ورزش رو از همه بهتر بلدی؟",
        "اگه قرار بود توی یه مسابقه استعدادی شرکت کنی، چی اجرا می‌کردی؟",
        "سریع‌ترین کاری که با دستات انجام می‌دی چیه؟",
        "تا حالا نقاشیت رو کسی تحسین کرده؟",
        "کدوم زبان رو علاوه بر فارسی خوب بلدی؟",
        "بهترین تردستی یا شعبده‌ای که بلدی چیه؟",
        "تا حالا شعر یا داستان نوشتی؟",
        "کدوم بازی فکری رو همیشه می‌بری؟",
        "اگه می‌تونستی توی المپیک شرکت کنی، کدوم رشته بود؟",
        "بهترین مقصد سفری که رفتی کجا بود؟",
        "سفر با قطار رو بیشتر دوست داری یا هواپیما؟",
        "تا حالا گم شدی توی یه شهر غریب؟ چی شد؟",
        "کدوم شهر ایران رو بیشتر دوست داری؟",
        "اگه می‌تونستی فردا بلیت یه جا رو بگیری، کجا می‌رفتی؟",
        "بهترین غذای محلی‌ای که توی سفر خوردی چی بود؟",
        "سفر جاده‌ای با دوستات رو ترجیح می‌دی یا سفر خانوادگی؟",
        "تا حالا توی چادر خوابیدی؟ کجا؟",
        "کدوم جاذبه تاریخی رو دیدی و خیلی خوشت اومد؟",
        "اگه قرار بود یه سوغاتی برای خودت از یه کشور دیگه بیاری، چی بود؟",
        "بهترین فیلم عمرت که چند بار دیدیش چیه؟",
        "کدوم بازیگر رو بیشتر از همه دوست داری؟",
        "آخرین سریالی که کامل دیدی چی بود؟",
        "کدوم آهنگ رو این روزها مدام زمزمه می‌کنی؟",
        "اگه قرار بود توی یه فیلم بازی کنی، چه نقشی بود؟",
        "کدوم کتاب بیشترین تأثیر رو روت گذاشت؟",
        "موسیقی موقع رانندگی یا پیاده‌روی؟ کدوم خواننده؟",
        "کدوم فیلم رو به همه پیشنهاد می‌دی؟",
        "اگه می‌تونستی با یه خواننده معروف دیدار کنی، کی بود؟",
        "کدوم ژانر فیلم رو اصلاً دوست نداری؟",
        "اولین شغلی که داشتی چی بود؟",
        "بهترین همکارت کی بوده؟",
        "اگه رئیس خودت بودی، چه قانونی برای محل کارت می‌ذاشتی؟",
        "سخت‌ترین روز کاریت چطور بود؟",
        "کدوم کارت رو با علاقه انجام می‌دی حتی بدون پول؟",
        "اگه می‌تونستی شغلت رو با یه نفر عوض کنی برای یه هفته، کی بود؟",
        "بهترین تعریفی که سر کار یا دانشگاه شنیدی چی بود؟",
        "صبح‌ها برای رفتن سر کار یا کلاس چقدر زود بیدار می‌شی؟",
        "اگه قرار بود یه تیم کاری بسازی، کی رو اول انتخاب می‌کردی؟",
        "کدوم مهارت کاری رو دوست داری تقویت کنی؟",
        "بزرگ‌ترین نقطه قوت شخصیتت چیه؟",
        "کدوم ویژگی اخلاقیت رو دوست داری بهتر کنی؟",
        "آدم درون‌گرایی هستی یا برون‌گرا؟",
        "وقتی ناراحتی، چطور خودت رو آروم می‌کنی؟",
        "به نظرت بقیه تو رو چطور آدمی می‌بینن؟",
        "کدوم تصمیم زندگیت رو بهترین تصمیمت می‌دونی؟",
        "وقتی استرس داری، چه نشونه‌ای توی رفتارت معلومه؟",
        "بیشتر با قلبت تصمیم می‌گیری یا با عقلت؟",
        "کدوم compliment یا تعریف هنوز یادته و خوشحالت می‌کنه؟",
        "اگه قرار بود خودت رو با یه حیوان توصیف کنی، کدوم بود و چرا؟",
        "شادترین لحظه هفته‌ات معمولاً کیه؟",
        "کدوم کار کوچیک روزمره بهت حس خوبی می‌ده؟",
        "اگه می‌تونستی یه عادت خوب رو فوری به دست بیاری، چی بود؟",
        "به نظرت صبور آدمی هستی؟",
        "وقتی اشتباه می‌کنی، زود قبولش می‌کنی؟",
        "کدوم جمله انگیزشی رو همیشه به خودت می‌گی؟",
        "اگه دوستت بخواد تو رو توی سه تا صفت خلاصه کنه، چی می‌گه؟",
        "بیشتر اهل برنامه‌ریزی هستی یا لحظه‌ای تصمیم می‌گیری؟",
        "کدوم خاطره بچگی شخصیت امروزت رو شکل داده؟",
        "اگه می‌تونستی یه نصیحت به خود ده سال پیشت بدی، چی بود؟",
    ],
    "en": [
        "What's your biggest fear?",
        "What was the last lie you told?",
        "What's the most embarrassing thing that ever happened to you?",
        "Do you have a weird habit nobody knows about?",
        "If you could change one thing about yourself, what would it be?",
        "When was the last time you cried, and why?",
        "What's one thing you regret doing?",
        "Tell a small secret you've never told anyone.",
        "If you were invisible for a day, what would you do first?",
        "What's a hidden talent you have?",
        "What's the weirdest dream you've ever had?",
        "What was the last thing you searched on your phone?",
        "What's the worst gift you've ever received?",
        "If you became rich tomorrow, what would you buy first?",
        "Which song do you love but never admit to others?",
        "What crazy thing do you want to try at least once?",
        "What behavior of people annoys you the most?",
        "What's your best childhood memory?",
        "If you could eat only one food forever, what would it be?",
        "What was your favorite cartoon as a child, and why did you love it?",
        "Describe a childhood game you could play for hours without getting bored.",
        "What is the silliest thing you believed as a little kid?",
        "Who was your childhood hero, real or fictional?",
        "What food did you refuse to eat as a child but enjoy now?",
        "Tell us about a toy you treasured most when you were young.",
        "What was the first movie you remember watching in a cinema?",
        "Did you have an imaginary friend growing up? What were they like?",
        "What is a happy childhood memory you wish you could relive for one day?",
        "What rule at home did you break most often as a kid?",
        "Which childhood nickname did your family give you?",
        "What was your dream job when you were ten years old?",
        "Describe the best birthday party you had as a child.",
        "What scared you at night when you were little?",
        "Which teacher from primary school do you still remember clearly, and why?",
        "What was the first song you learned by heart as a child?",
        "Did you ever trade or collect anything as a kid? What was it?",
        "What is a family trip from your childhood that you still talk about?",
        "What was your favorite playground activity?",
        "Tell us about a time you got lost, even for a minute, as a child.",
        "What book did you ask someone to read to you again and again?",
        "What was the biggest trouble you got into at home as a kid?",
        "Which holiday tradition from your childhood do you want to keep forever?",
        "What did you always want for your birthday but never received?",
        "Describe a friend from childhood you have lost touch with.",
        "What was your favorite snack after school?",
        "Did you believe in the tooth fairy or a similar character? Until what age?",
        "What is the first chore you were responsible for at home?",
        "Tell us about a picture of you as a child that always makes people laugh.",
        "What game did you invent with friends or siblings when you were young?",
        "What subject did you secretly enjoy even if it was not popular?",
        "Describe your most embarrassing moment in a classroom.",
        "Have you ever fallen asleep during a lesson? What happened?",
        "Who was the strictest teacher you ever had?",
        "What was the best excuse you ever gave for late homework?",
        "Did you ever cheat on a small test? How did it go?",
        "What school lunch did you trade away most often?",
        "Tell us about a school trip that went wrong in a funny way.",
        "What was your proudest moment at school?",
        "Which subject gave you the hardest time, and why?",
        "Have you ever forgotten your lines or words in a school presentation?",
        "What club or activity do you wish your school had offered?",
        "Describe a prank students pulled at your school.",
        "What was the first exam result you were truly proud of?",
        "Who sat next to you in your favorite class, and what were they like?",
        "Did you ever get sent out of class? For what?",
        "What hairstyle or fashion did you wear at school that you now laugh at?",
        "Tell us about a group project where one person did most of the work.",
        "What song reminds you instantly of your school years?",
        "Have you ever pretended to be sick to skip school?",
        "What was the nicest thing a teacher ever said to you?",
        "Which classroom rule did you think was unfair?",
        "What did you write in classmates' yearbooks or notebooks?",
        "Describe your first day at a new school.",
        "What talent did you show at a school talent show, or wish you had?",
        "What is a phrase your parents say all the time?",
        "Who in your family tells the best stories?",
        "Describe a family meal that always turns into laughter.",
        "What is a skill you learned from a grandparent?",
        "Which family member would you call first with good news?",
        "What is a small family tradition that means a lot to you?",
        "Tell us about a time your sibling covered for you, or you for them.",
        "What dish does your family cook better than anyone else?",
        "Who is the funniest person in your family, and why?",
        "What is a lesson your family taught you that you still use?",
        "Describe a photo that perfectly captures your family.",
        "What is the oldest object in your home, and what is its story?",
        "Which relative lives farthest away, and when did you last talk?",
        "What board game causes the biggest arguments in your family?",
        "Tell us about a surprise your family once planned for someone.",
        "What nickname does your family use for you at home?",
        "Who in your family is most likely to sing in the kitchen?",
        "What is a movie your whole family can quote?",
        "Describe a holiday when something unexpected happened at home.",
        "What advice from an older relative turned out to be true?",
        "What is the kindest thing a friend has ever done for you?",
        "Describe how you met your closest friend.",
        "What is an inside joke you have with a friend that nobody else understands?",
        "Who is the friend you can call at any hour, and why them?",
        "Tell us about a road trip or outing with friends that you loved.",
        "What is a promise you made to a friend and kept?",
        "Which friend would survive longest on a desert island, and why?",
        "What is the longest friendship you have, and how has it changed?",
        "Describe a time friends surprised you in a good way.",
        "What game night with friends do you remember most?",
        "Who among your friends gives the best advice?",
        "What is a song that always reminds you of a specific friend?",
        "Tell us about a friendly competition you still argue about.",
        "What is the best gift a friend ever gave you?",
        "Which friend is most likely to become famous one day?",
        "Describe a moment when a friend made you laugh until you cried.",
        "What is a habit your friends tease you about, in a friendly way?",
        "Have you ever made a new friend in an unusual place? Where?",
        "What is a meal you always eat with a particular friend?",
        "Who was your first best friend, and what do you remember about them?",
        "What is the first thing you notice about someone you like?",
        "Describe your idea of a perfect simple date, like a walk or coffee.",
        "What is the sweetest compliment you have ever received?",
        "Have you ever written a poem or song for someone you liked?",
        "What movie romance do you think is unrealistic but fun to watch?",
        "Tell us about a time you felt butterflies over something small and sweet.",
        "What quality matters more to you in a partner: humor or kindness? Why?",
        "Have you ever kept a ticket, note, or small souvenir from a happy day with someone?",
        "What song would you put on a playlist for someone you care about?",
        "Describe a fictional character you had a crush on as a teenager.",
        "What is a small fear you have that others find funny?",
        "Are you more afraid of heights, deep water, or dark places? Why?",
        "What was the last nightmare you remember?",
        "Describe a movie scene that frightened you more than you expected.",
        "Have you ever been startled by your own shadow or reflection?",
        "What sound at night makes you uneasy?",
        "Tell us about a fear you have mostly overcome.",
        "What insect or animal do you prefer to admire from far away?",
        "Have you ever avoided a place because of a spooky story about it?",
        "What would you do first if the lights went out during a storm?",
        "Describe a time you were brave even though you were scared.",
        "What is a fear you had as a child that seems silly now?",
        "Are you afraid of public speaking, or do you enjoy it?",
        "What is the highest place you have ever stood, and how did it feel?",
        "Have you ever tried a food you were afraid to taste? What was it?",
        "What is the first app you open in the morning?",
        "Describe your most unusual daily habit.",
        "How many alarms do you set before you actually wake up?",
        "What is a snack you cannot resist if it is in the house?",
        "Tell us about a habit you are trying to build right now.",
        "What do you always do before an important exam or meeting?",
        "How long can you go without checking your phone?",
        "What is your most-used emoji, and what does it say about you?",
        "Describe your bedtime routine in detail.",
        "What is a word or phrase you say too often?",
        "Do you make your bed every day, sometimes, or never?",
        "What is the longest you have kept a New Year resolution?",
        "Tell us about a collection or hobby you spend too much time on.",
        "What music do you listen to while cleaning or studying?",
        "How do you usually celebrate a small personal win?",
        "What is a habit you picked up from a friend or family member?",
        "Describe what your perfect lazy Sunday looks like.",
        "What do you do when you cannot fall asleep?",
        "What is the most screenshots you think are on your phone right now?",
        "Tell us about a routine that helps you focus.",
        "What is the oldest photo still saved on your phone?",
        "Describe the last meme that made you laugh out loud.",
        "How many unread notifications do you usually ignore?",
        "What is a group chat name on your phone that makes you smile?",
        "Tell us about a photo you took by accident that turned out great.",
        "What app do you wish you used less?",
        "Have you ever sent a message to the wrong person? What happened, in general terms?",
        "What is your current phone wallpaper, and why did you choose it?",
        "Describe a video you have rewatched many times.",
        "What is the funniest autocorrect mistake your phone has made?",
        "How do you decide what to post and what to keep private?",
        "What is a song in your recent search history you would happily share?",
        "Tell us about a kind comment or message you received online.",
        "What emoji do you never use, and why?",
        "How many photos do you take before choosing one to share?",
        "What is the best inexpensive purchase you have ever made?",
        "Describe something you saved up for and were proud to buy.",
        "What would you do with a small unexpected gift of money, like the cost of a nice dinner?",
        "Tell us about a purchase you regretted within a week.",
        "What is something you would rather make yourself than buy?",
        "Have you ever found money in a pocket or old bag? How much, roughly?",
        "What is the most generous thing you have done with your money for a friend?",
        "Describe a free activity you enjoy more than many paid ones.",
        "What is a skill that could earn you money one day?",
        "If you had to start a tiny shop, what would you sell?",
        "What is a food combination you love that others find strange?",
        "Describe the best meal you have ever eaten while traveling.",
        "What dish can you cook well enough to teach someone else?",
        "Tell us about a cooking attempt that failed in a funny way.",
        "What is your go-to comfort food on a hard day?",
        "Have you ever eaten something very spicy on a dare? How did it end?",
        "What breakfast would you choose if calories and cost did not matter?",
        "Describe a fruit or vegetable you disliked as a child but like now.",
        "What restaurant or cafe holds a special memory for you?",
        "If you opened a tiny cafe, what would be on the menu?",
        "What snack do you always take on a long trip?",
        "Tell us about a family recipe you want to learn exactly.",
        "What is the strangest pizza topping you would actually try?",
        "Describe your perfect picnic, including three foods.",
        "What drink do you order most often when you go out?",
        "If you could live for a month in a treehouse, a lighthouse, or a houseboat, which would you pick, and why?",
        "If you could speak every language fluently for one year, what is the first conversation you would have?",
        "If you could pause time for one hour each day, how would you use that hour?",
        "If you could trade places with a fictional character for a week, who would you choose?",
        "If you could have a personal robot that does one chore perfectly, which chore would you assign?",
        "If you could visit any historical event as an invisible observer, which event would you watch?",
        "If you could receive a library containing every book ever written, what would you read first?",
        "If you could design your own small island, what three things would you build on it?",
        "If you could talk to animals for a single day, which animal would you interview first?",
        "If you could fly, but only as fast as a bicycle, where would you go first?",
        "If you could live in a famous movie world for a weekend, which movie, and what would you do?",
        "If you could have dinner with any inventor, living or historical, who, and what would you ask?",
        "If you could swap wardrobes with any celebrity for a month, whose style would you borrow?",
        "If you could be the mayor of a tiny town for a year, what is your first rule or project?",
        "If you could grow a garden that produces any fruit you plant, what would you plant first?",
        "If you could hear the soundtrack of your life playing softly all day, what genre would dominate today?",
        "If you could take a train that can go anywhere in the world overnight, where would you wake up?",
        "If you could have a photographic memory for exactly one subject, which subject would you choose?",
        "If you could open a door in your home that leads to any city, which city is on the other side?",
        "If you could spend a year living in another century, which century, and what job would you take?",
        "If you could become an expert at one instrument overnight, which instrument, and what song first?",
        "If you could have a friendly dragon the size of a dog, what would you name it and teach it?",
        "If you could live without internet for a month in exchange for a dream trip, would you accept? Why?",
        "If you could know the exact weather for the next ten years, how would that change your plans?",
        "If you could host a cooking show with no experience, what dish would you attempt in episode one?",
        "If you could turn any hobby into a successful job, which hobby would you pick?",
        "If you could meet yourself at age ten for five minutes, what would you tell them?",
        "If you could meet yourself at age eighty for five minutes, what would you ask them?",
        "If you could have a secret room in your house, what would you put inside it?",
        "If you could redesign the school day from scratch, what would your schedule look like?",
        "If you could give everyone in your town one free class, what would you teach?",
        "If you could spend a week on a research ship at sea, what would you hope to discover?",
        "If you could write a bestselling novel in one genre, which genre, and what is the title?",
        "If you could build a treehouse village with your friends, what would your house look like?",
        "If you could have perfect directions and never get lost, where would you explore first?",
        "If you could turn one ordinary object in your room into gold, once, which object would you choose?",
        "If you could star in a comedy film with your best friend, what would the plot be?",
        "If you could run a marathon with a famous athlete as your coach, who would you pick?",
        "If you could keep one app on your phone and delete all others for a month, which app survives?",
        "If you could have a personal theme song that plays when you enter a room, what style of song would it be?",
        "If you could live in a house shaped like any object, what shape would you choose?",
        "If you could spend a day as a professional chef in a busy kitchen, what would you cook?",
        "If you could spend a day as a pilot on a short flight, where would you fly?",
        "If you could give a speech to a stadium full of people on any topic, what topic would you choose?",
        "If you could have a time capsule opened in one hundred years, what three items would you put in it?",
        "What is a dream you have that you have not told many people about?",
        "Describe the house or apartment you hope to live in one day.",
        "What country is at the top of your travel wish list, and why?",
        "Tell us about a skill you hope to master in the next five years.",
        "What does a perfect day look like for you ten years from now?",
        "Have you ever had a dream so vivid you thought it was real?",
        "What is a small goal you want to finish before the end of this year?",
        "Describe a job you think would be fun for exactly one week.",
        "What place in your own country do you most want to visit?",
        "Tell us about a dream trip you would take with your family.",
        "What is the most embarrassing thing that has happened to you in public?",
        "Tell us about a time you waved at someone who was not waving at you.",
        "Have you ever tripped or slipped in front of a crowd? What happened?",
        "What is a harmless secret talent you have kept from most people?",
        "Describe a small secret you kept as a surprise that worked perfectly.",
        "What is a tiny lie you told as a child that you still remember?",
        "Tell us about a time you laughed at the worst possible moment.",
        "What is an unpopular food opinion you will defend?",
        "Do you think pineapple belongs on pizza? Defend your answer in two sentences.",
        "What is a popular movie you have never seen, and why not?",
        "Tell us about a song everyone loves that you secretly skip.",
        "What is the best concert or live performance you have ever attended?",
        "Describe a movie that made you cry, even a little.",
        "What book changed how you think about something?",
        "Tell us about a hidden talent, like juggling, whistling, or drawing.",
        "Can you solve a puzzle or cube quickly? How did you learn?",
        "What language would you love to speak fluently, and why?",
        "Describe a trip where everything went better than planned.",
        "What is the most beautiful natural place you have ever seen?",
        "Tell us about a souvenir you brought home that still matters to you.",
        "What work or volunteer experience taught you the most?",
        "Describe a task at work or school that you finished faster than everyone expected.",
        "What compliment about your work or effort meant the most to you?",
        "Are you more of a planner or a spontaneous person? Give an example.",
        "What personality trait do friends rely on you for?",
        "Tell us about a time you changed your mind about something important.",
        "What is a memory from last year that you never want to forget?",
        "Describe the last time you felt truly proud of yourself.",
        "What is a simple pleasure that always improves your day?",
        "Tell us about a random act of kindness you witnessed.",
        "What is the best advice you have ever ignored, and what happened?",
        "Describe a smell that instantly brings back a memory.",
        "What is a sound that always makes you feel calm?",
        "Have you ever kept a diary or journal? What did you write about?",
        "What is one thing on your bucket list that is unusual but achievable?",
    ],
}
TD_DARE = {
    "fa": [
        "یه ویس بفرست و توش یه شعر یا ترانه بخون.",
        "برای آخرین نفری که باهاش چت کردی فقط یه ایموجی بفرست و ببین چی میگه.",
        "تا ۱ دقیقه فقط با ایموجی حرف بزن.",
        "یه عکس از چیزی که الان جلوی چشمته بفرست.",
        "اسم ۱۰ تا شهر رو تو ۱۰ ثانیه بگو.",
        "یه جوک بگو (اگه خنده‌دار نبود، دوباره!).",
        "اسمت رو ۳ بار تند و پشت سر هم بگو بدون اشتباه.",
        "یه تقلید صدا از یه حیوون تو ویس بفرست.",
        "از دوستت تعریف کن، یه جمله‌ی قشنگ براش بنویس.",
        "عکس پروفایلت رو برای یه ساعت یه چیز خنده‌دار بذار.",
        "یه پیام تشکر برای یکی از اعضای خانواده‌ت بفرست.",
        "ده تا شنا یا دراز و نشست برو و بعد بگو انجام دادی!",
        "یه لیوان آب رو سر یه نفس بخور.",
        "تا ۳۰ ثانیه چشماتو ببند و بگو چی شنیدی.",
        "جمله‌ی «من بهترینم!» رو با بلندترین صدایی که می‌تونی بگو.",
        "از اینجا تا ۵ دقیقه‌ی بعد فقط با لهجه‌ی یه شهر دیگه حرف بزن.",
        "یه نقاشی ساده از ربات بکش و عکسش رو بفرست.",
        "یه خاطره‌ی خنده‌دار رو تو ۳ جمله تعریف کن.",
        "یه ویس بفرست و توش یه آهنگ بچگونه رو با جدیت کامل بخون",
        "با ویس صدای یه گربه رو تقلید کن که داره غذا می‌خواد",
        "یه ویس بفرست و اسم همه بازیکنا رو برعکس بگو",
        "با ویس یه تبلیغ خنده‌دار برای یه جوراب بساز و اجرا کن",
        "یه ویس بفرست و توش مثل گوینده اخبار، آب و هوای امروز رو اعلام کن",
        "با ویس صدای خروس رو سر صبح تقلید کن",
        "یه شعر کوتاه رو با ویس و با لحن خیلی جدی و حماسی بخون",
        "با ویس یه آهنگ معروف رو فقط با زمزمه و بدون کلمات اجرا کن",
        "یه ویس بفرست و توش ده تا کلمه رو با لهجه یه شهر دیگه بگو",
        "با ویس صدای زنگ ساعت رو تقلید کن تا بقیه بیدار بشن",
        "یه ویس بفرست و توش مثل ربات حرف بزن و خودت رو معرفی کن",
        "با ویس یه جوک بگو و خودت هم بلند بهش بخند",
        "یه ویس بفرست و توش صدای بارون و رعد و برق رو با دهنت دربیار",
        "با ویس مثل یه مجری مسابقه تلویزیونی، بازیکن بعدی رو معرفی کن",
        "یه جمله رو با ویس سه بار با سه حس مختلف بگو: شاد، ناراحت و عصبانی",
        "با ویس صدای یه پیرمرد مهربون رو تقلید کن که داره قصه می‌گه",
        "یه ویس بفرست و توش الفبا رو برعکس بگو",
        "با ویس آهنگ تولد رو برای خودت بخون و دست هم بزن",
        "یه ویس بفرست و توش مثل ورزشکار برنده مدال، مصاحبه کن",
        "با ویس صدای بوق ماشین‌های مختلف رو تقلید کن",
        "یه ویس بفرست و توش یه داستان ترسناک رو با صدای آروم تعریف کن",
        "با ویس مثل یه آشپز معروف، طرز تهیه نیمرو رو توضیح بده",
        "یه ویس بفرست و توش فقط با سوت یه آهنگ معروف بزن",
        "با ویس صدای خنده سه مدل مختلف رو نشون بده",
        "یه ویس بفرست و توش مثل دوبلور کارتونی حرف بزن",
        "با ویس یه شعار تبلیغاتی برای گروه‌تون بساز و بخون",
        "یه ویس بفرست و توش اسم خودت رو با هر حرفش یه کلمه بگو",
        "با ویس صدای موتور روشن شدن ماشین رو تقلید کن",
        "یه ویس بفرست و توش یه لالایی رو با صدای خواب‌آلود بخون",
        "با ویس مثل یه راهنمای تور، اتاق خودت رو معرفی کن",
        "فقط با ایموجی یه فیلم معروف رو تعریف کن تا بقیه حدس بزنن",
        "با ایموجی اسم یه آهنگ رو بنویس تا بقیه حدس بزنن",
        "یه جمله کامل فقط با ایموجی بساز و بفرست",
        "فقط با ایموجی بگو امروز چه حسی داری",
        "با ایموجی غذای موردعلاقه‌ات رو نشون بده",
        "یه ضرب‌المثل رو با ایموجی بنویس تا بقیه حدس بزنن",
        "با ایموجی یه حیوان رو توصیف کن بدون اینکه اسمش رو بگی",
        "فقط با ایموجی برنامه فردات رو بگو",
        "با ایموجی یه شهر معروف رو نشون بده",
        "یه جوک رو فقط با ایموجی تعریف کن",
        "با ایموجی نشون بده الان کجایی و چیکار می‌کنی",
        "فقط با ایموجی اسم بازیکن کناریت رو بنویس",
        "با ایموجی یه شغل رو توصیف کن تا بقیه حدس بزنن",
        "آخرین عکست توی گالری رو توصیف کن بدون اینکه بفرستیش",
        "عکس پروفایلت رو برای ده دقیقه به یه ایموجی خنده‌دار عوض کن",
        "یه نقاشی از بازیکن کناریت بکش و عکسش رو بفرست",
        "با خودکار روی کاغذ یه خورشید خندون بکش و عکس بفرست",
        "یه قلب روی کاغذ بکش، توش اسم گروه رو بنویس و عکسش رو بفرست",
        "از نزدیک‌ترین شیء به خودت عکس بگیر و بفرست",
        "یه سلفی با یه ژست خنده‌دار بگیر و بفرست",
        "روی کاغذ یه گربه بکش و عکسش رو بفرست",
        "با وسایل روی میزت یه صورتک بساز و عکس بگیر",
        "یه نقاشی از خونه رویاییت بکش و بفرست",
        "اسم خودت رو با خط خوش روی کاغذ بنویس و عکس بفرست",
        "یه گل بکش و رنگش کن و عکسش رو بفرست",
        "از پنجره اتاقت عکس بگیر و بفرست",
        "یه شکلک با دستات بساز و عکسش رو بفرست",
        "روی کاغذ نقشه گنج بکش و عکس بفرست",
        "یه نقاشی از خودت بکش و بفرست",
        "با حروف اسم خودت یه شکل بکش و عکس بفرست",
        "یه ماهی بکش که داره می‌خنده و عکسش رو بفرست",
        "از کفش‌هات عکس بگیر و بفرست",
        "یه برج با کتاب‌هات بساز و عکسش رو بفرست",
        "روی کاغذ بنویس «من بهترینم» و عکسش رو بفرست",
        "یه نقاشی از یه ربات مهربون بکش و بفرست",
        "از سایه خودت روی دیوار عکس بگیر",
        "یه صورت خندون روی دستت بکش و عکس بفرست",
        "به یه دوستت پیام بده و یه تعریف قشنگ ازش بکن",
        "برای مامان یا بابات یه پیام محبت‌آمیز بفرست",
        "به یه دوست قدیمی پیام بده و حالش رو بپرس",
        "توی گروه یه جوک تمیز و بامزه بفرست",
        "به یه نفر که مدتهاست حرف نزدی، یه سلام گرم بفرست",
        "یه پیام انگیزشی برای همه بازیکنا بنویس و بفرست",
        "به استاد یا معلم قدیمیت یه پیام تشکر بفرست",
        "برای خواهر یا برادرت یه پیام بامزه بفرست",
        "یه شعر کوتاه برای گروه بنویس و بفرست",
        "به یه دوستت بگو که امروز یادش بودی",
        "یه پیام صوتی تشکر برای کسی بفرست که اخیراً کمکت کرده",
        "اسم گروه رو توی یه جمله قشنگ بیار و بفرست",
        "یه خاطره خوب رو برای دوستت بنویس و یادآوری کن",
        "به یه نفر یه پیشنهاد فیلم خوب بده توی پیام",
        "یه معما بپرس توی گروه و جوابش رو نگه دار",
        "ده تا شنا برو و آخرش یه ویس بفرست که شمردیش",
        "بیست ثانیه پلانک بمون و بعدش خبر بده",
        "ده بار بشین و پاشو انجام بده",
        "یه دقیقه روی یه پا وایسا و تعادلت رو نگه دار",
        "پنج بار دور اتاق بچرخ و یه ویس بفرست",
        "ده تا پرش پروانه‌ای انجام بده",
        "سی ثانیه دستات رو بالا نگه دار بدون اینکه پایین بیاری",
        "یه لیوان آب رو روی سرت متعادل نگه دار برای بیست ثانیه",
        "ده بار با هر دست به سقف دست بزن",
        "روی پنجه پا بیست قدم راه برو",
        "پانزده ثانیه چشمات رو ببند و روی یه پا وایسا",
        "ده بار اسکوات بزن و شماره‌ها رو بلند بگو توی ویس",
        "یه دقیقه دیوار رو نگه دار به حالت نشستن روی صندلی خیالی",
        "با چشم بسته اسم خودت رو روی کاغذ بنویس و عکس بفرست",
        "یه توپ کاغذی بساز و سه بار بندازش توی سطل",
        "بیست بار طناب خیالی بزن",
        "دست راستت رو روی سرت و دست چپت رو روی شکمت بذار و هم‌زمان بچرخون",
        "یه قاشق رو روی بینیت متعادل کن و عکس بفرست",
        "ده ثانیه بدون پلک زدن به دوربین نگاه کن",
        "با یه دست بنویس و عکس بفرست؛ با دستی که همیشه نمی‌نویسی",
        "زبان‌پیچان «شش سرباز» رو سه بار سریع بگو توی ویس",
        "بگو «کارگاه کاشی‌کاری» پنج بار پشت سر هم بدون اشتباه",
        "یه جمله سخت رو برعکس بگو و ویس بفرست",
        "از یک تا بیست رو برعکس بشمار توی ویس",
        "اسم ماه‌های سال رو به ترتیب برعکس بگو",
        "یه شعر رو از آخر به اول بخون توی ویس",
        "حروف الفبا رو بدون حرف «ب» بگو",
        "یه دقیقه بدون استفاده از کلمه «من» حرف بزن",
        "اسم ده تا میوه رو توی ده ثانیه بگو",
        "اسم ده تا شهر رو توی پانزده ثانیه بگو",
        "یه جمله بساز که همه کلماتش با حرف «س» شروع بشن",
        "بدون اینکه لبات به هم بخورن یه جمله بگو توی ویس",
        "یه عدد صد رقمی نه، ولی از صد تا نود رو سریع بشمار",
        "کلمه «ماست و خیار» رو ده بار سریع تکرار کن",
        "یه دقیقه فقط با سوال حرف بزن، هیچ جمله خبری نگو",
        "اسم بازیکنا رو به ترتیب حروف الفبا بگو",
        "یه داستان رو فقط با سه جمله تعریف کن",
        "رنگ‌های رنگین‌کمان رو به ترتیب بگو",
        "یه جمله رو با سه لهجه مختلف بگو توی ویس",
        "بدون نفس عمیق، تا جایی که می‌تونی بشمار",
        "یه آهنگ رو با دهن بسته زمزمه کن تا بقیه حدس بزنن",
        "صدای یه ساز رو با دهنت تقلید کن",
        "مثل یه گربه جواب سوالای بقیه رو بده برای یه دقیقه",
        "برای دو دقیقه آخر هر جمله‌ات یه «میو» اضافه کن",
        "مثل یه پادشاه دستور بده که برات چای بیارن، توی ویس",
        "یه صحنه از فیلم موردعلاقه‌ات رو بازی کن و ویس بفرست",
        "مثل یه کودک پنج ساله یه خاطره تعریف کن",
        "صدای یه شخصیت کارتونی رو تقلید کن",
        "مثل یه پیرزن قصه‌گو یه قصه کوتاه بگو",
        "برای یه دقیقه هر سوالی رو با سوال جواب بده",
        "مثل یه مجری رادیو برنامه صبحگاهی اجرا کن",
        "یه تبلیغ برای یه محصول خیالی بساز و بازی کن",
        "مثل یه فوتبالیست بعد از گل زدن خوشحالی کن و توصیفش کن",
        "صدای خنده یه نوزاد رو تقلید کن",
        "مثل یه معلم سخت‌گیر درس بده توی ویس",
        "یه مکالمه تلفنی خیالی با خود آینده‌ات داشته باش",
        "مثل یه شاعر درباره یه لیوان آب شعر بگو",
        "صدای سه تا حیوان مختلف رو پشت سر هم تقلید کن",
        "مثل یه گزارشگر فوتبال یه بازی خیالی رو گزارش کن",
        "یه دقیقه مثل یه آدم خیلی خواب‌آلود حرف بزن",
        "مثل یه راهنمای موزه یه تابلوی خیالی رو معرفی کن",
        "یه بیت شعر حفظی بخون و ویس بفرست",
        "یه آهنگ رو با کلمات خودت بازنویسی کن و بخون",
        "اسم خودت رو با آهنگ و ریتم بخون",
        "یه سرود کوتاه برای تیم خیالیت بساز و اجرا کن",
        "آهنگ تولد رو با یه سبک جدید، مثلاً رپ، اجرا کن",
        "یه لالایی معروف رو با صدای بلند و جدی بخون",
        "یه آهنگ رو فقط با ضرب گرفتن روی میز همراهی کن",
        "متن یه آهنگ رو بدون آهنگ و با لحن خبری بخون",
        "یه شعر کودکانه رو با لحن حماسی اجرا کن",
        "یه سرود شاد مدرسه‌ای قدیمی رو از حفظ با ویس بخون",
        "اسم بازیکن بعدی رو سه بار با ریتم صدا کن",
        "یه آهنگ رو برعکس بخون؛ یعنی کلماتش رو از آخر بگو",
        "با دو تا قاشق ریتم بزن و ویس بفرست",
        "یه ملودی با سوت بزن که بقیه اسم آهنگ رو حدس بزنن",
        "یه شعر درباره امروز بساز و بخون",
        "با دستات صدای تشویق ریتمیک بساز و ویس بفرست",
        "یه آهنگ رو با صدای خیلی زیر بخون",
        "یه آهنگ رو با صدای خیلی بم بخون",
        "متن پیام آخر گروه رو با آهنگ بخون",
        "یه سرود برای صبح بخیر گفتن بساز و اجرا کن",
        "یه نقاشی با چشم بسته بکش و عکس بفرست",
        "با ده تا شیء توی اتاقت یه هرم بساز و عکس بگیر",
        "یه کلمه رو با بدنت و ژست نشون بده تا بقیه حدس بزنن",
        "بدون حرف زدن یه شغل رو با پانتومیم نشون بده",
        "یه فیلم رو با پانتومیم اجرا کن تا بقیه حدس بزنن",
        "یه حیوان رو با حرکت نشون بده بدون صدا",
        "اسم یه آهنگ رو با پانتومیم نشون بده",
        "یه ورزش رو با حرکت اجرا کن تا بقیه بگن چیه",
        "با صورتت پنج حس مختلف رو نشون بده و عکس بفرست",
        "یه ایموجی رو با صورتت تقلید کن و عکس بفرست",
        "موهای خودت رو یه مدل خنده‌دار درست کن و عکس بفرست",
        "یه کلاه با وسایل دم دست بساز و عکس بگیر",
        "جوراب رو روی دستت کن و باهاش یه نمایش عروسکی اجرا کن",
        "با یه حوله برای خودت شنل بساز و عکس بفرست",
        "یه سبیل با خودکار روی کاغذ بکش، جلوی صورتت بگیر و عکس بفرست",
        "سه تا کتاب رو روی سرت متعادل کن و عکس بگیر",
        "یه عینک با دستات بساز و عکس بفرست",
        "با انگشتات یه قلب بساز و عکس بگیر",
        "یه تاج کاغذی بساز، سرت بذار و عکس بفرست",
        "صورتت رو با سه تا شکلک مختلف نشون بده توی سه عکس",
        "یه نقاشی روی دست خودت بکش و عکس بفرست",
        "یه استوری با یه جمله انگیزشی بنویس و اسکرینش رو بفرست",
        "وضعیت واتساپ یا بیوی پروفایلت رو برای یک ساعت به یه جمله خنده‌دار عوض کن",
        "اسم خودت رو توی پروفایلت با ایموجی تزئین کن برای امروز",
        "یه پست با یه عکس از طبیعت بذار و یه کپشن قشنگ بنویس",
        "برای بازیکن کناریت یه اسم مستعار بامزه انتخاب کن و توی گروه اعلام کن",
        "یه نظرسنجی بامزه توی گروه بساز",
        "آخرین جست‌وجوت توی گوگل رو بگو، اگه معمولیه و مشکلی نداره",
        "یه اسکرین‌شات از صفحه اصلی گوشیت بفرست بدون پوشوندن چیزی خصوصی",
        "تعداد قدم‌های امروزت رو بگو یا اسکرین بفرست",
        "یه فکت جالب درباره خودت بنویس که بقیه نمی‌دونن",
        "یه توصیه کتاب یا فیلم توی گروه بنویس",
        "یه عکس از دست‌خطت بفرست که یه جمله قشنگ نوشتی",
        "یه پیام برای خودت در آینده بنویس و بفرست توی گروه",
        "یه لیست از سه آرزوی کوچیکت بنویس",
        "یه تشکر عمومی از همه بازیکنا توی گروه بنویس",
        "یه معمای ریاضی ساده طرح کن برای گروه",
        "یه کلمه فارسی سخت انتخاب کن و معنیش رو بگو",
        "یه ضرب‌المثل بگو و معنیش رو توضیح بده",
        "یه جوک معمایی بپرس و پنج دقیقه بعد جوابش رو بده",
        "یه خاطره خنده‌دار از بچگیت تعریف کن توی ویس",
        "یه داستان خیالی درباره گربه‌ای که پرواز می‌کنه تعریف کن",
        "ادامه یه داستان رو که بازیکن قبلی شروع کرده با سه جمله بگو",
        "یه پایان جدید برای یه افسانه معروف بساز",
        "درباره یه سیب که حرف می‌زنه یه داستان کوتاه بگو",
        "یه داستان ترسناک ولی بامزه توی سه جمله تعریف کن",
        "خاطره اولین روز مدرسه‌ات رو تعریف کن",
        "یه داستان درباره یه ربات آشپز بساز",
        "بهترین خوابی که دیدی رو تعریف کن",
        "یه افسانه درباره ماه و ستاره‌ها بساز",
        "داستان یه سفر خیالی به فضا رو تعریف کن",
        "یه خاطره از یه روز بارونی بگو",
        "درباره یه درخت سخنگو داستان بساز",
        "یه داستان با سه کلمه‌ای که بقیه می‌دن بساز",
        "خنده‌دارترین خوابی که دیدی رو تعریف کن",
        "یه قصه برای خواب با صدای آروم تعریف کن",
        "داستان یه ماهی که دوست داشت پرواز کنه رو بگو",
        "یه خاطره از یه مهمونی قدیمی تعریف کن",
        "درباره ابرقهرمان خیالی خودت داستان بساز",
        "یه پایان خنده‌دار برای فیلم موردعلاقه‌ات بساز",
        "داستان امروزت رو مثل یه افسانه قدیمی تعریف کن",
        "تا ده بشمار ولی به جای عدد پنج بگو «قورباغه»",
        "اسم رنگ‌ها رو بگو ولی هر بار یه رنگ اشتباه بگو تا بقیه درستش کنن",
        "یه کلمه رو انتخاب کن و برای یه دقیقه توی هر جمله‌ات بیارش",
        "بدون خندیدن به جوک‌های بقیه برای دو دقیقه مقاومت کن",
        "یه دقیقه کامل جدی باش و اصلاً نخند",
        "با هر بازیکن یه تعریف متفاوت و قشنگ بکن",
        "برای هر بازیکن یه لقب بامزه و مهربون انتخاب کن",
        "یه شعر با اسم همه بازیکنا بساز",
        "به هر بازیکن یه ایموجی مخصوص خودش اختصاص بده و دلیلش رو بگو",
        "یه خاطره خوب با هر کدوم از بازیکنا رو کوتاه بگو",
        "برای گروه یه اسم جدید و خنده‌دار پیشنهاد بده",
        "یه جایزه خیالی برای هر بازیکن طراحی کن و اعلام کن",
        "به هر بازیکن یه نمره از نظر خوش‌خنده بودن بده",
        "یه پیش‌بینی بامزه برای هفته آینده هر بازیکن بکن",
        "برای هر بازیکن یه شغل خیالی مناسب انتخاب کن",
        "یه کارت تبریک صوتی برای گروه بساز",
        "اسم هر بازیکن رو با یه صفت قشنگ ترکیب کن و بگو",
        "یه قانون خنده‌دار برای ادامه بازی پیشنهاد بده",
        "برای هر بازیکن یه آهنگ مناسب انتخاب کن و اسمش رو بگو",
        "یه جمله تشکر متفاوت برای هر بازیکن بنویس",
        "یه لیوان آب کامل بخور و ویس بفرست",
        "یه میوه بخور و مزه‌اش رو مثل منتقد غذا توصیف کن",
        "یه خوراکی رو با چشم بسته حدس بزن و نتیجه رو بگو",
        "یه ساندویچ ساده درست کن و عکسش رو بفرست",
        "یه لیوان چای یا دمنوش درست کن و عکس بفرست",
        "اسم پنج ادویه رو بگو و بگو کدوم رو بیشتر دوست داری",
        "یه میوه رو پوست بکن و عکسش رو بفرست",
        "مثل یه آشپز حرفه‌ای یه دستور پخت خیالی بگو",
        "یه بشقاب رو قشنگ بچین و عکس بفرست",
        "مزه سه خوراکی رو فقط با ایموجی توصیف کن",
        "یه نوشیدنی با وسایل خونه درست کن و اسم براش بذار",
        "آخرین چیزی که خوردی رو با جزئیات توصیف کن",
        "یه سیب یا پرتقال رو فقط با یه دست پوست بکن",
        "اسم ده تا غذای ایرانی رو توی پانزده ثانیه بگو",
        "یه دستور صبحانه سالم پیشنهاد بده و بنویس",
        "اگه سر سفره‌ای، یه عکس از میز غذات بفرست",
        "با خوراکی‌ها یه صورتک روی بشقاب بساز و عکس بفرست",
        "یه قاشق عسل یا مربا بخور و واکنش صورتت رو عکس بفرست",
        "اسم غذای موردعلاقه‌ات رو برعکس بنویس",
        "یه منوی خیالی برای رستوران خودت بنویس",
        "یه گره با بند کفشت بزن و باز کن سه بار سریع",
        "یه اوریگامی ساده با کاغذ بساز و عکس بفرست",
        "یه برج کارت یا کاغذ بساز و عکس بگیر",
        "یه موشک کاغذی بساز و پروازش بده",
        "با یه کش یا نخ یه شکل ستاره بساز",
        "یه بادکنک باد کن و روش یه صورت بکش",
        "یه گل کاغذی بساز و عکسش رو بفرست",
        "اسم خودت رو با حروف بریده از روزنامه بچین و عکس بفرست",
        "یه قاب عکس کاغذی بساز",
        "یه نشانه کتاب دست‌ساز درست کن و عکس بفرست",
        "با گیره‌های لباس یه حیوان بساز و عکس بگیر",
        "یه نقاشی با اثر انگشت بکش",
        "یه زنجیره کاغذی بساز و عکس بفرست",
        "یه جعبه کوچیک رو تزئین کن و عکس بفرست",
        "با لیوان‌ها یه برج بساز و عکس بگیر",
        "یه پروانه کاغذی بساز و عکسش رو بفرست",
        "روی یه سنگ کوچیک نقاشی بکش و عکس بفرست",
        "یه کیف کاغذی ساده بساز",
        "با چوب کبریت یا خلال یه خونه بساز و عکس بفرست",
        "یه تاج با برگ یا کاغذ بساز و عکس بگیر",
        "یه نقاشی مشترک با بازیکن بعدی شروع کن؛ نصفش رو بکش و بفرست",
        "پنج شیء هم‌رنگ توی اتاقت پیدا کن و عکسشون رو بفرست",
        "یه شیء رو پیدا کن که با حرف اول اسمت شروع بشه و عکس بفرست",
        "کوچیک‌ترین شیء اتاقت رو پیدا کن و عکس بفرست",
        "یه چیزی پیدا کن که ده سال قدمت داره و عکسش رو بفرست",
        "سه شیء آبی رنگ پیدا کن و کنار هم عکس بگیر",
        "یه کتاب با جلد قرمز پیدا کن و عکس بفرست",
        "قدیمی‌ترین عکست توی گالری رو توصیف کن",
        "یه شیء گرد پیدا کن و عکسش رو بفرست",
        "چیزی رو پیدا کن که بوی خوبی می‌ده و معرفیش کن",
        "یه گیاه یا گل توی خونه رو پیدا کن و عکس بفرست",
        "یه شیء که صدا می‌ده پیدا کن و صداش رو ویس بفرست",
        "آخرین کتابی که خوندی رو بیار و از جلدش عکس بفرست",
        "یه وسیله که کمتر استفاده می‌کنی رو پیدا کن و معرفیش کن",
        "سه تا چیز که امروز خوشحالت کرده پیدا کن و بنویس",
        "یه عکس از ساعت یا تقویم اتاقت بفرست",
        "یه شیء زرد رنگ پیدا کن و عکس بگیر",
        "یه چیزی که خودت ساختی رو پیدا کن و عکسش رو بفرست",
        "نرم‌ترین شیء اتاقت رو پیدا کن و معرفیش کن",
        "یه یادگاری قدیمی رو پیدا کن و داستانش رو بگو",
    ],
    "en": [
        "Send a voice message singing a line of any song.",
        "Send just one emoji to the last person you chatted with and see what they say.",
        "Talk using only emojis for one minute.",
        "Send a photo of whatever is in front of you right now.",
        "Name 10 cities in 10 seconds.",
        "Tell a joke (if it's not funny, try again!).",
        "Say your name 3 times fast without a mistake.",
        "Send a voice message imitating an animal.",
        "Write a nice compliment to a friend.",
        "Set a funny profile picture for one hour.",
        "Send a thank-you message to a family member.",
        "Do ten push-ups or sit-ups and tell us you did it!",
        "Drink a glass of water in one go.",
        "Close your eyes for 30 seconds and say what you hear.",
        "Shout «I'm the best!» as loud as you can.",
        "Draw a simple robot and send a photo of it.",
        "Tell a funny memory in 3 sentences.",
        "Send a voice note with the alphabet backwards as far as you can in one voice note.",
        "Send a voice note with a tongue twister three times without stopping: 'She sells seashells by the seashore'.",
        "Send a voice note with a tongue twister three times: 'Peter Piper picked a peck of pickled peppers'.",
        "Send a voice note with a tongue twister twice: 'Red lorry, yellow lorry'.",
        "Send a voice note with a tongue twister twice: 'Unique New York, unique New York'.",
        "Send a voice note with your full name spelled out loud, letter by letter, in a voice note.",
        "Send a voice note with a dramatic movie-trailer narration of what you had for breakfast.",
        "Send a voice note with a sports commentator describing an imaginary football goal.",
        "Send a voice note with a weather forecast for tomorrow, in the style of a TV presenter.",
        "Send a voice note with a robot voice reading the last sentence you typed today.",
        "Send a voice note with an opera-style version of 'Happy Birthday' in a voice note.",
        "Send a voice note with the chorus of a song you like, sung in a voice note.",
        "Send a voice note with a lullaby version of a fast, upbeat song in a voice note.",
        "Send a voice note with a rap made up on the spot about a banana.",
        "Send a voice note with a poem of four lines about the moon, read aloud in a voice note.",
        "Send a voice note with a poem of four lines about your phone, read aloud in a voice note.",
        "Send a voice note with a short story in exactly five sentences, told in a voice note.",
        "Send a voice note with counting from one to thirty in your best whisper voice.",
        "Send a voice note with counting from thirty down to one as fast as you can.",
        "Send a voice note with your best evil-villain laugh, followed by a hero laugh.",
        "Send a voice note with a pirate captain giving orders to the group in a voice note.",
        "Send a voice note with a tour guide welcoming everyone to an imaginary museum of socks.",
        "Send a voice note with a cooking-show host explaining how to make a sandwich.",
        "Send a voice note with a news anchor reporting that a cat has won a chess game.",
        "Send a voice note with an auctioneer selling an invisible hat, in a voice note.",
        "Send a voice note with a detective describing a mystery about a missing cookie.",
        "Send a voice note with a teacher giving the class a very serious lesson about pencils.",
        "Send a voice note with a superhero introducing themselves and their sillies superpower.",
        "Send a voice note with a dragon trying to order pizza, in a voice note.",
        "Send a voice note with a sleepy sloth explaining why it is late, in a voice note.",
        "Send a voice note with the sounds of a whole farmyard, one animal after another.",
        "Send a voice note with beatboxing for at least ten seconds in a voice note.",
        "Send a voice note with humming a famous song until someone in the group guesses it.",
        "Send a voice note with whistling or humming your favorite tune in a voice note.",
        "Send a voice note with saying 'hello' in as many languages as you know, in one voice note.",
        "Send a voice note with a tongue twister of your own invention, said twice in a voice note.",
        "Send a voice note with an advertisement for an imaginary toothpaste that makes you dance.",
        "Send a voice note with a motivational speech for a team of penguins, in a voice note.",
        "Send a voice note with reading a shopping list like it is a Shakespeare play.",
        "Send a voice note with a voice note where every word starts with the letter S, at least eight words.",
        "Draw a cat wearing sunglasses on paper, take a photo of it, and send the photo to the group.",
        "Draw a house on a floating island on paper, take a photo of it, and send the photo to the group.",
        "Draw a robot drinking tea on paper, take a photo of it, and send the photo to the group.",
        "Draw a dragon made of triangles on paper, take a photo of it, and send the photo to the group.",
        "Draw your dream car on paper, take a photo of it, and send the photo to the group.",
        "Draw a superhero whose power is making toast on paper, take a photo of it, and send the photo to the group.",
        "Draw a penguin at the beach on paper, take a photo of it, and send the photo to the group.",
        "Draw a castle on a cloud on paper, take a photo of it, and send the photo to the group.",
        "Draw a fish with legs going for a walk on paper, take a photo of it, and send the photo to the group.",
        "Draw a tree with a door and windows on paper, take a photo of it, and send the photo to the group.",
        "Draw a rocket shaped like a carrot on paper, take a photo of it, and send the photo to the group.",
        "Draw a smiling sun wearing a hat on paper, take a photo of it, and send the photo to the group.",
        "Draw a map of an imaginary treasure island on paper, take a photo of it, and send the photo to the group.",
        "Draw a monster that is friendly and fluffy on paper, take a photo of it, and send the photo to the group.",
        "Draw a self-portrait using only circles on paper, take a photo of it, and send the photo to the group.",
        "Draw a bicycle for a giant on paper, take a photo of it, and send the photo to the group.",
        "Draw an underwater city on paper, take a photo of it, and send the photo to the group.",
        "Draw a hot-air balloon shaped like a strawberry on paper, take a photo of it, and send the photo to the group.",
        "Draw a wizard's hat covered in stars on paper, take a photo of it, and send the photo to the group.",
        "Draw a snowman in summer clothes on paper, take a photo of it, and send the photo to the group.",
        "Draw a bridge between two mountains on paper, take a photo of it, and send the photo to the group.",
        "Draw a lighthouse on a tiny island on paper, take a photo of it, and send the photo to the group.",
        "Draw a fox reading a book on paper, take a photo of it, and send the photo to the group.",
        "Draw a cupcake castle on paper, take a photo of it, and send the photo to the group.",
        "Draw a train travelling through the clouds on paper, take a photo of it, and send the photo to the group.",
        "Draw a garden where the flowers have faces on paper, take a photo of it, and send the photo to the group.",
        "Draw a pirate ship with a rainbow sail on paper, take a photo of it, and send the photo to the group.",
        "Draw a clock that is melting, like in a famous painting on paper, take a photo of it, and send the photo to the group.",
        "Draw a pair of shoes that can fly on paper, take a photo of it, and send the photo to the group.",
        "Draw a campsite under a sky full of stars on paper, take a photo of it, and send the photo to the group.",
        "Draw a turtle carrying a tiny house on its shell on paper, take a photo of it, and send the photo to the group.",
        "Draw a keyboard where the keys are made of candy on paper, take a photo of it, and send the photo to the group.",
        "Draw a portrait of a friend using only five lines on paper, take a photo of it, and send the photo to the group.",
        "Draw a new emoji that does not exist yet on paper, take a photo of it, and send the photo to the group.",
        "Draw a flag for an imaginary country on paper, take a photo of it, and send the photo to the group.",
        "Draw a maze that a mouse must solve on paper, take a photo of it, and send the photo to the group.",
        "Draw a lighthouse keeper's cat on paper, take a photo of it, and send the photo to the group.",
        "Draw an ice-cream mountain on paper, take a photo of it, and send the photo to the group.",
        "Draw a superhero logo with your initials on paper, take a photo of it, and send the photo to the group.",
        "Draw a scene from your favorite movie in stick figures on paper, take a photo of it, and send the photo to the group.",
        "Send a voice note imitating a cat meowing for food.",
        "Send a voice note imitating a dog barking at the mail.",
        "Send a voice note imitating a cow in a field.",
        "Send a voice note imitating a rooster at sunrise.",
        "Send a voice note imitating a frog by a pond.",
        "Send a voice note imitating a duck quacking.",
        "Send a voice note imitating a horse neighing.",
        "Send a voice note imitating a sheep in the hills.",
        "Send a voice note imitating a pig snorting.",
        "Send a voice note imitating an owl at night.",
        "Send a voice note imitating a monkey at the zoo.",
        "Send a voice note imitating a lion roaring softly.",
        "Send a voice note imitating a bee buzzing around a flower.",
        "Send a voice note imitating a snake hissing.",
        "Send a voice note imitating a wolf howling at the moon.",
        "Send a voice note imitating a chicken clucking.",
        "Send a voice note imitating a rain storm starting and getting heavier.",
        "Send a voice note imitating a car engine that will not start.",
        "Send a voice note imitating a kettle coming to the boil.",
        "Send a voice note imitating a creaky old door opening.",
        "Send a voice note imitating a basketball bouncing down stairs.",
        "Send a voice note imitating a computer starting up in the 1990s.",
        "Send a voice note imitating a drum solo on a table.",
        "Send a voice note imitating a trumpet playing a fanfare.",
        "Send a voice note imitating a violin playing a sad tune.",
        "Send a voice note imitating a train arriving at a station.",
        "Send a voice note imitating a phone vibrating on a wooden table.",
        "Send a voice note imitating popcorn popping in a pan.",
        "Send a voice note imitating a clock ticking faster and faster.",
        "Send a voice note imitating a baby elephant trumpeting.",
        "Do 10 push-ups now and report honestly how many you managed in good form.",
        "Do 15 squats and send a message when you finish.",
        "Hold a plank for 30 seconds and tell the group your time.",
        "Do 20 jumping jacks and send a star emoji when done.",
        "Balance on one leg for 45 seconds without holding anything.",
        "Balance a book on your head and walk ten steps without it falling.",
        "Do 10 sit-ups and report how they felt.",
        "Spin around five times, then try to type your name correctly in one try.",
        "Hold your arms straight out to the sides for one full minute.",
        "Do 12 lunges, six on each leg, and confirm when finished.",
        "Try to touch your toes ten times without bending your knees more than a little.",
        "Stand up and sit down on a chair 15 times as fast as you safely can, and report your time.",
        "Do a wall sit for 40 seconds and tell the group if you made it.",
        "Hop on one foot ten times, then switch feet and do ten more.",
        "Walk around your room heel-to-toe in a straight line, like a tightrope walker, three times.",
        "Juggle two soft objects, like socks, for at least ten seconds and report your best attempt.",
        "Do 8 push-ups against a wall and send a checkmark when done.",
        "Stretch and try to make your fingertips reach as high as possible; hold for 20 seconds.",
        "Do 25 star jumps spread across the next two minutes and confirm completion.",
        "Try the chair pose from yoga for 30 seconds and describe how it felt.",
        "Type the next message using only emojis, no words at all.",
        "Send a message where every word begins with the same letter.",
        "Write a two-line poem about cheese and send it to the group.",
        "Write a four-line poem about rain and send it to the group.",
        "Write a short advertisement for tap water as if it were a luxury product.",
        "Describe your day so far using exactly ten words.",
        "Send the group a riddle and wait for someone to solve it.",
        "Invent a new word, give its definition, and use it in a sentence.",
        "Write a thank-you note to your shoes and send it to the group.",
        "Write a love letter to your favorite snack, keeping it funny and clean.",
        "Send a message typed entirely with your non-dominant hand.",
        "Send a message typed with your eyes closed, then send a corrected version.",
        "Write your name backwards and build a silly sentence from its letters.",
        "Create a three-emoji story and let the group guess what happens.",
        "Send five emojis that describe your current mood, in order.",
        "Write a haiku about a cat and send it to the group.",
        "Write a haiku about winter and send it to the group.",
        "Make up a headline for tomorrow's news about a heroic duck.",
        "Write a one-sentence review of the last movie you watched.",
        "Write a one-sentence review of your own cooking.",
        "Invent a slogan for a shop that sells only umbrellas.",
        "Invent a name and slogan for a band made up of your group members.",
        "Send a message using no letter 'e' anywhere in it, at least eight words long.",
        "Send a message where each sentence is shorter than the one before it.",
        "Translate 'the cat is on the roof' into any other language you know and send it.",
        "Write a tongue twister about pickles and send it as text.",
        "Write a short dialogue between a spoon and a fork and send it.",
        "Describe a pizza using only words that start with vowels in your first sentence.",
        "Send the group a fun fact you are confident is true.",
        "Write a weather report for an imaginary planet and send it.",
        "Create an acronym from the word 'BANANA' and send it.",
        "Create an acronym from the word 'ROBOT' and send it.",
        "Write a six-word story about a brave mouse and send it.",
        "Write a six-word story about a lost umbrella and send it.",
        "Send a message describing your hairstyle as if it were a landscape.",
        "Rename everyone in the group with friendly superhero names and send the list.",
        "Write a short product review for an ordinary pencil, giving it five stars.",
        "Write a formal complaint letter to the rain for ruining imaginary plans.",
        "Send a text that rhymes in every line, at least four lines.",
        "Write the alphabet with one letter missing on purpose and let the group find it.",
        "Send a kind message to a friend thanking them for something specific, then tell the group you did it.",
        "Send a friend a funny animal picture or emoji and report their reaction in one word.",
        "Send a family member a message saying you appreciate them, then confirm in the group.",
        "Send a friend a compliment about something they are good at.",
        "Send a friend a joke you made up yourself and share whether they laughed.",
        "Send a friend a message recommending a song you love, and say why.",
        "Send a friend a good-morning or good-evening message with three cheerful emojis.",
        "Send a friend a photo of something beautiful you saw recently, like a sunset or a flower.",
        "Send a friend a message asking about their day, and really listen to the answer.",
        "Send a family member a voice note saying something kind in a funny voice.",
        "Send a friend a memory you share and tell them it still makes you smile.",
        "Send a friend an invitation to do something simple together this week, like a walk.",
        "Send a friend a message in a language neither of you speaks well, using a dictionary app.",
        "Send a friend the first line of a story and ask them to add the next line.",
        "Send a friend a riddle and promise to reveal the answer in ten minutes.",
        "Change your profile photo to a picture of a cartoon animal for the next ten minutes.",
        "Change your profile photo to a photo of a flower or plant for the next ten minutes.",
        "Set your status or bio to a funny movie quote for the next hour.",
        "Set your status or bio to 'Professional snack taster' for the next hour.",
        "Set your status or bio to a line from a song you like for the rest of the day.",
        "Take a photo of the view from the nearest window and send it to the group.",
        "Take a photo of something blue closest to you and send it to the group.",
        "Take a photo of the oldest object near you and explain it in one sentence.",
        "Take a selfie making your silliest face and send it to the group.",
        "Take a photo of your shoes and give them a fashion review in the group.",
        "Find a shape in the clouds or in a pattern nearby, photograph it, and tell the group what you see.",
        "Take a photo of a book you own and recommend it in one sentence.",
        "Take a photo of your favorite mug or cup and tell its story.",
        "Arrange five small objects into a smiley face, photograph it, and send it.",
        "Build the tallest tower you can from books or cushions, photograph it, and send it.",
        "Make a paper plane, write a kind word on it, photograph it, and send the photo.",
        "Fold a piece of paper into any origami shape you can manage, photograph it, and send it.",
        "Write the word 'HELLO' in your best handwriting, photograph it, and send it.",
        "Write a kind note on paper, photograph it, and send it to the group.",
        "Draw a moustache on your finger, photograph it as a 'portrait', and send it.",
        "Act out an animal in a voice note using only sounds, and let the group guess which animal.",
        "Pretend to be a robot learning to dance and describe your moves in a voice note.",
        "Narrate your next two minutes like a nature documentary about yourself, in a voice note.",
        "Sing the alphabet song as if it were a dramatic opera, in a voice note.",
        "Sing 'Twinkle Twinkle Little Star' as if it were a rock song, in a voice note.",
        "Tell a joke in your most serious voice in a voice note, without laughing.",
        "Read the ingredients list of a food package like breaking news, in a voice note.",
        "Give a one-minute talk about why socks are important, in a voice note.",
        "Give a one-minute talk defending the honor of broccoli, in a voice note.",
        "Explain how to tie shoelaces to an imaginary alien, in a voice note.",
        "Describe an imaginary sport you invented, including its rules, in the group chat.",
        "Invent a dance move, name it, and describe it step by step in the group chat.",
        "Mime brushing a giant elephant's teeth and describe the scene in a message afterwards.",
        "Pretend the floor is lava for the next minute and report how you crossed your room.",
        "Speak only in questions for your next three messages in the group.",
        "End your next three group messages with the word 'banana'.",
        "Start your next three group messages with 'Once upon a time'.",
        "Use a different emoji at the end of every message for the rest of this round.",
        "Reply to the next five group messages using only GIF-free text reactions like 'wow' in creative ways.",
        "Call a soft toy or object by a formal title, like 'Sir Biscuit', for the rest of the round and use it in a message.",
        "Write the next group message as if you are a medieval knight reporting to a king.",
        "Write the next group message as if you are a pirate who has found a sandwich.",
        "Write the next group message in the style of a sports headline.",
        "Write the next group message as a rhyming couplet.",
        "Invent a secret handshake you could do alone on camera-free chat by describing it in five steps.",
        "Create a new group nickname for yourself that is funny and grand, and announce it formally.",
        "Host a 30-second imaginary award ceremony in a voice note, giving an award to your own shoes.",
        "Announce the start of an imaginary race between two houseplants, in a voice note.",
        "Give a guided tour of your desk or table in a voice note, as if it were a famous landmark.",
        "Retell a fairy tale in exactly three messages, changing the ending to something funny.",
        "Send a voice note counting your breaths out loud up to twenty, slowly and calmly.",
        "Take a photo of something round, something square, and something triangular near you, all in one picture.",
        "Write a four-line poem about a refrigerator and send it to the group.",
        "Do 10 gentle arm circles forward and 10 backward, then send a thumbs-up emoji.",
        "Send a voice note saying the days of the week in reverse order without pausing.",
        "Invent a recipe using only three imaginary ingredients and post it in the group.",
        "Take a photo of a shadow that looks like an animal and tell the group what animal you see.",
        "Write a birthday message for an imaginary person named Captain Mango and send it to the group.",
        "Send a voice note humming the tune of a doorbell, a car horn, and a bird song, one after another.",
        "Spell the longest word you know out loud in a voice note, then use it in a sentence.",
        "Write a two-sentence horror-free mystery about a missing sock and send it to the group.",
        "Do a slow-motion walk across your room and then describe it in the group like a movie scene.",
        "Send a message listing five things you can hear right now, in order from quietest to loudest.",
        "Create a flag using emojis only and explain what each part means.",
        "Take a photo of your hand next to an object to show how big or small it is, and send it.",
        "Write a short slogan for a library and send it to the group.",
        "Send a voice note reading the alphabet in a whisper, then again in your loudest safe indoor voice.",
        "Name five countries in ten seconds in a voice note, starting the timer yourself.",
        "Write a thank-you speech for winning an imaginary award for best laugh, and send it.",
        "Do 15 gentle heel raises while holding a chair for balance, then confirm in the group.",
        "Photograph a pattern made by arranging pens or pencils in a star shape and send it.",
        "Send a voice note where you say a different fruit on every count from one to ten.",
        "Write a one-line review of the weather today as if it were a hotel guest.",
        "Invent a new holiday, give it a name and one tradition, and announce it in the group.",
        "Send a message describing a cloud as if it were a character in a story, in three sentences.",
    ],
}


def td_markup(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(user_id, "td_truth"), callback_data="td:truth"),
         InlineKeyboardButton(t(user_id, "td_dare"), callback_data="td:dare")],
        [InlineKeyboardButton(t(user_id, "td_rand"), callback_data="td:rand")],
    ])


async def td_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    kind = q.data.split(":")[1]
    if kind == "rand":
        kind = random.choice(["truth", "dare"])
    lang = user_lang(uid)
    pool = (TD_TRUTH if kind == "truth" else TD_DARE)[lang]
    deck_key = f"td_deck_{kind}_{lang}"
    deck = [i for i in context.user_data.get(deck_key, []) if i < len(pool)]
    if not deck:
        deck = list(range(len(pool)))
        random.shuffle(deck)
    item = pool[deck.pop()]
    context.user_data[deck_key] = deck
    title = t(uid, "td_truth") if kind == "truth" else t(uid, "td_dare")
    await q.answer()
    try:
        await q.edit_message_text(f"{title}\n\n{item}", reply_markup=td_markup(uid))
    except BadRequest as e:
        logging.warning("td edit failed: %s", e)



# ===================== HOKM (حکم) =====================
# Standard Iranian Hokm. 4P: two fixed teams, حاکم picks trump from his
# first 5 cards, deal 5-4-4, first to 7 tricks ends the hand, scoring
# 1 / 2 (kot by ruler team) / 3 (ruler team kotted), match to 7 points.
# 2P: Pagat variant — 5 cards each, trump, ruler discards 3 / other 2,
# then alternating stock draws (see one card: keep it and discard the
# next unseen, or discard it and must keep the next) up to 13 cards each.

HK_SUITS = ["s", "h", "d", "c"]
HK_SUIT_EMOJI = {"s": "♠️", "h": "♥️", "d": "♦️", "c": "♣️"}
HK_RANK_LABEL = {11: "J", 12: "Q", 13: "K", 14: "A"}
HK_SEAT_NAMES = {
    "fa": {4: ["تو", "حریف راست", "یارت", "حریف چپ"], 2: ["تو", "حریف"]},
    "en": {4: ["You", "Right rival", "Your partner", "Left rival"], 2: ["You", "Rival"]},
}


def hk_card(card):
    suit, rank = card[0], int(card[1:])
    return suit, rank


def hk_card_str(card):
    suit, rank = hk_card(card)
    return f"{HK_RANK_LABEL.get(rank, str(rank))}{HK_SUIT_EMOJI[suit]}"


def hk_sort(hand):
    order = {s: i for i, s in enumerate(HK_SUITS)}
    return sorted(hand, key=lambda c: (order[c[0]], -int(c[1:])))


HK_SUIT_NAMES = {
    "fa": {"s": "پیک", "h": "دل", "d": "خشت", "c": "گشنیز"},
    "en": {"s": "Spades", "h": "Hearts", "d": "Diamonds", "c": "Clubs"},
}


def hk_hand_str(hand, lang="fa"):
    names = HK_SUIT_NAMES.get(lang, HK_SUIT_NAMES["fa"])
    groups = {}
    for c in hk_sort(hand):
        groups.setdefault(c[0], []).append(c)
    lines = []
    for s in HK_SUITS:
        if s in groups:
            tokens = " ".join(hk_card_str(c) for c in groups[s])
            lines.append(f"{HK_SUIT_EMOJI[s]} {names[s]}: \u200e{tokens}")
    return "\n".join(lines) if lines else "—"


def hk_deck():
    return [f"{s}{r}" for s in HK_SUITS for r in range(2, 15)]


def hk_team(seat, mode):
    return seat % 2 if mode == 4 else seat


def hk_legal(hand, trick):
    if not trick:
        return list(hand)
    led = trick[0][1][0]
    same = [c for c in hand if c[0] == led]
    return same if same else list(hand)


def hk_trick_winner(trick, trump):
    best_seat, best_card = trick[0]
    for seat, card in trick[1:]:
        cs, cr = hk_card(card)
        bs, br = hk_card(best_card)
        if cs == bs:
            if cr > br:
                best_seat, best_card = seat, card
        elif cs == trump:
            best_seat, best_card = seat, card
    return best_seat


def hk_suit_score(cards, suit):
    mine = [int(c[1:]) for c in cards if c[0] == suit]
    pts = {14: 6, 13: 5, 12: 4, 11: 3, 10: 2}
    return sum(pts.get(r, 1) for r in mine) + 2 * len(mine)


def hk_ai_trump(five):
    return max(HK_SUITS, key=lambda s: hk_suit_score(five, s))


def hk_ai_discard(hand, trump, n):
    def keep_value(c):
        suit, rank = hk_card(c)
        suit_len = sum(1 for x in hand if x[0] == suit)
        v = rank + 2 * suit_len
        if suit == trump:
            v += 100
        return v
    return sorted(hand, key=keep_value)[:n]


def hk_ai_draw_keep(card, hand, trump):
    suit, rank = hk_card(card)
    if suit == trump:
        trumps = sum(1 for x in hand if x[0] == trump)
        return rank >= 7 or trumps < 3
    if rank >= 12:
        return True
    same = sum(1 for x in hand if x[0] == suit)
    return same >= 2 and rank >= 9


def hk_ai_play(g, seat):
    hand = g["hands"][seat]
    trick = g["trick"]
    trump = g["trump"]
    mode = g["mode"]
    legal = hk_legal(hand, trick)
    if not trick:
        # leading the trick
        by_suit = {}
        for c in hand:
            by_suit.setdefault(c[0], []).append(c)
        trumps = by_suit.get(trump, [])
        if len(trumps) >= 4 and any(int(c[1:]) == 14 for c in trumps) \
                and any(int(c[1:]) == 13 for c in trumps):
            return max(trumps, key=lambda c: int(c[1:]))
        non_trump = {s: cs for s, cs in by_suit.items() if s != trump} or by_suit
        with_ace = [(s, cs) for s, cs in non_trump.items() if any(int(c[1:]) == 14 for c in cs)]
        if with_ace:
            s, cs = max(with_ace, key=lambda kv: len(kv[1]))
            return max(cs, key=lambda c: int(c[1:]))
        with_king = [(s, cs) for s, cs in non_trump.items() if any(int(c[1:]) == 13 for c in cs) and len(cs) >= 3]
        if with_king:
            s, cs = max(with_king, key=lambda kv: len(kv[1]))
            return max(cs, key=lambda c: int(c[1:]))
        s, cs = max(non_trump.items(), key=lambda kv: len(kv[1]))
        return min(cs, key=lambda c: int(c[1:]))
    win_seat = hk_trick_winner(trick, trump)
    my_team = hk_team(seat, mode)
    partner_winning = hk_team(win_seat, mode) == my_team
    lowest = min(legal, key=lambda c: int(c[1:]))
    if partner_winning:
        non_trump = [c for c in legal if c[0] != trump]
        return min(non_trump or legal, key=lambda c: int(c[1:]))
    win_card = dict(trick)[win_seat]
    ws, wr = hk_card(win_card)
    winners = []
    for c in legal:
        cs, cr = hk_card(c)
        if cs == ws and cr > wr:
            winners.append(c)
        elif cs == trump and ws != trump:
            winners.append(c)
    last_to_act = len(trick) == (mode - 1)
    if winners:
        cheap = min(winners, key=lambda c: (0 if c[0] == ws else 1, int(c[1:])))
        cs, cr = hk_card(cheap)
        if last_to_act:
            return cheap
        if cs == trump and ws != trump:
            trick_value = max(int(c[1:]) for _, c in trick)
            if cr <= 10 and trick_value >= 11:
                return cheap
        elif cr - wr <= 4:
            return cheap
    if lowest[0] == trump and len([c for c in legal if c[0] != trump]) > 0:
        non_trump = [c for c in legal if c[0] != trump]
        return min(non_trump, key=lambda c: int(c[1:]))
    return lowest


def hk_new_game(mode):
    return {
        "mode": mode, "scores": [0, 0], "hakem": None, "dealer": None,
        "phase": "setup", "trump": None, "hands": {}, "stock": [],
        "trick": [], "leader": 0, "turn": 0, "tricks": [0, 0],
        "last": "", "hand_no": 0, "discard_sel": [], "draw_card": None,
        "pending_rest": [],
    }


def hk_start_hand(uid, g):
    mode = g["mode"]
    n = mode
    g["hand_no"] += 1
    g["tricks"] = [0, 0]
    g["trick"] = []
    g["trump"] = None
    g["discard_sel"] = []
    g["draw_card"] = None
    deck = hk_deck()
    random.shuffle(deck)
    if g["hakem"] is None:
        # first hand: deal face-up around until the first ace appears
        pos = 0
        while True:
            card = deck[pos]
            seat = pos % n
            pos += 1
            if card[1:] == "14":
                g["hakem"] = seat
                break
        random.shuffle(deck)
    g["dealer"] = (g["hakem"] - 1) % n
    hakem = g["hakem"]
    hands = {s: [] for s in range(n)}
    if mode == 4:
        idx = 0
        for _ in range(5):
            for k in range(n):
                hands[(hakem + k) % n].append(deck[idx])
                idx += 1
        g["pending_rest"] = deck[idx:]
    else:
        idx = 0
        for _ in range(5):
            for k in range(n):
                hands[(hakem + k) % n].append(deck[idx])
                idx += 1
        g["stock"] = deck[idx:]
    g["hands"] = hands
    g["phase"] = "trump"
    g["last"] = ""
    if hakem != 0:
        g["trump"] = hk_ai_trump(hands[hakem])
        hk_after_trump(uid, g)


def hk_after_trump(uid, g):
    mode = g["mode"]
    n = mode
    hakem = g["hakem"]
    if mode == 4:
        rest = g["pending_rest"]
        idx = 0
        for batch in (4, 4):
            for _ in range(batch):
                for k in range(n):
                    g["hands"][(hakem + k) % n].append(rest[idx])
                    idx += 1
        g["pending_rest"] = []
        for s in range(n):
            g["hands"][s] = hk_sort(g["hands"][s])
        g["phase"] = "play"
        g["leader"] = hakem
        g["turn"] = hakem
    else:
        g["phase"] = "discard"
        for seat in (hakem, 1 - hakem):
            if seat != 0:
                need = 3 if seat == hakem else 2
                for c in hk_ai_discard(g["hands"][seat], g["trump"], need):
                    g["hands"][seat].remove(c)
        # the human (seat 0) discards through the UI; the discard-confirm
        # handler then calls hk_begin_draw


def hk_begin_draw(uid, g):
    g["phase"] = "draw"
    g["turn"] = g["hakem"]
    hk_advance_draw(uid, g)


def hk_draw_step_ai(g, seat):
    card = g["stock"].pop(0)
    if hk_ai_draw_keep(card, g["hands"][seat], g["trump"]):
        g["hands"][seat].append(card)
        if g["stock"]:
            g["stock"].pop(0)
    else:
        if g["stock"]:
            g["hands"][seat].append(g["stock"].pop(0))
    g["hands"][seat] = hk_sort(g["hands"][seat])


def hk_advance_draw(uid, g):
    guard = 0
    while g["stock"] and guard < 60:
        guard += 1
        seat = g["turn"]
        if seat == 0:
            if g["draw_card"] is None:
                g["draw_card"] = g["stock"].pop(0)
            return
        hk_draw_step_ai(g, seat)
        g["turn"] = 1 - seat
    if not g["stock"]:
        g["draw_card"] = None
        g["phase"] = "play"
        g["leader"] = g["hakem"]
        g["turn"] = g["hakem"]


def hk_apply_play(uid, g, seat, card):
    mode = g["mode"]
    n = mode
    g["hands"][seat].remove(card)
    g["trick"].append([seat, card])
    if len(g["trick"]) < n:
        g["turn"] = (seat + 1) % n
        return
    win = hk_trick_winner(g["trick"], g["trump"])
    wteam = hk_team(win, mode)
    g["tricks"][wteam] += 1
    lang = user_lang(uid)
    name = HK_SEAT_NAMES[lang][mode][win]
    win_card = dict(g["trick"])[win]
    g["last"] = t(uid, "hk_ev_trick", name=name, card=hk_card_str(win_card))
    g["trick"] = []
    g["leader"] = win
    g["turn"] = win
    if g["tricks"][0] >= 7 or g["tricks"][1] >= 7:
        hk_finish_hand(uid, g)


def hk_finish_hand(uid, g):
    mode = g["mode"]
    winner = 0 if g["tricks"][0] >= 7 else 1
    loser_tricks = g["tricks"][1 - winner]
    hakem_team = hk_team(g["hakem"], mode)
    if loser_tricks == 0:
        pts = 2 if winner == hakem_team else 3
        key = "hk_ev_kot" if winner == hakem_team else "hk_ev_hakem_kot"
    else:
        pts = 1
        key = "hk_ev_hand_win" if winner == 0 else "hk_ev_hand_lose"
    g["scores"][winner] += pts
    g["last_hand"] = t(uid, key, pts=pts,
                       a=g["tricks"][0], b=g["tricks"][1])
    add_xp(uid, 5 if winner == 0 else 2)
    if g["scores"][0] >= 7 or g["scores"][1] >= 7:
        g["phase"] = "match_over"
        if g["scores"][0] >= 7:
            add_xp(uid, 15)
    else:
        g["phase"] = "hand_over"
        if winner != hakem_team:
            g["hakem"] = (g["hakem"] + 1) % mode


def hk_advance(uid, g):
    guard = 0
    while g["phase"] == "play" and g["turn"] != 0 and guard < 120:
        guard += 1
        seat = g["turn"]
        card = hk_ai_play(g, seat)
        hk_apply_play(uid, g, seat, card)


def hk_render(uid, g):
    lang = user_lang(uid)
    mode = g["mode"]
    names = HK_SEAT_NAMES[lang][mode]
    title = t(uid, "hk_title4" if mode == 4 else "hk_title2")
    lines = [f"{title} • {t(uid, 'hk_round', n=g['hand_no'])}"]
    lines.append(t(uid, "hk_score", a=g["scores"][0], b=g["scores"][1]))
    lines.append(t(uid, "hk_tricks_line", a=g["tricks"][0], b=g["tricks"][1]))
    if g["trump"]:
        lines.append(t(uid, "hk_trump_line", suit=HK_SUIT_EMOJI[g["trump"]],
                       suitname=t(uid, f"hk_suit_{g['trump']}"),
                       hakem=names[g["hakem"]]))
    if g.get("last"):
        lines.append(f"▫️ {g['last']}")
    phase = g["phase"]
    kb = []
    if phase == "trump":
        lines.append("")
        lines.append(t(uid, "hk_your5", hand=hk_hand_str(g["hands"][0], user_lang(uid))))
        lines.append(t(uid, "hk_choose_trump"))
        kb.append([InlineKeyboardButton(
            f"{HK_SUIT_EMOJI[s]} {t(uid, f'hk_suit_{s}')}", callback_data=f"hk:t:{s}")
            for s in HK_SUITS])
    elif phase == "discard":
        need = 3 if g["hakem"] == 0 else 2
        sel = g["discard_sel"]
        lines.append("")
        lines.append(t(uid, "hk_your5", hand=hk_hand_str(g["hands"][0], user_lang(uid))))
        lines.append(t(uid, "hk_discard_ask", n=need, m=len(sel)))
        row = []
        for c in hk_sort(g["hands"][0]):
            mark = "✔️" if c in sel else ""
            row.append(InlineKeyboardButton(f"{mark}{hk_card_str(c)}", callback_data=f"hk:d:{c}"))
        kb.append(row)
        kb.append([InlineKeyboardButton(t(uid, "hk_discard_confirm"), callback_data="hk:dc")])
    elif phase == "draw":
        lines.append("")
        lines.append(t(uid, "hk_stock_line", n=len(g["stock"]) + (1 if g["draw_card"] else 0)))
        lines.append(t(uid, "hk_your_hand", hand=hk_hand_str(g["hands"][0], user_lang(uid))))
        if g["draw_card"]:
            lines.append(t(uid, "hk_draw_ask", card=hk_card_str(g["draw_card"])))
            kb.append([InlineKeyboardButton(t(uid, "hk_draw_keep"), callback_data="hk:k"),
                       InlineKeyboardButton(t(uid, "hk_draw_reject"), callback_data="hk:r")])
    elif phase in ("play", "hand_over", "match_over"):
        lines.append("")
        lines.append(t(uid, "hk_current_trick"))
        played = dict(g["trick"])
        for s in range(mode):
            mark = "👑" if s == g["hakem"] else "•"
            card = hk_card_str(played[s]) if s in played else "—"
            lines.append(f"{mark} {names[s]}: {card}")
        if phase == "play":
            lines.append("")
            if g["turn"] == 0:
                lines.append(t(uid, "hk_turn_you"))
            else:
                lines.append(t(uid, "hk_turn_other", name=names[g["turn"]]))
            lines.append(t(uid, "hk_your_hand", hand=hk_hand_str(g["hands"][0], user_lang(uid))))
            groups = {}
            for c in hk_sort(g["hands"][0]):
                groups.setdefault(c[0], []).append(c)
            for s in HK_SUITS:
                cards = groups.get(s, [])
                for i in range(0, len(cards), 6):
                    kb.append([InlineKeyboardButton(hk_card_str(c), callback_data=f"hk:p:{c}")
                               for c in cards[i:i + 6]])
        elif phase == "hand_over":
            lines.append("")
            lines.append(g.get("last_hand", ""))
            kb.append([InlineKeyboardButton(t(uid, "hk_next_hand"), callback_data="hk:n")])
        else:
            lines.append("")
            lines.append(g.get("last_hand", ""))
            lines.append(t(uid, "hk_match_win" if g["scores"][0] >= 7 else "hk_match_lose",
                           a=g["scores"][0], b=g["scores"][1]))
            kb.append([InlineKeyboardButton(t(uid, "hk_play_again"), callback_data="hk:again")])
    if phase not in ("match_over",):
        kb.append([InlineKeyboardButton(t(uid, "hk_quit"), callback_data="hk:q")])
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def hk_show(q, uid, g):
    text, kb = hk_render(uid, g)
    try:
        await q.edit_message_text(text, reply_markup=kb)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            logging.warning("hk edit failed: %s", e)


async def hokm_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    data = q.data[3:]
    g = context.user_data.get("hokm")
    if data in ("m2", "m4"):
        g = hk_new_game(2 if data == "m2" else 4)
        context.user_data["hokm"] = g
        hk_start_hand(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await q.answer()
        await hk_show(q, uid, g)
        return
    if g is None:
        await q.answer(t(uid, "hk_no_game"), show_alert=True)
        return
    if data == "q":
        context.user_data.pop("hokm", None)
        await q.answer()
        try:
            await q.edit_message_text(t(uid, "hk_quit_done"))
        except BadRequest:
            pass
        return
    if data == "again":
        g = hk_new_game(g["mode"])
        context.user_data["hokm"] = g
        hk_start_hand(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await q.answer()
        await hk_show(q, uid, g)
        return
    if data == "n" and g["phase"] == "hand_over":
        hk_start_hand(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await q.answer()
        await hk_show(q, uid, g)
        return
    if data.startswith("t:") and g["phase"] == "trump" and g["hakem"] == 0:
        g["trump"] = data[2:]
        await q.answer()
        hk_after_trump(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await hk_show(q, uid, g)
        return
    if data.startswith("d:") and g["phase"] == "discard":
        card = data[2:]
        sel = g["discard_sel"]
        if card in sel:
            sel.remove(card)
        elif card in g["hands"][0]:
            sel.append(card)
        await q.answer()
        await hk_show(q, uid, g)
        return
    if data == "dc" and g["phase"] == "discard":
        need = 3 if g["hakem"] == 0 else 2
        if len(g["discard_sel"]) != need:
            await q.answer(t(uid, "hk_discard_need", n=need), show_alert=True)
            return
        for c in g["discard_sel"]:
            g["hands"][0].remove(c)
        g["discard_sel"] = []
        await q.answer()
        hk_begin_draw(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await hk_show(q, uid, g)
        return
    if data in ("k", "r") and g["phase"] == "draw" and g["draw_card"]:
        card = g["draw_card"]
        g["draw_card"] = None
        if data == "k":
            g["hands"][0].append(card)
            dropped = g["stock"].pop(0) if g["stock"] else None
            g["last"] = t(uid, "hk_ev_draw_kept", card=hk_card_str(card),
                          dropped=hk_card_str(dropped) if dropped else "—")
        else:
            forced = g["stock"].pop(0) if g["stock"] else None
            if forced:
                g["hands"][0].append(forced)
            g["last"] = t(uid, "hk_ev_draw_forced", card=hk_card_str(card),
                          forced=hk_card_str(forced) if forced else "—")
        g["hands"][0] = hk_sort(g["hands"][0])
        g["turn"] = 1
        await q.answer()
        hk_advance_draw(uid, g)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await hk_show(q, uid, g)
        return
    if data.startswith("p:") and g["phase"] == "play":
        if g["turn"] != 0:
            await q.answer(t(uid, "hk_not_turn"), show_alert=True)
            return
        card = data[2:]
        hand = g["hands"][0]
        if card not in hand:
            await q.answer(t(uid, "hk_no_game"), show_alert=True)
            return
        legal = hk_legal(hand, g["trick"])
        if card not in legal:
            led = g["trick"][0][1][0]
            await q.answer(t(uid, "hk_follow", suit=HK_SUIT_EMOJI[led]), show_alert=True)
            return
        await q.answer()
        hk_apply_play(uid, g, 0, card)
        if g["phase"] == "play":
            hk_advance(uid, g)
        await hk_show(q, uid, g)
        return
    await q.answer()


async def games_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action, uid = q.data.split(":")[1], q.from_user.id
    await q.answer()
    if action == "rps":
        await context.bot.send_message(uid, t(uid, "rps_intro"), reply_markup=rps_markup(uid))
    elif action == "guess":
        context.user_data["guess"] = {"n": random.randint(1, 100), "tries": 0, "ts": time.time()}
        await context.bot.send_message(
            uid, t(uid, "guess_intro"),
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(t(uid, "guess_stop_btn"), callback_data="guess:stop")]]),
        )
    elif action == "hangman":
        context.user_data["hm"] = {"word": hm_norm(random.choice(HM_WORDS)),
                                    "guessed": [], "wrong": 0, "ts": time.time()}
        await context.bot.send_message(
            uid, t(uid, "hm_intro") + "\n\n" + hm_text(context.user_data["hm"], uid),
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(t(uid, "guess_stop_btn"), callback_data="hm:stop")]]),
        )
    elif action == "td":
        await context.bot.send_message(uid, t(uid, "td_intro"), reply_markup=td_markup(uid))
    elif action == "hokm":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(t(uid, "hk_mode4"), callback_data="hk:m4")],
            [InlineKeyboardButton(t(uid, "hk_mode2"), callback_data="hk:m2")],
        ])
        await context.bot.send_message(uid, t(uid, "hk_mode_ask"), reply_markup=kb)
    elif action == "quiz":
        recent = context.user_data.get("quiz_recent", [])
        pool = [i for i in range(len(QUIZ)) if i not in recent] or list(range(len(QUIZ)))
        idx = random.choice(pool)
        context.user_data["quiz_recent"] = (recent + [idx])[-5:]
        context.user_data["quiz_last"] = idx
        question, options, correct = QUIZ[idx]
        poll_msg = await context.bot.send_poll(uid, question, options, type=Poll.QUIZ,
                                               correct_option_id=correct, is_anonymous=False)
        polls = context.bot_data.setdefault("quiz_polls", {})
        polls[poll_msg.poll.id] = correct
        while len(polls) > 500:
            polls.pop(next(iter(polls)))


async def quiz_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pa = update.poll_answer
    correct = context.bot_data.get("quiz_polls", {}).pop(pa.poll_id, None)
    if correct is None or not pa.option_ids:
        return
    ud = context.user_data
    ud["quiz_total"] = ud.get("quiz_total", 0) + 1
    if pa.option_ids[0] == correct:
        ud["quiz_score"] = ud.get("quiz_score", 0) + 1
        add_xp(pa.user.id, 5)
        text = t(pa.user.id, "quiz_correct", score=ud["quiz_score"], total=ud["quiz_total"])
    else:
        text = t(pa.user.id, "quiz_wrong", score=ud.get("quiz_score", 0), total=ud["quiz_total"])
    try:
        await context.bot.send_message(pa.user.id, text)
    except TelegramError:
        pass


def rps_markup(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t(user_id, "rps_rock"), callback_data="rps:r"),
        InlineKeyboardButton(t(user_id, "rps_paper"), callback_data="rps:p"),
        InlineKeyboardButton(t(user_id, "rps_scissors"), callback_data="rps:s"),
    ]])


async def rps_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    mine, bot_pick = q.data.split(":")[1], random.choice("rps")
    sc = context.user_data.setdefault("rps", {"w": 0, "l": 0, "d": 0})
    if mine == bot_pick:
        res, sc["d"] = t(uid, "rps_draw"), sc["d"] + 1
    elif RPS_BEATS[mine] == bot_pick:
        res, sc["w"] = t(uid, "rps_win"), sc["w"] + 1
        add_xp(uid, 3)
    else:
        res, sc["l"] = t(uid, "rps_lose"), sc["l"] + 1
    await q.answer()
    try:
        await q.edit_message_text(
            t(uid, "rps_score", mine=RPS[mine], bot=RPS[bot_pick], res=res,
              w=sc["w"], l=sc["l"], d=sc["d"]),
            reply_markup=rps_markup(uid),
        )
    except BadRequest as e:
        logging.warning("rps edit failed: %s", e)


async def try_guess(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    g, msg = context.user_data.get("guess"), update.message
    if not g or not msg.text:
        return False
    if time.time() - g["ts"] > GUESS_TTL:
        context.user_data.pop("guess", None)
        return False
    tx = msg.text.strip().translate(FA_DIGITS)
    if not (tx.isascii() and tx.isdigit()):
        return False
    n = int(tx)
    uid = update.effective_user.id
    if not 1 <= n <= 100:
        await msg.reply_text(t(uid, "guess_range"))
        return True
    g["tries"] += 1
    g["ts"] = time.time()
    if n < g["n"]:
        await msg.reply_text(t(uid, "guess_up", tries=g["tries"]))
    elif n > g["n"]:
        await msg.reply_text(t(uid, "guess_down", tries=g["tries"]))
    else:
        context.user_data.pop("guess", None)
        await msg.reply_text(
            t(uid, "guess_win", n=n, tries=g["tries"]),
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(t(uid, "guess_again_btn"), callback_data="g:guess")]]),
        )
    return True


async def guess_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    g = context.user_data.pop("guess", None)
    await q.answer()
    try:
        await q.edit_message_text(
            t(q.from_user.id, "guess_over", n=g["n"]) if g else t(q.from_user.id, "guess_over_none"))
    except BadRequest:
        pass


def hm_norm(s: str) -> str:
    return s.strip().translate(HM_NORM)


def hm_mask(st) -> str:
    return " ".join(ch if ch in st["guessed"] else "⬜" for ch in st["word"])


def hm_text(st, user_id: int) -> str:
    parts = [f"🔤 {hm_mask(st)}"]
    if st["wrong"]:
        parts.append(HM_GALLOWS[st["wrong"]])
    parts.append(t(user_id, "hm_wrong", wrong=st["wrong"], max=HM_MAX_WRONG))
    if st["guessed"]:
        parts.append(t(user_id, "hm_guessed", letters=" ".join(st["guessed"])))
    parts.append(t(user_id, "hm_hint"))
    return "\n\n".join(parts)


async def try_hangman(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    st, msg = context.user_data.get("hm"), update.message
    if not st or not msg.text:
        return False
    if time.time() - st["ts"] > GUESS_TTL:
        context.user_data.pop("hm", None)
        return False
    tx = hm_norm(msg.text)
    if not tx or (len(tx) > 1 and tx != st["word"]):
        return False
    uid = update.effective_user.id
    st["ts"] = time.time()
    again = InlineKeyboardMarkup(
        [[InlineKeyboardButton(t(uid, "hm_again_btn"), callback_data="g:hangman")]])
    if len(tx) == 1:
        if tx in st["guessed"]:
            await msg.reply_text(t(uid, "hm_repeat"))
            return True
        st["guessed"].append(tx)
        if tx not in st["word"]:
            st["wrong"] += 1
            if st["wrong"] >= HM_MAX_WRONG:
                context.user_data.pop("hm", None)
                await msg.reply_text(
                    t(uid, "hm_lose", word=st["word"]) + "\n\n" + HM_GALLOWS[HM_MAX_WRONG],
                    reply_markup=again)
            else:
                await msg.reply_text(t(uid, "hm_notin") + "\n\n" + hm_text(st, uid))
            return True
        if not all(ch in st["guessed"] for ch in st["word"]):
            await msg.reply_text(t(uid, "hm_in") + "\n\n" + hm_text(st, uid))
            return True
    context.user_data.pop("hm", None)
    wins = context.user_data.get("hm_wins", 0) + 1
    context.user_data["hm_wins"] = wins
    add_xp(uid, 10)
    await msg.reply_text(t(uid, "hm_win", word=st["word"], wins=wins), reply_markup=again)
    return True


async def hm_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    st = context.user_data.pop("hm", None)
    await q.answer()
    try:
        await q.edit_message_text(
            t(q.from_user.id, "hm_over", word=st["word"]) if st
            else t(q.from_user.id, "hm_over_none"))
    except BadRequest:
        pass


def ttt_winner(b):
    for a, c, d in TTT_LINES:
        if b[a] != " " and b[a] == b[c] == b[d]:
            return b[a]
    return None


def ttt_new(uid, name, now) -> dict:
    return {"x": uid, "o": None, "names": {uid: name}, "board": [" "] * 9,
            "turn": "X", "winner": None, "over": False, "ts": now}


def ttt_store(imid, g) -> None:
    db.execute("INSERT OR REPLACE INTO ttt VALUES (?,?,?)",
               (imid, json.dumps(g), int(g["ts"])))
    db.commit()


def ttt_fetch(imid):
    row = db.execute("SELECT data FROM ttt WHERE imid = ?", (imid,)).fetchone()
    if not row:
        return None
    g = json.loads(row[0])
    g["names"] = {int(k): v for k, v in g["names"].items()}
    return g


def ttt_drop(imid) -> None:
    db.execute("DELETE FROM ttt WHERE imid = ?", (imid,))
    db.commit()


def ttt_text(g) -> str:
    x, o = g["names"][g["x"]], g["names"].get(g["o"], t(g["x"], "ttt_opponent"))
    head = t(g["x"], "ttt_head", x=x, o=o)
    if g["winner"]:
        return head + t(g["x"], "ttt_win", name=x if g['winner'] == 'X' else o)
    if g["over"]:
        return head + t(g["x"], "ttt_draw")
    if g["turn"] == "X":
        return head + t(g["x"], "ttt_turn_x", x=x)
    if g["o"]:
        return head + t(g["x"], "ttt_turn_o", o=o)
    return head + t(g["x"], "ttt_turn_open")


def ttt_markup(g) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(TTT_MARK[g["board"][r * 3 + c]], callback_data=f"t:{r * 3 + c}")
             for c in range(3)] for r in range(3)]
    if g["over"]:
        rows.append([InlineKeyboardButton(t(g["x"], "ttt_new_game"), callback_data="t:again")])
    return InlineKeyboardMarkup(rows)


async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.inline_query.from_user.id
    query = (update.inline_query.query or "").strip().lower()
    if query.startswith("hokm") or query == "حکم":
        results = []
        for mode in (4, 2):
            results.append(InlineQueryResultArticle(
                id=f"hokm{mode}",
                title=t(uid, f"hkm_inline_title{mode}"),
                description=t(uid, f"hkm_inline_desc{mode}"),
                input_message_content=InputTextMessageContent(
                    t(uid, "hkm_inline_content", mode=mode)),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(
                    t(uid, "hkm_start_btn"), callback_data=f"m:start{mode}")]]),
            ))
        await update.inline_query.answer(results, cache_time=0, is_personal=True)
        return
    result = InlineQueryResultArticle(
        id="xo",
        title=t(uid, "ttt_inline_title"),
        description=t(uid, "ttt_inline_desc"),
        input_message_content=InputTextMessageContent(t(uid, "ttt_inline_content")),
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(t(uid, "ttt_start_btn"), callback_data="t:start")]]),
    )
    await update.inline_query.answer([result], cache_time=0, is_personal=True)


# ================= Online multiplayer Hokm (inline, like TTT) =================
# The shared inline message shows the public table; each player's secret hand
# lives in a private message from the bot that only that player can use.
HKM_MP = {}


def hkm_store(g):
    g["ts"] = time.time()
    db.execute("INSERT OR REPLACE INTO hkm VALUES (?,?,?)",
               (g["imid"], json.dumps(g), int(g["ts"])))
    db.commit()


def hkm_fetch(imid):
    if not imid:
        return None
    g = HKM_MP.get(imid)
    if g is not None:
        return g
    row = db.execute("SELECT data FROM hkm WHERE imid = ?", (imid,)).fetchone()
    if not row:
        return None
    g = json.loads(row[0])
    HKM_MP[imid] = g
    return g


def hkm_drop(imid):
    HKM_MP.pop(imid, None)
    db.execute("DELETE FROM hkm WHERE imid = ?", (imid,))
    db.commit()


def hkm_cleanup(now):
    for k in [k for k, v in HKM_MP.items() if now - v.get("ts", now) > 86400]:
        del HKM_MP[k]
        db.execute("DELETE FROM hkm WHERE imid = ?", (k,))
    db.execute("DELETE FROM hkm WHERE ts < ?", (int(now - 86400),))
    db.commit()


def hkm_new(imid, mode, user):
    return {
        "imid": imid, "mode": mode, "creator": user.id,
        "players": [{"id": user.id, "name": user.first_name or "Player"}],
        "phase": "lobby", "scores": [0, 0], "hakem": None, "dealer": None,
        "trump": None, "hands": [], "stock": [], "pending_rest": [],
        "trick": [], "leader": 0, "turn": 0, "tricks": [0, 0],
        "last": "", "last_hand": "", "hand_no": 0,
        "discard_sel": {}, "discarded": [], "draw_card": None,
        "pm": {}, "ts": time.time(),
    }


def hkm_seat(g, uid):
    for i, p in enumerate(g["players"]):
        if p["id"] == uid:
            return i
    return None


def hkm_team_label(g, team):
    mode = g["mode"]
    return " + ".join(p["name"] for s, p in enumerate(g["players"])
                      if hk_team(s, mode) == team)


def hkm_start_hand(g):
    mode = g["mode"]
    n = mode
    g["hand_no"] += 1
    g["tricks"] = [0, 0]
    g["trick"] = []
    g["trump"] = None
    g["discard_sel"] = {}
    g["discarded"] = []
    g["draw_card"] = None
    g["last"] = ""
    g["last_hand"] = ""
    deck = hk_deck()
    random.shuffle(deck)
    if g["hakem"] is None:
        pos = 0
        while True:
            card = deck[pos]
            seat = pos % n
            pos += 1
            if card[1:] == "14":
                g["hakem"] = seat
                break
        random.shuffle(deck)
    g["dealer"] = (g["hakem"] - 1) % n
    hakem = g["hakem"]
    hands = [[] for _ in range(n)]
    idx = 0
    for _ in range(5):
        for k in range(n):
            hands[(hakem + k) % n].append(deck[idx])
            idx += 1
    if mode == 4:
        g["pending_rest"] = deck[idx:]
        g["stock"] = []
    else:
        g["stock"] = deck[idx:]
        g["pending_rest"] = []
    g["hands"] = hands
    g["phase"] = "trump"


def hkm_after_trump(g):
    mode = g["mode"]
    n = mode
    hakem = g["hakem"]
    if mode == 4:
        rest = g["pending_rest"]
        idx = 0
        for batch in (4, 4):
            for _ in range(batch):
                for k in range(n):
                    g["hands"][(hakem + k) % n].append(rest[idx])
                    idx += 1
        g["pending_rest"] = []
        for s in range(n):
            g["hands"][s] = hk_sort(g["hands"][s])
        g["phase"] = "play"
        g["leader"] = hakem
        g["turn"] = hakem
    else:
        g["phase"] = "discard"


def hkm_draw_offer(g):
    if g["stock"]:
        g["draw_card"] = g["stock"].pop(0)
    else:
        g["draw_card"] = None
        g["phase"] = "play"
        g["leader"] = g["hakem"]
        g["turn"] = g["hakem"]


def hkm_begin_draw(g):
    g["phase"] = "draw"
    g["turn"] = g["hakem"]
    g["draw_card"] = None
    hkm_draw_offer(g)


def hkm_draw_resolve(g, seat, keep):
    card = g["draw_card"]
    g["draw_card"] = None
    if keep:
        g["hands"][seat].append(card)
        if g["stock"]:
            g["stock"].pop(0)
    else:
        if g["stock"]:
            g["hands"][seat].append(g["stock"].pop(0))
    g["hands"][seat] = hk_sort(g["hands"][seat])
    g["turn"] = 1 - seat
    hkm_draw_offer(g)


def hkm_apply_play(g, seat, card):
    mode = g["mode"]
    n = mode
    g["hands"][seat].remove(card)
    g["trick"].append([seat, card])
    if len(g["trick"]) < n:
        g["turn"] = (seat + 1) % n
        return
    win = hk_trick_winner(g["trick"], g["trump"])
    wteam = hk_team(win, mode)
    g["tricks"][wteam] += 1
    win_card = dict(g["trick"])[win]
    g["last"] = t(g["creator"], "hk_ev_trick",
                 name=g["players"][win]["name"], card=hk_card_str(win_card))
    g["trick"] = []
    g["leader"] = win
    g["turn"] = win
    if g["tricks"][0] >= 7 or g["tricks"][1] >= 7:
        hkm_finish_hand(g)


def hkm_finish_hand(g):
    mode = g["mode"]
    cu = g["creator"]
    winner = 0 if g["tricks"][0] >= 7 else 1
    loser_tricks = g["tricks"][1 - winner]
    hakem_team = hk_team(g["hakem"], mode)
    if loser_tricks == 0:
        pts = 2 if winner == hakem_team else 3
        key = "hkm_ev_kot" if winner == hakem_team else "hkm_ev_hakem_kot"
    else:
        pts = 1
        key = "hkm_ev_hand"
    g["scores"][winner] += pts
    ta, tb = hkm_team_label(g, 0), hkm_team_label(g, 1)
    g["last_hand"] = t(cu, key, ta=ta, tb=tb, tw=hkm_team_label(g, winner),
                       pts=pts, a=g["tricks"][0], b=g["tricks"][1])
    for seat, p in enumerate(g["players"]):
        add_xp(p["id"], 5 if hk_team(seat, mode) == winner else 2)
    if g["scores"][0] >= 7 or g["scores"][1] >= 7:
        g["phase"] = "match_over"
        mw = 0 if g["scores"][0] >= 7 else 1
        g["last_hand"] = t(cu, "hkm_match_end", ta=ta, tb=tb,
                           tw=hkm_team_label(g, mw),
                           a=g["scores"][0], b=g["scores"][1])
        for seat, p in enumerate(g["players"]):
            if hk_team(seat, mode) == mw:
                add_xp(p["id"], 15)
    else:
        g["phase"] = "hand_over"
        if winner != hakem_team:
            g["hakem"] = (g["hakem"] + 1) % mode


def hkm_shared_text(g):
    cu = g["creator"]
    mode = g["mode"]
    names = [p["name"] for p in g["players"]]
    if g["phase"] == "lobby":
        return t(cu, "hkm_lobby", mode=mode, creator=names[0],
                 n=len(g["players"]),
                 names="\n".join(f"{i + 1}. {nm}" for i, nm in enumerate(names)))
    title = t(cu, "hk_title4" if mode == 4 else "hk_title2")
    lines = [f"{title} • {t(cu, 'hk_round', n=g['hand_no'])}"]
    lines.append(t(cu, "hkm_score_line", ta=hkm_team_label(g, 0),
                   a=g["scores"][0], tb=hkm_team_label(g, 1), b=g["scores"][1]))
    lines.append(t(cu, "hkm_tricks_line", ta=hkm_team_label(g, 0),
                   a=g["tricks"][0], tb=hkm_team_label(g, 1), b=g["tricks"][1]))
    if g["trump"]:
        lines.append(t(cu, "hk_trump_line", suit=HK_SUIT_EMOJI[g["trump"]],
                       suitname=t(cu, f"hk_suit_{g['trump']}"),
                       hakem=names[g["hakem"]]))
    if g.get("last"):
        lines.append(f"▫️ {g['last']}")
    phase = g["phase"]
    if phase == "trump":
        lines.append(t(cu, "hkm_wait_trump", name=names[g["hakem"]]))
    elif phase == "discard":
        lines.append(t(cu, "hkm_wait_discard", done=len(g["discarded"])))
    elif phase == "draw":
        lines.append(t(cu, "hkm_wait_draw", name=names[g["turn"]],
                       n=len(g["stock"]) + (1 if g["draw_card"] else 0)))
    elif phase in ("play", "hand_over", "match_over"):
        lines.append("")
        lines.append(t(cu, "hk_current_trick"))
        played = dict(g["trick"])
        for s in range(mode):
            mark = "👑" if s == g["hakem"] else "•"
            card = hk_card_str(played[s]) if s in played else "—"
            lines.append(f"{mark} {names[s]}: {card}")
        if phase == "play":
            lines.append(t(cu, "hkm_turn_name", name=names[g["turn"]]))
        else:
            lines.append("")
            lines.append(g.get("last_hand", ""))
    elif phase == "aborted":
        lines.append("")
        lines.append(g.get("last_hand", ""))
    return "\n".join(lines)


def hkm_shared_markup(g):
    cu = g["creator"]
    phase = g["phase"]
    kb = []
    if phase == "lobby":
        kb = [[InlineKeyboardButton(t(cu, "hkm_join_btn"), callback_data="m:join")],
              [InlineKeyboardButton(t(cu, "hkm_cancel_btn"), callback_data="m:cancel")]]
    elif phase in ("trump", "discard", "draw", "play"):
        kb = [[InlineKeyboardButton(t(cu, "hkm_hand_btn"), callback_data="m:hand")],
              [InlineKeyboardButton(t(cu, "hkm_leave_btn"), callback_data="m:leave")]]
    elif phase == "hand_over":
        kb = [[InlineKeyboardButton(t(cu, "hk_next_hand"), callback_data="m:n")],
              [InlineKeyboardButton(t(cu, "hkm_hand_btn"), callback_data="m:hand")]]
    elif phase == "match_over":
        kb = [[InlineKeyboardButton(t(cu, "hk_play_again"), callback_data="m:again")]]
    return InlineKeyboardMarkup(kb)


def hkm_pm_render(g, seat):
    uid = g["players"][seat]["id"]
    mode = g["mode"]
    names = [p["name"] for p in g["players"]]
    lines = [t(uid, "hkm_pm_head")]
    lines.append(t(uid, "hkm_score_line", ta=hkm_team_label(g, 0),
                   a=g["scores"][0], tb=hkm_team_label(g, 1), b=g["scores"][1]))
    lines.append(t(uid, "hkm_tricks_line", ta=hkm_team_label(g, 0),
                   a=g["tricks"][0], tb=hkm_team_label(g, 1), b=g["tricks"][1]))
    if g["trump"]:
        lines.append(t(uid, "hk_trump_line", suit=HK_SUIT_EMOJI[g["trump"]],
                       suitname=t(uid, f"hk_suit_{g['trump']}"),
                       hakem=names[g["hakem"]]))
    kb = []
    phase = g["phase"]
    hand = g["hands"][seat] if seat < len(g["hands"]) else []
    if phase == "trump":
        if seat == g["hakem"]:
            lines.append(t(uid, "hk_your5", hand=hk_hand_str(hand, user_lang(uid))))
            lines.append(t(uid, "hk_choose_trump"))
            kb.append([InlineKeyboardButton(
                f"{HK_SUIT_EMOJI[s]} {t(uid, f'hk_suit_{s}')}",
                callback_data=f"mp:t:{s}") for s in HK_SUITS])
        else:
            lines.append(t(uid, "hkm_wait_trump", name=names[g["hakem"]]))
    elif phase == "discard":
        if seat in g["discarded"]:
            lines.append(t(uid, "hkm_pm_discarded"))
        else:
            need = 3 if seat == g["hakem"] else 2
            sel = g["discard_sel"].get(str(seat), [])
            lines.append(t(uid, "hk_your5", hand=hk_hand_str(hand, user_lang(uid))))
            lines.append(t(uid, "hk_discard_ask", n=need, m=len(sel)))
            row = []
            for c in hk_sort(hand):
                mark = "✔️" if c in sel else ""
                row.append(InlineKeyboardButton(f"{mark}{hk_card_str(c)}",
                                                callback_data=f"mp:d:{c}"))
            kb.append(row)
            kb.append([InlineKeyboardButton(t(uid, "hk_discard_confirm"),
                                            callback_data="mp:dc")])
    elif phase == "draw":
        lines.append(t(uid, "hk_stock_line",
                       n=len(g["stock"]) + (1 if g["draw_card"] else 0)))
        lines.append(t(uid, "hk_your_hand", hand=hk_hand_str(hand, user_lang(uid))))
        if g["turn"] == seat and g["draw_card"]:
            lines.append(t(uid, "hk_draw_ask", card=hk_card_str(g["draw_card"])))
            kb.append([InlineKeyboardButton(t(uid, "hk_draw_keep"), callback_data="mp:k"),
                       InlineKeyboardButton(t(uid, "hk_draw_reject"), callback_data="mp:r")])
        else:
            lines.append(t(uid, "hkm_pm_wait_turn", name=names[g["turn"]]))
    elif phase == "play":
        lines.append(t(uid, "hk_current_trick"))
        played = dict(g["trick"])
        for s in range(mode):
            mark = "👑" if s == g["hakem"] else "•"
            card = hk_card_str(played[s]) if s in played else "—"
            lines.append(f"{mark} {names[s]}: {card}")
        lines.append(t(uid, "hk_your_hand", hand=hk_hand_str(hand, user_lang(uid))))
        if g["turn"] == seat:
            lines.append(t(uid, "hk_turn_you"))
            groups = {}
            for c in hk_sort(hand):
                groups.setdefault(c[0], []).append(c)
            for s in HK_SUITS:
                cards = groups.get(s, [])
                for i in range(0, len(cards), 6):
                    kb.append([InlineKeyboardButton(hk_card_str(c),
                                                    callback_data=f"mp:p:{c}")
                               for c in cards[i:i + 6]])
        else:
            lines.append(t(uid, "hkm_pm_wait_turn", name=names[g["turn"]]))
    elif phase in ("hand_over", "match_over", "aborted"):
        lines.append(g.get("last_hand", ""))
    if phase in ("trump", "discard", "draw", "play"):
        kb.append([InlineKeyboardButton(t(uid, "hkm_refresh"),
                                        callback_data="mp:sync")])
    return "\n".join(lines), InlineKeyboardMarkup(kb)


async def hkm_push_pm(context, g, seat):
    uid = g["players"][seat]["id"]
    text, kb = hkm_pm_render(g, seat)
    pm_id = g["pm"].get(str(uid))
    if pm_id:
        try:
            await context.bot.edit_message_text(text, chat_id=uid,
                                                message_id=pm_id, reply_markup=kb)
            return True
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return True
        except TelegramError:
            return False
    try:
        msg = await context.bot.send_message(uid, text, reply_markup=kb)
    except TelegramError:
        return False
    g["pm"][str(uid)] = msg.message_id
    idx = context.bot_data.setdefault("hkm_pm_index", {})
    idx[f"{uid}:{msg.message_id}"] = g["imid"]
    return True


async def hkm_push_all_pm(context, g):
    for seat in range(len(g["players"])):
        if str(g["players"][seat]["id"]) in g["pm"]:
            await hkm_push_pm(context, g, seat)


async def hkm_edit_shared(context, g):
    try:
        await context.bot.edit_message_text(
            hkm_shared_text(g), inline_message_id=g["imid"],
            reply_markup=hkm_shared_markup(g))
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            logging.warning("hkm shared edit failed: %s", e)
    except TelegramError as e:
        logging.warning("hkm shared edit failed: %s", e)


async def hkm_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    imid = q.inline_message_id
    user = q.from_user
    uid = user.id
    if not imid:
        await q.answer()
        return
    hkm_cleanup(time.time())
    data = q.data[2:]
    g = hkm_fetch(imid)
    if data.startswith("start"):
        if g:
            await q.answer(t(uid, "hkm_started"))
            return
        mode = 4 if data == "start4" else 2
        g = hkm_new(imid, mode, user)
        HKM_MP[imid] = g
        hkm_store(g)
        await q.answer()
        await hkm_edit_shared(context, g)
        return
    if g is None:
        await q.answer(t(uid, "hkm_expired"), show_alert=True)
        return
    seat = hkm_seat(g, uid)
    if data == "join":
        if g["phase"] != "lobby":
            await q.answer(t(uid, "hkm_started"))
            return
        if seat is not None:
            await q.answer(t(uid, "hkm_already"))
            return
        if len(g["players"]) >= g["mode"]:
            await q.answer(t(uid, "hkm_full"), show_alert=True)
            return
        g["players"].append({"id": uid, "name": user.first_name or "Player"})
        await q.answer(t(uid, "hkm_joined"))
        if len(g["players"]) >= g["mode"]:
            hkm_start_hand(g)
            hkm_store(g)
            await hkm_push_pm(context, g, g["hakem"])
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data == "cancel":
        if g["phase"] != "lobby":
            await q.answer()
            return
        if uid != g["creator"]:
            await q.answer(t(uid, "hkm_creator_only"), show_alert=True)
            return
        hkm_drop(imid)
        await q.answer()
        try:
            await q.edit_message_text(t(uid, "hkm_cancelled"))
        except BadRequest:
            pass
        return
    if seat is None:
        await q.answer(t(uid, "hkm_not_player"), show_alert=True)
        return
    if data == "hand":
        ok = await hkm_push_pm(context, g, seat)
        hkm_store(g)
        if ok:
            await q.answer()
        else:
            await q.answer(t(uid, "hkm_start_bot"), show_alert=True)
        return
    if data == "leave":
        if g["phase"] == "lobby":
            g["players"] = [p for p in g["players"] if p["id"] != uid]
            if uid == g["creator"] or not g["players"]:
                hkm_drop(imid)
                await q.answer()
                try:
                    await q.edit_message_text(t(uid, "hkm_cancelled"))
                except BadRequest:
                    pass
                return
            await q.answer()
            hkm_store(g)
            await hkm_edit_shared(context, g)
            return
        if g["phase"] in ("hand_over", "match_over", "aborted"):
            await q.answer()
            return
        g["phase"] = "aborted"
        g["last_hand"] = t(g["creator"], "hkm_aborted",
                           name=user.first_name or "Player")
        hkm_store(g)
        await q.answer()
        await hkm_push_all_pm(context, g)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data == "n" and g["phase"] == "hand_over":
        hkm_start_hand(g)
        hkm_store(g)
        await q.answer()
        await hkm_push_pm(context, g, g["hakem"])
        await hkm_push_all_pm(context, g)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data == "again" and g["phase"] == "match_over":
        old = g
        g = hkm_new(imid, old["mode"], user)
        g["players"] = old["players"]
        g["pm"] = old["pm"]
        g["creator"] = old["creator"]
        HKM_MP[imid] = g
        hkm_start_hand(g)
        hkm_store(g)
        await q.answer()
        await hkm_push_pm(context, g, g["hakem"])
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    await q.answer()


async def hkmp_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = q.from_user
    uid = user.id
    if not q.message:
        await q.answer()
        return
    idx = context.bot_data.get("hkm_pm_index", {})
    imid = idx.get(f"{uid}:{q.message.message_id}")
    g = hkm_fetch(imid) if imid else None
    if g is None:
        for cand in list(HKM_MP.values()):
            if cand["pm"].get(str(uid)) == q.message.message_id:
                g = cand
                break
    if g is None:
        await q.answer(t(uid, "hkm_expired"), show_alert=True)
        return
    seat = hkm_seat(g, uid)
    if seat is None:
        await q.answer(t(uid, "hkm_not_player"), show_alert=True)
        return
    data = q.data[3:]
    mode = g["mode"]
    if data == "sync":
        await q.answer()
        await hkm_push_pm(context, g, seat)
        hkm_store(g)
        return
    if data.startswith("t:") and g["phase"] == "trump" and seat == g["hakem"]:
        g["trump"] = data[2:]
        hkm_after_trump(g)
        hkm_store(g)
        await q.answer()
        if g["phase"] == "play":
            await hkm_push_all_pm(context, g)
            await hkm_push_pm(context, g, seat)
        else:
            for s in range(mode):
                await hkm_push_pm(context, g, s)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data.startswith("d:") and g["phase"] == "discard" and seat not in g["discarded"]:
        card = data[2:]
        sel = g["discard_sel"].setdefault(str(seat), [])
        if card in sel:
            sel.remove(card)
        elif card in g["hands"][seat]:
            sel.append(card)
        await q.answer()
        await hkm_push_pm(context, g, seat)
        hkm_store(g)
        return
    if data == "dc" and g["phase"] == "discard" and seat not in g["discarded"]:
        need = 3 if seat == g["hakem"] else 2
        sel = g["discard_sel"].get(str(seat), [])
        if len(sel) != need:
            await q.answer(t(uid, "hk_discard_need", n=need), show_alert=True)
            return
        for c in sel:
            g["hands"][seat].remove(c)
        g["discard_sel"][str(seat)] = []
        g["discarded"].append(seat)
        hkm_store(g)
        await q.answer()
        if len(g["discarded"]) >= 2:
            hkm_begin_draw(g)
            await hkm_push_pm(context, g, g["turn"])
            await hkm_push_pm(context, g, 1 - g["turn"])
        else:
            await hkm_push_pm(context, g, seat)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data in ("k", "r") and g["phase"] == "draw" and g["turn"] == seat and g["draw_card"]:
        hkm_draw_resolve(g, seat, keep=(data == "k"))
        hkm_store(g)
        await q.answer()
        if g["phase"] == "draw":
            await hkm_push_pm(context, g, g["turn"])
            await hkm_push_pm(context, g, seat)
        else:
            await hkm_push_all_pm(context, g)
            await hkm_push_pm(context, g, seat)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    if data.startswith("p:") and g["phase"] == "play":
        card = data[2:]
        if g["turn"] != seat:
            await q.answer(t(uid, "hk_not_turn"))
            return
        if card not in g["hands"][seat]:
            await q.answer()
            return
        if card not in hk_legal(g["hands"][seat], g["trick"]):
            await q.answer(t(uid, "hk_follow"), show_alert=True)
            return
        hkm_apply_play(g, seat, card)
        hkm_store(g)
        await q.answer()
        await hkm_push_pm(context, g, seat)
        if g["phase"] == "play":
            await hkm_push_pm(context, g, g["turn"])
        else:
            await hkm_push_all_pm(context, g)
        hkm_store(g)
        await hkm_edit_shared(context, g)
        return
    await q.answer()



async def ttt_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    imid, user, action, now = q.inline_message_id, q.from_user, q.data[2:], time.time()
    if not imid:
        await q.answer()
        return
    for k in [k for k, v in TTT.items() if now - v["ts"] > 86400]:
        del TTT[k]
        ttt_drop(k)
    db.execute("DELETE FROM ttt WHERE ts < ?", (int(now - 86400),))
    db.commit()
    g = TTT.get(imid)
    if g is None:
        g = ttt_fetch(imid)
        if g is not None:
            TTT[imid] = g

    if action == "start":
        if g:
            await q.answer(t(user.id, "ttt_started"))
            return
        g = TTT[imid] = ttt_new(user.id, user.first_name, now)
    elif g is None:
        await q.answer(t(user.id, "ttt_expired"), show_alert=True)
        return
    elif action == "again":
        if user.id not in (g["x"], g["o"]):
            await q.answer(t(user.id, "ttt_not_player"), show_alert=True)
            return
        if not g["over"]:
            await q.answer(t(user.id, "ttt_not_over"))
            return
        g["x"], g["o"] = g["o"], g["x"]
        g.update(board=[" "] * 9, turn="X", winner=None, over=False)
    elif action.isdigit():
        i, uid = int(action), user.id
        if g["o"] is None and uid != g["x"] and g["turn"] == "O":
            g["o"] = uid
            g["names"][uid] = user.first_name
            ttt_store(imid, g)
        mark = "X" if uid == g["x"] else "O" if uid == g["o"] else None
        if mark is None:
            await q.answer(t(user.id, "ttt_not_player") if g["o"] else t(user.id, "ttt_wait_x"),
                           show_alert=True)
            return
        if g["over"]:
            await q.answer(t(user.id, "ttt_over_hint"))
            return
        if mark != g["turn"]:
            await q.answer(t(user.id, "ttt_not_turn"))
            return
        if g["board"][i] != " ":
            await q.answer(t(user.id, "ttt_cell_taken"))
            return
        g["board"][i] = mark
        w = ttt_winner(g["board"])
        if w:
            g["winner"], g["over"] = w, True
            add_xp(g["x"] if w == "X" else g["o"], 2)
        elif " " not in g["board"]:
            g["over"] = True
        else:
            g["turn"] = "O" if mark == "X" else "X"
    else:
        await q.answer()
        return

    g["ts"] = now
    ttt_store(imid, g)
    await q.answer()
    try:
        await q.edit_message_text(ttt_text(g), reply_markup=ttt_markup(g))
    except BadRequest as e:
        logging.warning("ttt edit failed: %s", e)


async def maybe_auto_reply(msg, user_id: int):
    if get_setting("auto_on") != "1" or not get_setting("auto_reply"):
        return
    row = db.execute("SELECT last_auto FROM users WHERE user_id = ?", (user_id,)).fetchone()
    if row and time.time() - (row[0] or 0) < AUTO_REPLY_COOLDOWN:
        return
    await msg.reply_text(get_setting("auto_reply"))
    db.execute("UPDATE users SET last_auto = ? WHERE user_id = ?", (int(time.time()), user_id))
    db.commit()


def qa_markup(viewer_id: int, uid: int) -> InlineKeyboardMarkup:
    toggle = (InlineKeyboardButton(t(viewer_id, "qa_unblock"), callback_data=f"qa:unblock:{uid}")
              if is_blocked(uid) else
              InlineKeyboardButton(t(viewer_id, "qa_block"), callback_data=f"qa:block:{uid}"))
    return InlineKeyboardMarkup([
        [toggle, InlineKeyboardButton(t(viewer_id, "qa_info"), callback_data=f"qa:info:{uid}")],
        [InlineKeyboardButton(t(viewer_id, "qa_reply"), callback_data=f"qa:reply:{uid}")],
    ])


def qa_block_markup(viewer_id: int, uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(viewer_id, "qa_block_1h"), callback_data=f"qa:blockt:{uid}:3600"),
         InlineKeyboardButton(t(viewer_id, "qa_block_24h"), callback_data=f"qa:blockt:{uid}:86400")],
        [InlineKeyboardButton(t(viewer_id, "qa_block_7d"), callback_data=f"qa:blockt:{uid}:604800"),
         InlineKeyboardButton(t(viewer_id, "qa_block_perm"), callback_data=f"qa:blockt:{uid}:0")],
        [InlineKeyboardButton(t(viewer_id, "qa_cancel"), callback_data=f"qa:back:{uid}")],
    ])


async def qa_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_staff(q.from_user.id):
        await q.answer()
        return
    parts = q.data.split(":")
    action = parts[1]
    if action == "blockt":
        uid, secs = int(parts[2]), int(parts[3])
        err = block_guard(q.from_user.id, uid)
        if err:
            await q.answer(t(q.from_user.id, err), show_alert=True)
            return
        block_user(uid, secs, by=q.from_user.id)
        await q.answer(t(q.from_user.id, "staff_blocked_perm") if secs == 0
                       else t(q.from_user.id, "staff_blocked_for", dur=block_len_text(secs, q.from_user.id)))
        try:
            await q.edit_message_reply_markup(qa_markup(q.from_user.id, uid))
        except BadRequest:
            pass
        return
    uid = int(parts[2])
    if action == "block":
        await q.answer(t(q.from_user.id, "qa_block_ask"))
        try:
            await q.edit_message_reply_markup(qa_block_markup(q.from_user.id, uid))
        except BadRequest:
            pass
    elif action == "back":
        await q.answer()
        try:
            await q.edit_message_reply_markup(qa_markup(q.from_user.id, uid))
        except BadRequest:
            pass
    elif action == "unblock":
        err = block_guard(q.from_user.id, uid)
        if err:
            await q.answer(t(q.from_user.id, err), show_alert=True)
            return
        unblock_user(uid, by=q.from_user.id)
        await q.answer(t(q.from_user.id, "staff_unblocked"))
        try:
            await q.edit_message_reply_markup(qa_markup(q.from_user.id, uid))
        except BadRequest:
            pass
    elif action == "info":
        await q.answer()
        row = db.execute("SELECT name, username, joined, last_seen FROM users WHERE user_id = ?",
                         (uid,)).fetchone()
        count = db.execute("SELECT COUNT(*) FROM msgs WHERE user_id = ?", (uid,)).fetchone()[0]
        if row:
            name, uname, joined, last_seen = row
            name_disp = html.escape(name) if name else "؟"
            uname_t = f"@{uname}" if uname else t(q.from_user.id, "common_none")
            first = datetime.fromtimestamp(joined).strftime("%Y/%m/%d") if joined else "؟"
            last = datetime.fromtimestamp(last_seen).strftime("%Y/%m/%d %H:%M") if last_seen else "؟"
        else:
            name_disp, uname_t, first, last = "؟", t(q.from_user.id, "common_none"), "؟", "؟"
        status = t(q.from_user.id, "staff_status_blocked") if is_blocked(uid) else t(q.from_user.id, "staff_status_active")
        await context.bot.send_message(
            q.from_user.id,
            t(q.from_user.id, "staff_info_card", uid=uid, name=name_disp, uname=uname_t,
              count=count, xp=get_xp(uid), first=first, last=last, status=status),
            parse_mode=ParseMode.HTML,
        )
    elif action == "reply":
        await q.answer()
        tpls = get_tpls()
        if not tpls:
            context.user_data["quick_to"] = uid
            await context.bot.send_message(
                q.from_user.id,
                t(q.from_user.id, "staff_quick_on"),
            )
        else:
            rows = [[InlineKeyboardButton(f"💬 {name}", callback_data=f"qa:tpl:{uid}:{name}")]
                    for name, _ in tpls]
            rows.append([InlineKeyboardButton(t(q.from_user.id, "qa_custom"), callback_data=f"qa:custom:{uid}")])
            await context.bot.send_message(
                q.from_user.id, t(q.from_user.id, "qa_quick_choose"),
                reply_markup=InlineKeyboardMarkup(rows))
    elif action == "custom":
        context.user_data["quick_to"] = uid
        await q.answer()
        await context.bot.send_message(
            q.from_user.id,
            t(q.from_user.id, "staff_quick_on"),
        )
    elif action == "tpl":
        name = ":".join(parts[3:])
        row = db.execute("SELECT text FROM tpl WHERE name = ?", (name,)).fetchone()
        if not row:
            await q.answer(t(q.from_user.id, "staff_tpl_gone"), show_alert=True)
            return
        try:
            await context.bot.send_message(uid, row[0])
            await q.answer(t(q.from_user.id, "staff_sent"))
            await report_owner_reply(context, q.from_user, uid, None, reply_text=row[0])
        except Forbidden:
            await q.answer(t(q.from_user.id, "staff_user_blocked_bot_qa"), show_alert=True)
        except TelegramError as e:
            await q.answer(t(q.from_user.id, "staff_send_failed_qa", e=e), show_alert=True)


async def deliver_to_staff(context, msg, user, state) -> bool:
    cat = context.user_data.get("category") if state == "ok" else None
    delivered = False
    for rid in staff_recipients():
        pre_ids = []
        ok_rid = False
        try:
            if cat and not SHOW_SENDER_INFO:
                label = await context.bot.send_message(rid, t(rid, "staff_msg_cat_label", cat=t(rid, "cat_" + cat)))
                save_link(label.message_id, user.id)
                pre_ids.append(label.message_id)
            if SHOW_SENDER_INFO and state == "ok":
                uname = f"@{user.username}" if user.username else t(rid, "common_none")
                text = t(rid, "staff_new_msg", uid=user.id, name=html.escape(user.full_name), uname=uname)
                if cat:
                    text += t(rid, "staff_msg_cat_line", cat=t(rid, "cat_" + cat))
                header = await context.bot.send_message(rid, text, parse_mode=ParseMode.HTML)
                save_link(header.message_id, user.id)
                pre_ids.append(header.message_id)
            copied = await context.bot.copy_message(
                rid, msg.chat_id, msg.message_id, reply_markup=qa_markup(rid, user.id))
            save_link(copied.message_id, user.id)
            ok_rid = delivered = True
        except Forbidden:
            logging.warning("delivery to staff %s skipped (bot blocked)", rid)
        except TelegramError as e:
            logging.error("delivery to staff %s failed: %s", rid, e)
        if not ok_rid:
            for mid in pre_ids:
                try:
                    await context.bot.delete_message(rid, mid)
                except TelegramError:
                    pass
                db.execute("DELETE FROM msgs WHERE owner_msg_id = ?", (mid,))
            if pre_ids:
                db.commit()
    return delivered


async def unknown_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.message, update.effective_user
    if not is_staff(user.id):
        return
    text = " ".join(context.args).strip()
    if not text:
        await msg.reply_text(t(user.id, "unknown_need_text"))
        return
    delivered = False
    for rid in staff_recipients():
        pre_ids = []
        ok_rid = False
        try:
            uname = f"@{user.username}" if user.username else t(rid, "common_none")
            header = await context.bot.send_message(
                rid, t(rid, "staff_new_msg", uid=user.id, name=html.escape(user.full_name), uname=uname),
                parse_mode=ParseMode.HTML)
            save_link(header.message_id, user.id)
            pre_ids.append(header.message_id)
            sent = await context.bot.send_message(rid, text, reply_markup=qa_markup(rid, user.id))
            save_link(sent.message_id, user.id)
            ok_rid = delivered = True
        except Forbidden:
            logging.warning("delivery to staff %s skipped (bot blocked)", rid)
        except TelegramError as e:
            logging.error("delivery to staff %s failed: %s", rid, e)
        if not ok_rid:
            for mid in pre_ids:
                try:
                    await context.bot.delete_message(rid, mid)
                except TelegramError:
                    pass
                db.execute("DELETE FROM msgs WHERE owner_msg_id = ?", (mid,))
            if pre_ids:
                db.commit()
    if delivered:
        bump("msgs")
        add_xp(user.id, 1)
        await msg.reply_text(t(user.id, "sent_ok"))


def msg_brief(m, user_id: int) -> str:
    if m is None:
        return "—"
    if m.text:
        return m.text
    if m.caption:
        return m.caption
    if m.photo:
        return t(user_id, "brief_photo")
    if m.video:
        return t(user_id, "brief_video")
    if m.voice:
        return t(user_id, "brief_voice")
    if m.audio:
        return t(user_id, "brief_audio")
    if m.document:
        return t(user_id, "brief_file")
    if m.sticker:
        return t(user_id, "brief_sticker")
    return t(user_id, "brief_message")


async def report_owner_reply(context, replier, target_id, orig_text, reply_msg=None, reply_text=None):
    # Parham's rule: his own replies go to NOBODY; every other staff
    # member's replies are reported ONLY to parham.
    if replier.id == PARHAM_ID:
        return
    row = db.execute("SELECT name, username FROM users WHERE user_id = ?", (target_id,)).fetchone()
    tname = html.escape(row[0]) if row and row[0] else "؟"
    for wid in [PARHAM_ID]:
        runame = f"@{replier.username}" if replier.username else t(wid, "common_none")
        head = t(wid, "staff_owner_reply_head", rid=replier.id, rname=html.escape(replier.full_name),
                 runame=runame, tid=target_id, tname=tname,
                 orig=html.escape(orig_text) if orig_text else '—')
        try:
            await context.bot.send_message(wid, head, parse_mode=ParseMode.HTML)
            if reply_msg is not None:
                await context.bot.copy_message(wid, reply_msg.chat_id, reply_msg.message_id)
            elif reply_text:
                await context.bot.send_message(wid, reply_text)
        except TelegramError as e:
            logging.warning("reply report to %s failed: %s", wid, e)


async def from_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.message, update.effective_user
    if is_blocked(user.id):
        touch_user(user)
        if time.time() - context.user_data.get("block_note_ts", 0) > 3600:
            context.user_data["block_note_ts"] = time.time()
            await msg.reply_text(t(user.id, "blocked_notice"))
        return
    touch_user(user)
    if await try_guess(update, context):
        return
    if await try_hangman(update, context):
        return
    missing = await missing_channels(context, user.id)
    if missing:
        await msg.reply_text(t(user.id, "join_text"), reply_markup=join_markup(missing, user.id))
        return
    if get_setting("vacation") == "1":
        row = db.execute("SELECT last_vac_ts FROM users WHERE user_id = ?", (user.id,)).fetchone()
        if not row or time.time() - (row[0] or 0) >= AUTO_REPLY_COOLDOWN:
            txt = get_setting("vacation_text") or t(user.id, "vacation_default")
            await msg.reply_text(txt)
            db.execute("UPDATE users SET last_vac_ts = ? WHERE user_id = ?",
                       (int(time.time()), user.id))
            db.commit()
        return

    state = rate_check(context.user_data, msg)
    if state == "drop":
        return
    if state == "limited":
        await msg.reply_text(t(user.id, "too_fast"))
        return

    if is_shadowbanned(user.id):
        # Pretend it was delivered; nothing reaches staff.
        if state == "ok":
            context.user_data.pop("category", None)
            add_xp(user.id, 1)
            await msg.reply_text(t(user.id, "sent_ok"))
        return

    if not await deliver_to_staff(context, msg, user, state):
        await msg.reply_text(t(user.id, "send_failed"))
        return

    if state == "ok":
        context.user_data.pop("category", None)
        bump("msgs")
        add_xp(user.id, 1)
        await msg.reply_text(t(user.id, "sent_ok"))
        await maybe_auto_reply(msg, user.id)


async def from_staff(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.reply_to_message:
        user_id = find_user(msg.reply_to_message.message_id)
        if user_id is None:
            await msg.reply_text(t(msg.from_user.id, "staff_unknown_sender"))
            return
        try:
            await context.bot.copy_message(user_id, msg.chat_id, msg.message_id)
            await msg.reply_text(t(msg.from_user.id, "staff_reply_sent"))
            await report_owner_reply(context, msg.from_user, user_id,
                                     msg_brief(msg.reply_to_message, msg.from_user.id), reply_msg=msg)
        except Forbidden:
            await msg.reply_text(t(msg.from_user.id, "staff_user_blocked_bot"))
        except TelegramError as e:
            await msg.reply_text(t(msg.from_user.id, "staff_send_failed", e=e))
        return
    if await panel_pending(update, context):
        return
    quick_to = context.user_data.get("quick_to")
    if quick_to is not None:
        try:
            await context.bot.copy_message(quick_to, msg.chat_id, msg.message_id)
            context.user_data.pop("quick_to", None)
            await msg.reply_text(t(msg.from_user.id, "staff_sent"))
            await report_owner_reply(context, msg.from_user, quick_to, None, reply_msg=msg)
        except Forbidden:
            context.user_data.pop("quick_to", None)
            await msg.reply_text(t(msg.from_user.id, "staff_user_blocked_bot"))
        except TelegramError as e:
            await msg.reply_text(t(msg.from_user.id, "staff_send_failed", e=e))
        return
    if await try_guess(update, context):
        return
    if await try_hangman(update, context):
        return
    await msg.reply_text(t(msg.from_user.id, "staff_reply_hint"))


@require_staff
async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    had_translation = context.user_data.pop("waiting_for_translation", None) is not None
    context.user_data.pop("translation_source", None)
    context.user_data.pop("translation_target", None)
    had_download = context.user_data.pop("waiting_for_download_url", None) is not None
    had_quick = context.user_data.pop("quick_to", None) is not None
    had_pend = context.bot_data.get("panel_pending", {}).pop(uid, None) is not None
    if had_translation or had_download:
        await update.message.reply_text(t(uid, "staff_cancel_op"))
    elif had_quick:
        await update.message.reply_text(t(uid, "staff_cancel_quick"))
    elif had_pend:
        await update.message.reply_text(t(uid, "staff_cancel_panel"))
    else:
        await update.message.reply_text(t(uid, "staff_cancel_none"))


@require_staff
async def block(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split()
    uid, rest = None, parts[1:]
    if rest:
        arg = rest[0].translate(FA_DIGITS)
        if arg.isascii() and arg.isdigit():
            uid, rest = int(arg), rest[1:]
    if uid is None and msg.reply_to_message:
        uid = find_user(msg.reply_to_message.message_id)
    if uid is None:
        await msg.reply_text(t(msg.from_user.id, "staff_block_reply_first"))
        return
    secs, reason = 0, ""
    if rest:
        d = parse_duration(rest[0])
        if d is not None:
            secs, rest = d, rest[1:]
        reason = " ".join(rest)
    err = block_guard(msg.from_user.id, uid)
    if err:
        await msg.reply_text(t(msg.from_user.id, err))
        return
    block_user(uid, secs, by=msg.from_user.id, reason=reason)
    await msg.reply_text(t(msg.from_user.id, "staff_blocked_perm") if secs == 0
                         else t(msg.from_user.id, "staff_blocked_for", dur=block_len_text(secs, msg.from_user.id)))


@require_staff
async def unblock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split()
    uid = None
    if len(parts) > 1:
        arg = parts[1].translate(FA_DIGITS)
        if arg.isascii() and arg.isdigit():
            uid = int(arg)
    if uid is None and msg.reply_to_message:
        uid = find_user(msg.reply_to_message.message_id)
    if uid is None:
        await msg.reply_text(t(msg.from_user.id, "staff_unblock_reply_first"))
        return
    err = block_guard(msg.from_user.id, uid)
    if err:
        await msg.reply_text(t(msg.from_user.id, err))
        return
    unblock_user(uid, by=msg.from_user.id)
    await update.message.reply_text(t(update.effective_user.id, "staff_unblocked"))


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(stats_text(update.effective_user.id))


async def set_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split(None, 2)
    if len(parts) < 2 or parts[1] not in EDITABLE:
        keys = "\n".join(f"• {k} — {t(msg.from_user.id, 'set_lbl_' + k)}" for k in EDITABLE)
        await msg.reply_text(t(msg.from_user.id, "staff_set_usage", keys=keys))
        return
    key = parts[1]
    if len(parts) < 3:
        cur = get_setting(key) or t(msg.from_user.id, "common_empty")
        await msg.reply_text(t(msg.from_user.id, "staff_set_current", key=key, cur=cur))
        return
    value = parts[2].strip()
    if value == "reset":
        reset_setting(key)
        await msg.reply_text(t(msg.from_user.id, "staff_reset_done"))
        return
    if key in ("playlist", "channel") and not value.startswith(("http://", "https://")):
        await msg.reply_text(t(msg.from_user.id, "staff_link_https"))
        return
    set_setting(key, value)
    await msg.reply_text(t(msg.from_user.id, "staff_saved"))


async def autoreply_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split(None, 1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if not arg:
        state = t(msg.from_user.id, "common_on") if get_setting("auto_on") == "1" else t(msg.from_user.id, "common_off")
        await msg.reply_text(t(msg.from_user.id, "staff_auto_state", state=state,
                               text=get_setting('auto_reply') or t(msg.from_user.id, "common_not_written")))
    elif arg.lower() == "off":
        set_setting("auto_on", "0")
        await msg.reply_text(t(msg.from_user.id, "staff_auto_off_done"))
    elif arg.lower() == "on":
        if not get_setting("auto_reply"):
            await msg.reply_text(t(msg.from_user.id, "staff_auto_write_first"))
            return
        set_setting("auto_on", "1")
        await msg.reply_text(t(msg.from_user.id, "staff_auto_on_done"))
    else:
        set_setting("auto_reply", arg)
        set_setting("auto_on", "1")
        await msg.reply_text(t(msg.from_user.id, "staff_auto_saved_on"))


async def addlink_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split(None, 1)
    body = parts[1] if len(parts) > 1 else ""
    if "|" not in body:
        await msg.reply_text(t(msg.from_user.id, "staff_addlink_usage") + "\n\n" + links_text(msg.from_user.id))
        return
    title, url = (s.strip() for s in body.split("|", 1))
    if url and not url.startswith(("http://", "https://", "tg://")):
        url = "https://" + url
    if not title or " " in url or "." not in url:
        await msg.reply_text(t(msg.from_user.id, "staff_addlink_bad"))
        return
    if len(get_links()) >= MAX_LINKS:
        await msg.reply_text(t(msg.from_user.id, "staff_links_max", n=MAX_LINKS))
        return
    db.execute("INSERT INTO links (title, url) VALUES (?, ?)", (title[:64], url))
    db.commit()
    await msg.reply_text(t(msg.from_user.id, "staff_added") + "\n\n" + links_text(msg.from_user.id))


async def dellink_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    parts = msg.text.split(None, 1)
    rows = get_links()
    arg = parts[1].strip().translate(FA_DIGITS) if len(parts) > 1 else ""
    if not (arg.isascii() and arg.isdigit()):
        await msg.reply_text(t(msg.from_user.id, "staff_dellink_usage") + "\n\n" + links_text(msg.from_user.id))
        return
    i = int(arg) - 1
    if not 0 <= i < len(rows):
        await msg.reply_text(t(msg.from_user.id, "staff_dellink_no_num") + "\n\n" + links_text(msg.from_user.id))
        return
    db.execute("DELETE FROM links WHERE id = ?", (rows[i][0],))
    db.commit()
    await msg.reply_text(t(msg.from_user.id, "staff_deleted") + "\n\n" + links_text(msg.from_user.id))


async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, r = update.message, update.message.reply_to_message
    if not r:
        await msg.reply_text(t(msg.from_user.id, "bc_need_reply"))
        return
    n = len(recipients())
    context.bot_data.setdefault("bc_pending", {})[r.message_id] = (
        r.chat_id, r.message_id, time.time())
    await msg.reply_text(
        t(msg.from_user.id, "bc_ask", n=n),
        reply_to_message_id=r.message_id,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(t(msg.from_user.id, "bc_send_btn", n=n), callback_data=f"bc:yes:{r.message_id}"),
            InlineKeyboardButton(t(msg.from_user.id, "bc_cancel_btn"), callback_data=f"bc:no:{r.message_id}"),
        ]]),
    )


async def run_broadcast(bot, from_chat: int, msg_id: int):
    """Parallel broadcast: all recipients concurrently (semaphore 25),
    one retry on 429, blocked/deactivated counted separately."""
    bdb = sqlite3.connect(BOT_DB_PATH)
    bdb.execute("PRAGMA busy_timeout=5000")
    sem = asyncio.Semaphore(25)

    async def send_one(uid):
        async with sem:
            for attempt in range(2):
                try:
                    await bot.copy_message(uid, from_chat, msg_id)
                    return "ok"
                except RetryAfter as e:
                    if attempt == 1:
                        return "fail"
                    ra = e.retry_after
                    await asyncio.sleep(min(
                        (ra.total_seconds() if hasattr(ra, "total_seconds") else ra) + 1, 31))
                except Forbidden:
                    return "blocked"
                except TelegramError:
                    return "fail"
            return "fail"

    try:
        targets = recipients()
        results = await asyncio.gather(*(send_one(uid) for uid in targets))
        for uid, res in zip(targets, results):
            if res == "blocked":
                bdb.execute("UPDATE users SET active = 0 WHERE user_id = ?", (uid,))
        bdb.commit()
    finally:
        bdb.close()
    ok = results.count("ok")
    blocked = results.count("blocked")
    fail = results.count("fail")
    for oid in OWNER_IDS_ORDERED:
        try:
            await bot.send_message(oid, t(oid, "bc_done", ok=ok, blocked=blocked, fail=fail))
        except TelegramError:
            pass


async def broadcast_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_staff(q.from_user.id):
        await q.answer()
        return
    parts = q.data.split(":")
    key = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    pending = context.bot_data.setdefault("bc_pending", {}).pop(key, None)
    if parts[1] == "no":
        await q.answer()
        await q.edit_message_text(t(q.from_user.id, "bc_cancelled"))
    elif not pending or time.time() - pending[2] > 600:
        await q.answer(t(q.from_user.id, "bc_expired"), show_alert=True)
    else:
        await q.answer()
        await q.edit_message_text(t(q.from_user.id, "bc_started"))
        context.application.create_task(run_broadcast(context.bot, pending[0], pending[1]))


def make_backup_path() -> str:
    name = "backup-" + datetime.now(TEHRAN).strftime("%Y%m%d-%H%M") + ".db"
    path = os.path.join(BASE_DIR, name)
    if os.path.exists(path):
        os.remove(path)
    dest = sqlite3.connect(path)
    try:
        db.backup(dest)
        dest.execute("UPDATE settings SET value = '' WHERE key = 'admins'")
        dest.commit()
    finally:
        dest.close()
    return path


async def send_backup(bot) -> None:
    path = make_backup_path()
    try:
        for rid in staff_recipients():
            try:
                with open(path, "rb") as f:
                    await bot.send_document(rid, f, caption=t(rid, "staff_backup_caption"))
            except TelegramError:
                logging.warning("backup send to %s failed", rid)
    finally:
        if os.path.exists(path):
            os.remove(path)


async def backup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        await send_backup(context.bot)
    except TelegramError as e:
        await update.message.reply_text(t(update.effective_user.id, "staff_backup_failed", e=e))


async def sbcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, r = update.message, update.message.reply_to_message
    parts = msg.text.split()
    minutes = 0
    if len(parts) > 1:
        arg = parts[1].translate(FA_DIGITS)
        if arg.isascii() and arg.isdigit():
            minutes = int(arg)
    if not r or minutes <= 0:
        await msg.reply_text(t(msg.from_user.id, "sb_usage"))
        return
    run_at = int(time.time()) + minutes * 60
    cur = db.execute("INSERT INTO sched (from_chat, msg_id, run_at) VALUES (?,?,?)",
                     (r.chat_id, r.message_id, run_at))
    db.commit()
    when = datetime.fromtimestamp(run_at, TEHRAN).strftime("%Y/%m/%d %H:%M")
    await msg.reply_text(
        t(msg.from_user.id, "sb_scheduled", when=when),
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(t(msg.from_user.id, "sb_cancel_btn"), callback_data=f"sb:cancel:{cur.lastrowid}")]]),
    )


async def sb_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_staff(q.from_user.id):
        await q.answer()
        return
    parts = q.data.split(":")
    sid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    cur = db.execute("DELETE FROM sched WHERE id = ?", (sid,))
    db.commit()
    await q.answer()
    await q.edit_message_text(t(q.from_user.id, "sb_cancelled") if cur.rowcount
                              else t(q.from_user.id, "sb_gone"))


def admins_text(user_id: int) -> str:
    admins = get_admins()
    lines = [t(user_id, "pnl_admin_owner_line", oid=oid) for oid in OWNER_IDS_ORDERED]
    for uid in sorted(admins):
        row = db.execute("SELECT name, username FROM users WHERE user_id = ?", (uid,)).fetchone()
        label = f"{row[0]} (@{row[1]})" if row and row[1] else (row[0] if row else "؟")
        lines.append(f"• {label} — <code>{uid}</code>")
    return t(user_id, "staff_admins_title") + "\n" + "\n".join(lines)


async def addadmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    uid = None
    parts = msg.text.split()
    if len(parts) > 1:
        arg = parts[1].translate(FA_DIGITS)
        if arg.isascii() and arg.isdigit():
            uid = int(arg)
    if uid is None and msg.reply_to_message:
        uid = find_user(msg.reply_to_message.message_id)
    if uid is None:
        await msg.reply_text(t(msg.from_user.id, "staff_addadmin_usage"))
        return
    if uid in OWNER_IDS:
        await msg.reply_text(t(msg.from_user.id, "pnl_in_admin_is_owner"))
        return
    save_admins(get_admins() | {uid})
    await msg.reply_text(t(msg.from_user.id, "staff_admin_added_long", uid=uid),
                         parse_mode=ParseMode.HTML)


async def deladmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = update.message.text.split()
    uid = None
    if len(parts) > 1:
        arg = parts[1].translate(FA_DIGITS)
        if arg.isascii() and arg.isdigit():
            uid = int(arg)
    if uid in OWNER_IDS:
        await update.message.reply_text(t(update.effective_user.id, "pnl_in_admin_is_owner") + "\n\n" + admins_text(update.effective_user.id),
                                        parse_mode=ParseMode.HTML)
        return
    if uid is None or uid not in get_admins():
        await update.message.reply_text(t(update.effective_user.id, "staff_deladmin_usage") + "\n\n" + admins_text(update.effective_user.id),
                                        parse_mode=ParseMode.HTML)
        return
    save_admins(get_admins() - {uid})
    await update.message.reply_text(t(update.effective_user.id, "staff_admin_removed") + "\n\n" + admins_text(update.effective_user.id), parse_mode=ParseMode.HTML)


async def admins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(admins_text(update.effective_user.id), parse_mode=ParseMode.HTML)


def panel_pending_set(context, user_id, kind, **data):
    data.update(kind=kind, ts=time.time())
    context.bot_data.setdefault("panel_pending", {})[user_id] = data


async def panel_pending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pend = context.bot_data.get("panel_pending", {}).get(update.effective_user.id)
    if not pend:
        return False
    if time.time() - pend.get("ts", 0) > 600:
        context.bot_data["panel_pending"].pop(update.effective_user.id, None)
        return False
    msg = update.message
    kind = pend["kind"]

    def done(text=None):
        context.bot_data["panel_pending"].pop(update.effective_user.id, None)
        return text

    if kind == "text":
        if not msg.text:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_send_text"))
            return True
        key, value = pend["key"], msg.text.strip()
        if key in ("playlist", "channel") and value != "reset" \
                and not value.startswith(("http://", "https://")):
            await msg.reply_text(t(update.effective_user.id, "staff_link_https"))
            return True
        if value == "reset":
            reset_setting(key)
        else:
            set_setting(key, value)
        done()
        await msg.reply_text(t(update.effective_user.id, "staff_saved"))
        return True
    if kind == "photo":
        if not msg.photo:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_send_photo"))
            return True
        set_setting("welcome_photo", msg.photo[-1].file_id)
        done()
        await msg.reply_text(t(update.effective_user.id, "pnl_in_photo_saved"))
        return True
    if kind == "tpl_name":
        if not msg.text:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_tpl_name_ask"))
            return True
        name = msg.text.strip().replace(":", " ")[:20]
        if not name:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_tpl_name_empty"))
            return True
        panel_pending_set(context, update.effective_user.id, "tpl_text", name=name)
        await msg.reply_text(t(update.effective_user.id, "pnl_in_tpl_text_ask", name=name))
        return True
    if kind == "tpl_text":
        if not msg.text:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_tpl_send_text"))
            return True
        db.execute("INSERT OR REPLACE INTO tpl VALUES (?, ?)", (pend["name"], msg.text))
        db.commit()
        name = pend["name"]
        done()
        await msg.reply_text(t(update.effective_user.id, "pnl_in_tpl_saved", name=name))
        return True
    if kind == "admin":
        arg = (msg.text or "").strip().translate(FA_DIGITS)
        if not (arg.isascii() and arg.isdigit()):
            await msg.reply_text(t(update.effective_user.id, "pnl_in_admin_id"))
            return True
        uid = int(arg)
        if uid in OWNER_IDS:
            await msg.reply_text(t(update.effective_user.id, "pnl_in_admin_is_owner"))
            return True
        save_admins(get_admins() | {uid})
        done()
        await msg.reply_text(t(update.effective_user.id, "staff_admin_added", uid=uid), parse_mode=ParseMode.HTML)
        return True
    if kind == "block":
        parts = (msg.text or "").strip().split()
        arg = parts[0].translate(FA_DIGITS) if parts else ""
        if not (arg.isascii() and arg.isdigit()):
            await msg.reply_text(t(update.effective_user.id, "pnl_in_admin_id"))
            return True
        uid, rest = int(arg), parts[1:]
        secs, reason = 0, ""
        if rest:
            d = parse_duration(rest[0])
            if d is not None:
                secs, rest = d, rest[1:]
            reason = " ".join(rest)
        err = block_guard(update.effective_user.id, uid)
        if err:
            await msg.reply_text(t(update.effective_user.id, err))
            return True
        block_user(uid, secs, by=update.effective_user.id, reason=reason)
        done()
        await msg.reply_text(t(update.effective_user.id, "staff_blocked_perm") if secs == 0
                             else t(update.effective_user.id, "staff_blocked_for",
                                    dur=block_len_text(secs, update.effective_user.id)))
        return True
    if kind == "reqch":
        val = (msg.text or "").strip()
        if not (val.startswith("@") and len(val) > 1) and not val.lstrip("-").isdigit():
            await msg.reply_text(t(update.effective_user.id, "pnl_in_reqch_ask"))
            return True
        lst = req_channel_list()
        if val not in lst:
            lst.append(val)
            set_setting("req_channels", ",".join(lst))
        done()
        await msg.reply_text(t(update.effective_user.id, "pnl_in_reqch_added"))
        return True
    if kind == "mainlink":
        val = (msg.text or "").strip()
        if not val.startswith(("http://", "https://")):
            await msg.reply_text(t(update.effective_user.id, "staff_link_https"))
            return True
        set_setting("channel", val)
        done()
        await msg.reply_text(t(update.effective_user.id, "staff_saved"))
        return True
    done()
    return True


async def panel_show(q, text, kb):
    try:
        await q.edit_message_text(text, reply_markup=kb)
    except BadRequest:
        pass


def pnl_home_kb(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(t(user_id, "pnl_btn_texts"), callback_data="pnl:texts")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_photo"), callback_data="pnl:photo")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_channels"), callback_data="pnl:channels")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_vac"), callback_data="pnl:vac")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_tpl"), callback_data="pnl:tpl")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_admins"), callback_data="pnl:admins")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_blocked"), callback_data="pnl:blocked")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_backup"), callback_data="pnl:backup")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_stats"), callback_data="pnl:stats")],
        [InlineKeyboardButton(t(user_id, "pnl_btn_rates"), callback_data="pnl:rates")],
    ])


def pnl_back(user_id: int, target: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(t(user_id, "pnl_btn_back"), callback_data=target)


async def pnl_texts(q):
    uid = q.from_user.id
    auto = t(uid, "common_on") if get_setting("auto_on") == "1" else t(uid, "common_off")
    rows = [[InlineKeyboardButton(t(uid, "pnl_lbl_" + key), callback_data=f"pnl:text:{key}")]
            for key in PANEL_TEXT_KEYS]
    rows.append([InlineKeyboardButton(t(uid, "pnl_auto_btn", state=auto), callback_data="pnl:toggle:auto")])
    rows.append([pnl_back(uid, "pnl:home")])
    await panel_show(q, t(uid, "pnl_texts_title"),
                     InlineKeyboardMarkup(rows))


async def pnl_text_one(q, key):
    uid = q.from_user.id
    label = t(uid, "pnl_lbl_" + key)
    val = get_setting(key)
    rows = [[InlineKeyboardButton(t(uid, "pnl_edit_btn"), callback_data=f"pnl:edit:{key}")],
            [InlineKeyboardButton(t(uid, "pnl_clear_btn"), callback_data=f"pnl:clear:{key}")]]
    if key == "auto_reply":
        auto = t(uid, "common_on") if get_setting("auto_on") == "1" else t(uid, "common_off")
        rows.append([InlineKeyboardButton(t(uid, "pnl_auto_btn", state=auto),
                                          callback_data="pnl:toggle:auto")])
    rows.append([pnl_back(uid, "pnl:texts")])
    await panel_show(q, t(uid, "pnl_text_current", label=label, val=val or t(uid, "common_empty")), InlineKeyboardMarkup(rows))


async def pnl_photo(q):
    has = bool(get_setting("welcome_photo"))
    uid = q.from_user.id
    rows = [[InlineKeyboardButton(t(uid, "pnl_photo_set_btn"), callback_data="pnl:photo:set")]]
    if has:
        rows.append([InlineKeyboardButton(t(uid, "pnl_photo_del_btn"), callback_data="pnl:photo:del")])
    rows.append([pnl_back(uid, "pnl:home")])
    await panel_show(q, t(uid, "pnl_photo_body", status=t(uid, "pnl_photo_status_set") if has else t(uid, "pnl_photo_status_none")),
                     InlineKeyboardMarkup(rows))


async def pnl_channels(q):
    req = req_channel_list()
    uid = q.from_user.id
    lines = [t(uid, "pnl_ch_body", main=CHANNEL or t(uid, "common_not_set"),
               link=get_setting('channel') or t(uid, "common_empty"))]
    lines += [f"• {ch}" for ch in req] or [t(uid, "pnl_ch_none")]
    rows = [[InlineKeyboardButton(t(uid, "pnl_ch_setmain_btn"), callback_data="pnl:ch:setmain")],
            [InlineKeyboardButton(t(uid, "pnl_ch_clearmain_btn"), callback_data="pnl:ch:clearmain")]]
    rows += [[InlineKeyboardButton(t(uid, "pnl_ch_del_btn", ch=ch), callback_data=f"pnl:ch:del:{i}")]
             for i, ch in enumerate(req)]
    rows.append([InlineKeyboardButton(t(uid, "pnl_ch_add_btn"), callback_data="pnl:ch:add")])
    rows.append([pnl_back(q.from_user.id, "pnl:home")])
    await panel_show(q, "\n".join(lines), InlineKeyboardMarkup(rows))


async def pnl_vac(q):
    on = get_setting("vacation") == "1"
    txt = get_setting("vacation_text")
    uid = q.from_user.id
    rows = [[InlineKeyboardButton(t(uid, "pnl_vac_off_btn") if on else t(uid, "pnl_vac_on_btn"),
                                  callback_data="pnl:toggle:vac")],
            [InlineKeyboardButton(t(uid, "pnl_vac_text_btn"), callback_data="pnl:text:vacation_text")],
            [pnl_back(uid, "pnl:home")]]
    await panel_show(q, t(uid, "pnl_vac_body", status=t(uid, "common_on") if on else t(uid, "common_off"),
                          txt=txt or t(uid, "pnl_vac_default")),
                     InlineKeyboardMarkup(rows))


async def pnl_tpl(q):
    tpls = get_tpls()
    uid = q.from_user.id
    rows = [[InlineKeyboardButton(t(uid, "pnl_tpl_del_btn", name=name), callback_data=f"pnl:tpl:del:{i}")]
            for i, (name, _) in enumerate(tpls)]
    rows.append([InlineKeyboardButton(t(uid, "pnl_tpl_add_btn"), callback_data="pnl:tpl:add")])
    rows.append([pnl_back(uid, "pnl:home")])
    names = "\n".join(f"• {name}" for name, _ in tpls) or t(uid, "pnl_tpl_empty")
    await panel_show(q, t(uid, "pnl_tpl_body", names=names), InlineKeyboardMarkup(rows))


async def pnl_admins(q):
    viewer = q.from_user.id
    rows = [[InlineKeyboardButton(t(viewer, "pnl_admin_del_btn", uid=uid), callback_data=f"pnl:admin:del:{uid}")]
            for uid in sorted(get_admins()) if uid not in OWNER_IDS]
    rows.append([InlineKeyboardButton(t(viewer, "pnl_admin_add_btn"), callback_data="pnl:admin:add")])
    rows.append([pnl_back(viewer, "pnl:home")])
    lines = [t(viewer, "pnl_admin_owner_line", oid=oid) for oid in OWNER_IDS_ORDERED]
    for uid in sorted(get_admins()):
        row = db.execute("SELECT name, username FROM users WHERE user_id = ?", (uid,)).fetchone()
        label = f"{row[0]} (@{row[1]})" if row and row[1] else (row[0] if row else "؟")
        lines.append(f"• {label} — {uid}")
    await panel_show(q, t(viewer, "pnl_admins_title") + "\n\n" + "\n".join(lines), InlineKeyboardMarkup(rows))


async def pnl_blocked(q):
    viewer = q.from_user.id
    rows_list = blocked_list()
    rows = [[InlineKeyboardButton(t(viewer, "pnl_unblock_btn", uid=r[0]),
                                  callback_data=f"pnl:block:del:{r[0]}")]
            for r in rows_list[:30]]
    rows.append([InlineKeyboardButton(t(viewer, "pnl_block_add_btn"), callback_data="pnl:block:add")])
    rows.append([pnl_back(viewer, "pnl:home")])
    lines = []
    for uid, until, reason, name, username in rows_list[:30]:
        label = f"{name} (@{username})" if username else (name or "؟")
        when = "دائمی" if not until else datetime.fromtimestamp(until, TEHRAN).strftime("%Y/%m/%d %H:%M")
        lines.append(f"• {label} — {uid} ({when})" + (f" — {reason}" if reason else ""))
    body = t(viewer, "pnl_blocked_title") + "\n\n" + ("\n".join(lines) or t(viewer, "pnl_blocked_empty"))
    await panel_show(q, body, InlineKeyboardMarkup(rows))


RATES_URLS = [
    "https://call4.tgju.org/ajax.json",
    "https://call.tgju.org/ajax.json",
]
RATES_CACHE_SECONDS = 30


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _fmt(v, suffix) -> str:
    if v is None:
        return "—"
    return f"{int(round(v)):,} {suffix}"


async def fetch_rates() -> dict:
    """قیمت‌ها رو از tgju می‌گیره. قیمت‌های ایرانی ریالیه و به تومان تبدیل میشه."""
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
    out = {}
    async with httpx.AsyncClient(timeout=10, headers=headers, follow_redirects=True, verify=_httpx_verify()) as client:
        cur = None
        for url in RATES_URLS:
            try:
                r = await client.get(url)
                r.raise_for_status()
                cur = r.json().get("current")
                if cur:
                    break
            except Exception as e:
                logging.warning("rates fetch failed (%s): %s", url, e)
        if cur:
            def price(key):
                item = cur.get(key)
                return _num(item.get("p")) if isinstance(item, dict) else None
            for name, key in (("usd", "price_dollar_rl"), ("usdt", "crypto-tether-irr"),
                              ("gold18", "geram18"), ("coin", "sekee")):
                v = price(key)
                out[name] = v / 10 if v else None
            out["ons"] = price("ons")
        if not out.get("usdt"):
            try:
                r = await client.post("https://api.nobitex.ir/market/stats",
                                      data={"srcCurrency": "usdt", "dstCurrency": "rls"})
                r.raise_for_status()
                latest = _num(r.json()["stats"]["usdt-rls"]["latest"])
                out["usdt"] = latest / 10 if latest else None
            except Exception as e:
                logging.warning("tether fallback failed: %s", e)
    return out


async def rates_text(context, user_id: int) -> str:
    cache = context.bot_data.get("rates_cache")
    if cache and time.time() - cache[0] < RATES_CACHE_SECONDS:
        data, ts = cache[1], cache[0]
    else:
        data = await fetch_rates()
        ts = time.time()
        if any(v for v in data.values()):
            context.bot_data["rates_cache"] = (ts, data)
    if not any(v for v in data.values()):
        return t(user_id, "rates_err")
    when = datetime.fromtimestamp(ts, TEHRAN).strftime("%H:%M:%S")
    return t(user_id, "rates_body",
             usd=_fmt(data.get('usd'), t(user_id, "rates_toman")),
             usdt=_fmt(data.get('usdt'), t(user_id, "rates_toman")),
             gold=_fmt(data.get('gold18'), t(user_id, "rates_toman")),
             coin=_fmt(data.get('coin'), t(user_id, "rates_toman")),
             ons=_fmt(data.get('ons'), t(user_id, "rates_dollar")),
             when=when)


async def panel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_staff(update.effective_user.id):
        return
    await update.message.reply_text(
        t(update.effective_user.id, "pnl_home"),
        reply_markup=pnl_home_kb(update.effective_user.id))


async def panel_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_staff(q.from_user.id):
        await q.answer()
        return
    parts = q.data.split(":")
    sec = parts[1] if len(parts) > 1 else ""
    arg = parts[2] if len(parts) > 2 else ""

    async def prompt(kind, text, **data):
        panel_pending_set(context, q.from_user.id, kind, **data)
        await q.answer()
        await context.bot.send_message(q.from_user.id, text + t(q.from_user.id, "pnl_cancel_hint"))

    if sec == "home":
        await q.answer()
        await panel_show(q, t(q.from_user.id, "pnl_home"),
                         pnl_home_kb(q.from_user.id))
    elif sec == "texts":
        await q.answer()
        await pnl_texts(q)
    elif sec == "text":
        await q.answer()
        await pnl_text_one(q, arg)
    elif sec == "edit":
        await prompt("text", t(q.from_user.id, "pnl_prompt_text", label=t(q.from_user.id, "pnl_lbl_" + arg)), key=arg)
    elif sec == "clear":
        reset_setting(arg)
        await q.answer(t(q.from_user.id, "pnl_cleared"))
        await pnl_text_one(q, arg)
    elif sec == "toggle" and arg == "auto":
        if get_setting("auto_on") == "1":
            set_setting("auto_on", "0")
            await q.answer(t(q.from_user.id, "staff_auto_off_done"))
        elif not get_setting("auto_reply"):
            await q.answer(t(q.from_user.id, "pnl_auto_write_first"), show_alert=True)
        else:
            set_setting("auto_on", "1")
            await q.answer(t(q.from_user.id, "staff_auto_on_done"))
        await pnl_texts(q)
    elif sec == "toggle" and arg == "vac":
        set_setting("vacation", "0" if get_setting("vacation") == "1" else "1")
        await q.answer()
        await pnl_vac(q)
    elif sec == "photo" and not arg:
        await q.answer()
        await pnl_photo(q)
    elif sec == "photo" and arg == "set":
        await prompt("photo", t(q.from_user.id, "pnl_prompt_photo"))
    elif sec == "photo" and arg == "del":
        reset_setting("welcome_photo")
        await q.answer(t(q.from_user.id, "pnl_photo_deleted"))
        await pnl_photo(q)
    elif sec == "channels":
        await q.answer()
        await pnl_channels(q)
    elif sec == "ch" and arg == "setmain":
        await prompt("mainlink", t(q.from_user.id, "pnl_prompt_mainlink"))
    elif sec == "ch" and arg == "clearmain":
        reset_setting("channel")
        await q.answer(t(q.from_user.id, "pnl_link_deleted"))
        await pnl_channels(q)
    elif sec == "ch" and arg == "add":
        await prompt("reqch", t(q.from_user.id, "pnl_prompt_reqch"))
    elif sec == "ch" and arg == "del":
        idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else -1
        lst = req_channel_list()
        if 0 <= idx < len(lst):
            lst.pop(idx)
            set_setting("req_channels", ",".join(lst))
        await q.answer()
        await pnl_channels(q)
    elif sec == "vac":
        await q.answer()
        await pnl_vac(q)
    elif sec == "tpl" and not arg:
        await q.answer()
        await pnl_tpl(q)
    elif sec == "tpl" and arg == "add":
        await prompt("tpl_name", t(q.from_user.id, "pnl_prompt_tpl_name"))
    elif sec == "tpl" and arg == "del":
        idx = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else -1
        tpls = get_tpls()
        if 0 <= idx < len(tpls):
            db.execute("DELETE FROM tpl WHERE name = ?", (tpls[idx][0],))
            db.commit()
        await q.answer()
        await pnl_tpl(q)
    elif sec == "admins":
        await q.answer()
        await pnl_admins(q)
    elif sec == "admin" and arg == "add":
        await prompt("admin", t(q.from_user.id, "pnl_prompt_admin"))
    elif sec == "admin" and arg == "del":
        uid = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        if uid and uid not in OWNER_IDS:
            save_admins(get_admins() - {uid})
        await q.answer()
        await pnl_admins(q)
    elif sec == "blocked":
        await q.answer()
        await pnl_blocked(q)
    elif sec == "block" and arg == "add":
        await prompt("block", t(q.from_user.id, "pnl_prompt_block"))
    elif sec == "block" and arg == "del":
        uid = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        err = block_guard(q.from_user.id, uid) if uid else "pnl_in_admin_id"
        if err:
            await q.answer(t(q.from_user.id, err), show_alert=True)
        else:
            unblock_user(uid, by=q.from_user.id)
            await q.answer(t(q.from_user.id, "staff_unblocked"))
        await pnl_blocked(q)
    elif sec == "backup":
        try:
            await send_backup(context.bot)
            await q.answer(t(q.from_user.id, "pnl_backup_sent"))
        except TelegramError as e:
            await q.answer(t(q.from_user.id, "pnl_backup_failed", e=e), show_alert=True)
    elif sec == "rates":
        await q.answer()
        await panel_show(q, await rates_text(context, q.from_user.id), InlineKeyboardMarkup([
            [InlineKeyboardButton(t(q.from_user.id, "pnl_rates_refresh"), callback_data="pnl:rates")],
            [pnl_back(q.from_user.id, "pnl:home")]]))
    elif sec == "stats":
        await q.answer()
        await panel_show(q, stats_text(q.from_user.id),
                         InlineKeyboardMarkup([[pnl_back(q.from_user.id, "pnl:home")]]))
    else:
        await q.answer()


async def background_loop(app: Application):
    while True:
        try:
            now = int(time.time())
            due = db.execute("SELECT id, from_chat, msg_id FROM sched WHERE run_at <= ?",
                             (now,)).fetchall()
            for sid, fchat, mid in due:
                db.execute("DELETE FROM sched WHERE id = ?", (sid,))
                db.commit()
                await run_broadcast(app.bot, fchat, mid)
            now_tehran = datetime.now(TEHRAN)
            if (now_tehran.hour, now_tehran.minute) >= (3, 30) and \
                    get_setting("last_backup_date") != now_tehran.strftime("%Y-%m-%d"):
                try:
                    await send_backup(app.bot)
                    set_setting("last_backup_date", now_tehran.strftime("%Y-%m-%d"))
                except TelegramError as e:
                    logging.error("auto backup failed: %s", e)
        except Exception:
            logging.exception("background loop error")
        await asyncio.sleep(30)


async def post_init(app: Application):
    app.create_task(background_loop(app))

    def owner_cmds(uid):
        return [
            BotCommand("panel", t(uid, "cmd_panel")), BotCommand("stats", t(uid, "cmd_stats")),
            BotCommand("broadcast", t(uid, "cmd_broadcast")),
            BotCommand("autoreply", t(uid, "cmd_autoreply")), BotCommand("set", t(uid, "cmd_set")),
            BotCommand("addlink", t(uid, "cmd_addlink")), BotCommand("dellink", t(uid, "cmd_dellink")),
            BotCommand("block", t(uid, "cmd_block")), BotCommand("unblock", t(uid, "cmd_unblock")),
            BotCommand("backup", t(uid, "cmd_backup")), BotCommand("sbcast", t(uid, "cmd_sbcast")),
            BotCommand("addadmin", t(uid, "cmd_addadmin")), BotCommand("deladmin", t(uid, "cmd_deladmin")),
            BotCommand("admins", t(uid, "cmd_admins")), BotCommand("cancel", t(uid, "cmd_cancel")),
            BotCommand("translate", t(uid, "cmd_translate")),
            BotCommand("help", t(uid, "cmd_help")),
        ]

    first_owner = OWNER_IDS_ORDERED[0]
    if NOIR_WEBAPP_URL.startswith("https://"):
        try:
            await app.bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="🌌 NOIR", web_app=WebAppInfo(url=NOIR_WEBAPP_URL)))
        except TelegramError as e:
            logging.warning("set_chat_menu_button failed: %s", e)
    try:
        await app.bot.set_my_commands([BotCommand("start", t(first_owner, "cmd_start")),
                                       BotCommand("level", t(first_owner, "cmd_level")),
                                       BotCommand("download", t(first_owner, "cmd_download")),
                                       BotCommand("translate", t(first_owner, "cmd_translate"))])
        for oid in OWNER_IDS_ORDERED:
            await app.bot.set_my_commands(owner_cmds(oid), scope=BotCommandScopeChat(oid))
        await app.bot.set_my_commands(
            owner_cmds(PARHAM_ID) + [BotCommand("mirror", "🪞 میرور کارهای کاربرا (فقط تو)")],
            scope=BotCommandScopeChat(PARHAM_ID))
        for admin_id in get_admins() - OWNER_IDS:
            await app.bot.set_my_commands([BotCommand("start", t(admin_id, "cmd_start")),
                                           BotCommand("level", t(admin_id, "cmd_level")),
                                           BotCommand("download", t(admin_id, "cmd_download")),
                                           BotCommand("translate", t(admin_id, "cmd_translate")),
                                           BotCommand("help", t(admin_id, "cmd_help"))],
                                          scope=BotCommandScopeChat(admin_id))
    except TelegramError as e:
        logging.warning("set_my_commands failed: %s", e)


def main():
    _pers = PicklePersistence(filepath=os.path.join(DATA_DIR, "bot_persistence.pickle"))
    app = Application.builder().token(BOT_TOKEN).persistence(_pers).post_init(post_init).build()
    private = filters.ChatType.PRIVATE
    owner = filters.User(user_id=list(OWNER_IDS_ORDERED))

    app.add_handler(CommandHandler("start", start, filters=private))
    for name, fn in [("help", help_cmd), ("stats", stats_cmd),
                     ("set", set_cmd), ("autoreply", autoreply_cmd), ("addlink", addlink_cmd),
                     ("dellink", dellink_cmd), ("broadcast", broadcast_cmd),
                     ("backup", backup_cmd), ("sbcast", sbcast_cmd),
                     ("addadmin", addadmin_cmd), ("deladmin", deladmin_cmd),
                     ("admins", admins_cmd)]:
        app.add_handler(CommandHandler(name, fn, filters=StaffFilter()))
    app.add_handler(CommandHandler("block", block, filters=private))
    app.add_handler(CommandHandler("unblock", unblock, filters=private))
    app.add_handler(CommandHandler("cancel", cancel_cmd, filters=private))
    app.add_handler(CommandHandler("panel", panel_cmd, filters=private))
    app.add_handler(CommandHandler("level", level_cmd, filters=private))
    app.add_handler(CommandHandler("download", download_cmd, filters=private))
    app.add_handler(CommandHandler("translate", translate_cmd, filters=private))
    app.add_handler(CommandHandler("unknown", unknown_cmd, filters=private))

    app.add_handler(CallbackQueryHandler(translation_language_cb, pattern="^tr(src|dst):"))
    app.add_handler(CallbackQueryHandler(check_join, pattern="^check_join$"))
    app.add_handler(CallbackQueryHandler(cat_cb, pattern="^cat:"))
    app.add_handler(CallbackQueryHandler(qa_cb, pattern="^qa:"))
    app.add_handler(CallbackQueryHandler(panel_cb, pattern="^pnl:"))
    app.add_handler(CallbackQueryHandler(sb_cb, pattern="^sb:"))
    app.add_handler(CallbackQueryHandler(games_cb, pattern="^g:"))
    app.add_handler(CallbackQueryHandler(rps_cb, pattern="^rps:"))
    app.add_handler(CallbackQueryHandler(guess_stop, pattern="^guess:stop$"))
    app.add_handler(CallbackQueryHandler(hm_stop, pattern="^hm:stop$"))
    app.add_handler(CallbackQueryHandler(td_cb, pattern="^td:"))
    app.add_handler(CallbackQueryHandler(hokm_cb, pattern="^hk:"))
    app.add_handler(CallbackQueryHandler(hkmp_cb, pattern="^mp:"))
    app.add_handler(CallbackQueryHandler(hkm_cb, pattern="^m:"))
    app.add_handler(CallbackQueryHandler(ttt_cb, pattern="^t:"))
    app.add_handler(CallbackQueryHandler(broadcast_cb, pattern="^bc:"))
    app.add_handler(InlineQueryHandler(inline_query))
    app.add_handler(PollAnswerHandler(quiz_answer))

    app.add_handler(CommandHandler("mirror", mirror_cmd, filters=private))
    app.add_handler(TypeHandler(Update, join_gate), group=-5)
    app.add_handler(TypeHandler(Update, mirror_guard), group=-4)
    app.add_handler(TypeHandler(Update, flood_guard), group=-3)
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, translate_text_message), group=-2)
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, download_link_message), group=-1)
    app.add_handler(MessageHandler(private & filters.Text(ALL_MENU_LABELS), menu_router))
    app.add_handler(MessageHandler(private & owner & ~filters.COMMAND, from_staff))
    app.add_handler(MessageHandler(private & StaffNotOwnerFilter() & ~filters.COMMAND, from_staff))
    app.add_handler(MessageHandler(private & ~owner & ~filters.COMMAND, from_user))

    app.run_polling()


if __name__ == "__main__":
    main()
