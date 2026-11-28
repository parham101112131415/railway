<div align="center">

<img src="assets/banner.svg" width="100%" alt="King Downloader"/>

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=700&size=21&duration=2400&pause=800&color=EE3A3A&center=true&vCenter=true&width=780&lines=YouTube+%E2%80%A2+Instagram+%E2%80%A2+TikTok+%E2%80%A2+Spotify;Files+up+to+2+GB+%E2%80%94+sent+in+ONE+message+%F0%9F%93%A6;Reel+in+%E2%86%92+song+identified+in+seconds+%F0%9F%8E%B5;Full+dossier+%2B+synced+lyrics+%F0%9F%8E%A4;One+reel+%E2%86%92+the+whole+movie+found+%F0%9F%8E%AC;No+ads.+No+limits.+No+mercy.+%F0%9F%91%91" alt="Typing SVG"/>

<br/>

<img src="https://img.shields.io/badge/Python-3.12-0b0b0f?style=for-the-badge&logo=python&logoColor=ee3a3a"/>
<img src="https://img.shields.io/badge/Telegram-Bot_API_10.3-0b0b0f?style=for-the-badge&logo=telegram&logoColor=ee3a3a"/>
<img src="https://img.shields.io/badge/yt--dlp-latest-0b0b0f?style=for-the-badge&logo=youtube&logoColor=ee3a3a"/>
<img src="https://img.shields.io/badge/Docker-GHCR-0b0b0f?style=for-the-badge&logo=docker&logoColor=ee3a3a"/>
<img src="https://img.shields.io/badge/Deployed_on-Railway-0b0b0f?style=for-the-badge&logo=railway&logoColor=ee3a3a"/>
<img src="https://img.shields.io/badge/Max_file_size-2_GB-ee3a3a?style=for-the-badge&logo=telegram"/>

<br/><br/>

<a href="README-FA.md"><img src="https://img.shields.io/badge/%F0%9F%87%AE%F0%9F%87%B7_%D9%86%D8%B3%D8%AE%D9%87_%D9%81%D8%A7%D8%B1%D8%B3%DB%8C-README--FA.md-0b0b0f?style=flat-square"/></a>
<img src="https://komarev.com/ghpvc/?username=parham101112131415&repo=railway&label=REPO%20VIEWS&color=ee3a3a&style=flat-square"/>

<br/>

<img src="assets/status.svg" width="100%" alt="Bot status: online"/>

<img src="assets/bat.svg" width="100%" alt="The bat passes by"/>

</div>

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-action.svg" width="100%" alt="See it in action"/>

<div align="center">
<img src="assets/demo.gif" width="760" alt="Live demo: link in, 1.42 GB file out — in one message"/>
<br/>
<i>That progress bar is real. That 1.42 GB arrived in a <b>single</b> Telegram message.</i>
</div>

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-song.svg" width="100%" alt="Song ID — live"/>

<div align="center">
<img src="assets/eq.svg" width="100%" alt="Now identifying"/>
<br/>
<img src="assets/song.gif" width="760" alt="Song ID demo: reel in, exact song + dossier + synced lyrics out"/>
<br/>
<i>A real case: this exact reel stumped everyone — the bot named it in seconds, at 100% match.</i>
</div>

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-movie.svg" width="100%" alt="Movie finder — live"/>

<div align="center">
<img src="assets/movie.gif" width="760" alt="Movie finder demo: reel frames scanned, full movie card delivered"/>
<br/>
<i>Four frames are all it needs. Poster, ratings, cast — delivered as one card.</i>
</div>

<img src="assets/divider.svg" width="100%"/>

## ⚡ What is this?

**King Downloader** is a private, full-power Telegram media bot. Send it a link — it hunts down the
best available quality, downloads it, and delivers it back **inside Telegram**, even when the file
is **2 GB**. No sketchy websites, no ads, no "click here and wait 30 seconds" nonsense.

> 🎯 One link in → one perfect file out.

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-features.svg" width="100%" alt="Features"/>

| | |
|---|---|
| 🎬 **Multi-platform downloads** | YouTube, Instagram (reels, posts, profiles), TikTok, Spotify & more |
| 💎 **Real quality menu** | 144p → 720p and beyond — the *actual* best encode, picked by bitrate, not by label |
| 📦 **2 GB single sends** | Local Bot API server — huge files arrive in **one message**, no splitting |
| 🧩 **Smart chunked delivery** | Oversized videos are split into parts measured against live free disk space |
| 🎵 **Song identification** | AudD + ACRCloud fingerprinting — send a reel, get the exact song |
| 📋 **Full song dossier** | Artist, album, release date, ISRC, genre, Deezer / iTunes / MusicBrainz data merged into one card |
| 🎤 **Synced lyrics** | LRCLIB + Genius with artist/title scoring — the *right* "Hello", every time |
| 🎬 **Movie finder** | Send a reel → frames are analysed → full movie card with poster, ratings & plot |
| 👤 **Instagram dossiers** | Profile photo in HD + account creation-date estimation |
| ✂️ **Trim & cut** | Download exactly the seconds you need |
| 📝 **Subtitles & summaries** | Auto subtitles, AI summaries and Q&A on videos |
| 🔗 **Share links** | Password-protected expiring links to anything you downloaded |
| 🛡️ **Access control panel** | Per-user permission toggles — 16 granular permissions, owner-managed |
| 🚀 **Genesis fast lane** | Instant delivery for cached/known media — no waiting on re-downloads |

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-arch.svg" width="100%" alt="Architecture"/>

