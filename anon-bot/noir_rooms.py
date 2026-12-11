"""NOIR online multiplayer rooms + game engines (حکم / منچ / مار و پله / تخته‌نرد).

Pure Python + sqlite3 on top of noir_core (db(), ensure_profile, ApiError).
All game state lives server-side as JSON in noir_rooms.state_json; clients
only send actions and render the public state returned here. A player's hand
(hokm) is only ever included for that player.

Rules match the shop-test.html engines:
- حکم: first ace dealt face-up (anticlockwise from seat 0) makes the حاکم;
  5 cards each, حاکم names trump, then 4+4 (4P) or draw-and-burn (2P);
  anticlockwise play, follow suit, trump cuts, trick winner leads; first
  team to 7 tricks wins the hand; کوت 7-0 = 2, حاکم‌کُت = 3, normal = 1;
  match to 7 points; حاکم stays if his team won the hand, else passes
  anticlockwise; a team's collected tricks pile in front of its first
  collector.
- منچ (Ludo): pawn progress -1 = base, 0..50 = main track relative to the
  seat's start cell (absolute = (start+prog) % 52, starts [0,13,26,39]),
  51..55 = home column, 56 = finished. Roll 6 to leave base; extra turn on
  6, on capture and on finishing a pawn; three 6s in a row forfeit the turn;
  capture sends opponents home except on safe absolute cells
  [0,8,13,21,26,34,39,47]; exact roll to finish; first to bring all 4 home.
- مار و پله: classic snakes/ladders, exact 100 (overshoot = stay), extra
  turn on 6.
- تخته‌نرد: opening roll, higher starts with both dice (tie = re-roll);
  doubles = 4 moves; hit blots to the bar, must enter from the bar first;
  bear off when all 15 are home (overshoot only from the highest occupied
  point); dice must be used as fully as possible; first to bear off 15.
  points[] is signed: positive = seat 0 checkers (moves 23->0, home 0..5),
  negative = seat 1 checkers (moves 0->23, home 18..23).

Actions (act dicts):
  hokm:       {"type":"trump","suit":"♠"} | {"type":"draw","take":bool}
              | {"type":"play","card":[suit,rank]}
  mench:      {"type":"roll"} | {"type":"move","pawn":0..3}
  snakes:     {"type":"roll"}
  backgammon: {"type":"roll"} | {"type":"move","from":0..23|"bar",
              "to":0..23|"off"}   (optional "die" to disambiguate)
"""
from __future__ import annotations

import json
import random
import secrets
import time

import noir_core as core
from noir_core import ApiError

try:  # written in parallel; rooms must work standalone without it
    import noir_extra as _extra
except Exception:  # pragma: no cover
    _extra = None

GAMES = {
    "hokm": (2, 4),
    "mench": (2, 3, 4),
    "snakes": (2, 3, 4, 5, 6),
    "backgammon": (2,),
}
MODES = ("bot", "humans", "mixed")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
TURN_TIMEOUT_S = 180
BOT_STEP_CAP = 300
FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"


def _fa(n) -> str:
    return "".join(FA_DIGITS[int(c)] if c.isdigit() else c for c in str(n))


def _bot_name(seat: int) -> str:
    return f"ربات {_fa(seat + 1)}"


# ------------------------------------------------------------------ storage

_DDL = (
    """CREATE TABLE IF NOT EXISTS noir_rooms (
        code TEXT PRIMARY KEY, game TEXT NOT NULL, host_id INTEGER NOT NULL,
        mode TEXT NOT NULL, max_players INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'waiting',
        state_json TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS noir_room_players (
        code TEXT NOT NULL, user_id INTEGER, seat INTEGER NOT NULL,
        kind TEXT NOT NULL DEFAULT 'waiting', name TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(code, seat), UNIQUE(code, user_id))""",
)


def _tables_ready(con) -> None:
    for ddl in _DDL:
        con.execute(ddl)


def init_rooms() -> None:
    with core.db(write=True) as con:
        _tables_ready(con)


def _load(con, code: str):
    room = con.execute("SELECT * FROM noir_rooms WHERE code=?", (code,)).fetchone()
    if not room:
        raise ApiError(404, "این اتاق پیدا نشد.")
    seats = [dict(r) for r in con.execute(
        "SELECT * FROM noir_room_players WHERE code=? ORDER BY seat", (code,))]
    st = json.loads(room["state_json"] or "{}")
    st.setdefault("log", [])
    st.setdefault("gs", {})
    st.setdefault("winner_seat", None)
    st.setdefault("winner_team", None)
    return dict(room), seats, st


def _save(con, room, seats, st) -> None:
    now = int(time.time())
    con.execute("UPDATE noir_rooms SET status=?, state_json=?, updated_at=? WHERE code=?",
                (room["status"], json.dumps(st, ensure_ascii=False), now, room["code"]))
    room["updated_at"] = now
    for s in seats:
        con.execute("UPDATE noir_room_players SET user_id=?, kind=?, name=? WHERE code=? AND seat=?",
                    (s["user_id"], s["kind"], s["name"], room["code"], s["seat"]))


def _log(st, msg: str) -> None:
    st["log"] = (st["log"] + [msg])[-30:]


def _name_of(seats, seat) -> str:
    return seats[seat]["name"] or _bot_name(seat)


