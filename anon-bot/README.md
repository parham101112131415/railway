# NOIR anon bot + miniapp — Railway package

One service runs everything: `noir_api` (FastAPI, public on `$PORT`),
`anon_bot.py` (Telegram polling) and `dl_worker.py` (isolated yt-dlp
download worker over a unix socket). `start.sh` launches all three;
the API stays in the foreground for Railway healthchecks
(`/api/health`).

## Railway setup

1. New service from this directory (Dockerfile builder, see `railway.json`).
2. **Volume**: attach a volume mounted at **`/data`** (≥5 GB: bot.db +
   persistence + ~3.4 GB Argos models).
3. **Networking**: generate a public domain; that domain is the miniapp URL.
4. **Variables** (names only — copy values from the current VM `.env`):
   - `BOT_TOKEN` (required)
   - `OWNER_IDS` (required, comma-separated dual owners)
   - `OWNER_ID` (legacy fallback, keep as-is)
   - `PARHAM_ID`
   - `NOIR_WEBAPP_URL` = `https://<railway-domain>/` (set after domain exists, then redeploy/restart)
   - Optional: `CHANNEL`, `CHANNEL_LINK`, `NOIR_DAILY_XP_CAP`, `NOIR_DAILY_COIN_CAP`
   - Provided by Railway: `PORT`. Defaults in code: `DATA_DIR=/data`,
     `NOIR_DB_PATH=/data/bot.db`, `DL_WORKER_SOCK`, `DL_OUT_DIR`.
5. First boot downloads Argos Translate packages (~30 packages, ~3.4 GB)
   into `/data/argos/packages` in the background. Until that finishes the
   translator uses its LLM/MyMemory fallbacks. Later boots skip installed
   packages.

## Cutover (VM bot still running until then)

1. Deploy on Railway with `SKIP_BOT=1` first; verify `https://<domain>/api/health`.
2. Copy current `bot.db` (+ `bot_persistence.pickle`) from the VM into the
   Railway volume `/data/` (e.g. via a one-off `railway run`/SSH or upload),
   so users/XP/settings carry over.
3. Set `NOIR_WEBAPP_URL`, remove `SKIP_BOT`, redeploy.
4. **Stop the VM `anon-bot` service immediately** — Telegram polling allows
   only one consumer; two pollers = 409 conflicts and lost updates.
   Keep VM `noir-api`/tunnel until the miniapp button is verified on the
   Railway domain, then disable them.

## Risks / notes

- Downloader: YouTube/Instagram often login-wall datacenter IPs (Railway
  included) — same limitation as the VM today.
- Argos first-boot download needs outbound internet and ~3.4 GB volume;
  translator is degraded (fallback only) until it completes.
- `dl_worker.py` no longer runs in a separate mount namespace (single
  container); it still only receives allowlisted URLs over a unix socket,
  but a yt-dlp exploit would share the container. Accepted tradeoff for
  one-service deployment; split into a second Railway service if wanted.
- SQLite on the volume: bot + API share `bot.db` (WAL). Fine at this scale;
  don't run two replicas.
