"""NOIR Mini App API (FastAPI). All rules live in noir_core.py."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import noir_catalog as catalog_mod
import noir_core as core
import noir_extra as extra
import noir_mirror as mirror
import noir_owner as owner
import noir_rooms as rooms

BASE_DIR = Path(__file__).resolve().parent
BOT_DIR = Path(os.getenv("NOIR_BOT_DIR", str(BASE_DIR)))
WEB_DIR = BASE_DIR / "web"


def load_env(path: Path) -> None:
    """Read the same .env file the bot uses, without printing secrets."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env(BOT_DIR / ".env")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN تنظیم نشده. اون رو توی Variables هاست یا فایل .env بذار.")

core.configure(os.getenv("NOIR_DB_PATH") or (BOT_DIR / "bot.db"))
mirror.configure(BOT_TOKEN, str(core.DB_PATH),
                 int(os.getenv("PARHAM_ID", "8055210419") or 8055210419))
core.init_db()
extra.register_catalog()
extra.init_extra()
rooms.init_rooms()
owner.init_owner()

app = FastAPI(title="NOIR Mini App API", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(core.ApiError)
async def api_error_handler(_: Request, exc: core.ApiError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


# ---------------------------------------------------------------- owner mirror
# Every explicit miniapp action mirrors to Parham only. Polling/read endpoints
# (room state, state refresh, hub, leaderboard, config, health) never mirror;
# opening the miniapp mirrors once per session (10-min gap on state load).
import json as _json
import time as _time

_ITEM_NAMES = {i["id"]: i.get("name", i["id"]) for i in catalog_mod.CATALOG}
_GAME_FA = {"hokm": "حکم", "mench": "منچ", "snakes": "مار و پله",
            "backgammon": "تخته‌نرد"}
_mirror_seen: dict[int, float] = {}


def _item_label(item_id) -> str:
    item_id = str(item_id or "")
    name = _ITEM_NAMES.get(item_id)
    if not name:
        item = getattr(core, "ITEMS", {}).get(item_id) or {}
        name = item.get("name", item_id)
    return f"{name} ({item_id})" if name != item_id else item_id


def trunc_broadcast(body: dict) -> str:
    return str(body.get("text") or "")[:200]


def _mirror_detail(path: str, body: dict, resp: dict) -> tuple[str, str]:
    """(action, detail) for an action endpoint; ('', '') = don't mirror."""
    profile = resp.get("profile") or {}
    coins = profile.get("coins")
    tail = f" — موجودی: {coins:,} سکه" if isinstance(coins, int) else ""
    item = _item_label(body.get("item_id"))
    if path == "/api/profile":
        return "پروفایل مینی‌اپ رو عوض کرد", str(body.get("display_name") or "")
    if path == "/api/daily/claim":
        return "جایزه‌ی روزانه گرفت", tail.strip(" —")
    if path == "/api/quest/claim":
        return "جایزه‌ی ماموریت گرفت", str(body.get("quest_id") or "") + tail
    if path == "/api/store/buy":
        return "از فروشگاه خرید", item + tail
    if path == "/api/store/equip":
        return ("آیتم رو پوشید" if body.get("on", True) else "آیتم رو درآورد"), item
    if path == "/api/game/start":
        return "بازی آفلاین شروع کرد", str(body.get("game_id") or "")
    if path == "/api/game/finish":
        return "بازی آفلاین تموم کرد", f"امتیاز: {body.get('score')}" + tail
    if path == "/api/admin/grant":
        return "گرنت ادمین زد", (f"به {body.get('target')} — "
                                  f"{body.get('coins', 0)} سکه، {body.get('xp', 0)} امتیاز")
    if path == "/api/owner/broadcast":
        return "پیام همگانی فرستاد", trunc_broadcast(body)
    if path == "/api/x/prefs":
        return "تنظیمات مینی‌اپ رو عوض کرد", f"زبان: {body.get('lang')}، حالت: {body.get('mode')}"
    if path == "/api/x/buy":
        reward = (resp.get("reward") or {}).get("coins")
        extra_txt = f" — جعبه‌ی شانس: {reward:,} سکه برد" if reward else ""
        return "از فروشگاه خرید", item + extra_txt + tail
    if path == "/api/x/fav":
        return ("به علاقه‌مندی‌ها اضافه کرد" if body.get("on", True)
                else "از علاقه‌مندی‌ها حذف کرد"), item
    if path == "/api/x/cart":
        return ("به سبد خرید اضافه کرد" if body.get("on", True)
                else "از سبد خرید حذف کرد"), item
    if path == "/api/x/cart/checkout":
        return "سبد خرید رو تسویه کرد", tail.strip(" —")
    if path == "/api/x/gift":
        what = (f"{body.get('amount')} سکه" if body.get("kind") == "coins"
                else _item_label(body.get("item_id")))
        return "هدیه فرستاد", f"{what} به {body.get('target')}" + tail
    if path == "/api/x/redeem":
        reward = resp.get("reward") or {}
        names = "، ".join(_item_label(i) for i in (reward.get("item_ids") or []))
        bits = [str(body.get("code") or "")]
        if names:
            bits.append("آیتم‌ها: " + names)
        if reward.get("coins"):
            bits.append(f"{reward['coins']:,} سکه")
        if reward.get("xp"):
            bits.append(f"{reward['xp']:,} امتیاز")
        return "کد هدیه استفاده کرد", " — ".join(bits) + tail
    if path == "/api/x/wheel":
        return "چرخ شانس چرخوند", f"جایزه: {resp.get('prize')}" + tail
    if path == "/api/x/auction/bid":
        return "توی مزایده پیشنهاد داد", f"{body.get('amount')} سکه" + tail
    if path == "/api/x/referral":
        return "کد معرف ثبت کرد", str(body.get("code") or "") + tail
    if path == "/api/x/admin":
        act = str(body.get("action") or "")
        if act == "gift_code":
            ids = body.get("item_ids") or ([body["item_id"]] if body.get("item_id") else [])
            names = "، ".join(_item_label(i) for i in ids)
            bits = [f"کد: {resp.get('code') or body.get('code') or 'خودکار'}"]
            if body.get("coins"):
                bits.append(f"{body['coins']} سکه")
            if body.get("xp"):
                bits.append(f"{body['xp']} امتیاز")
            if names:
                bits.append("آیتم‌ها: " + names)
            if body.get("uses"):
                bits.append(f"{body['uses']} نفر")
            return "کد هدیه ساخت", " — ".join(bits)
        bits = [f"{k}={body[k]}" for k in
                ("item_id", "user_id", "price", "pct", "coins", "code", "on")
                if body.get(k) not in (None, "")]
        return "اکشن پنل ادمین مینی‌اپ", act + (" — " + "، ".join(bits) if bits else "")
    if path.startswith("/api/x/room/"):
        game = _GAME_FA.get(resp.get("game") or body.get("game") or "",
                            resp.get("game") or body.get("game") or "")
        code = resp.get("code") or body.get("code") or ""
        verb = {"create": "اتاق بازی ساخت", "join": "وارد اتاق بازی شد",
                "leave": "از اتاق بازی رفت", "start": "بازی آنلاین رو شروع کرد",
                "fill": "اتاق رو با ربات پر کرد",
                "action": "حرکت بازی آنلاین زد"}.get(path.rsplit("/", 1)[-1], "")
        if not verb:
            return "", ""
        detail = f"{game} — اتاق {code}".strip(" —")
        if path.endswith("/action"):
            act = body.get("action") or {}
            kind = act.get("type") or act.get("kind") or ""
            if kind:
                detail += f" — {kind}"
            if resp.get("status") == "finished" or resp.get("winner") is not None:
                detail += " — بازی تموم شد"
        return verb, detail
    return "", ""


@app.middleware("http")
async def owner_mirror_mw(request: Request, call_next):
    body = {}
    if request.method == "POST":
        try:
            raw = await request.body()
            body = _json.loads(raw) if raw else {}
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}
    response = await call_next(request)
    try:
        path = request.url.path
        is_open = path in ("/api/x/state", "/api/me") and response.status_code == 200
        action, detail = ("", "")
        resp = {}
        if request.method == "POST" or is_open:
            chunks = [c async for c in response.body_iterator]
            payload = b"".join(chunks)
            response = JSONResponse(
                content=_json.loads(payload) if payload else None,
                status_code=response.status_code,
                headers={k: v for k, v in response.headers.items()
                         if k.lower() not in ("content-length", "content-type")})
            try:
                resp = _json.loads(payload) if payload else {}
                if not isinstance(resp, dict):
                    resp = {}
            except Exception:
                resp = {}
            if not is_open:
                action, detail = _mirror_detail(path, body, resp)
        if is_open or action:
            user = core.verify_init_data(
                request.headers.get("x-telegram-init-data") or "", BOT_TOKEN)
            uid = int(user.get("id") or 0)
            name = " ".join(x for x in (user.get("first_name"),
                                        user.get("last_name")) if x)
            now = _time.time()
            if is_open:
                if now - _mirror_seen.get(uid, 0) > 600:
                    mirror.emit(uid, name, user.get("username"),
                                "مینی‌اپ رو باز کرد")
                _mirror_seen[uid] = now
            elif response.status_code < 400:
                mirror.emit(uid, name, user.get("username"), action, detail)
            elif response.status_code != 401:
                mirror.emit(uid, name, user.get("username"),
                            action + " (ناموفق)",
                            str(resp.get("detail") or response.status_code))
    except Exception:
        pass  # mirror must never break the API
    return response


def who(init_data: str | None) -> dict:
    try:
        user = core.verify_init_data(init_data or "", BOT_TOKEN)
    except core.ApiError as e:
        print(f"[auth] FAIL len={len(init_data or '')} status={e.status}", flush=True)
        raise
    if core.maintenance_on() and not core.is_parham(int(user.get("id") or 0)):
        raise core.ApiError(503, "maintenance: 🔧 مینی‌اپ در حال تعمیراته. کمی بعد دوباره سر بزن.")
    if core.blocked_now(int(user.get("id") or 0)):
        raise core.ApiError(403, "blocked: 🚫 حساب شما مسدود شده و نمی‌تونید از ربات و مینی‌اپ استفاده کنید.")
    print(f"[auth] OK user={user.get('id')}", flush=True)
    return user


class ProfileUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=40)
    avatar_id: int = Field(ge=0, le=core.AVATAR_COUNT - 1)