# ------------------------------------------------------------------ lifecycle

def create(user: dict, game: str, count: int, mode: str) -> dict:
    if game not in GAMES:
        raise ApiError(400, "این بازی وجود نداره.")
    if count not in GAMES[game]:
        raise ApiError(400, "تعداد بازیکن برای این بازی درست نیست.")
    if mode not in MODES:
        raise ApiError(400, "حالت بازی نامعتبره.")
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        code = None
        for _ in range(50):
            cand = "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))
            if not con.execute("SELECT 1 FROM noir_rooms WHERE code=?", (cand,)).fetchone():
                code = cand
                break
        if code is None:
            raise ApiError(500, "ساخت کد اتاق نشد، دوباره تلاش کن.")
        now = int(time.time())
        name = core.clean_name(user.get("first_name") or "") or "NOIR"
        con.execute("INSERT INTO noir_rooms(code,game,host_id,mode,max_players,status,state_json,created_at,updated_at)"
                    " VALUES(?,?,?,?,?,'waiting','{}',?,?)", (code, game, uid, mode, count, now, now))
        for seat in range(count):
            if seat == 0:
                con.execute("INSERT INTO noir_room_players VALUES(?,?,0,'human',?)", (code, uid, name))
            else:
                con.execute("INSERT INTO noir_room_players VALUES(?,NULL,?,'waiting','')", (code, seat))
        room, seats, st = _load(con, code)
        _log(st, f"🏠 اتاق ساخته شد: {code}")
        if mode == "bot":
            _fill_bots(seats)
            _start_game(room, seats, st)
            _run_bots(room, seats, st)
        _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def join(user: dict, code: str) -> dict:
    code = (code or "").strip().upper()
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        room, seats, st = _load(con, code)
        mine = next((s for s in seats if s["user_id"] == uid and s["kind"] == "human"), None)
        if mine is not None:
            return _public(room, seats, st, uid)
        if room["status"] != "waiting":
            raise ApiError(409, "این بازی شروع شده و دیگه نمی‌شه وارد شد.")
        free = next((s for s in seats if s["kind"] == "waiting"), None)
        if free is None:
            raise ApiError(409, "اتاق پره.")
        free["user_id"] = uid
        free["kind"] = "human"
        free["name"] = core.clean_name(user.get("first_name") or "") or "NOIR"
        _log(st, f"👋 {free['name']} وارد اتاق شد")
        if room["mode"] == "humans" and all(s["kind"] == "human" for s in seats):
            _start_game(room, seats, st)
            _run_bots(room, seats, st)
        _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def leave(user: dict, code: str) -> dict:
    code = (code or "").strip().upper()
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        room, seats, st = _load(con, code)
        mine = next((s for s in seats if s["user_id"] == uid and s["kind"] == "human"), None)
        if mine is None:
            raise ApiError(404, "تو توی این اتاق نیستی.")
        if room["status"] == "waiting":
            if uid == room["host_id"]:
                con.execute("DELETE FROM noir_room_players WHERE code=?", (code,))
                con.execute("DELETE FROM noir_rooms WHERE code=?", (code,))
                return {"code": code, "game": room["game"], "status": "deleted",
                        "mode": room["mode"], "max": room["max_players"],
                        "host_id": room["host_id"], "seats": [], "turn": None,
                        "winner_seat": None, "winner_team": None, "log": [],
                        "game_state": {}, "my_seat": None}
            mine.update(user_id=None, kind="waiting", name="")
            _log(st, "🚪 یه بازیکن اتاق رو ترک کرد")
        elif room["status"] == "playing":
            mine["kind"] = "bot"
            if "(ربات)" not in mine["name"]:
                mine["name"] = f"{mine['name']} (ربات)"
            _log(st, f"🚪 {mine['name']} رفت؛ ربات جاش بازی می‌کنه")
            _run_bots(room, seats, st)
        _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def start(user: dict, code: str) -> dict:
    code = (code or "").strip().upper()
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        room, seats, st = _load(con, code)
        if uid != room["host_id"]:
            raise ApiError(403, "فقط سازنده‌ی اتاق می‌تونه بازی رو شروع کنه.")
        if room["status"] != "waiting":
            raise ApiError(409, "بازی قبلاً شروع شده.")
        _fill_bots(seats)
        _start_game(room, seats, st)
        _run_bots(room, seats, st)
        _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def fill(user: dict, code: str) -> dict:
    """Alias of start: fill empty seats with bots and begin."""
    return start(user, code)


