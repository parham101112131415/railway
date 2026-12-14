"""Forced channel membership (عضویت اجباری) tests.

Bot gate (join_gate group -5), check_join flow, inline queries, and the
miniapp API 403 join_required path. Temp DB only; get_chat_member and the
Bot API HTTP call are faked — nothing leaves the machine.
"""
import asyncio, hashlib, hmac, json, os, sys, tempfile, time
from types import SimpleNamespace as NS
from urllib.parse import urlencode

tmp = tempfile.mkdtemp()
os.environ["OWNER_IDS"] = "8055210419,8779230094"
os.environ["PARHAM_ID"] = "8055210419"
os.environ["BOT_TOKEN"] = "123456:test-token-for-tests"
os.environ["CHANNEL"] = "@noidPlay"
os.environ["DATA_DIR"] = tmp
os.environ["NOIR_DB_PATH"] = os.path.join(tmp, "bot.db")
os.environ["NOIR_WEBAPP_URL"] = "https://example.com/noir"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import anon_bot as bot
from telegram.constants import ChatMemberStatus
from telegram.ext import ApplicationHandlerStop

OWNER = 8055210419
ADMIN = 111
MEMBER = 222
OUTSIDER = 333

bot.set_setting("admins", str(ADMIN))

# membership state the fake bot reports; flip OUTSIDER to member later
MEMBERS = {MEMBER, OWNER, ADMIN}
member_calls = []


class FakeBot:
    def __init__(self):
        self.sent = []  # (chat_id, text, reply_markup)

    async def get_chat_member(self, chat, user_id):
        member_calls.append((chat, user_id))
        status = (ChatMemberStatus.MEMBER if user_id in MEMBERS
                  else ChatMemberStatus.LEFT)
        return NS(status=status, is_member=user_id in MEMBERS)

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text, reply_markup))
        return NS(message_id=len(self.sent))


def fake_user(uid):
    return NS(id=uid, is_bot=False, full_name=f"U{uid}", username=None,
              first_name=f"U{uid}", last_name=None)


def fake_ctx():
    return NS(bot=FakeBot(), bot_data={}, user_data={}, args=[])


def msg_update(uid, text, chat_type="private"):
    user = fake_user(uid)
    msg = NS(chat=NS(type=chat_type), chat_id=uid, text=text,
             from_user=user)
    return NS(effective_user=user, message=msg, edited_message=None,
              callback_query=None, inline_query=None, poll_answer=None)


def cb_update(uid, data, chat_type="private"):
    user = fake_user(uid)
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append((text, show_alert))

    async def edit_markup(markup):
        answers.append(("edit_markup", markup))

    q = NS(data=data, from_user=user, answer=answer,
           edit_message_reply_markup=edit_markup,
           message=NS(chat=NS(type=chat_type), chat_id=uid))
    upd = NS(effective_user=user, message=None, edited_message=None,
             callback_query=q, inline_query=None, poll_answer=None)
    return upd, answers


def inline_update(uid, query="xo"):
    user = fake_user(uid)
    answers = []

    async def answer(results, **kw):
        answers.append((results, kw))

    iq = NS(from_user=user, query=query, answer=answer)
    upd = NS(effective_user=user, message=None, edited_message=None,
             callback_query=None, inline_query=iq, poll_answer=None)
    return upd, answers


async def expect_stop(coro):
    try:
        await coro
    except ApplicationHandlerStop:
        return True
    return False


