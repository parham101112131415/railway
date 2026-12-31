"""Raw HTTP client for official Rubika Bot API v3. No rubpy/self-bot."""
import os, json, mimetypes
import requests

BASE = "https://botapi.rubika.ir/v3"

class RubikaError(Exception):
    pass

class Rubika:
    def __init__(self, token):
        self.token = token
        self.s = requests.Session()

    def call(self, method, payload=None, timeout=60):
        url = f"{BASE}/{self.token}/{method}"
        r = self.s.post(url, json=payload or {}, timeout=timeout)
        try:
            data = r.json()
        except Exception:
            raise RubikaError(f"{method}: HTTP {r.status_code} non-JSON: {r.text[:200]}")
        if data.get("status") != "OK":
            raise RubikaError(f"{method}: {json.dumps(data)[:400]}")
        return data.get("data") or {}

    def get_me(self):
        return self.call("getMe")

    def get_updates(self, offset_id=None, limit=100):
        p = {"limit": limit}
        if offset_id:
            p["offset_id"] = offset_id
        return self.call("getUpdates", p, timeout=90)

    def send_message(self, chat_id, text, chat_keypad=None, inline_keypad=None,
                     reply_to=None, chat_keypad_type=None):
        p = {"chat_id": chat_id, "text": text[:4000]}
        if chat_keypad:
            p["chat_keypad"] = chat_keypad
            p["chat_keypad_type"] = chat_keypad_type or "New"
        if inline_keypad:
            p["inline_keypad"] = inline_keypad
        if reply_to:
            p["reply_to_message_id"] = reply_to
        return self.call("sendMessage", p)

    def edit_message(self, chat_id, message_id, text):
        return self.call("editMessageText",
                         {"chat_id": chat_id, "message_id": message_id, "text": text[:4000]})

    def delete_message(self, chat_id, message_id):
        return self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def request_send_file(self, file_type):
        return self.call("requestSendFile", {"type": file_type})

    def upload(self, upload_url, path):
        name = os.path.basename(path)
        with open(path, "rb") as f:
            r = self.s.post(upload_url, files={"file": (name, f)}, timeout=1800)
        try:
            data = r.json()
        except Exception:
            raise RubikaError(f"upload: HTTP {r.status_code}: {r.text[:200]}")
        # upload response shape: {"data": {"file_id": ...}} or flat
        d = data.get("data") or data
        fid = d.get("file_id") if isinstance(d, dict) else None
        if not fid:
            raise RubikaError(f"upload: no file_id in {json.dumps(data)[:300]}")
        return fid

    def send_file(self, chat_id, file_type, path=None, file_id=None, text=None,
                  chat_keypad=None, inline_keypad=None, reply_to=None):
        """file_type: File|Image|Video|Voice|Music|Gif. 3-step upload if path."""
        if path and not file_id:
            up = self.request_send_file(file_type)
            upload_url = up.get("upload_url") or up.get("uploadUrl")
            if not upload_url:
                raise RubikaError(f"requestSendFile: no upload_url in {json.dumps(up)[:300]}")
            file_id = self.upload(upload_url, path)
        p = {"chat_id": chat_id, "file_id": file_id, "type": file_type}
        if text:
            p["text"] = text[:2000]
        if chat_keypad:
            p["chat_keypad"] = chat_keypad
            p["chat_keypad_type"] = "New"
        if inline_keypad:
            p["inline_keypad"] = inline_keypad
        if reply_to:
            p["reply_to_message_id"] = reply_to
        res = self.call("sendFile", p, timeout=300)
        res["_file_id"] = file_id
        return res

    def get_file(self, file_id):
        return self.call("getFile", {"file_id": file_id})

    def download_file(self, file_id, dest):
        info = self.get_file(file_id)
        url = info.get("download_url") or info.get("downloadUrl")
        if not url:
            raise RubikaError(f"getFile: no download_url {json.dumps(info)[:300]}")
        with self.s.get(url, stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
        return dest

def keypad(rows):
    """rows: list of list of (id, text) -> Rubika keypad dict (Simple buttons)."""
    return {"rows": [{"buttons": [
        {"id": str(i), "type": "Simple", "button_text": t} for i, t in row
    ]} for row in rows], "resize_keyboard": True, "one_time_keyboard": False}