class ItemBody(BaseModel):
    item_id: str = Field(min_length=1, max_length=40)


class EquipBody(ItemBody):
    on: bool = True


class QuestBody(BaseModel):
    quest_id: str = Field(min_length=1, max_length=20)


class StartBody(BaseModel):
    game_id: str = Field(min_length=1, max_length=20)


class FinishBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    score: float
    detail: dict | None = None


@app.get("/api/health")
def health():
    return {"ok": True, "service": "NOIR"}


@app.get("/api/config")
def config():
    return core.public_config()


@app.get("/api/me")
def me(x_telegram_init_data: str | None = Header(default=None)):
    return core.me(who(x_telegram_init_data))


@app.post("/api/profile")
def profile(body: ProfileUpdate, x_telegram_init_data: str | None = Header(default=None)):
    return core.update_profile(who(x_telegram_init_data), body.display_name, body.avatar_id)


@app.post("/api/daily/claim")
def daily_claim(x_telegram_init_data: str | None = Header(default=None)):
    return core.claim_daily(who(x_telegram_init_data))


@app.post("/api/quest/claim")
def quest_claim(body: QuestBody, x_telegram_init_data: str | None = Header(default=None)):
    return core.claim_quest(who(x_telegram_init_data), body.quest_id)


@app.post("/api/store/buy")
def store_buy(body: ItemBody, x_telegram_init_data: str | None = Header(default=None)):
    return core.buy_item(who(x_telegram_init_data), body.item_id)


