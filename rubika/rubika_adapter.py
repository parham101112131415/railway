#!/usr/bin/env python3
"""
rubika_adapter.py — لایه سازگاری روبیکا برای bridge_bot.py (همان فایل کامل ربات تلگرام).

معماری: یک سرور محلی کوچک، سطح Bot API تلگرام را شبیه‌سازی می‌کند
(POST /bot<token>/<method> و GET /file/bot<token>/<path>) و هر متد را به
API رسمی روبیکا v3 (botapi.rubika.ir، HTTP خام — بدون rubpy/سلف‌بات) ترجمه می‌کند.
bridge_bot.py بدون تغییر منطق/منو/متن روی آن اجرا می‌شود؛ فقط env:
  PLATFORM=rubika  TELEGRAM_LOCAL_API=1  LOCAL_API_URL=http://127.0.0.1:<port>
  SPLIT_CHUNK_BYTES=45MB  TELEGRAM_MAX_BYTES=50MB  (سقف آپلود روبیکا)

تفاوت‌های پلتفرم که اینجا جذب می‌شوند:
- دکمه‌های اینلاین تلگرام: کال‌بک اینلاین روبیکا فقط وب‌هوکی است و در پولینگ
  نمی‌آید؛ پس اینلاین‌ها با همان برچسب و همان ترتیب به chat keypad روبیکا
  نگاشت می‌شوند و ضربه‌ی کاربر (aux_data.button_id) به callback_query تلگرامی
  برگردانده می‌شود تا هندلرهای bridge_bot عیناً اجرا شوند.
- کیبورد پایین (reply keyboard) = chat keypad روبیکا با همان برچسب‌ها؛
  ضربه‌اش به پیام متنی همان برچسب تبدیل می‌شود (مثل تلگرام).
- آیدی چت/کاربر روبیکا رشته‌ای (GUID) است؛ به عدد پایدار نگاشت می‌شود
  (data/adapter_state.json) تا منطق عددی ربات دست نخورد. آیدی ثابت مالک
  تلگرام (8055210419، آینه‌ی مالک) به چت مالک روبیکا نگاشت می‌شود.
- فایل >۵۰ مگ: تکه‌تکه‌ی قابل‌پخش ویدیو/موزیک، بدون سقف تعداد پارت،
  ترتیبی، کپشن «بخش i از n» (split_video.split_parts، کی‌فریم‌محور).
  (خود bridge_bot هم با SPLIT_CHUNK_BYTES=45MB تکه می‌کند؛ اینجا شبکه‌ی امن دوم است.)
- parse_mode تلگرام (HTML/Markdown) به متن ساده‌ی خوانا تبدیل می‌شود؛
  لینک‌ها حفظ می‌شوند.
- setMyCommands -> setCommands روبیکا (منوی دستورات کنار کیبورد).
- لینک اشتراک: bridge_bot با PLATFORM=rubika لینک rubika.ir/<username>?start=s_xxx
  می‌سازد؛ StartedBot با aux_data.start_id به «/start s_xxx» تبدیل می‌شود و
  تایپ دستی همان دستور هم کار می‌کند.
- مالکیت: کد KING-xxxx قبلی حفظ می‌شود؛ اولین کسی که بفرستد مالک می‌شود و
  بعدش پیام /start دقیق تلگرامی را می‌گیرد.
"""
import asyncio
import html as _html
import json
import os
import re
import threading
import time
import traceback

from aiohttp import web

from rubika_api import Rubika, RubikaError, keypad
from split_video import split_parts

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
os.makedirs(DATA, exist_ok=True)
STATE_F = os.path.join(DATA, "adapter_state.json")
LEGACY_STATE_F = os.path.join(DATA, "state.json")
TMP_DIR = os.path.join(BASE, "downloads", "adapter_tmp")
os.makedirs(TMP_DIR, exist_ok=True)

OWNER_TG_ID = 8055210419  # آینه‌ی مالک در کد تلگرامی


def _load_state():
    st = {}
    try:
        st = json.load(open(STATE_F, encoding="utf-8"))
    except Exception:
        st = {}
    if not st:
        # مهاجرت از state ربات قبلی روبیکا: مالک/کد ادعا/آفست حفظ شوند
        try:
            old = json.load(open(LEGACY_STATE_F, encoding="utf-8"))
            st = {
                "owner_chat": old.get("owner"),
                "claim_code": old.get("claim_code"),
                "offset": old.get("offset"),
                "seen": old.get("seen", [])[-500:],
            }
        except Exception:
            st = {}
    st.setdefault("owner_chat", None)
    st.setdefault("claim_code", None)
    st.setdefault("offset", None)
    st.setdefault("seen", [])
    st.setdefault("idmap", {})      # rubika str id -> int
    st.setdefault("names", {})      # rubika chat id -> display name
    st.setdefault("next_int", 1000000001)
    st.setdefault("next_msg", 1)
    st.setdefault("next_update", 1)
    return st


