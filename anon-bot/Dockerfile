FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

WORKDIR /app

# ffmpeg: yt-dlp post-processing for the download worker.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY anon_bot.py noir_core.py noir_api.py noir_catalog.py noir_extra.py noir_rooms.py noir_mirror.py noir_owner.py noir_x2.py x2_shell.html dl_worker.py argos_bootstrap.py start.sh ./
COPY web ./web
RUN chmod +x start.sh

# Railway volume must be mounted at /data (bot.db, persistence, Argos models).
CMD ["bash", "start.sh"]
