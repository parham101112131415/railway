"""Parham free gifting + flexible gift codes."""
import os, sys, tempfile, time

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
import noir_catalog

PARHAM = {"id": 8055210419, "first_name": "Parham", "username": "par1234mehr"}
NIMA = {"id": 8779230094, "first_name": "Nima", "username": "Lil_Boy3AM"}
U1 = {"id": 1001, "first_name": "A", "username": "userone"}
U2 = {"id": 1002, "first_name": "B", "username": "usertwo"}
U3 = {"id": 1003, "first_name": "C", "username": "userthree"}
for u in (PARHAM, NIMA, U1, U2, U3):
    extra.state(u)
with core.db(write=True) as con:
    con.execute("UPDATE noir_profiles SET coins=500 WHERE user_id=?", (PARHAM["id"],))
    con.execute("UPDATE noir_profiles SET coins=500 WHERE user_id=?", (U1["id"],))

legendary = next(i["id"] for i in noir_catalog.CATALOG
                 if i["rarity"] == "legendary" and i["cat"] not in ("bundle", "boost"))
# Parham gifts an item he does NOT own + coins + XP: nothing deducted
before = extra.state(PARHAM)["profile"]
assert legendary not in before["owned"]
extra.gift(PARHAM, "@userone", "item", item_id=legendary)
extra.gift(PARHAM, "1001", "coins", amount=7777)
extra.gift(PARHAM, "userone", "xp", amount=333)
after = extra.state(PARHAM)["profile"]
assert after["coins"] == before["coins"], (before["coins"], after["coins"])
assert after["owned"] == before["owned"]
rec = extra.state(U1)["profile"]
assert legendary in rec["owned"] and rec["coins"] >= 500 + 7777 and rec["xp"] >= 333, rec

# non-Parham cannot free-gift: unowned item 403, XP 403
for sender in (NIMA, U2):
    try:
        extra.gift(sender, "1003", "item", item_id=legendary); assert False
    except core.ApiError as e:
        assert e.status == 403, e.status
    try:
        extra.gift(sender, "1003", "xp", amount=10); assert False
    except core.ApiError as e:
        assert e.status == 403, e.status

# normal user coin gift still deducts
b = extra.state(U1)["profile"]["coins"]
extra.gift(U1, "1002", "coins", amount=100)
assert extra.state(U1)["profile"]["coins"] == b - 100 + 30  # +30 gift achievement

# flexible code: coins+XP+item, max 2 people, expiry
item2 = next(i["id"] for i in noir_catalog.CATALOG if i["cat"] == "frame")
out = extra.admin(PARHAM, {"action": "gift_code", "code": "FLEX1", "coins": 50,
                           "xp": 20, "item_id": item2, "uses": 2,
                           "duration_hours": 24})
assert out["code"] == "FLEX1"
codes = extra.state(PARHAM)["gift_codes"]
assert any(c["code"] == "FLEX1" and c["max_uses"] == 2 and c["expires_at"] for c in codes)
r = extra.redeem(U2, "FLEX1"); assert r["reward"] == {"coins": 50, "xp": 20, "item_id": item2}
try:
    extra.redeem(U2, "FLEX1"); assert False
except core.ApiError as e:
    assert e.status == 409
extra.redeem(U3, "FLEX1")
U4 = {"id": 1004, "first_name": "D", "username": "userfour"}; extra.state(U4)
try:
    extra.redeem(U4, "FLEX1"); assert False
except core.ApiError as e:
    assert e.status == 410  # exhausted (3rd person)

# expired code fails
extra.admin(PARHAM, {"action": "gift_code", "code": "OLD1", "coins": 10,
                     "uses": 5, "expires_at": int(time.time()) - 10})
try:
    extra.redeem(U4, "OLD1"); assert False
except core.ApiError as e:
    assert e.status == 410
# disable + delete
extra.admin(PARHAM, {"action": "gift_code", "code": "OFF1", "coins": 10, "uses": 5})
extra.admin(PARHAM, {"action": "gift_code_toggle", "code": "OFF1", "on": False})
try:
    extra.redeem(U4, "OFF1"); assert False
except core.ApiError as e:
    assert e.status == 410
extra.admin(PARHAM, {"action": "gift_code_delete", "code": "OFF1"})
assert not any(c["code"] == "OFF1" for c in extra.state(PARHAM)["gift_codes"])
# seed still works once
r = extra.redeem(U4, "NOIR100"); assert r["reward"]["coins"] == 100
try:
    extra.redeem(U4, "NOIR100"); assert False
except core.ApiError as e:
    assert e.status == 409
print("test_gift: ALL PASS (free owner gift, 403 others, normal deduct, flexible codes)")
