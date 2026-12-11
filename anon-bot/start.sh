#!/bin/bash
# One Railway service: NOIR API (public, $PORT) + anon bot (polling)
# + isolated yt-dlp download worker (unix socket).
set -u
cd "$(dirname "$0")"

export DATA_DIR="${DATA_DIR:-/data}"
export NOIR_DB_PATH="${NOIR_DB_PATH:-$DATA_DIR/bot.db}"
export DL_WORKER_SOCK="${DL_WORKER_SOCK:-/tmp/dl-worker.sock}"
export DL_OUT_DIR="${DL_OUT_DIR:-/tmp/dl-out}"
mkdir -p "$DATA_DIR" "$DL_OUT_DIR" "$DATA_DIR/xdg"

# Self-heal a volume filled by an earlier oversized/partial Argos
# bootstrap (500 MB trial volume): if $DATA_DIR/argos exists but its
# marker is missing or does not match the desired pairs, delete the
# whole argos dir to reclaim space before anything else writes.
# bot.db / bot_persistence.pickle / .bot_token are never touched.
# Stale *.tmp files in DATA_DIR (interrupted seed writes) go too.
ARGOS_PAIRS="${ARGOS_PAIRS:-fa_en,en_fa}"
export ARGOS_PAIRS
desired_pairs="$(printf '%s' "$ARGOS_PAIRS" | tr ',' '\n' | sed 's/ //g' | sort | paste -sd, -)"
if [ -d "$DATA_DIR/argos" ]; then
  marker="$(cat "$DATA_DIR/argos/.pairs" 2>/dev/null || true)"
  if [ "$marker" != "$desired_pairs" ]; then
    echo "[argos] marker '${marker:-<missing>}' != desired '$desired_pairs'; wiping $DATA_DIR/argos to reclaim space"
    rm -rf "$DATA_DIR/argos"
  fi
fi
rm -f "$DATA_DIR"/*.tmp
mkdir -p "$DATA_DIR/argos/packages"

# DB seed migration: if DB_SEED_URL / PERSIST_SEED_URL are set and the
# target file does not exist yet, download base64 text and decode into
# place before starting bot/api. Existing files are never overwritten
# UNLESS FORCE_SEED=1 (cutover re-seed): then existing file is backed
# up to <dest>.pre-force-seed and replaced by the seed. Remove
# FORCE_SEED after the forced boot or every restart re-seeds.
# Download/decode failure logs loudly but boot continues (existing
# file kept untouched on failure).
seed_file() {
  url="$1"; dest="$2"; label="$3"
  if [ -n "$url" ] && { [ ! -f "$dest" ] || [ "${FORCE_SEED:-0}" = "1" ]; }; then
    echo "[seed] $label downloading seed (FORCE_SEED=${FORCE_SEED:-0})..."
    tmp="$(mktemp)"
    if python3 -c 'import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$url" "$tmp" \
       && base64 -d "$tmp" > "$dest.tmp" && [ -s "$dest.tmp" ]; then
      if [ -f "$dest" ]; then
        cp -a "$dest" "$dest.pre-force-seed"
        echo "[seed] $label existing file backed up to $dest.pre-force-seed"
      fi
      mv "$dest.tmp" "$dest"
      echo "[seed] $label seeded ($(stat -c%s "$dest") bytes)"
    else
      echo "[seed] ERROR: $label seed download/decode FAILED, continuing boot with existing file" >&2
      rm -f "$dest.tmp"
    fi
    rm -f "$tmp"
  fi
}
seed_file "${DB_SEED_URL:-}" "$DATA_DIR/bot.db" "bot.db"
seed_file "${PERSIST_SEED_URL:-}" "$DATA_DIR/bot_persistence.pickle" "bot_persistence.pickle"

# BOT_TOKEN seed: dashboard setup needs no secret typing. If BOT_TOKEN
# env is empty, load from $DATA_DIR/.bot_token if present, else download
# base64 text from TOKEN_SEED_URL, decode, persist chmod 600, export.
# Never log the value.
if [ -z "${BOT_TOKEN:-}" ]; then
  if [ -s "$DATA_DIR/.bot_token" ]; then
    BOT_TOKEN="$(cat "$DATA_DIR/.bot_token")"
    export BOT_TOKEN
    echo "[seed] BOT_TOKEN loaded from volume file"
  elif [ -n "${TOKEN_SEED_URL:-}" ]; then
    echo "[seed] BOT_TOKEN missing, downloading seed..."
    tmp="$(mktemp)"
    if python3 -c 'import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$TOKEN_SEED_URL" "$tmp" \
       && base64 -d "$tmp" > "$DATA_DIR/.bot_token.tmp" && [ -s "$DATA_DIR/.bot_token.tmp" ]; then
      mv "$DATA_DIR/.bot_token.tmp" "$DATA_DIR/.bot_token"
      chmod 600 "$DATA_DIR/.bot_token"
      BOT_TOKEN="$(cat "$DATA_DIR/.bot_token")"
      export BOT_TOKEN
      echo "[seed] BOT_TOKEN seeded and persisted to volume"
    else
      echo "[seed] ERROR: BOT_TOKEN seed download/decode FAILED, continuing boot without it" >&2
      rm -f "$DATA_DIR/.bot_token.tmp"
    fi
    rm -f "$tmp"
  else
    echo "[seed] WARNING: BOT_TOKEN env empty and no TOKEN_SEED_URL set" >&2
  fi
fi

# Argos fa<->en pair only by default (~262 MB; ARGOS_PAIRS overrides)
# downloads into the volume in the background; other languages and the
# pre-download window use the LLM/MyMemory fallback. Bootstrap checks
# free space first and never crashes the app.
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