class Adapter:
    def __init__(self, token):
        self.rb = Rubika(token)
        self.st = _load_state()
        self.lock = threading.Lock()
        self.cb_map = {}        # button id -> callback_data
        self.rk_map = {}        # button id -> reply label
        self.label_map = {}     # button label -> callback_data (keypad text fallback)
        self.quality_kb = {}    # chat_int -> last quality reply_markup
        self.qt_pending = set() # chats awaiting آره/نه prompt
        self.edit_last = {}     # (chat,tg_id) -> last progress edit time
        self.cb_counter = 0
        self.msg_map = {}       # (chat_int, tg_msg_id) -> rubika message_id str
        self.last_kb_msg = {}   # chat_int -> (tg_msg_id, rubika_msg_id, text)
        self.on_claim = None    # callable(owner_int) — runner وصل می‌کند
        self.me = None
        self._save()

    # ---------- state / ids ----------
    def _save(self):
        with self.lock:
            tmp = STATE_F + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.st, f, ensure_ascii=False)
            os.replace(tmp, STATE_F)

    def to_int(self, rubika_id):
        if rubika_id is None:
            return None
        s = str(rubika_id)
        with self.lock:
            if s not in self.st["idmap"]:
                self.st["idmap"][s] = self.st["next_int"]
                self.st["next_int"] += 1
                self._save_locked()
            return self.st["idmap"][s]

    def _save_locked(self):
        tmp = STATE_F + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.st, f, ensure_ascii=False)
        os.replace(tmp, STATE_F)

    def to_rubika_chat(self, chat_int):
        try:
            chat_int = int(chat_int)
        except Exception:
            return str(chat_int)
        if chat_int == OWNER_TG_ID and self.st.get("owner_chat"):
            return self.st["owner_chat"]
        for k, v in self.st["idmap"].items():
            if v == chat_int:
                return k
        return None

    def next_msg_id(self):
        with self.lock:
            n = self.st["next_msg"]
            self.st["next_msg"] = n + 1
            return n

    def next_update_id(self):
        with self.lock:
            n = self.st["next_update"]
            self.st["next_update"] = n + 1
            return n

    # ---------- text cleaning ----------
    @staticmethod
    def clean_text(text, parse_mode=None):
        if not text:
            return text or ""
        t = str(text)
        if parse_mode and str(parse_mode).upper() == "HTML":
            def _link(m):
                url, label = m.group(1), _html.unescape(m.group(2))
                if url.startswith("tg://"):
                    return label
                return url if label.strip() == url.strip() else f"{label} ({url})"
            t = re.sub(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', _link, t,
                       flags=re.IGNORECASE | re.DOTALL)
            t = re.sub(r"<br\s*/?>", "\n", t, flags=re.IGNORECASE)
            t = re.sub(r"</?(?:b|strong|i|em|u|s|code|pre|blockquote|tg-spoiler)[^>]*>",
                       "", t, flags=re.IGNORECASE)
            t = re.sub(r"<[^>]+>", "", t)
            return _html.unescape(t)
        if parse_mode and "MARKDOWN" in str(parse_mode).upper():
            t = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", t)
            t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
            t = re.sub(r"\*([^*\n]+)\*", r"\1", t)
            t = re.sub(r"`([^`]+)`", r"\1", t)
            t = re.sub(r"\\([_*`\[\]()~>#+\-=|{}.!])", r"\1", t)
            return t
        return t

    # ---------- keyboards ----------
    def _button_id(self, prefix, value, store):
        self.cb_counter += 1
        bid = f"{prefix}{self.cb_counter}"
        store[bid] = value
        return bid

    def convert_markup(self, markup, text):
        """reply_markup تلگرام -> (chat_keypad روبیکا یا None, متن نهایی, نوع کی‌پد)"""
        if not markup or not isinstance(markup, dict):
            return None, text, None
        if markup.get("remove_keyboard"):
            return None, text, "Remove"
        rows = []
        url_lines = []
        if markup.get("inline_keyboard"):
            for row in markup["inline_keyboard"]:
                out = []
                for b in row:
                    label = b.get("text", "")
                    if b.get("url"):
                        url_lines.append(f"{label}: {b['url']}")
                        continue
                    data = b.get("callback_data") or label
                    self.label_map[label] = data
                    bid = self._button_id("cb", data, self.cb_map)
                    out.append((bid, label))
                if out:
                    rows.append(out)
        elif markup.get("keyboard"):
            for row in markup["keyboard"]:
                out = []
                for b in row:
                    label = b.get("text", "") if isinstance(b, dict) else str(b)
                    bid = self._button_id("rk", label, self.rk_map)
                    out.append((bid, label))
                if out:
                    rows.append(out)
        if url_lines:
            text = (text + "\n\n" + "\n".join(url_lines)).strip()
        if not rows:
            return None, text, None
        return keypad(rows), text, "New"

    def _tg_message(self, chat_int, tg_msg_id, text="", **extra):
        msg = {
            "message_id": tg_msg_id,
            "date": int(time.time()),
            "chat": {"id": chat_int, "type": "private"},
            "from": {"id": self.bot_int_id(), "is_bot": True,
                     "first_name": (self.me or {}).get("bot_title") or "king downloader",
                     "username": (self.me or {}).get("username")},
        }
        if text:
            msg["text"] = text
        msg.update(extra)
        return msg

    def bot_int_id(self):
        return 8848609316

    def _record_sent(self, chat_int, tg_msg_id, rubika_msg_id, text, had_kb):
        if rubika_msg_id:
            self.msg_map[(chat_int, tg_msg_id)] = str(rubika_msg_id)
            if had_kb:
                self.last_kb_msg[chat_int] = (tg_msg_id, str(rubika_msg_id), text)

    @staticmethod
    def _sent_msg_id(res):
        if isinstance(res, dict):
            return (res.get("message_id") or (res.get("message") or {}).get("message_id")
                    or res.get("id"))
        return None

    # ---------- ارسال ----------
    def _reply_to_rubika(self, chat_int, params):
        rp = params.get("reply_parameters") or {}
        mid = params.get("reply_to_message_id") or (
            rp.get("message_id") if isinstance(rp, dict) else None)
        if mid:
            return self.msg_map.get((chat_int, int(mid)))
        return None

    def send_message(self, params):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        if not chat:
            raise RubikaError(f"unknown chat {chat_int}")
        text = self.clean_text(params.get("text", ""), params.get("parse_mode"))
        kp, text, kp_type = self.convert_markup(params.get("reply_markup"), text)
        reply_to = self._reply_to_rubika(chat_int, params)
        chunks = [text[i:i + 4000] for i in range(0, max(len(text), 1), 4000)] or [""]
        last = None
        for i, chunk in enumerate(chunks):
            is_last = i == len(chunks) - 1
            res = self.rb.send_message(
                chat, chunk,
                chat_keypad=kp if is_last else None,
                chat_keypad_type=kp_type if is_last else None,
                reply_to=reply_to if i == 0 else None)
            tg_id = self.next_msg_id()
            self._record_sent(chat_int, tg_id, self._sent_msg_id(res), chunk,
                              bool(kp) and is_last)
            last = self._tg_message(chat_int, tg_id, chunk)
        self._save()
        return last

    _FILE_TYPES = {
        "sendVideo": "Video", "sendAnimation": "Gif", "sendVideoNote": "Video",
        "sendAudio": "Music", "sendVoice": "Voice", "sendPhoto": "Image",
        "sendDocument": "File", "sendSticker": "Image",
    }
    _FILE_FIELDS = {
        "sendVideo": "video", "sendAnimation": "animation",
        "sendVideoNote": "video_note", "sendAudio": "audio",
        "sendVoice": "voice", "sendPhoto": "photo",
        "sendDocument": "document", "sendSticker": "sticker",
    }

    def send_file(self, method, params, files):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        if not chat:
            raise RubikaError(f"unknown chat {chat_int}")
        field = self._FILE_FIELDS[method]
        ftype = self._FILE_TYPES[method]
        caption = self.clean_text(params.get("caption", ""), params.get("parse_mode"))
        kp, caption, kp_type = self.convert_markup(params.get("reply_markup"), caption)
        reply_to = self._reply_to_rubika(chat_int, params)
        value = params.get(field)
        upload = files.get(field)  # (filename, bytes) از multipart

        # ارسال با file_id موجود (کش خود پلتفرم) یا URL
        if upload is None and isinstance(value, str) and value and not value.startswith("file://"):
            if value.startswith("http://") or value.startswith("https://"):
                path = self._download_url(value)
                return self._send_local_file(chat, chat_int, ftype, path, caption,
                                             kp, reply_to, cleanup=True)
            res = self.rb.send_file(chat, ftype, file_id=value,
                                    text=caption[:2000] or None,
                                    chat_keypad=kp, reply_to=reply_to)
            self._send_caption_rest(chat, caption)
            tg_id = self.next_msg_id()
            self._record_sent(chat_int, tg_id, self._sent_msg_id(res), caption, bool(kp))
            self._save()
            return self._tg_message(chat_int, tg_id, "",
                                    **self._media_extra(method, value, caption))
        # فایل محلی: multipart یا file://path (حالت local_mode)
        if upload is not None:
            fname, data = upload
            path = os.path.join(TMP_DIR, f"{int(time.time()*1000)}_{os.path.basename(fname or 'file')}")
            with open(path, "wb") as f:
                f.write(data)
            return self._send_local_file(chat, chat_int, ftype, path, caption,
                                         kp, reply_to, cleanup=True)
        if isinstance(value, str) and value.startswith("file://"):
            path = value[len("file://"):]
            return self._send_local_file(chat, chat_int, ftype, path, caption,
                                         kp, reply_to, cleanup=False)
        raise RubikaError(f"{method}: no file payload")

    def _send_caption_rest(self, chat, caption):
        rest = caption[2000:]
        while rest:
            chunk, rest = rest[:4000], rest[4000:]
            try:
                self.rb.send_message(chat, chunk)
            except Exception:
                break

    def _send_local_file(self, chat, chat_int, ftype, path, caption, kp,
                         reply_to, cleanup=False):
        # ویدیو/موزیک بزرگ: تکه‌های قابل‌پخش بدون سقف تعداد، ترتیبی
        parts = [path]
        if ftype in ("Video", "Music") and os.path.getsize(path) > 20 * 1024 * 1024:
            parts = split_parts(path)
        n = len(parts)
        last = None
        first_file_id = None
        for i, part in enumerate(parts, 1):
            cap = caption if n == 1 else (
                f"{caption}\n🎬 بخش {i} از {n}" if caption else f"🎬 بخش {i} از {n}")
            res = self.rb.send_file(
                chat, ftype, path=part, text=cap[:2000] or None,
                chat_keypad=kp if i == n else None,
                reply_to=reply_to if i == 1 else None)
            fid = res.get("_file_id")
            first_file_id = first_file_id or fid
            tg_id = self.next_msg_id()
            self._record_sent(chat_int, tg_id, self._sent_msg_id(res), cap,
                              bool(kp) and i == n)
            method = {"Video": "sendVideo", "Music": "sendAudio", "Image": "sendPhoto",
                      "Voice": "sendVoice", "Gif": "sendAnimation"}.get(ftype, "sendDocument")
            last = self._tg_message(chat_int, tg_id, "",
                                    **self._media_extra(method, fid, cap,
                                                        size=os.path.getsize(part)))
            if n > 1:
                time.sleep(0.5)
        self._send_caption_rest(chat, caption)
        if cleanup:
            for p in parts:
                try:
                    os.remove(p)
                except Exception:
                    pass
            if path not in parts:
                try:
                    os.remove(path)
                except Exception:
                    pass
        self._save()
        return last

    @staticmethod
    def _media_extra(method, file_id, caption, size=None):
        fid = str(file_id or "")
        extra = {}
        if caption:
            extra["caption"] = caption
        if method in ("sendVideo", "sendAnimation", "sendVideoNote"):
            extra["video"] = {"file_id": fid, "file_unique_id": fid,
                              "width": 0, "height": 0, "duration": 0,
                              "file_size": size}
        elif method == "sendAudio":
            extra["audio"] = {"file_id": fid, "file_unique_id": fid,
                              "duration": 0, "file_size": size}
        elif method == "sendVoice":
            extra["voice"] = {"file_id": fid, "file_unique_id": fid,
                              "duration": 0, "file_size": size}
        elif method == "sendPhoto":
            extra["photo"] = [{"file_id": fid, "file_unique_id": fid,
                               "width": 0, "height": 0, "file_size": size}]
        else:
            extra["document"] = {"file_id": fid, "file_unique_id": fid,
                                 "file_size": size}
        return extra

    def _download_url(self, url):
        import requests
        path = os.path.join(TMP_DIR, f"url_{int(time.time()*1000)}")
        with requests.get(url, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        return path

    def send_media_group(self, params, files):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        media = params.get("media") or []
        if isinstance(media, str):
            media = json.loads(media)
        out = []
        for item in media:
            mtype = item.get("type", "document")
            method = {"photo": "sendPhoto", "video": "sendVideo",
                      "audio": "sendAudio"}.get(mtype, "sendDocument")
            field = self._FILE_FIELDS[method]
            sub = {"chat_id": chat_int, "caption": item.get("caption", ""),
                   "parse_mode": item.get("parse_mode")}
            val = item.get("media", "")
            sub_files = {}
            if isinstance(val, str) and val.startswith("attach://"):
                key = val[len("attach://"):]
                if key in files:
                    sub_files[field] = files[key]
            else:
                sub[field] = val
            out.append(self.send_file(method, sub, sub_files))
        return out

    def edit_message_text(self, params):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        tg_id = int(params.get("message_id") or 0)
        rubika_mid = self.msg_map.get((chat_int, tg_id))
        text = self.clean_text(params.get("text", ""), params.get("parse_mode"))
        if params.get("reply_markup"):
            self.quality_kb[chat_int] = params["reply_markup"]
        kp, text, kp_type = self.convert_markup(params.get("reply_markup"), text)
        if chat:
            if rubika_mid and not kp:
                now = time.time()
                if now - self.edit_last.get((chat_int, tg_id), 0) < 1:
                    return self._tg_message(chat_int, tg_id, text)
                self.edit_last[(chat_int, tg_id)] = now
                try:
                    self.rb.edit_message(chat, rubika_mid, text[:4000])
                except Exception as e:
                    print(f"[adapter] editMessageText: {e}", flush=True)
            if kp and rubika_mid:
                now = time.time()
                if now - self.edit_last.get((chat_int, tg_id), 0) >= 1:
                    self.edit_last[(chat_int, tg_id)] = now
                    try:
                        self.rb.edit_message(chat, rubika_mid, text[:4000])
                    except Exception as e:
                        print(f"[adapter] editMessageText: {e}", flush=True)
                    try:
                        self.rb.call("editChatKeypad", {"chat_id": chat, "chat_keypad": kp, "chat_keypad_type": "New"})
                    except Exception as e:
                        print(f"[adapter] editChatKeypad: {e}", flush=True)
                    self.last_kb_msg[chat_int] = (tg_id, rubika_mid, text)
            elif kp:
                try:
                    res = self.rb.send_message(chat, text[:4000], chat_keypad=kp, chat_keypad_type="New")
                    self._record_sent(chat_int, tg_id, self._sent_msg_id(res), text, True)
                except Exception as e:
                    print(f"[adapter] edit keypad send: {e}", flush=True)
            elif kp_type == "Remove":
                try:
                    self.rb.call("editChatKeypad",
                                 {"chat_id": chat, "chat_keypad": {"rows": []}, "chat_keypad_type": "Remove"})
                except Exception:
                    pass
        return self._tg_message(chat_int, tg_id, text)

    def edit_reply_markup(self, params):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        tg_id = int(params.get("message_id") or 0)
        rubika_mid = self.msg_map.get((chat_int, tg_id))
        if params.get("reply_markup"):
            self.quality_kb[chat_int] = params["reply_markup"]
        kp, _, _ = self.convert_markup(params.get("reply_markup"), "")
        if chat and kp:
            if chat_int in self.qt_pending:
                self.qt_pending.discard(chat_int)
                try:
                    self.rb.send_message(chat, "دیگه چیزی نمی‌خوای؟",
                        chat_keypad=keypad([[("more_yes", "آره، یکی دیگه هم می‌خوام")],
                                            [("more_no", "نه، دانلود کن")]]),
                        chat_keypad_type="New")
                except Exception as e:
                    print(f"[adapter] prompt send: {e}", flush=True)
            else:
                try:
                    res = self.rb.send_message(chat, "انتخاب کن:", chat_keypad=kp, chat_keypad_type="New")
                    self._record_sent(chat_int, tg_id, self._sent_msg_id(res), "", True)
                except Exception as e:
                    print(f"[adapter] markup send: {e}", flush=True)
        return self._tg_message(chat_int, tg_id, "")

    def delete_message(self, params):
        chat_int = int(params["chat_id"])
        chat = self.to_rubika_chat(chat_int)
        rubika_mid = self.msg_map.get((chat_int, int(params.get("message_id") or 0)))
        if chat and rubika_mid:
            try:
                self.rb.delete_message(chat, rubika_mid)
            except Exception:
                pass
        return True

    # ---------- دریافت آپدیت روبیکا -> آپدیت تلگرام ----------
    def _user_obj(self, sender_id, name=""):
        return {"id": self.to_int(sender_id) if sender_id else 0,
                "is_bot": False, "first_name": name or "کاربر"}

    def _incoming_message(self, chat_rubika, msg, text_override=None):
        chat_int = self.to_int(chat_rubika)
        sender = msg.get("sender_id") or chat_rubika
        name = msg.get("sender_name") or self.st["names"].get(str(chat_rubika), "")
        tg_id = self.next_msg_id()
        if msg.get("message_id"):
            self.msg_map[(chat_int, tg_id)] = str(msg["message_id"])
        out = {
            "message_id": tg_id,
            "date": int(time.time()),
            "chat": {"id": chat_int, "type": "private"},
            "from": self._user_obj(sender, name),
        }
        text = text_override if text_override is not None else (msg.get("text") or "")
        file_id = msg.get("file_id") or (msg.get("file") or {}).get("file_id")
        fname = (msg.get("file") or {}).get("file_name") or msg.get("file_name") or ""
        if file_id and not text:
            ext = os.path.splitext(fname)[1].lower()
            fid = str(file_id)
            base = {"file_id": fid, "file_unique_id": fid}
            if ext in (".mp3", ".m4a", ".flac", ".wav", ".aac"):
                out["audio"] = {**base, "duration": 0}
            elif ext in (".ogg", ".opus"):
                out["voice"] = {**base, "duration": 0}
                out["audio"] = {**base, "duration": 0}
            elif ext in (".mp4", ".mkv", ".mov", ".webm", ".m4v"):
                out["video"] = {**base, "width": 0, "height": 0, "duration": 0}
                out["document"] = {**base, "file_name": fname or "video.mp4",
                                   "mime_type": "video/mp4"}
            elif ext in (".jpg", ".jpeg", ".png", ".webp"):
                out["photo"] = [{**base, "width": 0, "height": 0}]
            else:
                # نوع نامعلوم: سند + صوت تا هندلر تشخیص آهنگ هم ببیندش
                out["document"] = {**base, "file_name": fname or "file",
                                   "mime_type": "application/octet-stream"}
                out["audio"] = {**base, "duration": 0}
            if msg.get("caption"):
                out["caption"] = msg["caption"]
        elif text:
            out["text"] = text
            if text.startswith("/"):
                cmd = text.split()[0]
                out["entities"] = [{"type": "bot_command", "offset": 0,
                                    "length": len(cmd)}]
        return out

    def convert_update(self, u):
        """یک آپدیت روبیکا -> لیست آپدیت تلگرامی (ممکن است خالی باشد)."""
        utype = u.get("type") or ""
        # کال‌بک اینلاین (اگر روزی در پولینگ آمد)
        if utype == "InlineMessage" or "inline_message" in u:
            im = u.get("inline_message") or u
            chat_r = im.get("chat_id") or u.get("chat_id")
            bid = im.get("button_id") or (im.get("aux_data") or {}).get("button_id")
            if chat_r and bid and str(bid) in self.cb_map:
                return [self._callback_update(chat_r, im, self.cb_map[str(bid)])]
            return []
        msg = u.get("new_message") or u.get("message") or {}
        chat_r = u.get("chat_id") or msg.get("chat_id")
        if not chat_r:
            return []
        aux = msg.get("aux_data") or u.get("aux_data") or {}
        if msg.get("sender_name"):
            self.st["names"][str(chat_r)] = msg["sender_name"]

        # شروع بات / دیپ‌لینک اشتراک
        start_id = aux.get("start_id") or msg.get("start_id")
        if utype == "StartedBot" or start_id:
            text = f"/start {start_id}" if start_id else "/start"
            m = self._incoming_message(chat_r, msg, text_override=text)
            return [{"update_id": self.next_update_id(), "message": m}]
        if utype in ("StoppedBot", "RemovedBot"):
            return []

        bid = aux.get("button_id")
        if str(bid) == "more_no":
            return [self._callback_update(chat_r, msg, "qgo")]
        if str(bid) == "more_yes":
            markup = self.quality_kb.get(self.to_int(chat_r))
            if markup:
                kp, _, _ = self.convert_markup(markup, "")
                try:
                    self.rb.send_message(chat_r, "یکی دیگه انتخاب کن:", chat_keypad=kp, chat_keypad_type="New")
                except Exception:
                    pass
            return []
        print(f"[adapter] update type={utype} bid={bid} text={(msg.get(chr(39)+chr(39)) or msg.get('text') or '')[:60]!r} labels={len(self.label_map)}", flush=True)
        if bid:
            bid = str(bid)
            if bid in self.cb_map:
                if str(self.cb_map[bid]).startswith("qt:"):
                    self.qt_pending.add(self.to_int(chat_r))
                return [self._callback_update(chat_r, msg, self.cb_map[bid])]
            if bid in self.rk_map:
                m = self._incoming_message(chat_r, msg,
                                           text_override=self.rk_map[bid])
                return [{"update_id": self.next_update_id(), "message": m}]
            # دکمه‌ی کیبورد ربات قبلی روی صفحه‌ی کاربر مانده -> منوی تازه
            m = self._incoming_message(chat_r, msg, text_override="/start")
            return [{"update_id": self.next_update_id(), "message": m}]

        text = (msg.get("text") or "").strip()
        if text.startswith("آره"):
            markup = self.quality_kb.get(self.to_int(chat_r))
            if markup:
                kp, _, _ = self.convert_markup(markup, "")
                try:
                    self.rb.send_message(chat_r, "یکی دیگه انتخاب کن:", chat_keypad=kp, chat_keypad_type="New")
                except Exception:
                    pass
            return []
        if text.startswith("نه، دانلود"):
            return [self._callback_update(chat_r, msg, "qgo")]
        if text in self.label_map:
            data = self.label_map[text]
            if data.startswith("qt:"):
                self.qt_pending.add(self.to_int(chat_r))
            return [self._callback_update(chat_r, msg, data)]
        # ادعای مالکیت با کد قبلی
        if (self.st.get("claim_code") and not self.st.get("owner_chat")
                and text == self.st["claim_code"]):
            self.st["owner_chat"] = str(chat_r)
            self.st["owner_user"] = str(msg.get("sender_id") or chat_r)
            self.st["claim_code"] = None
            self._save()
            owner_int = self.to_int(self.st["owner_user"])
            print(f"[adapter] مالک ثبت شد (chat_int={owner_int})", flush=True)
            if self.on_claim:
                try:
                    self.on_claim(owner_int)
                except Exception:
                    traceback.print_exc()
            try:
                self.rb.send_message(chat_r, "👑 مالک ثبت شدی پرهام! همه‌ی قابلیت‌ها برات بازه.")
            except Exception:
                pass
            m = self._incoming_message(chat_r, msg, text_override="/start")
            return [{"update_id": self.next_update_id(), "message": m}]

        if utype == "EditedMessage":
            m = self._incoming_message(chat_r, msg)
            return [{"update_id": self.next_update_id(), "edited_message": m}]
        m = self._incoming_message(chat_r, msg)
        if not (m.get("text") or m.get("audio") or m.get("video")
                or m.get("document") or m.get("photo") or m.get("voice")):
            return []
        return [{"update_id": self.next_update_id(), "message": m}]

    def _callback_update(self, chat_r, msg, data):
        chat_int = self.to_int(chat_r)
        sender = msg.get("sender_id") or chat_r
        last = self.last_kb_msg.get(chat_int)
        if last:
            tg_id, _rubika_mid, text = last
        else:
            tg_id, text = self.next_msg_id(), ""
        cb_msg = self._tg_message(chat_int, tg_id, text or "…")
        return {
            "update_id": self.next_update_id(),
            "callback_query": {
                "id": str(self.next_update_id()),
                "from": self._user_obj(sender),
                "message": cb_msg,
                "chat_instance": str(chat_int),
                "data": data,
            },
        }

    def poll_updates(self, timeout=10):
        """پولینگ روبیکا تا رسیدن آپدیت یا پایان timeout (ثانیه)."""
        deadline = time.time() + max(1, min(int(timeout or 10), 25))
        seen = set(self.st.get("seen", []))
        while True:
            try:
                data = self.rb.get_updates(offset_id=self.st.get("offset"), limit=100)
            except Exception as e:
                print(f"[adapter] getUpdates: {type(e).__name__}: {str(e)[:200]}",
                      flush=True)
                time.sleep(3)
                if time.time() >= deadline:
                    return []
                continue
            updates = data.get("updates") or []
            if data.get("next_offset_id"):
                self.st["offset"] = data["next_offset_id"]
            out = []
            for u in updates:
                msg0 = u.get("new_message") or u.get("message") or {}
                uid = str(u.get("update_id") or msg0.get("message_id") or json.dumps(u, sort_keys=True))
                if uid in seen:
                    continue
                seen.add(uid)
                try:
                    out.extend(self.convert_update(u))
                except Exception:
                    traceback.print_exc()
            self.st["seen"] = list(seen)[-500:]
            self._save()
            if out or time.time() >= deadline:
                return out
            time.sleep(2)

    # ---------- دیسپچ متدهای Bot API ----------
    def dispatch(self, method, params, files):
        params = params or {}
        if method == "getMe":
            if not self.me:
                self.me = self.rb.get_me().get("bot", {}) or {}
            return {"id": self.bot_int_id(), "is_bot": True,
                    "first_name": self.me.get("bot_title") or "king downloader",
                    "username": self.me.get("username"),
                    "can_join_groups": True,
                    "can_read_all_group_messages": True,
                    "supports_inline_queries": False}
        if method == "getUpdates":
            return self.poll_updates(params.get("timeout", 10))
        if method in ("deleteWebhook", "setWebhook", "logOut", "close"):
            # عمداً pending دور ریخته نمی‌شود تا کد ادعای مالکیت گم نشود
            return True
        if method == "getWebhookInfo":
            return {"url": "", "has_custom_certificate": False,
                    "pending_update_count": 0}
        if method == "sendMessage":
            return self.send_message(params)
        if method in self._FILE_TYPES:
            return self.send_file(method, params, files)
        if method == "sendMediaGroup":
            return self.send_media_group(params, files)
        if method == "editMessageText":
            return self.edit_message_text(params)
        if method == "editMessageReplyMarkup":
            return self.edit_reply_markup(params)
        if method == "editMessageCaption":
            p = dict(params)
            p["text"] = params.get("caption", "")
            return self.edit_message_text(p)
        if method in ("deleteMessage",):
            return self.delete_message(params)
        if method == "answerCallbackQuery":
            if params.get("show_alert") and params.get("text"):
                chat_r = self.st.get("owner_chat")
                # چت دقیق کال‌بک در این متد نیست؛ هشدار مهم را به مالک نمی‌فرستیم
                print(f"[adapter] callback alert: {params.get('text')}", flush=True)
            return True
        if method == "answerInlineQuery":
            return True
        if method == "sendChatAction":
            return True
        if method == "setMyCommands":
            cmds = params.get("commands") or []
            if isinstance(cmds, str):
                cmds = json.loads(cmds)
            bot_commands = [{"command": c.get("command", ""),
                             "description": c.get("description", "")}
                            for c in cmds if c.get("command")]
            try:
                self.rb.call("setCommands", {"bot_commands": bot_commands})
                print(f"[adapter] setCommands: {[c['command'] for c in bot_commands]}",
                      flush=True)
            except Exception as e:
                print(f"[adapter] setCommands failed: {e}", flush=True)
            return True
        if method == "getMyCommands":
            return []
        if method in ("setChatMenuButton", "getChatMenuButton",
                      "setMyDescription", "setMyShortDescription",
                      "setMyName", "deleteMyCommands"):
            return True if method != "getChatMenuButton" else {"type": "commands"}
        if method == "getChat":
            chat_int = int(params.get("chat_id") or 0)
            chat_r = self.to_rubika_chat(chat_int)
            return {"id": chat_int, "type": "private",
                    "first_name": self.st["names"].get(str(chat_r), "کاربر")}
        if method == "getFile":
            fid = str(params.get("file_id") or "")
            return {"file_id": fid, "file_unique_id": fid, "file_path": fid}
        if method in ("forwardMessage", "copyMessage"):
            raise RubikaError(f"{method} not supported on Rubika adapter")
        print(f"[adapter] متد پشتیبانی‌نشده: {method}", flush=True)
        return True

    def download_rubika_file(self, file_id):
        info = self.rb.get_file(file_id)
        url = info.get("download_url") or info.get("downloadUrl")
        if not url:
            raise RubikaError("getFile: no download_url")
        import requests
        r = requests.get(url, timeout=600)
        r.raise_for_status()
        return r.content


# ---------- سرور HTTP محلی ----------
def start_server(adapter, port):
    async def handle_method(request):
        method = request.match_info["method"]
        params, files = {}, {}
        ctype = request.content_type or ""
        try:
            if ctype.startswith("multipart/"):
                reader = await request.multipart()
                async for part in reader:
                    if part.filename:
                        files[part.name] = (part.filename, await part.read())
                    else:
                        raw = await part.text()
                        try:
                            params[part.name] = json.loads(raw)
                        except Exception:
                            params[part.name] = raw
            elif ctype.startswith("application/x-www-form-urlencoded"):
                params = dict(await request.post())
            elif ctype.startswith("application/json"):
                params = await request.json()
            else:
                params = dict(request.query)
                body = await request.text()
                if body:
                    try:
                        params.update(json.loads(body))
                    except Exception:
                        pass
            # PTB گاهی فیلدها را JSON-string می‌فرستد
            for k in ("reply_markup", "reply_parameters", "commands", "media"):
                if isinstance(params.get(k), str):
                    try:
                        params[k] = json.loads(params[k])
                    except Exception:
                        pass
            result = await asyncio.to_thread(adapter.dispatch, method, params, files)
            return web.json_response({"ok": True, "result": result})
        except Exception as e:
            traceback.print_exc()
            msg = str(e)[:300]
            # توکن هرگز در پاسخ/لاگ نیاید
            msg = re.sub(r"botapi\.rubika\.ir/v3/[^/]+/", "botapi.rubika.ir/v3/***/", msg)
            return web.json_response(
                {"ok": False, "error_code": 400, "description": msg}, status=400)

    async def handle_file(request):
        file_id = request.match_info["path"]
        try:
            data = await asyncio.to_thread(adapter.download_rubika_file, file_id)
            return web.Response(body=data, content_type="application/octet-stream")
        except Exception as e:
            return web.Response(status=404, text=str(e)[:200])

    app = web.Application(client_max_size=4 * 1024 ** 3)
    app.router.add_post("/bot{token}/{method}", handle_method)
    app.router.add_get("/file/bot{token}/{path:.*}", handle_file)

    def _run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        runner = web.AppRunner(app)
        loop.run_until_complete(runner.setup())
        site = web.TCPSite(runner, "127.0.0.1", port)
        loop.run_until_complete(site.start())
        print(f"[adapter] سرور محلی Bot API روی 127.0.0.1:{port}", flush=True)
        loop.run_forever()

    t = threading.Thread(target=_run, daemon=True, name="rubika-adapter")
    t.start()
    return t