@app.post("/api/store/equip")
def store_equip(body: EquipBody, x_telegram_init_data: str | None = Header(default=None)):
    return core.equip_item(who(x_telegram_init_data), body.item_id, body.on)


@app.post("/api/game/start")
def game_start(body: StartBody, x_telegram_init_data: str | None = Header(default=None)):
    return core.start_game(who(x_telegram_init_data), body.game_id)


@app.post("/api/game/finish")
def game_finish(body: FinishBody, x_telegram_init_data: str | None = Header(default=None)):
    return core.finish_game(who(x_telegram_init_data), body.session_id, body.score, body.detail)


@app.get("/api/leaderboard/{board}")
def leaderboard(board: str, x_telegram_init_data: str | None = Header(default=None)):
    return core.leaderboard(who(x_telegram_init_data), board)


@app.get("/api/hub")
def hub(x_telegram_init_data: str | None = Header(default=None)):
    return core.hub(who(x_telegram_init_data))


class GrantBody(BaseModel):
    target: str = Field(min_length=1, max_length=64)
    coins: int = Field(default=0)
    xp: int = Field(default=0)
    notify: bool = True


@app.get("/api/admin/users")
def admin_users(q: str = "", x_telegram_init_data: str | None = Header(default=None)):
    return core.admin_users(who(x_telegram_init_data), q[:64])


@app.get("/api/admin/log")
def admin_log(x_telegram_init_data: str | None = Header(default=None)):
    return core.admin_log(who(x_telegram_init_data))


