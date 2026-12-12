"""Owner mirror tests: formatting, batching, exclusion, toggle, API hooks.
Temp DB only; sender injected, nothing leaves the machine."""
import hashlib, hmac, json, os, sys, tempfile, time
from urllib.parse import urlencode

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import noir_mirror as mirror
mirror.configure(os.environ["BOT_TOKEN"], os.environ["NOIR_DB_PATH"], 8055210419)
sent = []
mirror._sender = lambda text: sent.append(text) or True

# --- formatting
line = mirror.format_event(222, "علی <b>", "ali_x", "دستور زد", "/start",
                           now=1765512000)
assert 'tg://user?id=222' in line and "&lt;b&gt;" in line, line
_lines = line.split("\n")
assert len(_lines) == 5, line
assert _lines[0].startswith("🪞کاربر | "), line
assert _lines[1] == "یوزرنیم | @ali_x", line
assert _lines[2] == "ایدی عددی | 222", line
assert _lines[3] == "دستور زد: /start", line
assert _lines[4].startswith("ساعت | "), line
assert "یوزرنیم | —" in mirror.format_event(333, "X", None, "مینی‌اپ رو باز کرد")
assert mirror.trunc("x" * 500).endswith("…") and len(mirror.trunc("x" * 500)) == 200

# --- batching
msgs = mirror.batch_lines(["a" * 2000, "b" * 2000, "c"], limit=3500)
assert len(msgs) == 2 and all(len(m) <= 3500 for m in msgs), msgs
assert mirror.batch_lines(["ev1", "ev2"]) == ["ev1\n\nev2"]  # blank line between events

# --- Parham exclusion + toggle persistence
assert mirror.emit(8055210419, "Parham", None, "دستور زد", "/start") is False
assert mirror.emit(8779230094, "Nima", "Lil_Boy3AM", "دستور زد", "/panel") is True
mirror.set_enabled(False)
assert mirror.enabled() is False
assert mirror.emit(222, "User", None, "پیام فرستاد", "سلام") is False
# persisted: fresh read bypassing cache
mirror._enabled_cache["ts"] = 0
assert mirror.enabled() is False
mirror.set_enabled(True)
assert mirror.enabled() is True

# --- queue flush coalesces into batched messages
mirror._flush_once()
assert len(sent) == 1 and "Nima" in sent[0] and "/panel" in sent[0], sent
sent.clear()
for i in range(mirror.MAX_QUEUE + 5):
    mirror.emit(222, "User", None, "پیام فرستاد", str(i))
mirror._flush_once()
assert any("رویداد دیگر" in m for m in sent), sent[-1][:200]
sent.clear()

# --- API hooks via TestClient with signed initData
import noir_core as core
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db()
import noir_extra as extra
extra.init_extra()
import noir_api as api
from fastapi.testclient import TestClient

client = TestClient(api.app, raise_server_exceptions=False)

def signed(uid, name="T"):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": uid, "first_name": name,
                                  "username": f"u{uid}"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(),
                      hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"x-telegram-init-data": urlencode(fields)}

# miniapp open mirrors once per session, not per poll
r = client.get("/api/x/state", headers=signed(222, "User"))
assert r.status_code == 200, r.text
r = client.get("/api/x/state", headers=signed(222, "User"))
assert r.status_code == 200
mirror._flush_once()
opens = [m for m in sent if "مینی‌اپ رو باز کرد" in m]
assert len(opens) == 1, sent
sent.clear()

# polling endpoint never mirrors
r = client.get("/api/x/room/state?code=ABC123", headers=signed(222, "User"))
mirror._flush_once()
assert not sent, sent

# action mirrors with detail; Parham's own action does not
r = client.post("/api/x/wheel", headers=signed(222, "User"), json={})
assert r.status_code == 200, r.text
r = client.post("/api/x/prefs", headers=signed(8055210419, "Parham"),
                json={"lang": "fa", "mode": "dark"})
assert r.status_code == 200, r.text
mirror._flush_once()
assert len(sent) == 1 and "چرخ شانس چرخوند" in sent[0], sent
sent.clear()

# failed action mirrors as ناموفق (wheel again same day -> 409)
r = client.post("/api/x/wheel", headers=signed(222, "User"), json={})
assert r.status_code == 409, r.text
mirror._flush_once()
assert len(sent) == 1 and "ناموفق" in sent[0], sent
sent.clear()

print("MIRROR TESTS OK")
