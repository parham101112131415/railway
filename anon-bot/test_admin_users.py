"""Admin panel users/coins lists (Parham's order 2026-12-14): owners and
admins see every user with name/username/id, join time, last mini-app
visit, last mini-app action, coins and XP; coins list sorted desc.
Non-admin -> 403. No recorded visit/action -> nulls (UI shows «—»)."""
import os, sys, tempfile, time

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import noir_core as core
import noir_extra as extra
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db(); extra.init_extra()

PARHAM = {"id": 8055210419, "first_name": "Parham", "username": "par1234mehr"}
NIMA = {"id": 8779230094, "first_name": "Nima", "username": "Lil_Boy3AM"}
ADMIN = {"id": 2002, "first_name": "Adm", "username": "adm"}
USER = {"id": 1001, "first_name": "A", "username": "userone"}
GHOST = {"id": 1003, "first_name": "G", "username": ""}  # never visited/acted

now = int(time.time())
with core.db(write=True) as con:
    for u in (PARHAM, NIMA, ADMIN, USER, GHOST):
        core.ensure_profile(con, u, now - 86400)
    con.execute("INSERT INTO noir_x_admins(user_id, added_by, ts) VALUES(?,?,?)",
                (ADMIN["id"], PARHAM["id"], now))
    con.execute("UPDATE noir_profiles SET coins=500 WHERE user_id=?", (USER["id"],))
    con.execute("UPDATE noir_profiles SET coins=9000 WHERE user_id=?", (NIMA["id"],))
    con.execute("UPDATE users SET xp=321, joined=? WHERE user_id=?",
                (now - 86400, USER["id"]))
    # pre-tracking user: only a stored mini-app event exists (fallback),
    # plus a bot message that must NOT be reported as mini-app action
    con.execute("CREATE TABLE IF NOT EXISTS mirror_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, "
                "user_id INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '', "
                "username TEXT, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '')")
    con.execute("INSERT INTO mirror_events(ts,user_id,name,username,action,detail) "
                "VALUES(?,?,?,?,?,?)",
                (now - 3600, USER["id"], "A", "userone", "از فروشگاه خرید", "آیتم تست"))
    con.execute("INSERT INTO mirror_events(ts,user_id,name,username,action,detail) "
                "VALUES(?,?,?,?,?,?)",
                (now - 60, USER["id"], "A", "userone", "پیام فرستاد", "متن خصوصی"))

# tracked activity wins over the fallback
extra.track_activity(NIMA["id"], visit=True, now=now - 120)
extra.track_activity(NIMA["id"], "چرخ شانس چرخوند", "جایزه: 50", now=now - 100)

def expect_403(fn):
    try:
        fn()
    except core.ApiError as e:
        assert e.status == 403, e.status
        return
    raise AssertionError("expected 403")

expect_403(lambda: extra.admin_users_list(USER))
expect_403(lambda: extra.admin_users_list(GHOST))

for caller in (PARHAM, NIMA, ADMIN):  # owners + admin all allowed
    r = extra.admin_users_list(caller)
    by_id = {u["user_id"]: u for u in r["users"]}
    assert len(r["users"]) == 5, r["users"]
    u = by_id[USER["id"]]
    assert (u["name"], u["username"]) == ("A", "userone"), u
    assert u["joined"] == now - 86400, u
    assert u["coins"] == 500 and u["xp"] == 321, u
    assert u["last_visit"] == now - 3600, u            # fallback event time
    assert u["last_action"].startswith("از فروشگاه خرید"), u
    assert "متن خصوصی" not in u["last_action"], u     # bot msg never leaks
    n = by_id[NIMA["id"]]
    assert n["last_visit"] == now - 120, n
    assert n["last_action"].startswith("چرخ شانس چرخوند"), n
    g = by_id[GHOST["id"]]
    assert g["last_visit"] is None and g["last_action"] == "", g
    coins = [x["coins"] for x in r["by_coins"]]
    assert coins == sorted(coins, reverse=True), coins
    assert r["by_coins"][0]["user_id"] == NIMA["id"], r["by_coins"][0]

print("ALL PASS")