@app.post("/api/admin/grant")
def admin_grant(body: GrantBody, x_telegram_init_data: str | None = Header(default=None)):
    res = core.admin_grant(who(x_telegram_init_data), body.target, body.coins, body.xp)
    res["notified"] = False
    t = res["target"]
    if body.notify and t["id"] != res["profile"]["user_id"]:
        parts = []
        if res["applied"]["coins"]:
            parts.append(f"{abs(res['applied']['coins']):,} سکه")
        if res["applied"]["xp"]:
            parts.append(f"{abs(res['applied']['xp']):,} امتیاز")
        gift = res["applied"]["coins"] >= 0 and res["applied"]["xp"] >= 0
        if parts:
            text = ("🎁 مالک ربات برات " + " و ".join(parts) + " فرستاد.") if gift else \
                   ("مالک ربات " + " و ".join(parts) + " از حسابت کم کرد.")
            res["notified"] = core.send_telegram(BOT_TOKEN, t["id"], text)
    return res



# ---------------------------------------------------------------- NOIR expansion (shop/economy/admin/rooms)

class XBody(BaseModel):
    model_config = {"extra": "allow"}


@app.get("/api/x/state")
def x_state(x_telegram_init_data: str | None = Header(default=None)):
    return extra.state(who(x_telegram_init_data))


@app.post("/api/x/prefs")
def x_prefs(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    d = body.model_dump()
    return extra.prefs(who(x_telegram_init_data), d.get("lang"), d.get("mode"))


@app.post("/api/x/buy")
def x_buy(body: ItemBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.buy(who(x_telegram_init_data), body.item_id)


@app.post("/api/x/fav")
def x_fav(body: EquipBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.fav(who(x_telegram_init_data), body.item_id, body.on)


@app.post("/api/x/cart")
def x_cart(body: EquipBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.cart(who(x_telegram_init_data), body.item_id, body.on)


@app.post("/api/x/cart/checkout")
def x_checkout(x_telegram_init_data: str | None = Header(default=None)):
    return extra.checkout(who(x_telegram_init_data))


@app.post("/api/x/gift")
def x_gift(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    d = body.model_dump()
    return extra.gift(who(x_telegram_init_data), str(d.get("target", "")), str(d.get("kind", "coins")),
                      d.get("amount"), d.get("item_id"))


@app.post("/api/x/redeem")
def x_redeem(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.redeem(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.post("/api/x/wheel")
def x_wheel(x_telegram_init_data: str | None = Header(default=None)):
    return extra.wheel(who(x_telegram_init_data))


@app.post("/api/x/auction/bid")
def x_bid(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.auction_bid(who(x_telegram_init_data), body.model_dump().get("amount"))


@app.post("/api/x/referral")
def x_referral(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.referral(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.post("/api/x/admin")
def x_admin(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return extra.admin(who(x_telegram_init_data), body.model_dump())


@app.post("/api/x/room/create")
def room_create(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    d = body.model_dump()
    return rooms.create(who(x_telegram_init_data), str(d.get("game", "")), d.get("count"), str(d.get("mode", "bot")))


@app.post("/api/x/room/join")
def room_join(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return rooms.join(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.post("/api/x/room/leave")
def room_leave(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return rooms.leave(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.post("/api/x/room/start")
def room_start(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return rooms.start(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.post("/api/x/room/fill")
def room_fill(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return rooms.fill(who(x_telegram_init_data), str(body.model_dump().get("code", "")))


@app.get("/api/x/room/state")
def room_state(code: str = "", x_telegram_init_data: str | None = Header(default=None)):
    return rooms.state(who(x_telegram_init_data), code)


@app.post("/api/x/room/action")
def room_action(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    d = body.model_dump()
    return rooms.action(who(x_telegram_init_data), str(d.get("code", "")), d.get("action") or {})

# ---------------------------------------------------------------- owner panel
# Parham-only (broadcast: all owners). Server-enforced in noir_owner.

@app.get("/api/owner/state")
def owner_state(x_telegram_init_data: str | None = Header(default=None)):
    return owner.state(who(x_telegram_init_data))


@app.post("/api/owner/action")
def owner_action(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return owner.action(who(x_telegram_init_data), body.model_dump())


@app.post("/api/owner/broadcast")
def owner_broadcast(body: XBody, x_telegram_init_data: str | None = Header(default=None)):
    return owner.broadcast(who(x_telegram_init_data),
                           str(body.model_dump().get("text") or ""), BOT_TOKEN)


@app.get("/api/owner/broadcast/status")
def owner_broadcast_status(x_telegram_init_data: str | None = Header(default=None)):
    return owner.broadcast_status(who(x_telegram_init_data))


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