def state(user: dict, code: str) -> dict:
    code = (code or "").strip().upper()
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        room, seats, st = _load(con, code)
        if room["status"] == "playing":
            turn = st["gs"].get("turn")
            if turn is not None and seats[turn]["kind"] == "bot":
                _run_bots(room, seats, st)
                _save(con, room, seats, st)
            elif (turn is not None and seats[turn]["kind"] == "human"
                  and time.time() - room["updated_at"] > TURN_TIMEOUT_S):
                # idle human: a bot plays this one turn for them
                _log(st, f"⏰ {_name_of(seats, turn)} دیر کرد؛ ربات این نوبت رو بازی کرد")
                steps = 0
                while (room["status"] == "playing" and st["gs"].get("turn") == turn
                       and steps < 50):
                    if not _bot_action(room, seats, st, turn):
                        break
                    steps += 1
                _run_bots(room, seats, st)
                _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def action(user: dict, code: str, act: dict) -> dict:
    code = (code or "").strip().upper()
    if not isinstance(act, dict) or not act.get("type"):
        raise ApiError(400, "حرکت نامعتبره.")
    with core.db(write=True) as con:
        uid = core.ensure_profile(con, user)
        _tables_ready(con)
        room, seats, st = _load(con, code)
        if room["status"] != "playing":
            raise ApiError(409, "بازی در حال انجام نیست.")
        mine = next((s for s in seats if s["user_id"] == uid and s["kind"] == "human"), None)
        if mine is None:
            raise ApiError(403, "تو بازیکن این اتاق نیستی.")
        seat = mine["seat"]
        gs = st["gs"]
        # backgammon opening roll may be triggered by either player
        opening_roll = (room["game"] == "backgammon" and gs.get("opening")
                        and act.get("type") == "roll")
        if gs.get("turn") != seat and not opening_roll:
            raise ApiError(409, "نوبت تو نیست.")
        _apply(room, seats, st, seat, act)
        _run_bots(room, seats, st)
        _save(con, room, seats, st)
        _maybe_record_win(con, room, seats, st)
        return _public(room, seats, st, uid)


def _fill_bots(seats) -> None:
    for s in seats:
        if s["kind"] == "waiting":
            s.update(user_id=None, kind="bot", name=_bot_name(s["seat"]))


def _start_game(room, seats, st) -> None:
    room["status"] = "playing"
    n = room["max_players"]
    game = room["game"]
    if game == "hokm":
        st["gs"] = _hokm_new(n)
        _hokm_deal_hand(room, seats, st, hakem=None, hand_no=1)
    elif game == "mench":
        st["gs"] = {"pawns": [[-1] * 4 for _ in range(n)], "turn": 0,
                    "dice": None, "last_roll": None, "sixes": 0, "movable": []}
    elif game == "snakes":
        st["gs"] = {"pos": [0] * n, "turn": 0, "dice": None, "last_roll": None,
                    "last_from": None, "last_to": None, "last_landed": None}
    elif game == "backgammon":
        pts = [0] * 24
        pts[23] = 2; pts[12] = 5; pts[7] = 3; pts[5] = 5
        pts[0] = -2; pts[11] = -5; pts[16] = -3; pts[18] = -5
        st["gs"] = {"points": pts, "bar": [0, 0], "off": [0, 0], "turn": 0,
                    "dice": [], "moves_left": [], "opening": True}
    _log(st, "▶️ بازی شروع شد")


def _finish(room, seats, st, winner_seat, winner_team=None) -> None:
    room["status"] = "done"
    st["winner_seat"] = winner_seat
    st["winner_team"] = winner_team
    if winner_team is not None and room["max_players"] == 4:
        _log(st, f"🏁 تیم {_fa(winner_team + 1)} برنده شد!")
    else:
        _log(st, f"🏁 {_name_of(seats, winner_seat)} برنده شد!")


def _maybe_record_win(con, room, seats, st) -> None:
    if room["status"] != "done" or st.get("win_recorded"):
        return
    st["win_recorded"] = True
    con.execute("UPDATE noir_rooms SET state_json=? WHERE code=?",
                (json.dumps(st, ensure_ascii=False), room["code"]))
    if _extra is None or not hasattr(_extra, "record_win"):
        return
    if room["game"] == "hokm" and room["max_players"] == 4 and st.get("winner_team") is not None:
        winners = [s for s in seats if s["seat"] % 2 == st["winner_team"]]
    elif st.get("winner_seat") is not None:
        winners = [seats[st["winner_seat"]]]
    else:
        winners = []
    for s in winners:
        if s["kind"] == "human" and s["user_id"]:
            try:
                _extra.record_win(con, s["user_id"], room["game"])
            except Exception:
                pass
            finally:
                # noir_extra's DDL uses executescript, which commits and ends
                # our transaction; reopen one so core.db() can COMMIT cleanly.
                if not con.in_transaction:
                    con.execute("BEGIN IMMEDIATE")


# ------------------------------------------------------------------ dispatch

def _apply(room, seats, st, seat, act) -> None:
    game = room["game"]
    if game == "hokm":
        _hokm_action(room, seats, st, seat, act)
    elif game == "mench":
        _mench_action(room, seats, st, seat, act)
    elif game == "snakes":
        _snakes_action(room, seats, st, seat, act)
    elif game == "backgammon":
        _bg_action(room, seats, st, seat, act)


def _run_bots(room, seats, st) -> None:
    steps = 0
    while room["status"] == "playing" and steps < BOT_STEP_CAP:
        turn = st["gs"].get("turn")
        if turn is None or seats[turn]["kind"] != "bot":
            return
        if not _bot_action(room, seats, st, turn):
            return
        steps += 1


