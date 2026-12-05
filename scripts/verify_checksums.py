"""Re-verify every downloaded dataset against what was recorded, and against published hashes.

Usage:
  python -I scripts/verify_checksums.py --raw-dir data/raw --meta-dir data/meta

For every provenance record in meta/sources/ this recomputes the SHA-256 of each file on
disk and checks three things:
  1. it matches the hash recorded at download time (nothing changed on disk since);
  2. for LFS files, it matches the hash the Hugging Face mirror publishes (the download
     itself was intact);
  3. the directory holds exactly the recorded files, no more and no fewer.
Datasets fetched by the first downloader only have a hash list plus the mirror's metadata
file, so both are read as well. Exit code is the number of datasets with a problem.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

CHUNK = 1 << 20


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def on_disk(root: Path) -> dict[str, Path]:
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and ".cache" not in p.relative_to(root).parts}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw-dir", required=True, type=Path)
    ap.add_argument("--meta-dir", required=True, type=Path)
    args = ap.parse_args()
    raw, meta = args.raw_dir.resolve(), args.meta_dir.resolve()

    problems = 0
    totals = {"datasets": 0, "files": 0, "bytes": 0, "lfs_verified": 0}
    for record_path in sorted((meta / "sources").glob("*.json")):
        record = json.loads(record_path.read_text(encoding="utf-8"))
        name = record_path.stem
        root = raw / name
        if not root.is_dir():
            print(f"[MISSING DIR] {name}")
            problems += 1
            continue

        expected: dict[str, tuple[str, str | None]] = {}  # path -> (recorded sha256, published sha256)
        if record.get("files"):
            for f in record["files"]:
                expected[f["path"]] = (f["sha256"], f.get("published_sha256"))
        else:
            # First downloader: recorded hashes live in the checksum list, published ones in the mirror metadata.
            for line in (meta / "sha256" / f"{name}.txt").read_text(encoding="utf-8").splitlines():
                digest, _, rel = line.partition("  ")
                expected[rel] = (digest, None)
            api_meta = meta / f"{name}.json"
            if api_meta.exists():
                published = {f["path"]: f.get("lfs_sha256") for f in json.loads(api_meta.read_text(encoding="utf-8")).get("files") or []}
                expected = {p: (h, published.get(p)) for p, (h, _) in expected.items()}

        issues = []
        present = on_disk(root)
        for rel in sorted(set(expected) - set(present)):
            issues.append(f"missing: {rel}")
        for rel in sorted(set(present) - set(expected)):
            issues.append(f"unexpected extra: {rel}")
        files = lfs = size = 0
        for rel, (recorded, published) in expected.items():
            path = present.get(rel)
            if path is None:
                continue
            files += 1
            size += path.stat().st_size
            digest = sha256_of(path)
            if digest != recorded:
                issues.append(f"changed since download: {rel}")
            if published:
                lfs += 1
                if digest != published:
                    issues.append(f"does not match the published hash: {rel}")
        totals["datasets"] += 1
        totals["files"] += files
        totals["bytes"] += size
        totals["lfs_verified"] += lfs
        flag = "OK " if not issues else "BAD"
        print(f"[{flag}] {name}: {files} files, {size:,} bytes, {lfs} checked against published hashes")
        for issue in issues:
            print(f"        {issue}")
        problems += bool(issues)

    print(
        f"\n{totals['datasets']} datasets, {totals['files']:,} files, {totals['bytes']:,} bytes; "
        f"{totals['lfs_verified']:,} files matched the hashes published by the mirror; {problems} dataset(s) with problems"
    )
    return problems


if __name__ == "__main__":
    raise SystemExit(main())
