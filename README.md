<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0b0b0f,45:7a0c0c,100:ee3a3a&height=230&section=header&text=%F0%9F%91%91%20KING%20DOWNLOADER&fontSize=54&fontColor=ffffff&fontAlignY=38&desc=Telegram%27s%20most%20overbuilt%20media%20bot&descAlignY=58&descSize=18&animation=fadeIn" width="100%"/>

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=700&size=21&duration=2600&pause=900&color=EE3A3A&center=true&vCenter=true&width=760&lines=YouTube+%E2%80%A2+Instagram+%E2%80%A2+TikTok+%E2%80%A2+Spotify;Files+up+to+2+GB+%E2%80%94+sent+in+ONE+message;Instant+song+identification+%F0%9F%8E%B5;Full+song+dossier+%2B+synced+lyrics;Movie+finder+from+a+single+reel+%F0%9F%8E%AC;Zero+ads.+Zero+limits.+Just+send+the+link." alt="Typing SVG"/>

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

</div>

---

## ⚡ What is this?

**King Downloader** is a private, full-power Telegram media bot. Send it a link — it hunts down the
best available quality, downloads it, and delivers it back **inside Telegram**, even when the file
is **2 GB**. No sketchy websites, no ads, no "click here and wait 30 seconds" nonsense.

> 🎯 One link in → one perfect file out.

---

## 🔥 Features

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

---

## 🏗️ Architecture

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

---

## 🛠️ Tech stack

<div align="center">
<img src="https://skillicons.dev/icons?i=python,docker,telegram,githubactions,linux,git,github&theme=dark"/>
</div>

- **python-telegram-bot** (async) with a **local Bot API server** for 2 GB uploads
- **yt-dlp** with per-platform tuned extractors & client rotation
- **Telethon** harvest session for the Genesis fast lane
- **Xray-core** sidecar tunnel for region-locked platforms
- **Docker** image built by GitHub Actions → GHCR → **Railway**
- All secrets are injected via **environment variables** — nothing sensitive lives in this repo 🔐

---

## 🚀 Deployment

```bash
# The image is published automatically on every push:
ghcr.io/parham101112131415/railway:latest
```

Configuration is 100% environment-driven (`BOT_TOKEN`, API keys, session strings,
cookie payloads and tunnel config are all supplied as variables at runtime).

---

<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:ee3a3a,55:7a0c0c,100:0b0b0f&height=140&section=footer&text=Built%20with%20obsession%20by%20Parham&fontSize=24&fontColor=ffffff&animation=fadeIn" width="100%"/>

**👑 King Downloader** — *send the link, keep the file.*

</div>