def _bot_action(room, seats, st, seat) -> bool:
    """One bot sub-step for `seat`. Returns False if no progress possible."""
    game = room["game"]
    gs = st["gs"]
    try:
        if game == "hokm":
            if gs["phase"] == "trump":
                _apply(room, seats, st, seat,
                       {"type": "trump", "suit": _hokm_pick_trump(gs["hands"][seat])})
            elif gs["phase"] == "draw":
                shown = gs["shown"]
                hand = gs["hands"][seat]
                same = sum(1 for c in hand if c[0] == shown[0])
                take = shown[0] == gs["trump"] or shown[1] >= 10 or (shown[1] >= 8 and same >= 2)
                _apply(room, seats, st, seat, {"type": "draw", "take": take})
            elif gs["phase"] == "play":
                _apply(room, seats, st, seat,
                       {"type": "play", "card": _hokm_bot_card(gs, seat)})
            else:
                return False
        elif game == "mench":
            if gs["dice"] is None:
                _apply(room, seats, st, seat, {"type": "roll"})
            elif gs["movable"]:
                _apply(room, seats, st, seat,
                       {"type": "move", "pawn": _mench_bot_pawn(gs, seat)})
            else:
                return False
        elif game == "snakes":
            _apply(room, seats, st, seat, {"type": "roll"})
        elif game == "backgammon":
            if gs["opening"] or not gs["moves_left"]:
                _apply(room, seats, st, seat, {"type": "roll"})
            else:
                moves = _bg_legal(gs, seat)
                if not moves:
                    return False
                m = _bg_bot_move(gs, seat, moves)
                _apply(room, seats, st, seat,
                       {"type": "move", "from": m["from"], "to": m["to"], "die": m["die"]})
        return True
    except ApiError:
        return False


# ------------------------------------------------------------------ حکم

SUITS = ["♠", "♥", "♦", "♣"]
RANK_FA = {11: "سرباز", 12: "بی‌بی", 13: "شاه", 14: "آس"}


def _card_fa(card) -> str:
    return f"{RANK_FA.get(card[1], _fa(card[1]))} {card[0]}"


def _hokm_new(n) -> dict:
    return {"n": n, "phase": "trump", "hakem": 0, "trump": None, "turn": 0,
            "hands": [[] for _ in range(n)], "rest": [], "shown": None,
            "burned": [], "trick": [], "leader": 0, "tricks": [0] * n,
            "score": [0, 0], "piles": [[] for _ in range(n)],
            "collector": [None, None], "last_trick": None, "hand_no": 1}


def _hokm_next(gs, p) -> int:
    return (p - 1) % gs["n"]  # anticlockwise


def _hokm_team(gs, p) -> int:
    return p % 2 if gs["n"] == 4 else p


def _hokm_deal_hand(room, seats, st, hakem, hand_no) -> None:
    gs = st["gs"]
    n = gs["n"]
    deck = [[s, r] for s in SUITS for r in range(2, 15)]
    random.shuffle(deck)
    if hakem is None:  # first ace face-up, dealt anticlockwise from seat 0
        order = [(n - i) % n for i in range(n)]
        for k, card in enumerate(deck):
            if card[1] == 14:
                hakem = order[k % n]
                break
        _log(st, f"🂡 آس اومد دستِ {_name_of(seats, hakem)} — حاکم شد 👑")
    gs.update(hakem=hakem, trump=None, trick=[], leader=hakem, turn=hakem,
              tricks=[0] * n, piles=[[] for _ in range(n)],
              collector=[None, None], last_trick=None, hand_no=hand_no,
              phase="trump", shown=None, burned=[])
    hands = [[] for _ in range(n)]
    p = hakem
    for _ in range(n):
        hands[p] = deck[:5]
        deck = deck[5:]
        p = _hokm_next(gs, p)
    gs["hands"] = hands
    gs["rest"] = deck
    if hand_no > 1:
        _log(st, f"🃏 دور {_fa(hand_no)} — حاکم: {_name_of(seats, hakem)} 👑")


def _hokm_pick_trump(hand) -> str:
    def key(s):
        cards = [c for c in hand if c[0] == s]
        return len(cards) * 20 + sum(c[1] for c in cards)
    return max(SUITS, key=key)


def _hokm_sort(hand):
    return sorted(hand, key=lambda c: (SUITS.index(c[0]), -c[1]))


def _hokm_legal(gs, seat):
    hand = gs["hands"][seat]
    if not gs["trick"]:
        return list(hand)
    led = gs["trick"][0]["card"][0]
    follow = [c for c in hand if c[0] == led]
    return follow or list(hand)


def _hokm_trick_winner(gs, trick) -> int:
    best = trick[0]
    for t in trick[1:]:
        bc, c = best["card"], t["card"]
        if c[0] == bc[0] and c[1] > bc[1]:
            best = t
        elif c[0] == gs["trump"] and bc[0] != gs["trump"]:
            best = t
    return best["seat"]


def _hokm_team_tricks(gs):
    if gs["n"] == 4:
        return [gs["tricks"][0] + gs["tricks"][2], gs["tricks"][1] + gs["tricks"][3]]
    return [gs["tricks"][0], gs["tricks"][1]]


