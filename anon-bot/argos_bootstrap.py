"""Download Argos Translate packages into the volume on first boot.

The bot offers 16 languages; Argos pivots through English, so we need
<lang>->en and en-><lang> for every language except en (~30 packages,
~3.4 GB total). Runs in the background from start.sh: until it finishes,
the translator falls back to LLM/MyMemory exactly as it does today.
Idempotent: already-installed pairs are skipped, so restarts are cheap.
"""
import os
import sys

LANGS = ["fa", "ar", "tr", "de", "fr", "es", "ru", "it", "pt", "zh",
         "ja", "ko", "hi", "nl", "ur"]


def main() -> int:
    data_dir = os.getenv("DATA_DIR", "/data")
    os.environ.setdefault("ARGOS_PACKAGES_DIR",
                          os.path.join(data_dir, "argos", "packages"))
    os.environ.setdefault("XDG_DATA_HOME", os.path.join(data_dir, "xdg"))
    os.makedirs(os.environ["ARGOS_PACKAGES_DIR"], exist_ok=True)
    try:
        import argostranslate.package as pkg
    except Exception as exc:  # pragma: no cover
        print(f"[argos] import failed: {exc}", flush=True)
        return 1
    installed = {(p.from_code, p.to_code) for p in pkg.get_installed_packages()}
    wanted = [(c, "en") for c in LANGS] + [("en", c) for c in LANGS]
    missing = [pair for pair in wanted if pair not in installed]
    if not missing:
        print("[argos] all packages already installed", flush=True)
        return 0
    print(f"[argos] downloading {len(missing)} packages...", flush=True)
    pkg.update_package_index()
    available = {(p.from_code, p.to_code): p for p in pkg.get_available_packages()}
    failed = []
    for pair in missing:
        p = available.get(pair)
        if p is None:
            failed.append(pair)
            continue
        try:
            pkg.install_from_path(p.download())
            print(f"[argos] installed {pair[0]}->{pair[1]}", flush=True)
        except Exception as exc:
            print(f"[argos] {pair} failed: {exc}", flush=True)
            failed.append(pair)
    print(f"[argos] done, failed={failed}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
