"""Owner-only auxiliary mini-app + bridge tests (noir_x2). Temp DB, fake
tokens/secrets, offline. Covers: initData HMAC valid/invalid/non-owner,
generic-404 shape == unknown route, 409 dangerous w/o confirm, 422
in_chat/invalid patch, command-queue idempotency + at-least-once
redelivery, bridge auth failure, settings version/applied flow, chats
snapshot, unconfigured feature = all 404."""
import hashlib, hmac, json, os, sys, tempfile, time
from urllib.parse import urlencode

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:noir-test-token"
os.environ["SELF_BOT_TOKEN"] = "654321:ghost-test-token"
os.environ["SELFBOT_ROUTE_SLUG"] = "test-slug-0123456789abcdef0123456789"
os.environ["SELFBOT_BRIDGE_SECRET"] = "test-bridge-secret"
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import noir_core as core
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db()
import noir_extra as extra
extra.register_catalog(); extra.init_extra()
import noir_mirror as mirror
mirror.configure(os.environ["BOT_TOKEN"], os.environ["NOIR_DB_PATH"], 8055210419)
mirror._sender = lambda text: True
import noir_owner as owner
owner.init_owner()
import noir_api as api
from fastapi.testclient import TestClient

client = TestClient(api.app, raise_server_exceptions=False)
PARHAM, NIMA = 8055210419, 8779230094
SLUG = os.environ["SELFBOT_ROUTE_SLUG"]
BASE = f"/x/{SLUG}/api/self"
BRIDGE = {"x-self-bridge-secret": os.environ["SELFBOT_BRIDGE_SECRET"]}