def _hokm_action(room, seats, st, seat, act) -> None:
    gs = st["gs"]
    kind = act.get("type")
    if kind == "trump":
        if gs["phase"] != "trump" or seat != gs["hakem"]:
            raise ApiError(409, "الان وقت انتخاب حکم نیست.")
        suit = act.get("suit")
        if suit not in SUITS:
            raise ApiError(400, "خال حکم نامعتبره.")
        gs["trump"] = suit
        _log(st, f"👑 {_name_of(seats, seat)} حکم رو {suit} انتخاب کرد")
        if gs["n"] == 2:  # draw-and-burn until 13 each
            gs["phase"] = "draw"
            gs["turn"] = gs["hakem"]
            gs["shown"] = gs["rest"].pop()
        else:  # 4 + 4 anticlockwise from hakem
            p = gs["hakem"]
            for _ in range(2):
                for _ in range(gs["n"]):
                    gs["hands"][p].extend(gs["rest"][:4])
                    gs["rest"] = gs["rest"][4:]
                    p = _hokm_next(gs, p)
            gs["hands"] = [_hokm_sort(h) for h in gs["hands"]]
            gs["phase"] = "play"
            gs["turn"] = gs["leader"] = gs["hakem"]
    elif kind == "draw":
        if gs["phase"] != "draw" or seat != gs["turn"] or not gs["shown"]:
            raise ApiError(409, "الان نوبت برداشتن تو نیست.")
        take = bool(act.get("take"))
        shown = gs["shown"]
        if take:
            gs["hands"][seat].append(shown)
            gs["burned"].append(gs["rest"].pop())
        else:
            gs["burned"].append(shown)
            gs["hands"][seat].append(gs["rest"].pop())
        gs["shown"] = None
        if all(len(h) >= 13 for h in gs["hands"]):
            gs["hands"] = [_hokm_sort(h) for h in gs["hands"]]
            gs["phase"] = "play"
            gs["turn"] = gs["leader"] = gs["hakem"]
            _log(st, "🃏 برداشتن تموم شد؛ بازی شروع می‌شه")
        else:
            gs["turn"] = 1 - seat
            gs["shown"] = gs["rest"].pop()
    elif kind == "play":
        if gs["phase"] != "play":
            raise ApiError(409, "الان وقت بازی کردن کارت نیست.")
        card = act.get("card")
        if (not isinstance(card, (list, tuple)) or len(card) != 2
                or card[0] not in SUITS or not isinstance(card[1], int)
                or not 2 <= card[1] <= 14):
            raise ApiError(400, "کارت نامعتبره.")
        card = [card[0], card[1]]
        if card not in gs["hands"][seat]:
            raise ApiError(400, "این کارت دست تو نیست.")
        if card not in _hokm_legal(gs, seat):
            raise ApiError(400, "باید از خالِ زمین بازی کنی.")
        gs["hands"][seat].remove(card)
        gs["trick"].append({"seat": seat, "card": card})
        if len(gs["trick"]) < gs["n"]:
            gs["turn"] = _hokm_next(gs, seat)
            return
        winner = _hokm_trick_winner(gs, gs["trick"])
        team = _hokm_team(gs, winner)
        gs["tricks"][winner] += 1
        if gs["collector"][team] is None:
            gs["collector"][team] = winner
        target = gs["collector"][team]
        gs["piles"][target].extend(t["card"] for t in gs["trick"])
        gs["last_trick"] = {"winner": winner,
                            "cards": [{"seat": t["seat"], "card": t["card"]}
                                      for t in gs["trick"]]}
        _log(st, f"🏆 دست رو برد: {_name_of(seats, winner)}")
        gs["trick"] = []
        gs["leader"] = gs["turn"] = winner
        tt = _hokm_team_tricks(gs)
        if tt[0] >= 7 or tt[1] >= 7:
            _hokm_hand_end(room, seats, st, 0 if tt[0] >= 7 else 1, tt)
    else:
        raise ApiError(400, "حرکت نامعتبره.")


def _hokm_hand_end(room, seats, st, win_team, tt) -> None:
    gs = st["gs"]
    hakem_team = _hokm_team(gs, gs["hakem"])
    kot = tt[1 - win_team] == 0
    pts = (2 if win_team == hakem_team else 3) if kot else 1
    gs["score"][win_team] += pts
    label = "🔥 کُت!" if kot and win_team == hakem_team else \
            "🔥 حاکم‌کُت!" if kot else "🏆"
    _log(st, f"{label} دست {_fa(tt[0])}–{_fa(tt[1])} تموم شد (+{_fa(pts)} امتیاز)؛ "
             f"امتیاز بازی {_fa(gs['score'][0])}–{_fa(gs['score'][1])}")
    if gs["score"][win_team] >= 7:
        gs["phase"] = "done"
        winner_seat = win_team if gs["n"] == 2 else win_team  # a seat of the team
        _finish(room, seats, st, winner_seat, winner_team=win_team)
        return
    next_hakem = gs["hakem"] if win_team == hakem_team else _hokm_next(gs, gs["hakem"])
    _hokm_deal_hand(room, seats, st, hakem=next_hakem, hand_no=gs["hand_no"] + 1)


def _hokm_bot_card(gs, seat):
    legal = _hokm_legal(gs, seat)
    trump = gs["trump"]
    if not gs["trick"]:  # lead highest non-trump
        non = [c for c in legal if c[0] != trump]
        return max(non or legal, key=lambda c: c[1])
    cur = _hokm_trick_winner(gs, gs["trick"])
    partner_winning = gs["n"] == 4 and cur == (seat + 2) % 4
    if partner_winning:
        return min(legal, key=lambda c: c[1])
    winning = [c for c in legal
               if _hokm_trick_winner(gs, gs["trick"] + [{"seat": seat, "card": c}]) == seat]
    if winning:  # cheapest win, non-trump first
        return min(winning, key=lambda c: (c[0] == trump, c[1]))
    non = [c for c in legal if c[0] != trump]
    return min(non or legal, key=lambda c: c[1])


