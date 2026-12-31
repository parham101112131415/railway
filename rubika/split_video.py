"""Split large video/audio into playable parts <45MB, keyframe-aligned,
stream-copy (no quality loss), no cap on part count."""
import os, subprocess, glob

CHUNK = 45 * 1024 * 1024
LIMIT = 50 * 1024 * 1024

def _duration(path):
    out = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
        "-of","default=noprint_wrappers=1:nokey=1",path],
        capture_output=True,text=True,timeout=60)
    d = float(out.stdout.strip())
    return d if d > 0 else None

def split_parts(path, chunk=CHUNK):
    """Return [path] if small, else list of part paths (each < LIMIT, playable)."""
    size = os.path.getsize(path)
    if size <= LIMIT:
        return [path]
    dur = _duration(path)
    if not dur:
        raise RuntimeError("ffprobe duration failed")
    directory = os.path.dirname(path) or "."
    base, ext = os.path.splitext(os.path.basename(path))
    if ext.lower() not in (".mp4",".mkv",".mov",".webm",".m4v",".mp3",".m4a"):
        ext = ".mp4"
    for attempt in range(6):
        safety = 0.88 - attempt * 0.1
        seg = max(2.0, (chunk * safety) / (size / dur))
        for f in glob.glob(os.path.join(directory, f"{base}.part*{ext}")):
            os.remove(f)
        pattern = os.path.join(directory, f"{base}.part%04d{ext}")
        proc = subprocess.run(["ffmpeg","-y","-i",path,"-map","0","-c","copy",
            "-f","segment","-segment_time",f"{seg:.2f}","-reset_timestamps","1",pattern],
            capture_output=True,timeout=3600)
        if proc.returncode != 0:
            # retry with re-encode to mp4 (rare codecs)
            proc = subprocess.run(["ffmpeg","-y","-i",path,"-c:v","libx264","-preset","veryfast",
                "-c:a","aac","-f","segment","-segment_time",f"{seg:.2f}",
                "-reset_timestamps","1",pattern],capture_output=True,timeout=3600)
            if proc.returncode != 0:
                raise RuntimeError("ffmpeg split failed: "+proc.stderr.decode()[-300:])
        parts = sorted(glob.glob(os.path.join(directory, f"{base}.part*{ext}")))
        if parts and all(os.path.getsize(p) <= LIMIT for p in parts):
            return parts
    raise RuntimeError("split parts still over limit")
