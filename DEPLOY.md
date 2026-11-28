# 🚀 Deployment Guide — From Zero

Deploy your own **King Downloader** bot on [Railway](https://railway.com) — no server to manage, everything runs from environment variables.

This guide assumes you know **nothing**. Follow it top to bottom and your bot will be online.

---

## What you are deploying

A Telegram bot that:

- Downloads from YouTube / Instagram / TikTok and more — files up to **2 GB**, sent as a single message
- Identifies songs from reels and voice messages (AudD + ACRCloud)
- Finds movies from a few frames of a clip (TMDB / OMDB + an AI vision model)
- Uses a **local Telegram Bot API server** (that's how 2 GB uploads are possible) and an optional **Xray tunnel** for region-locked platforms

The bot is **whitelist-gated**: it only answers the owner IDs you configure. Nobody else can use your instance.

---

## Before you start — accounts you will need

| # | Account | Cost | Used for |
|---|---------|------|----------|
| 1 | Telegram | free | The bot itself + your owner account |
| 2 | [Railway](https://railway.com) | trial / hobby | Hosting |
| 3 | [AudD](https://audd.io) | free trial | Song recognition |
| 4 | [ACRCloud](https://www.acrcloud.com) | free tier | Song recognition (second engine) |
| 5 | [Groq](https://console.groq.com) | free tier | Voice transcription + AI text |
| 6 | [Google Cloud](https://console.cloud.google.com) | free | YouTube Data API keys |
| 7 | [Google AI Studio](https://aistudio.google.com) | free | Gemini API key (movie module) |
| 8 | [TMDB](https://www.themoviedb.org) | free | Movie data |
| 9 | [OMDB](https://www.omdbapi.com) | free | Movie ratings |
| 10 | [OpenRouter](https://openrouter.ai) | free models exist | Movie-frame identification |
| 11 | [Apify](https://apify.com) | free tier | Extra platform scrapers |

You can skip some of them — see **Required vs optional** below. The bot starts fine with only the *Required* set; the matching features simply turn off when a key is missing.

---

## Step 1 — Get the code onto Railway

1. **Fork this repository** to your own GitHub account (button at the top right of the repo page).
2. Go to [railway.com](https://railway.com) → sign in with GitHub.
3. **New Project → Deploy from GitHub repo** → pick your fork.
4. Railway detects the `Dockerfile` and builds the image automatically. The first build takes a few minutes.

> The image is published by GitHub Actions to GHCR on every push, so later updates are just: push to your fork → Railway redeploys.

---

## Step 2 — Create your bot (BotFather)

1. Open Telegram and talk to **[@BotFather](https://t.me/BotFather)**.
2. Send `/newbot`, choose a name and a username (must end in `bot`).
3. BotFather gives you a **token** that looks like `123456789:AAE...`. Keep it secret — this becomes `BOT_TOKEN`.

Also get **your own Telegram user ID**: talk to **[@userinfobot](https://t.me/userinfobot)** — it replies with a number. This becomes `OWNER_ID`. Without it, the bot won't answer you (it's whitelist-gated by design).

---

## Step 3 — Telegram API ID + Hash (for the local Bot API server)

The 2 GB upload capability needs Telegram *app* credentials, separate from the bot token:

1. Go to [my.telegram.org](https://my.telegram.org) → log in with your phone number.
2. Open **API development tools** → create an app (any name/platform).
3. You get an **api_id** (a number) and an **api_hash** (a hex string) → these become `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`.

---

## Step 4 — Set the variables in Railway

Open your Railway service → **Variables** tab. You can add them one by one, or click **Raw Editor** and paste the whole template below, then fill in the values:

```env
BOT_TOKEN=
OWNER_ID=
ADMIN_ID=
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
DOWNLOAD_DIR=/tmp/downloads
GENESIS_SESSION_STRING=
IG_COOKIES_TEXT=
MOVIE_IG_COOKIES_TEXT=
YT_COOKIES_TEXT=
XRAY_CLIENT_JSON=
AUDD_API_TOKEN=
ACR_ACCESS_KEY=
ACR_ACCESS_SECRET=
GROQ_API_KEY=
MOVIE_GROQ_API_KEY=
APIFY_API_TOKEN=
YOUTUBE_DATA_API_KEY=
YOUTUBE_SEARCH_API_KEY=
GEMINI_API_KEY=
TMDB_API_KEY=
OMDB_API_KEY=
OPENROUTER_API_KEY=
```

### Required vs optional

| Variable | Required? | If missing |
|----------|-----------|------------|
| `BOT_TOKEN` | ✅ **Required** | Bot cannot start at all |
| `OWNER_ID` | ✅ **Required** | Bot starts but answers nobody |
| `TELEGRAM_API_ID` + `TELEGRAM_API_HASH` | ✅ **Required** | Local Bot API won't run → uploads capped at 50 MB and slow |
| `DOWNLOAD_DIR` | preset | — (leave as `/tmp/downloads`) |
| `GENESIS_SESSION_STRING` | Optional | Genesis fast lane off; downloads use the normal path |
| `IG_COOKIES_TEXT` | Optional ⭐ | Instagram may rate-limit (HTTP 429) or refuse reels |
| `MOVIE_IG_COOKIES_TEXT` | Optional | Movie module's Instagram lane weakens |
| `YT_COOKIES_TEXT` | Optional | Some YouTube videos may hit bot-checks / age gates |
| `XRAY_CLIENT_JSON` | Optional ⭐ | Instagram/TikTok go direct; region locks and 429s more likely |
| `AUDD_API_TOKEN` | Optional | One song-recognition engine off |
| `ACR_ACCESS_KEY` + `ACR_ACCESS_SECRET` | Optional | Second song-recognition engine off |
| `GROQ_API_KEY` / `MOVIE_GROQ_API_KEY` | Optional | Voice transcription + AI summaries off |
| `APIFY_API_TOKEN` | Optional | Extra scraper fallbacks off |
| `YOUTUBE_DATA_API_KEY` | Optional | YouTube metadata lookups limited |
| `YOUTUBE_SEARCH_API_KEY` | Optional | In-bot YouTube search off (can reuse the key above) |
| `GEMINI_API_KEY` | Optional | Movie module AI features off |
| `TMDB_API_KEY` | Optional | Movie finder loses its main database |
| `OMDB_API_KEY` | Optional | Movie ratings missing |
| `OPENROUTER_API_KEY` | Optional | Movie-frame identification off |
| `ADMIN_ID` | Optional | Movie module admins; set it to the same ID as `OWNER_ID` |

`OWNER_ID` and `ADMIN_ID` accept one ID or several, comma-separated: `111111111,222222222`.

---

## Step 5 — Where each value comes from

### BOT_TOKEN
Step 2 above — from **@BotFather** in Telegram.

### OWNER_ID / ADMIN_ID
Your numeric Telegram ID — from **@userinfobot**.

### TELEGRAM_API_ID / TELEGRAM_API_HASH
Step 3 above — from **my.telegram.org → API development tools**.

### GENESIS_SESSION_STRING (optional)
A login session of *your own Telegram account*, used to fetch files through the Genesis channel bot at full speed. Generate it **on your own computer**:

```bash
pip install telethon
```

```python
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

with TelegramClient(StringSession(), YOUR_API_ID, "YOUR_API_HASH") as client:
    print(client.session.save())
```

Run it, enter your phone number and the login code Telegram sends you. The long string it prints is the value. ⚠️ It is a full login to your account — treat it like a password.

### IG_COOKIES_TEXT / MOVIE_IG_COOKIES_TEXT (optional)
Instagram session cookies in **Netscape format**:

1. Log into [instagram.com](https://www.instagram.com) in your desktop browser.
2. Install a cookies exporter extension (search your browser's store for **"Get cookies.txt"**).
3. On the Instagram tab, export the cookies and copy the **entire file text** into the variable.
4. You can paste the same export into both variables.

Cookies expire — when Instagram starts failing, export fresh ones and update the variable.

### YT_COOKIES_TEXT (optional)
Same method, but exported from [youtube.com](https://www.youtube.com) while logged in.

### XRAY_CLIENT_JSON (optional)
A client config for an [Xray](https://github.com/XTLS/Xray-core) outbound — the bot routes Instagram/TikTok traffic through it to dodge datacenter-IP rate limits. You get the values from **your own VPN server/panel** (e.g. a 3X-UI panel: your VLESS link contains address, port, UUID, path, host). Build a JSON like this:

```json
{
  "inbounds": [
    { "port": 10810, "listen": "127.0.0.1", "protocol": "socks", "settings": { "udp": true } }
  ],
  "outbounds": [
    {
      "protocol": "vless",
      "settings": {
        "vnext": [
          { "address": "YOUR_SERVER_HOST", "port": 443,
            "users": [ { "id": "YOUR_UUID", "encryption": "none" } ] }
        ]
      },
      "streamSettings": {
        "network": "ws",
        "security": "tls",
        "wsSettings": { "path": "/ws", "headers": { "Host": "YOUR_SERVER_HOST" } },
        "tlsSettings": { "serverName": "YOUR_SERVER_HOST" }
      }
    }
  ]
}
```

Keep the inbound port at **10810** — the bot expects the tunnel there. On startup the deploy log prints a line confirming the tunnel is up.

### AUDD_API_TOKEN
[audd.io](https://audd.io) → sign up → dashboard → your **API token**.

### ACR_ACCESS_KEY / ACR_ACCESS_SECRET
[acrcloud.com](https://www.acrcloud.com) → console → create a project (Audio & Video Recognition) → the project page shows **Access Key** and **Access Secret**.

### GROQ_API_KEY / MOVIE_GROQ_API_KEY
[console.groq.com](https://console.groq.com) → **API Keys** → create key. You can use the same key in both variables.

### APIFY_API_TOKEN
[apify.com](https://apify.com) → **Settings → API & Integrations** → your personal API token.

### YOUTUBE_DATA_API_KEY / YOUTUBE_SEARCH_API_KEY
1. [console.cloud.google.com](https://console.cloud.google.com) → create a project.
2. **APIs & Services → Library** → enable **YouTube Data API v3**.
3. **APIs & Services → Credentials → Create credentials → API key**.
4. Use that key for `YOUTUBE_DATA_API_KEY`. For `YOUTUBE_SEARCH_API_KEY` you can create a second key (separate quota) or reuse the same one.

### GEMINI_API_KEY
[aistudio.google.com](https://aistudio.google.com) → **Get API key** → create key.

### TMDB_API_KEY
[themoviedb.org](https://www.themoviedb.org) → sign up → **Settings → API** → request an API key (developer) → use the **v3 auth key**.

### OMDB_API_KEY
[omdbapi.com/apikey.aspx](https://www.omdbapi.com/apikey.aspx) → choose the free tier → the key arrives by email (click the activation link inside).

### OPENROUTER_API_KEY
[openrouter.ai](https://openrouter.ai) → **Keys** → create key.

---

## Step 6 — Deploy and verify

1. After setting the variables, Railway redeploys automatically (or press **Deploy**).
2. Open the deployment **Logs**. A healthy startup looks like this, in order:
   - the local Bot API server starts
   - the Xray tunnel line confirms it is up (only if you set `XRAY_CLIENT_JSON`)
   - the movie module loads
   - `Application started` and your bot's `@username` appears
   - steady `getUpdates` polling with `200 OK` responses
3. Open your bot in Telegram and send `/start` — it should greet you. Send it a YouTube link to test the full path.

As the owner you also get the `/users` panel inside the bot, where you can grant other people access permission-by-permission.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Deployment crashes immediately, token errors | `BOT_TOKEN` missing/wrong | Re-copy it from BotFather, no spaces |
| Bot online but ignores you | Your ID isn't in `OWNER_ID` | Get your ID from @userinfobot and set it |
| Uploads stuck at 50 MB / very slow | Local Bot API not running | Check `TELEGRAM_API_ID`/`TELEGRAM_API_HASH` |
| Instagram reels hang or fail | No/expired cookies, or datacenter IP limited | Fresh `IG_COOKIES_TEXT`; add `XRAY_CLIENT_JSON` |
| Song recognition never matches | Recognition keys missing | Set AudD and/or ACRCloud keys |
| Movie finder can't identify | No vision/database keys | Set `OPENROUTER_API_KEY` + `TMDB_API_KEY` |
| Everything worked, then IG broke overnight | Instagram killed the session | Export fresh cookies, update the variable, redeploy |

---

## 🔒 Security rules (read this!)

- **Never** put any of these values in the GitHub repo — variables live only in Railway. Anyone with your `BOT_TOKEN` or `GENESIS_SESSION_STRING` owns that account.
- If a token leaks: revoke it at the source (BotFather → `/revoke` for bot tokens) and set the new value in Railway.
- Your fork can stay public safely **only because** the secrets are in variables, not in code. Keep it that way.

---

*Built with obsession. Now go send your bot a link. 👑*