# ------------------------------------------------------------------ منچ

MENCH_START = [0, 13, 26, 39]
MENCH_SAFE = {0, 8, 13, 21, 26, 34, 39, 47}


def _mench_abs(seat, prog):
    return (MENCH_START[seat] + prog) % 52 if 0 <= prog <= 50 else -1


def _mench_moves(gs, seat, dice):
    out = []
    for i, prog in enumerate(gs["pawns"][seat]):
        if prog == -1:
            if dice == 6:
                out.append(i)
        elif prog < 56 and prog + dice <= 56:
            out.append(i)
    return out


def _mench_action(room, seats, st, seat, act) -> None:
    gs = st["gs"]
    n = room["max_players"]
    if act.get("type") == "roll":
        if gs["dice"] is not None:
            raise ApiError(409, "اول مهره‌ت رو حرکت بده.")
        dice = random.randint(1, 6)
        gs["last_roll"] = dice
        _log(st, f"🎲 {_name_of(seats, seat)} تاس آورد: {_fa(dice)}")
        if dice == 6:
            gs["sixes"] += 1
            if gs["sixes"] >= 3:
                _log(st, "🎲🎲🎲 سه تا شش! نوبت سوخت")
                gs["sixes"] = 0
                gs["dice"] = None
                gs["movable"] = []
                gs["turn"] = (seat + 1) % n
                return
        else:
            gs["sixes"] = 0
        gs["dice"] = dice
        gs["movable"] = _mench_moves(gs, seat, dice)
        if not gs["movable"]:
            _log(st, "حرکتی نداره، نوبت رد شد")
            gs["dice"] = None
            gs["sixes"] = 0
            gs["turn"] = (seat + 1) % n
    elif act.get("type") == "move":
        if gs["dice"] is None:
            raise ApiError(409, "اول تاس بنداز.")
        pawn = act.get("pawn")
        if pawn not in gs["movable"]:
            raise ApiError(400, "این مهره رو نمی‌تونی حرکت بدی.")
        dice = gs["dice"]
        prog = gs["pawns"][seat][pawn]
        to = 0 if prog == -1 else prog + dice
        gs["pawns"][seat][pawn] = to
        extra = dice == 6 or to == 56
        abs_cell = _mench_abs(seat, to)
        if abs_cell >= 0 and abs_cell not in MENCH_SAFE:
            hit = False
            for q in range(n):
                if q == seat:
                    continue
                for i, r in enumerate(gs["pawns"][q]):
                    if _mench_abs(q, r) == abs_cell:
                        gs["pawns"][q][i] = -1
                        hit = True
            if hit:
                extra = True
                _log(st, f"💥 {_name_of(seats, seat)} مهره‌ی حریف رو زد!")
        if to == 56:
            _log(st, f"🏁 یه مهره‌ی {_name_of(seats, seat)} به خونه رسید")
        gs["dice"] = None
        gs["movable"] = []
        if all(r == 56 for r in gs["pawns"][seat]):
            _finish(room, seats, st, seat)
            return
        if not extra:
            gs["sixes"] = 0
            gs["turn"] = (seat + 1) % n
    else:
        raise ApiError(400, "حرکت نامعتبره.")


def _mench_bot_pawn(gs, seat) -> int:
    dice = gs["dice"]
    best, best_score = gs["movable"][0], -1e9
    for i in gs["movable"]:
        prog = gs["pawns"][seat][i]
        to = 0 if prog == -1 else prog + dice
        score = to
        if prog == -1:
            score += 30
        if to == 56:
            score += 50
        abs_cell = _mench_abs(seat, to)
        if abs_cell >= 0:
            if abs_cell in MENCH_SAFE:
                score += 10
            elif any(_mench_abs(q, r) == abs_cell
                     for q, pawns in enumerate(gs["pawns"]) if q != seat
                     for r in pawns):
                score += 40
        if score > best_score:
            best, best_score = i, score
    return best


# ------------------------------------------------------------------ مار و پله

SL_SNAKES = {16: 6, 47: 26, 49: 11, 56: 53, 62: 19, 64: 60, 87: 24, 93: 73, 95: 75, 98: 78}
SL_LADDERS = {1: 38, 4: 14, 9: 31, 21: 42, 28: 84, 36: 44, 51: 67, 71: 91, 80: 100}


def _snakes_action(room, seats, st, seat, act) -> None:
    if act.get("type") != "roll":
        raise ApiError(400, "حرکت نامعتبره.")
    gs = st["gs"]
    n = room["max_players"]
    dice = random.randint(1, 6)
    frm = gs["pos"][seat]
    landed = frm + dice
    gs["dice"] = gs["last_roll"] = dice
    gs["last_from"] = frm
    if landed > 100:
        gs["last_landed"] = gs["last_to"] = frm
        _log(st, f"🎲 {_name_of(seats, seat)} {_fa(dice)} آورد؛ دقیق لازم داره!")
    else:
        to = SL_LADDERS.get(landed, SL_SNAKES.get(landed, landed))
        gs["pos"][seat] = to
        gs["last_landed"] = landed
        gs["last_to"] = to
        if to > landed:
            _log(st, f"🪜 {_name_of(seats, seat)} {_fa(dice)} آورد: {_fa(landed)}→{_fa(to)}")
        elif to < landed:
            _log(st, f"🐍 {_name_of(seats, seat)} {_fa(dice)} آورد: {_fa(landed)}→{_fa(to)}")
        else:
            _log(st, f"🎲 {_name_of(seats, seat)} {_fa(dice)} آورد → {_fa(to)}")
        if to == 100:
            _finish(room, seats, st, seat)
            return
    if dice != 6:
        gs["turn"] = (seat + 1) % n
    else:
        _log(st, f"🎲 شش! {_name_of(seats, seat)} دوباره تاس می‌ندازه")


