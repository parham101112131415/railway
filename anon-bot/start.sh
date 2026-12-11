#!/bin/bash
# One Railway service: NOIR API (public, $PORT) + anon bot (polling)
# + isolated yt-dlp download worker (unix socket).
set -u
cd "$(dirname "$0")"

export DATA_DIR="${DATA_DIR:-/data}"
export NOIR_DB_PATH="${NOIR_DB_PATH:-$DATA_DIR/bot.db}"
export DL_WORKER_SOCK="${DL_WORKER_SOCK:-/tmp/dl-worker.sock}"
export DL_OUT_DIR="${DL_OUT_DIR:-/tmp/dl-out}"
mkdir -p "$DATA_DIR" "$DL_OUT_DIR" "$DATA_DIR/argos/packages" "$DATA_DIR/xdg"

# Argos models (~3.4 GB) download into the volume in the background;
# translator falls back to LLM/MyMemory until they land.
if [ "${SKIP_ARGOS:-0}" != "1" ]; then
  python -u argos_bootstrap.py &
fi

# Download worker (yt-dlp). SKIP_DL_WORKER=1 disables (local tests).
if [ "${SKIP_DL_WORKER:-0}" != "1" ]; then
  python -u dl_worker.py &
fi

# Anon bot polling. SKIP_BOT=1 disables (local boot test / API-only).
if [ "${SKIP_BOT:-0}" != "1" ]; then
  python -u anon_bot.py &
fi

# API in foreground so Railway healthchecks / logs track it.
exec python -m uvicorn noir_api:app --host 0.0.0.0 --port "${PORT:-8000}"
