"""Download a minimal set of Argos Translate packages into the volume.

Railway trial volume is only 500 MB, so by default ONLY the fa<->en pair
is installed (~131 MB per direction installed, ~262 MB total). Every
other language pair uses the bot's existing LLM/MyMemory fallback.
Override with ARGOS_PAIRS="fa_en,en_fa,tr_en,en_tr" if a bigger volume
is ever attached.

Runs in the background from start.sh and must NEVER crash the app:
every failure is logged and exits 0. Free space is checked before
downloading (estimated package size + 100 MB headroom); if there is
not enough room the download is skipped entirely.

On success a marker file ($DATA_DIR/argos/.pairs) records the installed
pair set. start.sh deletes $DATA_DIR/argos before boot when the marker
is missing or does not match the desired pairs, which self-heals a
volume filled by a partial/oversized earlier bootstrap.
"""
import os
import re
import shutil
import sys

DEFAULT_PAIRS = "fa_en,en_fa"
# Installed size of fa_en / en_fa is ~131 MB each; budget generously.
EST_PACKAGE_BYTES = 160 * 1024 * 1024
HEADROOM_BYTES = 100 * 1024 * 1024
PAIR_RE = re.compile(r"^([a-z]{2,3})_([a-z]{2,3})$")


def desired_pairs() -> list[tuple[str, str]]:
    raw = os.getenv("ARGOS_PAIRS", DEFAULT_PAIRS)
    pairs = []
    for token in raw.split(","):
        token = token.strip().lower()
        m = PAIR_RE.match(token)
        if m:
            pairs.append((m.group(1), m.group(2)))
        elif token:
            print(f"[argos] ignoring invalid ARGOS_PAIRS entry {token!r}",
                  flush=True)
    return pairs


def marker_value(pairs: list[tuple[str, str]]) -> str:
    return ",".join(sorted(f"{a}_{b}" for a, b in pairs))


def write_marker(data_dir: str, pairs: list[tuple[str, str]]) -> None:
    marker = os.path.join(data_dir, "argos", ".pairs")
    tmp = marker + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(marker_value(pairs) + "\n")
    os.replace(tmp, marker)


def prune_broken_packages(packages_dir: str) -> None:
    """Remove package dirs without metadata.json (partial downloads).

    argostranslate crashes listing installed packages when a partial
    package is present, so clean those first. Only dirs inside the
    Argos packages dir are touched.
    """
    if not os.path.isdir(packages_dir):
        return
    for name in os.listdir(packages_dir):
        path = os.path.join(packages_dir, name)
        if os.path.isdir(path) and not os.path.isfile(
                os.path.join(path, "metadata.json")):
            print(f"[argos] removing partial package dir {name}", flush=True)
            shutil.rmtree(path, ignore_errors=True)


def main() -> int:
    data_dir = os.getenv("DATA_DIR", "/data")
    packages_dir = os.path.join(data_dir, "argos", "packages")
    os.environ.setdefault("ARGOS_PACKAGES_DIR", packages_dir)
    os.environ.setdefault("XDG_DATA_HOME", os.path.join(data_dir, "xdg"))
    # Download zips go to the container tmpfs, not the small volume.
    os.environ.setdefault("XDG_CACHE_HOME", "/tmp/argos-cache")
    pairs = desired_pairs()
    if not pairs:
        print("[argos] no pairs requested, skipping", flush=True)
        return 0
    os.makedirs(packages_dir, exist_ok=True)
    prune_broken_packages(packages_dir)
    try:
        import argostranslate.package as pkg
    except Exception as exc:
        print(f"[argos] import failed: {exc}", flush=True)
        return 0
    try:
        installed = {(p.from_code, p.to_code)
                     for p in pkg.get_installed_packages()}
    except Exception as exc:
        print(f"[argos] listing installed failed: {exc}", flush=True)
        return 0
    missing = [pair for pair in pairs if pair not in installed]
    if not missing:
        print(f"[argos] all requested packages installed: "
              f"{marker_value(pairs)}", flush=True)
        write_marker(data_dir, pairs)
        return 0

    free = shutil.disk_usage(data_dir).free
    needed = len(missing) * EST_PACKAGE_BYTES + HEADROOM_BYTES
    if free < needed:
        print(f"[argos] SKIP download: free={free // (1024*1024)}MB "
              f"< needed~{needed // (1024*1024)}MB "
              f"({len(missing)} packages + 100MB headroom); "
              f"translator fallback stays active", flush=True)
        return 0

    print(f"[argos] downloading {len(missing)} packages: "
          f"{[f'{a}_{b}' for a, b in missing]} "
          f"(free={free // (1024*1024)}MB)", flush=True)
    try:
        pkg.update_package_index()
        available = {(p.from_code, p.to_code): p
                     for p in pkg.get_available_packages()}
    except Exception as exc:
        print(f"[argos] package index failed: {exc}", flush=True)
        return 0
    failed = []
    for pair in missing:
        free = shutil.disk_usage(data_dir).free
        if free < EST_PACKAGE_BYTES + HEADROOM_BYTES:
            print(f"[argos] SKIP {pair[0]}_{pair[1]}: free="
                  f"{free // (1024*1024)}MB too low", flush=True)
            failed.append(pair)
            continue
        p = available.get(pair)
        if p is None:
            print(f"[argos] {pair[0]}_{pair[1]} not in index", flush=True)
            failed.append(pair)
            continue
        try:
            pkg.install_from_path(p.download())
            print(f"[argos] installed {pair[0]}->{pair[1]}", flush=True)
        except Exception as exc:
            print(f"[argos] {pair[0]}_{pair[1]} failed: {exc}", flush=True)
            failed.append(pair)
            prune_broken_packages(packages_dir)
    if failed:
        # No marker: start.sh wipes $DATA_DIR/argos next boot and the
        # bootstrap retries from a clean slate instead of crash-looping
        # on a full volume.
        print(f"[argos] done with failures={failed}; marker not written",
              flush=True)
        return 0
    write_marker(data_dir, pairs)
    print(f"[argos] done, marker written: {marker_value(pairs)}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # never crash the app over Argos
        print(f"[argos] bootstrap error (ignored): {exc}", flush=True)
        sys.exit(0)
