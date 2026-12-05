"""Download selected files of one Hugging Face dataset through hf-mirror.com, transferring with curl.

Usage (paths are passed as arguments, so this can be launched from any directory):

  python -I scripts/hf_download.py --repo owner/name --out data/raw/owner__name \
      --meta-dir data/meta [--include PATTERN ...] [--exclude PATTERN ...] \
      [--priority PREFIX ...] [--workers 4] [--attempts 6] [--resume]

Why curl, and why fail fast: the mirror only answers metadata itself; every file is a
302 to Hugging Face's Xet bridge (cas-bridge.xethub.hf.co), which from this network is
fast most of the time and then stalls for minutes. huggingface_hub's HTTP client also
gets connection resets and TLS handshake timeouts here (measured 2026-11-30). So each
file is fetched by curl with a short connect timeout and a stall detector, retried on
any error, and several files run at once so one stalled transfer never blocks the rest.
Nothing from huggingface_hub is used.

Rules the script enforces:

* The target directory must be new or empty (or --resume for the same dataset), so
  files from different datasets never mix.
* Files come from the mirror's own metadata, pinned to one revision, written to a
  .part file and renamed only after the size matches.
* LFS files carry a published SHA-256 in the metadata; every one is verified against
  it. Nothing inside the repository is executed, imported or built.
* Provenance goes to <meta-dir>/sources/<name>.json, checksums to
  <meta-dir>/sha256/<name>.txt. A dataset with any failed file gets no completion
  record, so download_queue.py picks it up again on the next run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import quote

ENDPOINT = "https://hf-mirror.com"
CHUNK = 1 << 20
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
WINDOWS_INVALID = re.compile(r'[<>:"\\|?*\x00-\x1f]')
PRINT_LOCK = threading.Lock()


@dataclass(frozen=True)
class RemoteFile:
    path: str
    size: int | None  # None when the metadata does not say
    sha256: str | None  # published hash of LFS files


def say(text: str = "") -> None:
    """Console code pages vary, so keep stdout ASCII; provenance goes to UTF-8 JSON."""
    with PRINT_LOCK:
        sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")
        sys.stdout.flush()


def curl() -> str:
    found = shutil.which("curl")
    if not found:
        raise SystemExit("curl.exe not found on PATH")
    return found


def run_curl(args: list[str], *, retries: int, delay: int, connect_timeout: int, max_time: int, stall: tuple[int, int] | None = None) -> subprocess.CompletedProcess:
    cmd = [curl(), "-sL", "--fail", "--retry", str(retries), "--retry-delay", str(delay), "--retry-all-errors",
           "--connect-timeout", str(connect_timeout), "--max-time", str(max_time)]
    if stall:  # abort when slower than stall[0] bytes/s for stall[1] seconds; counted as a retryable error
        cmd += ["--speed-limit", str(stall[0]), "--speed-time", str(stall[1])]
    return subprocess.run(cmd + args, capture_output=True, text=True)


def portable(path: str) -> bool:
    """True when the repository path can be written as-is on Windows."""
    for segment in path.split("/"):
        if not segment or segment != segment.strip() or segment.endswith(".") or WINDOWS_INVALID.search(segment):
            return False
        if segment.split(".")[0].upper() in WINDOWS_RESERVED:
            return False
    return True


def wanted(path: str, include: list[str] | None, exclude: list[str] | None) -> bool:
    if include and not any(fnmatchcase(path, p) for p in include):
        return False
    return not (exclude and any(fnmatchcase(path, p) for p in exclude))


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def fetch(url: str, dest: Path, expected: int | None, attempts: int) -> None:
    """Download to dest.part and rename into place only once the size matches."""
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)  # curl does not create directories
    last = ""
    for attempt in range(1, attempts + 1):
        proc = run_curl(["-o", str(part), url], retries=10, delay=2, connect_timeout=15, max_time=600, stall=(1000, 30))
        size = part.stat().st_size if part.exists() else -1
        if proc.returncode == 0 and size >= 0 and (expected is None or size == expected):
            part.replace(dest)
            return
        part.unlink(missing_ok=True)
        last = f"curl exit {proc.returncode}, {size:,} bytes, expected {expected}"
        if proc.stderr.strip():
            last += f" :: {proc.stderr.strip()[:160]}"
        if attempt < attempts:
            time.sleep(5 * attempt)
    raise RuntimeError(last)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="dataset id, owner/name")
    ap.add_argument("--out", required=True, type=Path, help="dataset directory (new or empty)")
    ap.add_argument("--meta-dir", required=True, type=Path, help="where checksums and provenance are written")
    ap.add_argument("--include", nargs="*", default=None, help="glob patterns to keep")
    ap.add_argument("--exclude", nargs="*", default=None, help="glob patterns to skip")
    ap.add_argument("--priority", nargs="*", default=None, help="path prefixes to fetch first")
    ap.add_argument("--workers", type=int, default=4, help="concurrent curl transfers")
    ap.add_argument("--resume", action="store_true", help="allow re-running into a non-empty target directory")
    ap.add_argument("--attempts", type=int, default=6, help="outer attempts per file after curl's own retries")
    args = ap.parse_args()

    out = args.out.resolve()
    name = out.name
    has_files = out.exists() and any(p.is_file() and not p.name.endswith(".part") for p in out.rglob("*"))
    if has_files and not args.resume:
        say(f"[refuse] {out} is not empty; pass --resume only when it holds the same dataset")
        return 2
    out.mkdir(parents=True, exist_ok=True)

    # One metadata call, pinned to a revision so every file comes from the same snapshot.
    api_dir = args.meta_dir.resolve() / "api"
    api_dir.mkdir(parents=True, exist_ok=True)
    api_json = api_dir / f"{name}.json"
    url = f"{ENDPOINT}/api/datasets/{quote(args.repo, safe='/')}?blobs=true"
    meta: dict = {}
    for attempt in range(1, args.attempts + 1):
        proc = run_curl(["-o", str(api_json), url], retries=5, delay=10, connect_timeout=20, max_time=120)
        try:
            meta = json.loads(api_json.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a truncated body is just another failed attempt
            meta = {}
        if proc.returncode == 0 and meta.get("siblings") is not None:
            break
        say(f"[attempt {attempt}/{args.attempts}] metadata: curl exit {proc.returncode}")
        if attempt == args.attempts:
            return 1
        time.sleep(20 * attempt)

    revision = str(meta["sha"])
    # The API response is untrusted data: only these three fields are read, and coerced.
    siblings: list[RemoteFile] = []
    for s in meta["siblings"]:
        if not (isinstance(s, dict) and isinstance(s.get("rfilename"), str)):
            continue
        size = (s.get("lfs") or {}).get("size") or s.get("size")
        siblings.append(RemoteFile(s["rfilename"], int(size) if size else None, (s.get("lfs") or {}).get("sha256")))

    selected = [s for s in siblings if wanted(s.path, args.include, args.exclude)]
    skipped = [s.path for s in selected if not portable(s.path)]
    selected = [s for s in selected if portable(s.path)]
    prefixes = args.priority or []
    order = {s.path: i for i, s in enumerate(selected)}
    selected.sort(key=lambda s: (next((k for k, p in enumerate(prefixes) if s.path.startswith(p)), len(prefixes)), order[s.path]))
    total = sum(s.size or 0 for s in selected)
    say(f"{args.repo}@{revision[:12]}: {len(siblings)} files in repo, {len(selected)} selected, {total:,} bytes"
        + (f"; skipped as not Windows-portable: {skipped}" if skipped else ""))

    def work(s: RemoteFile) -> tuple[RemoteFile, str, str]:
        dest = out / s.path
        url = f"{ENDPOINT}/datasets/{quote(args.repo, safe='/')}/resolve/{revision}/{quote(s.path, safe='/')}"
        if dest.exists() and (s.size is None or dest.stat().st_size == s.size):
            status = "have"
        else:
            fetch(url, dest, s.size, args.attempts)
            status = "got"
        digest = sha256_of(dest)
        if s.sha256 and digest != s.sha256:
            raise RuntimeError("sha256 mismatch against the published hash")
        return s, status, digest

    started = time.time()
    done, failed = [], []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(work, s): s for s in selected}
        for fut in as_completed(futures):
            s = futures[fut]
            try:
                s2, status, digest = fut.result()
            except Exception as e:  # noqa: BLE001 - report the file, keep the others going
                failed.append(f"{s.path} ({e})")
                say(f"  FAIL  {s.path}: {e}")
                continue
            done.append({"path": s2.path, "size": s2.size or 0, "sha256": digest, "published_sha256": s2.sha256})
            say(f"  {status:<4}  {s2.size or 0:>12,}  {s2.path}")
    for stale in out.rglob("*.part"):
        stale.unlink()

    done.sort(key=lambda f: f["path"])
    record = {
        "repo_id": args.repo,
        "endpoint": ENDPOINT,
        "revision": revision,
        "include": args.include,
        "exclude": args.exclude,
        "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_s": round(time.time() - started, 1),
        "n_files": len(done),
        "total_bytes": sum(f["size"] for f in done),
        "selected_files": len(selected),
        "failed_files": failed,
        "integrity": "LFS files verified against the published SHA-256; plain git blobs verified by size",
        "local_dir": str(out),
        "files": done,
    }
    say(f"[done] {args.repo}: {len(done)} files, {record['total_bytes']:,} bytes in {time.time() - started:.0f}s; failed: {len(failed)}")
    (args.meta_dir / "sha256").mkdir(parents=True, exist_ok=True)
    (args.meta_dir / "sources").mkdir(parents=True, exist_ok=True)
    if failed:
        # No completion record, so the queue picks this dataset up again next time.
        (args.meta_dir / "sources" / "_failed").mkdir(parents=True, exist_ok=True)
        (args.meta_dir / "sources" / "_failed" / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        return 1
    (args.meta_dir / "sha256" / f"{name}.txt").write_text("".join(f"{f['sha256']}  {f['path']}\n" for f in done), encoding="utf-8")
    (args.meta_dir / "sources" / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