async def bot_tests():
    # --- non-member: /start, menu button, plain message all stopped,
    #     only the join prompt is sent (no menu / Mini App markup)
    for text in ("/start", bot.BTN_SEND, bot.BTN_LEVEL, "سلام"):
        ctx = fake_ctx()
        stopped = await expect_stop(bot.join_gate(msg_update(OUTSIDER, text), ctx))
        assert stopped, text
        assert len(ctx.bot.sent) == 1, (text, ctx.bot.sent)
        _, sent_text, markup = ctx.bot.sent[0]
        assert "عضو" in sent_text
        datas = [b.callback_data for row in markup.inline_keyboard for b in row]
        urls = [b.url for row in markup.inline_keyboard for b in row]
        assert datas[-1] == "check_join" and "https://t.me/noidPlay" in urls

    # --- prompt throttling: second blocked tap within 5s sends no prompt
    ctx = fake_ctx()
    assert await expect_stop(bot.join_gate(msg_update(OUTSIDER, "/start"), ctx))
    assert await expect_stop(bot.join_gate(msg_update(OUTSIDER, bot.BTN_SEND), ctx))
    assert len(ctx.bot.sent) == 1

    # --- non-member callback stopped + alert + prompt
    ctx = fake_ctx()
    upd, answers = cb_update(OUTSIDER, "cat:free")
    assert await expect_stop(bot.join_gate(upd, ctx))
    assert answers and answers[0][1] is True  # show_alert
    assert len(ctx.bot.sent) == 1

    # --- check_join callback passes the gate
    ctx = fake_ctx()
    upd, _ = cb_update(OUTSIDER, "check_join")
    assert not await expect_stop(bot.join_gate(upd, ctx))

    # --- group/inline game callbacks pass (not private chat)
    ctx = fake_ctx()
    upd, _ = cb_update(OUTSIDER, "t:4", chat_type="group")
    assert not await expect_stop(bot.join_gate(upd, ctx))
    upd, _ = cb_update(OUTSIDER, "t:4")
    upd.callback_query.message = None  # inline message button
    assert not await expect_stop(bot.join_gate(upd, ctx))

    # --- member / owner / admin pass everything, nothing sent
    for uid in (MEMBER, OWNER, ADMIN):
        for text in ("/start", bot.BTN_SEND, "سلام"):
            ctx = fake_ctx()
            assert not await expect_stop(bot.join_gate(msg_update(uid, text), ctx)), (uid, text)
            assert ctx.bot.sent == []

    # --- inline query: non-member gets empty + switch_pm join prompt
    ctx = fake_ctx()
    upd, answers = inline_update(OUTSIDER, "xo")
    assert await expect_stop(bot.join_gate(upd, ctx))
    assert answers[0][0] == [] and answers[0][1].get("switch_pm_text")
    # member inline passes to the real handler
    ctx = fake_ctx()
    upd, answers = inline_update(MEMBER, "hokm")
    assert not await expect_stop(bot.join_gate(upd, ctx)) and answers == []

    # --- membership cache: only a <=3s burst absorber, never minutes.
    #     Leaving the channel must lock the user out on the next tap.
    assert bot._MEMBER_TTL_OK <= 3 and bot._MEMBER_TTL_MISSING <= 3
    ctx = fake_ctx()
    member_calls.clear()
    for _ in range(3):
        assert not await expect_stop(bot.join_gate(msg_update(MEMBER, "سلام"), ctx))
    assert len(member_calls) == 1, member_calls  # burst absorbed

    def expire_bot_cache(c):
        for k, (ts, missing, ttl) in list(c.bot_data["member_cache"].items()):
            c.bot_data["member_cache"][k] = (ts - 10, missing, ttl)

    # member leaves the channel -> next update blocked with join prompt
    MEMBERS.discard(MEMBER)
    expire_bot_cache(ctx)
    assert await expect_stop(bot.join_gate(msg_update(MEMBER, bot.BTN_SEND), ctx))
    assert len(ctx.bot.sent) == 1 and "عضو" in ctx.bot.sent[0][1]
    # rejoins -> passes again
    MEMBERS.add(MEMBER)
    expire_bot_cache(ctx)
    assert not await expect_stop(bot.join_gate(msg_update(MEMBER, bot.BTN_SEND), ctx))

    # --- check_join: still not joined -> alert, no menu
    ctx = fake_ctx()
    upd, answers = cb_update(OUTSIDER, "check_join")
    await bot.check_join(upd, ctx)
    assert answers and answers[0][1] is True and ctx.bot.sent == []

    # --- check_join after joining (fresh check beats the negative cache):
    #     join_ok + main menu keyboard + Mini App inline button
    ctx = fake_ctx()
    assert await expect_stop(bot.join_gate(msg_update(OUTSIDER, "/start"), ctx))
    MEMBERS.add(OUTSIDER)
    upd, answers = cb_update(OUTSIDER, "check_join")
    await bot.check_join(upd, ctx)
    texts = [s[1] for s in ctx.bot.sent]
    assert any("تأیید شد" in x for x in texts), texts
    markups = [s[2] for s in ctx.bot.sent]
    assert any(getattr(m, "keyboard", None) for m in markups), markups
    assert any(getattr(m, "inline_keyboard", None) and
               m.inline_keyboard[0][0].web_app for m in markups), markups
    # and now the gate lets them through
    assert not await expect_stop(bot.join_gate(msg_update(OUTSIDER, bot.BTN_SEND), ctx))
    MEMBERS.discard(OUTSIDER)

    # --- transient network error: retried, NO misleading admin warning
    # (2026-12-14: one httpx.ConnectError warned both owners to admin the
    # bot in @noidPlay while it already was admin)
    from telegram.error import BadRequest, NetworkError
    ctx = fake_ctx()
    flaky = {"n": 0}
    real_gcm = ctx.bot.get_chat_member

    async def flaky_gcm(chat, user_id):
        flaky["n"] += 1
        if flaky["n"] < 3:
            raise NetworkError("httpx.ConnectError: ")
        return await real_gcm(chat, user_id)

    ctx.bot.get_chat_member = flaky_gcm
    assert await bot.missing_channels(ctx, MEMBER, fresh=True) == []
    assert flaky["n"] == 3 and ctx.bot.sent == [], (flaky, ctx.bot.sent)

    # network down for good: fail open, still no admin warning
    ctx = fake_ctx()

    async def dead_gcm(chat, user_id):
        raise NetworkError("httpx.ConnectError: ")

    ctx.bot.get_chat_member = dead_gcm
    assert await bot.missing_channels(ctx, OUTSIDER, fresh=True) == []
    assert ctx.bot.sent == [], ctx.bot.sent

    # real Telegram refusal (chat not found / bot not admin): warn owners
    ctx = fake_ctx()

    async def refused_gcm(chat, user_id):
        raise BadRequest("Chat not found")

    ctx.bot.get_chat_member = refused_gcm
    assert await bot.missing_channels(ctx, OUTSIDER, fresh=True) == []
    warned = [s for s in ctx.bot.sent if "ادمین" in s[1]]
    assert len(warned) == 2, ctx.bot.sent