def signed(uid, token=None, auth_date=None):
    fields = {"auth_date": str(auth_date or int(time.time())),
              "user": json.dumps({"id": uid, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData",
                      (token or os.environ["SELF_BOT_TOKEN"]).encode(),
                      hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"x-telegram-init-data": urlencode(fields)}

# --- generic 404 shape identical to an unknown route
unknown = client.get("/definitely-not-a-route")
assert unknown.status_code == 404, unknown.text
for resp in (client.get("/x/wrong-slug-0123456789abcdef0123/"),
             client.get(f"/x/wrong-slug-0123456789abcdef0123/api/self/state",
                        headers=signed(PARHAM)),
             client.get(f"{BASE}/state", headers=signed(NIMA)),       # non-owner
             client.get("/api/self/bridge/poll"),                      # no secret
             client.get("/api/self/bridge/poll",
                        headers={"x-self-bridge-secret": "wrong"}),
             client.post("/api/self/bridge/ack", json={}),
             client.get("/api/self/state", headers=signed(PARHAM))):   # not a route
    assert resp.status_code == 404, resp.text
    assert resp.json() == unknown.json(), (resp.text, unknown.text)

# --- shell: slug-gated, no-store/noindex, not in public /static
r = client.get(f"/x/{SLUG}/")
assert r.status_code == 200 and "text/html" in r.headers["content-type"], r.text[:200]
assert r.headers["cache-control"] == "no-store"
assert "noindex" in r.headers["x-robots-tag"]
assert client.get("/static/../x2_shell.html").status_code in (404, 400)
assert client.get("/static/x2_shell.html").status_code == 404

# --- auth: valid owner / invalid HMAC / NOIR-token-signed / expired / missing
r = client.get(f"{BASE}/state", headers=signed(PARHAM))
assert r.status_code == 200, r.text
st = r.json()
assert st["settings"]["master"] is False and st["online"] is False
assert st["version"] == 0 and st["applied_version"] == 0
bad = signed(PARHAM); bad["x-telegram-init-data"] += "x"
assert client.get(f"{BASE}/state", headers=bad).status_code == 401
assert client.get(f"{BASE}/state",
                  headers=signed(PARHAM, token=os.environ["BOT_TOKEN"])).status_code == 401
assert client.get(f"{BASE}/state",
                  headers=signed(PARHAM, auth_date=int(time.time()) - 7200)).status_code == 401
assert client.get(f"{BASE}/state").status_code == 401

# --- settings: valid patch bumps version; invalid patches apply nothing
r = client.post(f"{BASE}/settings", headers=signed(PARHAM),
                json={"patch": {"clock_name": True, "text_mode": "بولد"}})
assert r.status_code == 200 and r.json() == {"ok": True, "version": 1,
                                             "applied_version": 0}, r.text
for patch in ({"nope": True}, {"clock_name": "yes"}, {"clock_interval_min": 3},
              {"text_mode": "x"}, {"price_sources": ["نوبیتکس", "نوبیتکس"]},
              {"dangerous_unlocked": True}, {}, {"master": 1}):
    r = client.post(f"{BASE}/settings", headers=signed(PARHAM), json={"patch": patch})
    assert r.status_code == 422, (patch, r.text)
st = client.get(f"{BASE}/state", headers=signed(PARHAM)).json()
assert st["version"] == 1 and st["settings"]["clock_name"] is True
assert st["settings"]["master"] is False  # {"master": 1} rejected, nothing applied

# --- commands: 422 in_chat/unknown, 409 dangerous w/o confirm, queue ok
r = client.post(f"{BASE}/command", headers=signed(PARHAM),
                json={"type": "run_command", "command": "تگ همه", "confirm": True})
assert r.status_code == 422 and r.json()["detail"] == "in_chat_only", r.text
r = client.post(f"{BASE}/command", headers=signed(PARHAM),
                json={"type": "run_command", "command": "دستور ناموجود"})
assert r.status_code == 422 and r.json()["detail"] == "unknown_command", r.text
r = client.post(f"{BASE}/command", headers=signed(PARHAM),
                json={"type": "run_command", "command": "ذخیره یک‌بارمصرف"})
assert r.status_code == 409 and r.json()["detail"] == "confirm_required", r.text
r = client.post(f"{BASE}/command", headers=signed(PARHAM),
                json={"type": "run_command", "command": "ذخیره یک‌بارمصرف",
                      "args": "روشن", "confirm": True,
                      "idempotency_key": "k1"})
assert r.status_code == 200 and r.json()["status"] == "queued", r.text
cid = r.json()["id"]
# idempotent replay: same key -> same id, no duplicate queue entry
r = client.post(f"{BASE}/command", headers=signed(PARHAM),
                json={"type": "run_command", "command": "ذخیره یک‌بارمصرف",
                      "args": "روشن", "confirm": True, "idempotency_key": "k1"})
assert r.json()["id"] == cid, r.text
r = client.post(f"{BASE}/command", headers=signed(PARHAM), json={"type": "restart"})
assert r.status_code == 200, r.text
rid = r.json()["id"]
assert client.post(f"{BASE}/command", headers=signed(NIMA),
                   json={"type": "restart"}).status_code == 404

# --- bridge poll: patch since_version, commands claimed, redelivery
r = client.get("/api/self/bridge/poll?since_version=0&since_command=0",
               headers=BRIDGE)
assert r.status_code == 200, r.text
poll = r.json()
assert poll["settings_version"] == 1
assert poll["settings_patch"] == {"clock_name": True, "text_mode": "بولد"}, poll
assert [c["id"] for c in poll["commands"]] == [cid, rid], poll  # k1 only once
assert poll["commands"][0]["confirm"] is True
# unacked claimed commands are redelivered (at-least-once; VM dedupes by id)
poll2 = client.get("/api/self/bridge/poll?since_version=1", headers=BRIDGE).json()
assert poll2["settings_patch"] == {}
assert [c["id"] for c in poll2["commands"]] == [cid, rid], poll2

# --- bridge ack: applied_version monotonic, duplicate ack harmless
r = client.post("/api/self/bridge/ack", headers=BRIDGE,
                json={"applied_version": 1,
                      "results": [{"id": cid, "status": "done", "detail": ""},
                                  {"id": rid, "status": "error",
                                   "detail": "not_supported"}]})
assert r.status_code == 200 and r.json()["applied_version"] == 1, r.text
r = client.post("/api/self/bridge/ack", headers=BRIDGE,
                json={"applied_version": 0,
                      "results": [{"id": cid, "status": "error", "detail": "dup"}]})
assert r.json()["applied_version"] == 1, r.text  # no regression
poll3 = client.get("/api/self/bridge/poll?since_version=1", headers=BRIDGE).json()
assert poll3["commands"] == [], poll3
st = client.get(f"{BASE}/state", headers=signed(PARHAM)).json()
assert st["version"] == 1 and st["applied_version"] == 1

# --- bridge state/heartbeat + chats snapshot
r = client.post("/api/self/bridge/state", headers=BRIDGE, json={
    "online": True, "profile": {"name": "p.m"}, "subscription": {"hours_left": 23},
    "chats": [{"id": -1001, "title": "گروه تست", "type": "supergroup",
               "sub": "گروه", "last_ts": 1760000000},
              {"id": 42, "title": "پیوی", "type": "private", "sub": "",
               "last_ts": 1760000100}]})
assert r.status_code == 200, r.text
st = client.get(f"{BASE}/state", headers=signed(PARHAM)).json()
assert st["online"] is True and st["profile"] == {"name": "p.m"}
r = client.get(f"{BASE}/chats?q=تست", headers=signed(PARHAM))
assert [c["id"] for c in r.json()["chats"]] == [-1001], r.text
assert r.json()["stale_seconds"] is not None and r.json()["stale_seconds"] < 60
assert client.get(f"{BASE}/chats", headers=signed(NIMA)).status_code == 404

# --- mirror exclusion: private paths never reach the mirror
emitted = []
mirror._sender = lambda text: emitted.append(text) or True
client.post(f"{BASE}/settings", headers=signed(PARHAM),
            json={"patch": {"poker": True}})
client.get("/api/self/bridge/poll", headers=BRIDGE)
assert emitted == [], emitted


# --- VM-signed self-auth token (X-Self-Auth): primary auth, no bot token
import base64 as _b64
def self_token(uid, exp=None, secret=None):
    payload = _b64.urlsafe_b64encode(json.dumps(
        {"uid": uid, "exp": exp or int(time.time()) + 3600},
        separators=(",", ":")).encode()).decode().rstrip("=")
    sig = _b64.urlsafe_b64encode(hmac.new(
        (secret or os.environ["SELFBOT_BRIDGE_SECRET"]).encode(),
        payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return {"x-self-auth": f"{payload}.{sig}"}

assert client.get(f"{BASE}/state", headers=self_token(PARHAM)).status_code == 200
assert client.get(f"{BASE}/state",
                  headers=self_token(PARHAM, exp=int(time.time()) - 10)).status_code == 401
assert client.get(f"{BASE}/state", headers=self_token(NIMA)).status_code == 404
assert client.get(f"{BASE}/state",
                  headers=self_token(PARHAM, secret="wrong-secret")).status_code == 401
tampered = self_token(PARHAM); tampered["x-self-auth"] += "x"
assert client.get(f"{BASE}/state", headers=tampered).status_code == 401
assert client.get(f"{BASE}/state", headers={"x-self-auth": "garbage"}).status_code == 401
# SELF_BOT_TOKEN not required: token auth works without it, initData 401s
_saved_tok = os.environ.pop("SELF_BOT_TOKEN")
try:
    assert client.get(f"{BASE}/state", headers=self_token(PARHAM)).status_code == 200
    assert client.get(f"{BASE}/state").status_code == 401
    assert client.get(f"/x/{SLUG}/").status_code == 200
finally:
    os.environ["SELF_BOT_TOKEN"] = _saved_tok
# missing bridge secret -> invisible 404 even with a valid token + shell
_saved_sec = os.environ.pop("SELFBOT_BRIDGE_SECRET")
try:
    for resp in (client.get(f"/x/{SLUG}/"),
                 client.get(f"{BASE}/state", headers=self_token(PARHAM, secret=_saved_sec))):
        assert resp.status_code == 404 and resp.json() == unknown.json(), resp.text
finally:
    os.environ["SELFBOT_BRIDGE_SECRET"] = _saved_sec

# --- unconfigured feature: everything generic-404 (env removed at runtime)
owner_hdr = signed(PARHAM)
saved = {k: os.environ.pop(k) for k in
         ("SELF_BOT_TOKEN", "SELFBOT_ROUTE_SLUG", "SELFBOT_BRIDGE_SECRET")}
try:
    for resp in (client.get(f"/x/{SLUG}/"),
                 client.get(f"{BASE}/state", headers=owner_hdr),
                 client.get("/api/self/bridge/poll", headers=BRIDGE)):
        assert resp.status_code == 404 and resp.json() == unknown.json(), resp.text
finally:
    os.environ.update(saved)

# --- NOIR surface untouched: health + config carry no x2/self references
assert client.get("/api/health").json() == {"ok": True, "service": "NOIR"}
cfg = client.get("/api/config").text
assert SLUG not in cfg and "self" not in cfg.lower().replace("itself", ""), cfg

print("X2 TESTS OK")