# ------------------------------------------------------------------ تخته‌نرد

def _bg_moves_for(points, bar, seat, die):
    """All single-checker moves for one die on a given board."""
    moves = []
    if bar[seat] > 0:
        to = 24 - die if seat == 0 else die - 1
        if (points[to] >= -1 if seat == 0 else points[to] <= 1):
            moves.append({"from": "bar", "to": to, "die": die})
        return moves
    direction = -1 if seat == 0 else 1
    all_home = all(
        (v <= 0 or 0 <= i <= 5) if seat == 0 else (v >= 0 or 18 <= i <= 23)
        for i, v in enumerate(points))
    for i, v in enumerate(points):
        if (v <= 0 if seat == 0 else v >= 0):
            continue
        to = i + direction * die
        if 0 <= to < 24:
            if (points[to] >= -1 if seat == 0 else points[to] <= 1):
                moves.append({"from": i, "to": to, "die": die})
        elif all_home:
            dist = i + 1 if seat == 0 else 24 - i
            if die == dist:
                moves.append({"from": i, "to": "off", "die": die})
            elif die > dist:
                higher = any(
                    (points[j] > 0 and i < j <= 5) if seat == 0
                    else (points[j] < 0 and 18 <= j < i)
                    for j in range(24))
                if not higher:
                    moves.append({"from": i, "to": "off", "die": die})
    return moves


def _bg_apply_on(points, bar, off, seat, m):
    points, bar, off = list(points), list(bar), list(off)
    if m["from"] == "bar":
        bar[seat] -= 1
    else:
        points[m["from"]] += -1 if seat == 0 else 1
    if m["to"] == "off":
        off[seat] += 1
    else:
        if seat == 0 and points[m["to"]] == -1:
            points[m["to"]] = 0
            bar[1] += 1
        elif seat == 1 and points[m["to"]] == 1:
            points[m["to"]] = 0
            bar[0] += 1
        points[m["to"]] += 1 if seat == 0 else -1
    return points, bar, off


def _bg_max_use(points, bar, off, seat, dice) -> int:
    if not dice:
        return 0
    best = 0
    for die in set(dice):
        rest = list(dice)
        rest.remove(die)
        for m in _bg_moves_for(points, bar, seat, die):
            p2, b2, o2 = _bg_apply_on(points, bar, off, seat, m)
            best = max(best, 1 + _bg_max_use(p2, b2, o2, seat, rest))
    return best


def _bg_legal(gs, seat):
    """Legal first moves, filtered so the dice get used as fully as possible."""
    dice = gs["moves_left"]
    if not dice:
        return []
    points, bar, off = gs["points"], gs["bar"], gs["off"]
    target = _bg_max_use(points, bar, off, seat, dice)
    if target == 0:
        return []
    out, seen = [], set()
    for die in set(dice):
        rest = list(dice)
        rest.remove(die)
        for m in _bg_moves_for(points, bar, seat, die):
            key = (m["from"], m["to"], die)
            if key in seen:
                continue
            seen.add(key)
            p2, b2, o2 = _bg_apply_on(points, bar, off, seat, m)
            if 1 + _bg_max_use(p2, b2, o2, seat, rest) >= target:
                out.append(m)
    return out


def _bg_end_turn(room, seats, st, seat) -> None:
    gs = st["gs"]
    gs["moves_left"] = []
    gs["turn"] = 1 - seat


