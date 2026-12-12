"""NOIR Mini App API (FastAPI). All rules live in noir_core.py."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import noir_core as core
import noir_extra as extra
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
core.init_db()
extra.register_catalog()
extra.init_extra()
rooms.init_rooms()

app = FastAPI(title="NOIR Mini App API", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(core.ApiError)
async def api_error_handler(_: Request, exc: core.ApiError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


def who(init_data: str | None) -> dict:
    try:
        user = core.verify_init_data(init_data or "", BOT_TOKEN)
    except core.ApiError as e:
        print(f"[auth] FAIL len={len(init_data or '')} status={e.status}", flush=True)
        raise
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

@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
