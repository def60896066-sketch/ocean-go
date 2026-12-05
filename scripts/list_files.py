"""Print the file list recorded in a hf_meta.py record, optionally filtered.

Usage:
  python -I scripts/list_files.py data/meta/owner__name.json [--prefix data/1688/cleaned] [--min-kb 50] [--all]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}GB"


def main() -> int:
    sys.stdout.reconfigure(encoding="ascii", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("meta_json", type=Path)
    ap.add_argument("--prefix", default="")
    ap.add_argument("--min-kb", type=float, default=0.0)
    ap.add_argument("--all", action="store_true", help="do not cap the number of lines")
    args = ap.parse_args()
    rec = json.loads(args.meta_json.read_text(encoding="utf-8"))
    files = rec.get("files") or []
    shown = [f for f in files if f["path"].startswith(args.prefix) and f["size"] >= args.min_kb * 1024]
    shown.sort(key=lambda f: f["path"])
    print(f"{rec['id']} | license={rec.get('license_card') or '/'.join(rec.get('license_tags') or []) or 'NONE'} | {len(files)} files | {human(rec.get('total_bytes') or 0)}")
    print(f"showing {len(shown)} files, {human(sum(f['size'] for f in shown))}")
    for f in shown if args.all else shown[:80]:
        print(f"  {human(f['size']):>10}  {f['path']}")
    if len(shown) > 80 and not args.all:
        print(f"  ... {len(shown) - 80} more (use --all)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