def _bg_action(room, seats, st, seat, act) -> None:
    gs = st["gs"]
    if act.get("type") == "roll":
        if gs["opening"]:
            a, b = random.randint(1, 6), random.randint(1, 6)
            gs["dice"] = [a, b]
            if a == b:
                _log(st, f"🎲 تاس شروع {_fa(a)}–{_fa(b)} مساوی شد؛ دوباره")
                return
            gs["opening"] = False
            gs["turn"] = 0 if a > b else 1
            gs["moves_left"] = [a, b]
            _log(st, f"🎲 تاس شروع {_fa(a)}–{_fa(b)}؛ {_name_of(seats, gs['turn'])} شروع می‌کنه")
            if not _bg_legal(gs, gs["turn"]):
                _log(st, "🚫 حرکتی نداره!")
                _bg_end_turn(room, seats, st, gs["turn"])
            return
        if gs["moves_left"]:
            raise ApiError(409, "اول حرکت‌هات رو انجام بده.")
        a, b = random.randint(1, 6), random.randint(1, 6)
        gs["dice"] = [a, b]
        gs["moves_left"] = [a, a, a, a] if a == b else [a, b]
        _log(st, f"🎲 {_name_of(seats, seat)} تاس آورد: {_fa(a)}–{_fa(b)}")
        if not _bg_legal(gs, seat):
            _log(st, f"🚫 {_name_of(seats, seat)} حرکتی نداره!")
            _bg_end_turn(room, seats, st, seat)
    elif act.get("type") == "move":
        if gs["opening"] or not gs["moves_left"]:
            raise ApiError(409, "اول تاس بنداز.")
        frm, to, die = act.get("from"), act.get("to"), act.get("die")
        legal = _bg_legal(gs, seat)
        match = next((m for m in legal if m["from"] == frm and m["to"] == to
                      and (die is None or m["die"] == die)), None)
        if match is None:
            raise ApiError(400, "این حرکت قانونی نیست.")
        hit = (match["to"] != "off" and
               ((seat == 0 and gs["points"][match["to"]] == -1) or
                (seat == 1 and gs["points"][match["to"]] == 1)))
        gs["points"], gs["bar"], gs["off"] = _bg_apply_on(
            gs["points"], gs["bar"], gs["off"], seat, match)
        gs["moves_left"].remove(match["die"])
        if hit:
            _log(st, f"💥 {_name_of(seats, seat)} مهره‌ی حریف رو زد!")
        if gs["off"][seat] >= 15:
            _finish(room, seats, st, seat)
            return
        if not gs["moves_left"] or not _bg_legal(gs, seat):
            if gs["moves_left"]:
                _log(st, "🚫 حرکت دیگه‌ای نداره")
            _bg_end_turn(room, seats, st, seat)
    else:
        raise ApiError(400, "حرکت نامعتبره.")


def _bg_bot_move(gs, seat, moves):
    def score(m):
        s = random.random() * 3
        if m["to"] != "off":
            v = gs["points"][m["to"]]
            if (seat == 0 and v == -1) or (seat == 1 and v == 1):
                s += 40  # hit
            if (seat == 0 and v == 1) or (seat == 1 and v == -1):
                s += 12  # make a point
            if (seat == 0 and m["to"] <= 5) or (seat == 1 and m["to"] >= 18):
                s += 6
            s += (23 - m["to"] if seat == 0 else m["to"]) * 0.1  # advance
        else:
            s += 35  # bear off
        if m["from"] == "bar":
            s += 30  # enter
        return s
    return max(moves, key=score)


# ------------------------------------------------------------------ public state

def _public(room, seats, st, uid) -> dict:
    gs = st["gs"]
    my_seat = next((s["seat"] for s in seats
                    if s["user_id"] == uid and s["kind"] == "human"), None)
    game_state = {}
    if room["status"] in ("playing", "done") and gs:
        game = room["game"]
        if game == "hokm":
            game_state = {
                "phase": gs["phase"], "hakem": gs["hakem"], "trump": gs["trump"],
                "hand": _hokm_sort(gs["hands"][my_seat]) if my_seat is not None else [],
                "counts": [len(h) for h in gs["hands"]],
                "trick": [{"seat": t["seat"], "card": t["card"]} for t in gs["trick"]],
                "tricks": _hokm_team_tricks(gs), "score": list(gs["score"]),
                "piles": [len(p) // max(1, gs["n"]) for p in gs["piles"]],
                "collector": list(gs["collector"]),
                "legal": (_hokm_legal(gs, my_seat)
                          if my_seat is not None and gs["turn"] == my_seat
                          and gs["phase"] == "play" else []),
                "draw_shown": (gs["shown"] if gs["phase"] == "draw"
                               and my_seat is not None and gs["turn"] == my_seat else None),
                "last_trick": gs["last_trick"], "hand_no": gs["hand_no"],
            }
        elif game == "mench":
            game_state = {
                "pawns": [list(p) for p in gs["pawns"]],
                "dice": gs["dice"], "last_roll": gs["last_roll"],
                "movable": (list(gs["movable"]) if my_seat is not None
                            and gs["turn"] == my_seat else []),
                "finished": [sum(1 for r in p if r == 56) for p in gs["pawns"]],
            }
        elif game == "snakes":
            game_state = {
                "pos": list(gs["pos"]), "dice": gs["dice"],
                "last_roll": gs["last_roll"], "last_from": gs["last_from"],
                "last_to": gs["last_to"], "last_landed": gs["last_landed"],
            }
        elif game == "backgammon":
            game_state = {
                "points": list(gs["points"]), "bar": list(gs["bar"]),
                "off": list(gs["off"]), "dice": list(gs["dice"]),
                "moves_left": list(gs["moves_left"]), "opening": gs["opening"],
                "legal": (_bg_legal(gs, my_seat)
                          if my_seat is not None and gs["turn"] == my_seat
                          and not gs["opening"] else []),
            }
    return {
        "code": room["code"], "game": room["game"], "status": room["status"],
        "mode": room["mode"], "max": room["max_players"],
        "host_id": room["host_id"],
        "seats": [{"seat": s["seat"], "kind": s["kind"], "name": s["name"],
                   "user_id": s["user_id"], "me": s["seat"] == my_seat}
                  for s in seats],
        "turn": gs.get("turn") if room["status"] == "playing" else None,
        "winner_seat": st.get("winner_seat"),
        "winner_team": st.get("winner_team"),
        "log": st["log"][-12:],
        "game_state": game_state,
        "my_seat": my_seat,
    }