```mermaid
flowchart LR
    U["👤 User"] -->|link| B["🤖 Bridge Bot<br/>python-telegram-bot"]
    B --> L["📡 Local Bot API<br/>2 GB uploads"]
    B --> D["⬇️ Downloader<br/>yt-dlp engine"]
    D --> X["🛡️ Xray tunnel<br/>IG / TikTok egress"]
    D --> G["⚡ Genesis harvester<br/>Telethon fast lane"]
    B --> S["🎵 Song ID<br/>AudD • ACRCloud"]
    B --> M["🎬 Movie ID<br/>TMDB • OMDB"]
    B --> DB[("🗄️ File cache<br/>file_id reuse")]
```

<div align="center">
<img src="assets/terminal.svg" width="100%" alt="Live session terminal"/>
</div>

<img src="assets/divider.svg" width="100%"/>

## 📊 The forge behind the crown

<div align="center">
<img height="165" src="https://github-readme-stats.vercel.app/api?username=parham101112131415&show_icons=true&theme=radical&bg_color=0b0b0f&title_color=ee3a3a&icon_color=ee3a3a&text_color=ffffff&border_color=ee3a3a"/>
<img height="165" src="https://github-readme-stats.vercel.app/api/top-langs/?username=parham101112131415&layout=compact&theme=radical&bg_color=0b0b0f&title_color=ee3a3a&text_color=ffffff&border_color=ee3a3a"/>
<br/>
<img src="https://streak-stats.demolab.com?user=parham101112131415&theme=radical&background=0b0b0f&ring=ee3a3a&fire=ee3a3a&currStreakLabel=ee3a3a&sideLabels=ffffff&currStreakNum=ffffff&sideNums=ffffff&dates=8a8a96&border=ee3a3a"/>
<br/>
<img src="https://github-readme-activity-graph.vercel.app/graph?username=parham101112131415&bg_color=0b0b0f&color=ffb3ab&line=ee3a3a&point=ffffff&area=true&area_color=ee3a3a&hide_border=true&title_color=ee3a3a" width="92%"/>
<br/>
<img src="https://github-profile-trophy.vercel.app/?username=parham101112131415&theme=radical&no-frame=true&column=6&margin-w=8&title=Commit,Repository,Star,Follower,Issue,PullRequest"/>
<br/>
<img src="https://raw.githubusercontent.com/parham101112131415/railway/output/github-contribution-grid-snake-dark.svg" width="92%" alt="The snake eats the contribution graph"/>
<br/>
<a href="https://github.com/parham101112131415/railway"><img height="120" src="https://github-readme-stats.vercel.app/api/pin/?username=parham101112131415&repo=railway&theme=radical&bg_color=0b0b0f&title_color=ee3a3a&text_color=ffffff&border_color=ee3a3a"/></a>
<a href="https://github.com/parham101112131415/parham-3x-ui"><img height="120" src="https://github-readme-stats.vercel.app/api/pin/?username=parham101112131415&repo=parham-3x-ui&theme=radical&bg_color=0b0b0f&title_color=ee3a3a&text_color=ffffff&border_color=ee3a3a"/></a>
</div>

<img src="assets/divider.svg" width="100%"/>

<img src="assets/h-stack.svg" width="100%" alt="Tech stack"/>

<div align="center">
<img src="https://skillicons.dev/icons?i=python,docker,telegram,githubactions,linux,git,github&theme=dark"/>
</div>

<img src="assets/marquee.svg" width="100%" alt="Tech marquee"/>

- **python-telegram-bot** (async) with a **local Bot API server** for 2 GB uploads
- **yt-dlp** with per-platform tuned extractors & client rotation
- **Telethon** harvest session for the Genesis fast lane
- **Xray-core** sidecar tunnel for region-locked platforms
- **Docker** image built by GitHub Actions → GHCR → **Railway**
- All secrets are injected via **environment variables** — nothing sensitive lives in this repo 🔐

<img src="assets/divider.svg" width="100%"/>

## 🚀 Deployment

```bash
# The image is published automatically on every push:
ghcr.io/parham101112131415/railway:latest
```

Configuration is 100% environment-driven (`BOT_TOKEN`, API keys, session strings,
cookie payloads and tunnel config are all supplied as variables at runtime).

<img src="assets/waves.svg" width="100%"/>

<div align="center">

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=600&size=17&duration=2200&pause=1200&color=FF6A3D&center=true&vCenter=true&width=600&lines=Thanks+for+stopping+by+%F0%9F%91%8B;Now+go+send+the+bot+a+link.+%F0%9F%91%91" alt="Thanks"/>

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:ee3a3a,55:7a0c0c,100:0b0b0f&height=160&section=footer&text=Built%20with%20obsession%20by%20Parham&fontSize=24&fontColor=ffffff&fontAlignY=82&animation=fadeIn" width="100%"/>

**👑 King Downloader** — *send the link, keep the file.*

</div>
