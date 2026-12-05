"""Run hf_download.py for every dataset in a plan file, strictly one at a time.

Usage:
  python -I scripts/download_queue.py --plan scripts/download_plan.json \
      --raw-dir data/raw --meta-dir data/meta [--only NAME ...] [--tier core|pivot] [--pause 45]

A dataset that already has a provenance record in <meta-dir>/sources/ is skipped,
so the queue can simply be re-launched after an interruption. A failing dataset is
recorded and does not stop the queue; the exit code is the number of failures.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def say(text: str = "") -> None:
    sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")
    sys.stdout.flush()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", required=True, type=Path)
    ap.add_argument("--raw-dir", required=True, type=Path)
    ap.add_argument("--meta-dir", required=True, type=Path)
    ap.add_argument("--only", nargs="*", default=None, help="dataset names to run; default = all")
    ap.add_argument("--tier", choices=["core", "pivot"], default=None, help="run only this tier")
    ap.add_argument("--pause", type=int, default=45, help="seconds to wait between datasets (the mirror throttles bursts)")
    ap.add_argument("--include-deferred", action="store_true", help="also run entries the plan marks as deferred")
    args = ap.parse_args()

    plan = json.loads(args.plan.read_text(encoding="utf-8"))["datasets"]
    raw = args.raw_dir.resolve()
    meta = args.meta_dir.resolve()
    (meta / "sources").mkdir(parents=True, exist_ok=True)

    selected = [
        d for d in plan
        if (args.only is None or d["name"] in args.only)
        and (args.tier is None or d["tier"] == args.tier)
        and (args.include_deferred or not d.get("deferred"))
    ]
    todo = [d for d in selected if not (meta / "sources" / f"{d['name']}.json").exists()]
    skipped = [d["name"] for d in selected if (meta / "sources" / f"{d['name']}.json").exists()]
    say(f"queue: {len(todo)} to download, {len(skipped)} already done {skipped}")

    failures = []
    for i, d in enumerate(todo, 1):
        if i > 1:
            time.sleep(args.pause)
        say(f"\n=== [{i}/{len(todo)}] {d['repo']} ({d['tier']}) ===")
        cmd = [sys.executable, "-I", str(HERE / "hf_download.py"), "--repo", d["repo"], "--out", str(raw / d["name"]), "--meta-dir", str(meta), "--resume"]
        if d.get("include"):
            cmd += ["--include", *d["include"]]
        if d.get("exclude"):
            cmd += ["--exclude", *d["exclude"]]
        if d.get("priority"):
            cmd += ["--priority", *d["priority"]]
        started = time.time()
        proc = subprocess.run(cmd)
        if proc.returncode != 0:
            failures.append(d["name"])
            say(f"[FAILED] {d['name']} (exit {proc.returncode}) after {time.time() - started:.0f}s")
        time.sleep(5)

    say(f"\nqueue finished: {len(todo) - len(failures)} ok, {len(failures)} failed {failures}")
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(main())
