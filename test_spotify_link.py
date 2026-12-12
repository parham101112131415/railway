"""Unit tests: real Spotify track link (never /search/) — 2026-12-12.

Run: BOT_BASE=. <venv>/python test_spotify_link.py
Network is mocked except nothing here touches the wire.
"""
import asyncio
import os
import sys

os.environ.setdefault("BOT_BASE", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bridge_bot as bb

AZIZ = "https://open.spotify.com/track/1vScd1irK1jt3McYg8hwqt"
passed = []


def check(name, cond):
    assert cond, f"FAIL: {name}"
    passed.append(name)
    print(f"ok - {name}")


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))


class FakeCtx:
    def __init__(self):
        self.bot = FakeBot()


async def main():
    bb._SPOTIFY_LINK_CACHE.clear()

    # 1) AudD payload WITH spotify field -> exact real track link + format
    audd = {
        "artist": "هایده", "title": "Aziztarin",
        "spotify": {"id": "1vScd1irK1jt3McYg8hwqt",
                    "external_urls": {"spotify": AZIZ + "?si=xyz"}},
        "apple_music": {"url": "https://music.apple.com/us/album/aziztarin/6793109441?i=6793110580"},
    }
    bb._remember_engine_links("هایده", "Aziztarin", audd, None, None)
    url = await bb.resolve_spotify_track_url("هایده Aziztarin", artist="هایده", title="Aziztarin")
    check("audd spotify field -> exact track url (clean, no si)", url == AZIZ)
    ctx = FakeCtx()
    await bb.send_spotify_link_if_available(1, ctx, "هایده Aziztarin", artist="هایده", title="Aziztarin")
    check("message format", ctx.bot.sent == [(1, f"🟢 اسپاتیفای:\n{AZIZ}")])
    check("no /search/ link sent", all("/search/" not in t for _, t in ctx.bot.sent))

    # 2) ACR external_ids spotify id
    bb._SPOTIFY_LINK_CACHE.clear()
    acr = {"artist": "The Weeknd", "title": "Blinding Lights",
           "external_ids": {"isrc": "USUG11904206",
                            "spotify": {"track": {"id": "0sf12qNH5qcw8qpgymFOqD"}}}}
    bb._remember_engine_links("The Weeknd", "Blinding Lights", None, None, acr)
    url = await bb.resolve_spotify_track_url("", artist="The Weeknd", title="Blinding Lights")
    check("acr external_ids -> track url",
          url == "https://open.spotify.com/track/0sf12qNH5qcw8qpgymFOqD")

    # 3) Shazam hub spotify uri
    bb._SPOTIFY_LINK_CACHE.clear()
    shz = {"artist": "هایده", "title": "Aziztarin", "isrc": "USBMF9120635",
           "hub": {"actions": [{"type": "uri", "uri": "spotify:track:1vScd1irK1jt3McYg8hwqt"}]}}
    bb._remember_engine_links("هایده", "Aziztarin", None, shz, None)
    url = await bb.resolve_spotify_track_url("هایده - Aziztarin")
    check("shazam hub uri + title-only query parse", url == AZIZ)

    # 4) Losing engine's wrong-song link is NOT remembered
    bb._SPOTIFY_LINK_CACHE.clear()
    wrong = {"artist": "Someone Else", "title": "Other Song",
             "spotify": {"external_urls": {"spotify": "https://open.spotify.com/track/AAAAAAAAAAAAAAAAAAAAAA"}}}
    bb._remember_engine_links("هایده", "Aziztarin", wrong, None, None)
    orig_fb = bb._spotify_fallback_lookup
    bb._spotify_fallback_lookup = lambda a, t, isrc=None: None
    try:
        url = await bb.resolve_spotify_track_url("", artist="هایده", title="Aziztarin")
    finally:
        bb._spotify_fallback_lookup = orig_fb
    check("wrong-engine link ignored + fallback miss -> None", url is None)

    # 5) Fallback hit (mocked) + send; fallback miss -> silence
    bb._SPOTIFY_LINK_CACHE.clear()
    bb._spotify_fallback_lookup = lambda a, t, isrc=None: AZIZ
    try:
        ctx = FakeCtx()
        await bb.send_spotify_link_if_available(2, ctx, "هایده - Aziztarin")
        check("fallback hit sent", ctx.bot.sent == [(2, f"🟢 اسپاتیفای:\n{AZIZ}")])
    finally:
        bb._spotify_fallback_lookup = orig_fb
    bb._SPOTIFY_LINK_CACHE.clear()
    bb._spotify_fallback_lookup = lambda a, t, isrc=None: None
    try:
        ctx = FakeCtx()
        await bb.send_spotify_link_if_available(3, ctx, "ناشناخته - هیچی")
        check("fallback miss -> no message at all", ctx.bot.sent == [])
    finally:
        bb._spotify_fallback_lookup = orig_fb

    # 6) oEmbed verification: match accepted, wrong track rejected
    orig_oe = bb._spotify_oembed
    bb._spotify_oembed = lambda tid: ("Aziztarin", "Hayedeh")
    try:
        check("oembed verify match (هایده=Hayedeh)",
              bb._verify_spotify_candidate("1vScd1irK1jt3McYg8hwqt", "هایده", "Aziztarin") == AZIZ)
        check("oembed verify wrong title rejected",
              bb._verify_spotify_candidate("1vScd1irK1jt3McYg8hwqt", "هایده", "Soghati") is None)
        check("oembed verify wrong artist rejected",
              bb._verify_spotify_candidate("1vScd1irK1jt3McYg8hwqt", "Homeyra", "Aziztarin") is None)
    finally:
        bb._spotify_oembed = orig_oe

    # 7) AudD without spotify field: isrc/apple remembered for fallback
    bb._SPOTIFY_LINK_CACHE.clear()
    audd2 = {"artist": "هایده", "title": "Aziztarin",
             "apple_music": {"url": "https://music.apple.com/x", "isrc": "USBMF9120635"}}
    bb._remember_engine_links("هایده", "Aziztarin", audd2, None, None)
    ent = bb._SPOTIFY_LINK_CACHE[bb._song_cache_key("هایده", "Aziztarin")]
    check("audd no-spotify -> isrc remembered", ent.get("isrc") == "USBMF9120635" and not ent.get("url"))

    # 8) Spotify official search (embed anon token): Fadaei - Azadi case
    #    2026-12-12 — track IS on Spotify, MusicBrainz has no record.
    music = bb._music
    AZADI = "https://open.spotify.com/track/22ggCD7PmMhQLIibG0FTu8"
    orig_tok, orig_items = music._spotify_anon_token, music._spotify_search_items
    music._spotify_anon_token = lambda force=False: "tok"
    seen_queries = []

    def fake_items(query, token):
        seen_queries.append(query)
        if query.startswith("isrc:"):
            return [{"id": "22ggCD7PmMhQLIibG0FTu8", "name": "Azadi",
                     "artists": [{"name": "Fadaei"}],
                     "duration_ms": 180338,
                     "album": {"name": "Rend"},
                     "external_ids": {"isrc": "USCGH2606125"}}]
        return [{"id": "00eAIGpo3ioA7dwQS7KMvF", "name": "Azadi",
                 "artists": [{"name": "Khojaste"}], "duration_ms": 218345,
                 "album": {"name": "Azadi"}, "external_ids": {}}]

    music._spotify_search_items = fake_items
    try:
        url = music.spotify_search_url("Azadi", "Fadaei",
                                       isrc="USCGH2606125", want_dur=180,
                                       album="Rend")
        check("spotify search ISRC -> Azadi track", url == AZADI)
        check("spotify search asked ISRC first",
              seen_queries and seen_queries[0] == "isrc:USCGH2606125")
        # wrong-artist same-title candidate must be rejected
        music._spotify_search_items = lambda q, t: fake_items("x", t)
        url = music.spotify_search_url("Azadi", "Fadaei", want_dur=180)
        check("spotify search wrong artist/duration rejected", url is None)
    finally:
        music._spotify_anon_token, music._spotify_search_items = \
            orig_tok, orig_items

    # 9) Dossier (fetch_full_info) fills Spotify even when source is
    #    YouTube/Deezer — never "Spotify: ---" for a track on Spotify.
    orig = (music._deezer_full, music._itunes_full, music._mb_full,
            music._mb_search_full, music.spotify_search_url)
    music._deezer_full = lambda *a, **k: {
        "isrc": "USCGH2606125", "album": "Rend",
        "deezer_url": "https://www.deezer.com/track/3758502562"}
    music._itunes_full = lambda *a, **k: {}
    music._mb_full = lambda isrc: {}
    music._mb_search_full = lambda *a, **k: {}
    music.spotify_search_url = lambda *a, **k: AZADI
    try:
        info = music.fetch_full_info(
            "Azadi", "Fadaei",
            {"title": "Azadi", "artist": "Fadaei", "duration": "3:00",
             "sid": "yt:stjxXmZNdC8"})
        check("dossier spotify_url filled from search",
              info.get("spotify_url") == AZADI)
        check("dossier text shows spotify link, not ---",
              f"Spotify: {AZADI}" in music.build_dossier(info))
    finally:
        (music._deezer_full, music._itunes_full, music._mb_full,
         music._mb_search_full, music.spotify_search_url) = orig

    print(f"\nALL PASS ({len(passed)})")


if __name__ == "__main__":
    asyncio.run(main())
