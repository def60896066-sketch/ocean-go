"""Remove downloader leftovers from data/raw: bookkeeping directories and .part files.

Usage:
  python -I scripts/clean_raw.py --raw-dir data/raw [--apply]

Only touches things downloaders create: any directory named .cache (written by
huggingface_hub) and files ending in .part (written by hf_download.py). Dataset
files are never removed. Paths are handled with the \\\\?\\ prefix because huggingface_hub
builds cache paths longer than Windows' 260-character limit. Without --apply it
only lists what it would remove.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

LONG_PREFIX = "\\\\?\\"


def extended(path: Path) -> str:
    text = str(path.resolve())
    return text if text.startswith(LONG_PREFIX) else LONG_PREFIX + text


def rmtree(path: Path) -> None:
    root = extended(path)
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            os.remove(os.path.join(dirpath, name))
        for name in dirnames:
            os.rmdir(os.path.join(dirpath, name))
    os.rmdir(root)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw-dir", required=True, type=Path)
    ap.add_argument("--apply", action="store_true", help="actually delete; default is a dry run")
    args = ap.parse_args()
    raw = args.raw_dir.resolve()

    caches = [p for p in raw.rglob(".cache") if p.is_dir()]
    parts = [p for p in raw.rglob("*.part") if p.is_file()]
    for p in caches:
        print(f"dir   {p.relative_to(raw).as_posix()}")
    for p in parts:
        print(f"file  {p.relative_to(raw).as_posix()} ({p.stat().st_size:,} bytes)")
    if not args.apply:
        print(f"\n{len(caches)} directories and {len(parts)} files would be removed. Re-run with --apply.")
        return 0
    for p in parts:
        os.remove(extended(p))
    for p in sorted(caches, key=lambda x: len(x.parts), reverse=True):  # deepest first
        if p.exists():
            rmtree(p)
    left = [p for p in raw.rglob(".cache")] + [p for p in raw.rglob("*.part")]
    print(f"\nremoved; {len(left)} left")
    return 0 if not left else 1


if __name__ == "__main__":
    raise SystemExit(main())
