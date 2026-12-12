"""Owner panel tests: Parham-only enforcement, clamp-0 add/subtract, level/
streak, daily reset, crown, invisibility, give/take, shadowban, broadcast
(all owners), profile view, maintenance, mirror log. Temp DB, fake sender."""
import hashlib, hmac, json, os, sys, tempfile, time
from urllib.parse import urlencode

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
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
PARHAM, NIMA, ADMIN, USER = 8055210419, 8779230094, 555, 222

def signed(uid, name="T"):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": uid, "first_name": name, "username": f"u{uid}"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return {"x-telegram-init-data": urlencode(fields)}

# seed users + admin
for uid, name in [(PARHAM, "Parham"), (NIMA, "Nima"), (ADMIN, "Admin"), (USER, "User")]:
    r = client.get("/api/x/state", headers=signed(uid, name)); assert r.status_code == 200, r.text
with core.db(write=True) as con:
    con.execute("INSERT OR IGNORE INTO noir_x_admins(user_id) VALUES(?)", (ADMIN,))

def act(uid, body):
    return client.post("/api/owner/action", headers=signed(uid), json=body)

# --- enforcement: every owner action is Parham-only
actions = [
    {"action": "adjust_self", "kind": "coins", "mode": "add", "amount": "10"},
    {"action": "adjust_user", "target": USER, "kind": "coins", "amount": "10"},
    {"action": "set_level", "level": "5"}, {"action": "set_streak", "streak": "5"},
    {"action": "reset_daily"}, {"action": "crown", "on": True},
    {"action": "invisible", "on": True},
    {"action": "shadowban", "target": USER, "on": True},
    {"action": "maintenance", "on": True},
    {"action": "profile_view", "target": USER}, {"action": "mirror_log"},
]
for uid in (NIMA, ADMIN, USER):
    assert client.get("/api/owner/state", headers=signed(uid)).status_code == 403, uid
    for body in actions:
        r = act(uid, body)
        assert r.status_code == 403, (uid, body, r.text)
# state flag: only Parham sees is_parham
assert client.get("/api/x/state", headers=signed(PARHAM)).json()["is_parham"] is True
assert client.get("/api/x/state", headers=signed(NIMA)).json()["is_parham"] is False

# --- add/subtract clamp at 0, huge amounts, cap
r = act(PARHAM, {"action": "adjust_self", "kind": "coins", "mode": "add", "amount": "1000"})
assert r.status_code == 200 and r.json()["after"]["coins"] >= 1000, r.text
bal = r.json()["after"]["coins"]
r = act(PARHAM, {"action": "adjust_self", "kind": "coins", "mode": "sub", "amount": str(bal)})
assert r.json()["after"]["coins"] == 0, r.text
r = act(PARHAM, {"action": "adjust_self", "kind": "coins", "mode": "add", "amount": "1000"})
r = act(PARHAM, {"action": "adjust_self", "kind": "coins", "mode": "sub", "amount": "1000000"})
assert r.json()["after"]["coins"] == 0, r.text  # never negative
r = act(PARHAM, {"action": "adjust_self", "kind": "xp", "amount": "999999999999999999999"})
assert r.json()["after"]["xp"] == owner.MAX_BALANCE, r.text  # capped, JS-safe
r = act(PARHAM, {"action": "adjust_self", "kind": "xp", "amount": "-999999999999999999999"})
assert r.json()["after"]["xp"] == 0, r.text
r = act(PARHAM, {"action": "adjust_self", "kind": "coins", "mode": "add", "amount": "۵۰۰"})
assert r.json()["after"]["coins"] == 500, r.text  # Persian digits

# --- level + streak manual, persisted in snapshot
r = act(PARHAM, {"action": "set_level", "level": "42"})
assert r.json()["profile"]["level"]["index"] == 42, r.text
r = act(PARHAM, {"action": "set_streak", "streak": "365"})
assert r.json()["profile"]["daily"]["streak"] == 365, r.text
me = client.get("/api/me", headers=signed(PARHAM)).json()
assert me["level"]["index"] == 42 and me["daily"]["streak"] == 365, me

# --- daily reset: claim + wheel, reset, claim again
assert client.post("/api/daily/claim", headers=signed(PARHAM)).status_code == 200
assert client.post("/api/x/wheel", headers=signed(PARHAM), json={}).status_code == 200
assert client.post("/api/daily/claim", headers=signed(PARHAM)).status_code == 409
assert act(PARHAM, {"action": "reset_daily"}).status_code == 200
assert client.post("/api/daily/claim", headers=signed(PARHAM)).status_code == 200
assert client.post("/api/x/wheel", headers=signed(PARHAM), json={}).status_code == 200

