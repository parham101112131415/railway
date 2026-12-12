"""Buying a theme auto-equips it (replacing the previous theme), including
via cart checkout; equipped theme persists in snapshot for reopen."""
import os, sys, tempfile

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

user = {"id": 4242, "first_name": "T", "username": "t4242"}
with core.db(write=True) as con:
    uid = core.ensure_profile(con, user)
    con.execute("UPDATE noir_profiles SET coins=100000 WHERE user_id=?", (uid,))

themes = [i for i, v in extra._catalog_cache().items() if v["cat"] == "theme"] \
    if hasattr(extra, "_catalog_cache") else None
if not themes:
    import noir_catalog
    themes = [i["id"] for i in noir_catalog.CATALOG if i["cat"] == "theme"]
assert len(themes) == 12, themes

# buy first theme -> equipped immediately
r = extra.buy(user, themes[0])
assert r["profile"]["equipped"].get("theme") == themes[0], r["profile"]["equipped"]
# buy second theme -> replaces, still equipped (not first-of-category only)
r = extra.buy(user, themes[1])
assert r["profile"]["equipped"].get("theme") == themes[1], r["profile"]["equipped"]
# cart checkout with a theme -> auto-equipped too
extra.cart(user, themes[2], True)
r = extra.checkout(user)
snap = r.get("profile") or r
assert snap["equipped"].get("theme") == themes[2], snap["equipped"]
# persists across a fresh state read (reopen)
st = extra.state(user)
assert st["profile"]["equipped"].get("theme") == themes[2]
# unequip -> no theme (default black+purple)
snap = core.equip_item(user, themes[2], False)
assert not snap["equipped"].get("theme"), snap["equipped"]
print("test_theme: ALL PASS (buy/checkout auto-equip, replace, persist, unequip)")