asyncio.run(bot_tests())
print("bot gate OK")

# ---------------------------------------------------------------- miniapp API
import noir_core as core
core.configure(os.environ["NOIR_DB_PATH"]); core.init_db()
import noir_extra as extra
extra.init_extra()
import noir_api as api

extra.state({"id": ADMIN, "first_name": "Admin"})
extra.admin({"id": OWNER, "first_name": "Parham"},
            {"action": "admin_add", "user_id": ADMIN})

api_members = {MEMBER}
api_calls = []


def fake_status(chat, uid):
    api_calls.append((chat, uid))
    return (uid in api_members), False


api._chat_member_status = fake_status


def signed(uid):
    fields = {"auth_date": str(int(time.time())),
              "user": json.dumps({"id": uid, "first_name": "T"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode(),
                      hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def expect_join_err(uid, fresh=False):
    try:
        api.who(signed(uid), fresh=fresh)
    except core.ApiError as e:
        assert e.status == 403, (e.status, e.message)
        assert e.extra.get("code") == "join_required", e.extra
        chans = e.extra.get("channels") or []
        assert chans and chans[0]["username"] == "noidPlay", chans
        assert chans[0]["url"] == "https://t.me/noidPlay", chans
        return e
    raise AssertionError(f"expected join_required 403 for {uid}")


# non-member blocked everywhere who() guards; member/owner/admin pass
expect_join_err(OUTSIDER)
assert api.who(signed(MEMBER))["id"] == MEMBER
assert api.who(signed(OWNER))["id"] == OWNER
assert api.who(signed(ADMIN))["id"] == ADMIN

# cache: only a <=3s burst absorber, never minutes
assert api._MEMBER_TTL_OK <= 3 and api._MEMBER_TTL_MISSING <= 3
api_calls.clear()
for _ in range(3):
    assert api.who(signed(MEMBER))["id"] == MEMBER
assert api_calls == [], api_calls  # positive cache from first check
expect_join_err(OUTSIDER)
assert api_calls == [], api_calls  # negative cache too

# retry with fresh=1 after joining succeeds immediately
api_members.add(OUTSIDER)
expect_join_err(OUTSIDER)                       # still cached negative
assert api.who(signed(OUTSIDER), fresh=True)["id"] == OUTSIDER
assert api.who(signed(OUTSIDER))["id"] == OUTSIDER  # positive now cached

# member leaves the channel -> next request 403 join_required
def expire_api_cache():
    for k, (ts, missing, ttl) in list(api._member_cache.items()):
        api._member_cache[k] = (ts - 10, missing, ttl)

assert api.who(signed(MEMBER))["id"] == MEMBER
api_members.discard(MEMBER)
expire_api_cache()
expect_join_err(MEMBER)
api_members.add(MEMBER)
expire_api_cache()
assert api.who(signed(MEMBER))["id"] == MEMBER

# fail-open on Bot API error (bot-not-admin): never lock everyone out
api._member_cache.clear()
api._chat_member_status = lambda chat, uid: (True, True)
assert api.who(signed(999))["id"] == 999

print("miniapp API gate OK")
print("ALL PASS")
