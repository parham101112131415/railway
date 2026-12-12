"""Admin coin/XP grant is Parham-only (Nima/admin/user -> 403) +
one-time revert of Nima's 2026-12-12 self-grant (1000 coins, 10000 XP):
runs exactly once, floors at 0, logged in noir_admin_log."""
import os, sys, tempfile

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import noir_core as core
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db()

PARHAM = {"id": 8055210419, "first_name": "Parham", "username": "par1234mehr"}
NIMA = {"id": 8779230094, "first_name": "Nima", "username": "Lil_Boy3AM"}
USER = {"id": 1001, "first_name": "A", "username": "userone"}

def balances(uid):
    with core.db() as con:
        r = con.execute("SELECT COALESCE(p.coins,0) c, u.xp x FROM users u "
                        "LEFT JOIN noir_profiles p ON p.user_id=u.user_id WHERE u.user_id=?",
                        (uid,)).fetchone()
    return r["c"], r["x"]

def expect_403(fn):
    try:
        fn()
    except core.ApiError as e:
        assert e.status == 403, e.status
        return
    raise AssertionError("expected 403")

# seed users (fresh DB: revert flag already set by first init, no effect)
with core.db(write=True) as con:
    for u in (PARHAM, NIMA, USER):
        core.ensure_profile(con, u)
    con.execute("UPDATE noir_profiles SET coins=2000 WHERE user_id=?", (NIMA["id"],))
    con.execute("UPDATE users SET xp=15000 WHERE user_id=?", (NIMA["id"],))

# --- grant access: only Parham
r = core.admin_grant(PARHAM, str(USER["id"]), 100, 10)
assert r["applied"] == {"coins": 100, "xp": 10}, r
expect_403(lambda: core.admin_grant(NIMA, str(NIMA["id"]), 1000, 10000))
expect_403(lambda: core.admin_grant(NIMA, str(USER["id"]), 1, 0))
expect_403(lambda: core.admin_grant(USER, str(USER["id"]), 1, 0))
assert balances(NIMA["id"]) == (2000, 15000)  # Nima's attempts changed nothing

# --- revert migration: simulate live DB (flag absent), run init
with core.db(write=True) as con:
    con.execute("DELETE FROM settings WHERE key='revert_nima_self_grant_20261212'")
core.init_db()
assert balances(NIMA["id"]) == (1000, 5000), balances(NIMA["id"])
with core.db() as con:
    flag = con.execute("SELECT value FROM settings WHERE key='revert_nima_self_grant_20261212'").fetchone()[0]
    log = con.execute("SELECT admin_id, target_id, coins, xp FROM noir_admin_log "
                      "WHERE target_id=? ORDER BY id DESC LIMIT 1", (NIMA["id"],)).fetchone()
assert flag == "coins=-1000,xp=-10000", flag
assert tuple(log) == (8055210419, 8779230094, -1000, -10000), tuple(log)

# --- exactly once: second init changes nothing, no extra log row
core.init_db(); core.init_db()
assert balances(NIMA["id"]) == (1000, 5000)
with core.db() as con:
    n = con.execute("SELECT COUNT(*) FROM noir_admin_log WHERE target_id=? AND coins=-1000",
                    (NIMA["id"],)).fetchone()[0]
assert n == 1, n

# --- floor at 0 if he already spent some
with core.db(write=True) as con:
    con.execute("DELETE FROM settings WHERE key='revert_nima_self_grant_20261212'")
    con.execute("UPDATE noir_profiles SET coins=300 WHERE user_id=?", (NIMA["id"],))
    con.execute("UPDATE users SET xp=42 WHERE user_id=?", (NIMA["id"],))
core.init_db()
assert balances(NIMA["id"]) == (0, 0), balances(NIMA["id"])
with core.db() as con:
    flag = con.execute("SELECT value FROM settings WHERE key='revert_nima_self_grant_20261212'").fetchone()[0]
assert flag == "coins=-300,xp=-42", flag

print("test_admin_grant: ALL PASS")