# --- crown visible to others, toggleable
act(PARHAM, {"action": "adjust_self", "kind": "xp", "mode": "add", "amount": "500"})
act(PARHAM, {"action": "crown", "on": True})
board = client.get("/api/leaderboard/xp", headers=signed(USER)).json()["entries"]
mine = [e for e in board if e["name"] == "Parham"]
assert mine and mine[0]["equipped"].get("crown") == 1, board
act(PARHAM, {"action": "crown", "on": False})
board = client.get("/api/leaderboard/xp", headers=signed(USER)).json()["entries"]
assert not [e for e in board if e["equipped"].get("crown")], board

# --- invisibility hides + reversible (core board and extra state board)
act(PARHAM, {"action": "invisible", "on": True})
board = client.get("/api/leaderboard/xp", headers=signed(USER)).json()["entries"]
assert not [e for e in board if e["name"] == "Parham"], board
st = client.get("/api/x/state", headers=signed(USER)).json()
assert not [e for e in st["leaderboard"]["xp"] if e["name"] == "Parham"], st["leaderboard"]
act(PARHAM, {"action": "invisible", "on": False})
board = client.get("/api/leaderboard/xp", headers=signed(USER)).json()["entries"]
assert [e for e in board if e["name"] == "Parham"], board

# --- give/take any user, floor 0
r = act(PARHAM, {"action": "adjust_user", "target": USER, "kind": "coins", "amount": "300"})
assert r.json()["after"]["coins"] >= 300, r.text
r = act(PARHAM, {"action": "adjust_user", "target": USER, "kind": "coins", "amount": "-999999"})
assert r.json()["after"]["coins"] == 0, r.text

# --- shadowban: set/list/unset, owners immune; bot delivery path checks it
r = act(PARHAM, {"action": "shadowban", "target": NIMA, "on": True})
assert r.status_code == 400, r.text
r = act(PARHAM, {"action": "shadowban", "target": USER, "on": True})
assert [s["user_id"] for s in r.json()["shadowbanned"]] == [USER], r.text
src = open(os.path.join(os.path.dirname(__file__), "anon_bot.py"), encoding="utf-8").read()
assert "is_shadowbanned(user.id)" in src and "deliver_to_staff" in src
r = act(PARHAM, {"action": "shadowban", "target": USER, "on": False})
assert r.json()["shadowbanned"] == [], r.text

# --- profile view
r = act(PARHAM, {"action": "profile_view", "target": USER})
v = r.json()["view"]
assert v["user_id"] == USER and "coins" in v and "items" in v and "history" in v, v

# --- broadcast: all owners yes, admin/user no; counts sent/failed
sent_to = []
owner._sender = lambda token, uid, text: sent_to.append(uid) or uid != USER
for uid in (ADMIN, USER):
    r = client.post("/api/owner/broadcast", headers=signed(uid), json={"text": "hi"})
    assert r.status_code == 403, (uid, r.text)
r = client.post("/api/owner/broadcast", headers=signed(NIMA), json={"text": "سلام همه"})
assert r.status_code == 200 and r.json()["total"] == 3, r.text  # everyone but sender
for _ in range(100):
    st = client.get("/api/owner/broadcast/status", headers=signed(NIMA)).json()
    if st["done"]:
        break
    time.sleep(0.05)
assert st["done"] and st["sent"] == 2 and st["failed"] == 1, st
assert NIMA not in sent_to and PARHAM in sent_to, sent_to
owner._sender = None

# --- mirror log persisted + listed
assert mirror.emit(USER, "User", "u222", "دستور زد", "/start") is True
r = act(PARHAM, {"action": "mirror_log"})
ev = r.json()["mirror_events"]
assert ev and ev[0]["user_id"] == USER and ev[0]["action"] == "دستور زد", ev

# --- maintenance: non-Parham 503, Parham passes, off restores
act(PARHAM, {"action": "maintenance", "on": True})
assert client.get("/api/x/state", headers=signed(USER)).status_code == 503
assert client.get("/api/x/state", headers=signed(NIMA)).status_code == 503
assert client.get("/api/x/state", headers=signed(PARHAM)).status_code == 200
assert client.get("/api/health").status_code == 200
act(PARHAM, {"action": "maintenance", "on": False})
assert client.get("/api/x/state", headers=signed(USER)).status_code == 200

print("OWNER PANEL TESTS OK")
