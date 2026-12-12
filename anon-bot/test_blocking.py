"""Blocking tests: panel admin actions, API enforcement, guards. Temp DB only."""
import hashlib, hmac, json, os, sys, tempfile, time
from urllib.parse import urlencode

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import noir_core as core
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db()
import noir_extra as extra
extra.init_extra()
import noir_api as api

OWNER = {"id": 8055210419, "first_name": "Parham"}
NIMA = {"id": 8779230094, "first_name": "Nima"}
ADMIN = {"id": 111, "first_name": "Admin"}
USER = {"id": 222, "first_name": "User"}
OTHER = {"id": 333, "first_name": "Other"}
for u in (OWNER, NIMA, ADMIN, USER, OTHER):
    extra.state(u)
extra.admin(OWNER, {"action": "admin_add", "user_id": 111})

def signed(uid):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": uid, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)

def expect_err(fn, status):
    try:
        fn()
    except core.ApiError as e:
        assert e.status == status, (e.status, e.message)
        return e
    raise AssertionError(f"expected ApiError {status}")

# non-admin cannot block
expect_err(lambda: extra.admin(USER, {"action": "block_user", "user_id": 333}), 403)
# owners can never be blocked (by admin or owner)
expect_err(lambda: extra.admin(ADMIN, {"action": "block_user", "user_id": 8055210419}), 400)
expect_err(lambda: extra.admin(OWNER, {"action": "block_user", "user_id": 8779230094}), 400)
# admin cannot block admin; owner can
expect_err(lambda: extra.admin(ADMIN, {"action": "block_user", "user_id": 111}), 400)  # self
extra.admin(OWNER, {"action": "admin_add", "user_id": 444}); extra.state({"id": 444, "first_name": "A2"})
expect_err(lambda: extra.admin(ADMIN, {"action": "block_user", "user_id": 444}), 403)

# admin blocks regular user -> API denied (existing session cut), state list shows it
extra.admin(ADMIN, {"action": "block_user", "user_id": 222, "reason": "spam"})
assert core.blocked_now(222)
e = expect_err(lambda: api.who(signed(222)), 403)
assert "blocked" in e.message
st = extra.state(ADMIN)
assert [b["user_id"] for b in st["blocked"]] == [222] and st["blocked"][0]["reason"] == "spam"
assert extra.state(OTHER)["blocked"] == []  # regular users don't see the list
# audit log written
with core.db() as con:
    acts = [r["action"] for r in con.execute("SELECT action FROM noir_x_log")]
assert "block_user" in acts

# unblock restores API access
extra.admin(ADMIN, {"action": "unblock_user", "user_id": 222})
assert not core.blocked_now(222)
assert api.who(signed(222))["id"] == 222
assert extra.state(ADMIN)["blocked"] == []

# timed block expires
extra.admin(OWNER, {"action": "block_user", "user_id": 333, "seconds": 60})
assert core.blocked_now(333) and not core.blocked_now(333, now=time.time() + 120)
extra.admin(OWNER, {"action": "unblock_user", "user_id": 333})

# owner blocks an admin -> that admin loses API too; owner unblocks
extra.admin(OWNER, {"action": "block_user", "user_id": 111})
expect_err(lambda: api.who(signed(111)), 403)
extra.admin(NIMA, {"action": "unblock_user", "user_id": 111})
assert api.who(signed(111))["id"] == 111

print("ALL BLOCKING TESTS PASSED")
