"""Fetch compact competitor-listing snapshots for 选品调研 (read by app/selection_data.py).

Source: McAuley Lab, Amazon Reviews 2023 (https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023),
the item metadata ("meta"). One category's full file is 0.2 to 18 GB, so this script takes only the first
`--bytes` of it with HTTP range requests. The file is not ordered by ASIN, so a prefix is close to a
random sample of the category; the ratio is written into PROVENANCE.json and shown by the product.
It keeps the listing fields and writes a compact parquet, the provenance note and a checksum line.
Research-use data: read the dataset card before any other use.

    python scripts/fetch_selection_snapshots.py                       # the two home categories, then All_Beauty from the local file
    python scripts/fetch_selection_snapshots.py --only beauty        # no download at all
    python scripts/fetch_selection_snapshots.py --only home --bytes 268435456
    python scripts/fetch_selection_snapshots.py --recopy              # rebuild the compact tables from the raw files already on disk
    python scripts/fetch_selection_snapshots.py --record-only         # rewrite the manifest records (meta/sources, meta/profiles); no download

The raw prefix stays beside the compact table (raw/), so the compacting step can be re-run offline.
Set HF_ENDPOINT to use another mirror of huggingface.co.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import DATA_RAW_DIR, LOREAL_RAW_DIR  # noqa: E402

REPO = "McAuley-Lab/Amazon-Reviews-2023"
DATASET = "McAuley-Lab__Amazon-Reviews-2023__meta-prefix"
ENDPOINT = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
CHUNK = 16 * 2**20  # one range request at a time: a dropped connection costs at most this much
NOT_A_FEATURE = {"", "null", "nullify", "nan", "none"}
DETAILS = ("Mounting Type", "Installation Method", "Material", "Room Type", "Item Weight", "Style", "Color", "Brand", "Number of Items",
           "Item Dimensions", "Product Dimensions", "Size", "Capacity", "Special Feature", "Shape", "Finish Type", "Unit Count",
           "Recommended Uses For Product", "Specific Uses For Product", "Indoor Outdoor Usage", "Water Resistance Level",
           "Date First Available", "Care Instructions", "Power Source", "Item Form", "Skin Type", "Hair Type", "Scent",
           "Age Range (Description)", "Seasons", "Occasion", "Sleeve Length", "Closure Type", "Fit Type", "Pattern", "Fabric Type")
TARGETS = {
    "home": {"name": "home_and_kitchen", "category": "Home_and_Kitchen"},
    "tools": {"name": "tools_and_home_improvement", "category": "Tools_and_Home_Improvement"},
    "beauty": {"name": "all_beauty", "category": "All_Beauty", "local": "amazon_beauty_meta.jsonl.gz"},
}
COLUMNS = ["asin", "title", "store", "price", "rating", "rating_number", "features", "main_category", "details", "snapshot"]
SCHEMA = pa.schema([("asin", pa.string()), ("title", pa.string()), ("store", pa.string()), ("price", pa.float64()), ("rating", pa.float32()),
                    ("rating_number", pa.int32()), ("features", pa.string()), ("main_category", pa.string()), ("details", pa.string()),
                    ("snapshot", pa.string())])


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


# curl, not urllib: on this network the mirror resets Python's TLS connections (SSL: UNEXPECTED_EOF, 2026-11-30 and
# 2026-12-05) while curl goes through. Same settings as scripts/hf_download.py: give up on a slow transfer, retry inside.
CURL_BASE = ["curl", "-s", "-L", "--connect-timeout", "15"]


def curl_bytes(url: str, timeout: int = 60) -> bytes:
    for attempt in range(1, 7):
        result = subprocess.run([*CURL_BASE, "--max-time", str(timeout), "--retry", "4", "--retry-all-errors", url], capture_output=True)
        if result.returncode == 0 and result.stdout:
            return result.stdout
        time.sleep(2 * attempt)
    raise OSError(f"curl could not fetch {url[:80]} (exit {result.returncode}): {result.stderr.decode(errors='replace')[:160]}")


def curl_range(url: str, start: int, end: int, out: Path) -> None:
    """Bytes start..end of the remote file, written to `out` (which must not exist before the call)."""
    out.unlink(missing_ok=True)
    result = subprocess.run([*CURL_BASE, "--speed-time", "30", "--speed-limit", "1024", "--retry", "6", "--retry-all-errors",
                             "-r", f"{start}-{end}", "-o", str(out), url], capture_output=True)
    size = out.stat().st_size if out.exists() else 0
    if result.returncode != 0 or size != end - start + 1:
        out.unlink(missing_ok=True)
        raise OSError(f"curl exit {result.returncode}, got {size} of {end - start + 1} bytes: {result.stderr.decode(errors='replace')[:160]}")


def remote_file(category: str) -> dict:
    """Where the mirror serves one metadata file right now: its commit, its URL and its size in bytes."""
    revision = json.loads(curl_bytes(f"{ENDPOINT}/api/datasets/{REPO}")).get("sha")
    rows = json.loads(curl_bytes(f"{ENDPOINT}/api/datasets/{REPO}/tree/{revision}/raw/meta_categories"))
    name = f"meta_{category}.jsonl"
    size = next((int(row.get("size") or 0) for row in rows if row.get("path") == f"raw/meta_categories/{name}"), 0)
    if not size:
        raise OSError(f"the mirror has no raw/meta_categories/{name}")
    return {"revision": revision, "url": f"{ENDPOINT}/datasets/{REPO}/resolve/{revision}/raw/meta_categories/{name}", "bytes": size}


def fetch_prefix(url: str, path: Path, wanted: int, chunk: int = CHUNK) -> None:
    """The first `wanted` bytes of the remote file, on disk at `path`, in whole lines; resumes from what is there."""
    have = path.stat().st_size if path.exists() else 0
    if have > wanted:
        with path.open("r+b") as handle:
            handle.truncate(wanted)
        have = wanted
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    began, began_at = time.time(), have
    while have < wanted:
        end = min(have + chunk, wanted) - 1
        for attempt in range(1, 7):
            try:
                curl_range(url, have, end, part)
                break
            except OSError as error:
                if attempt == 6:
                    raise
                log(f"{path.name}: {error} at {have / 2**20:.0f} MB, retry {attempt}/6")
                time.sleep(3 * attempt)
        with path.open("ab") as handle, part.open("rb") as piece:
            shutil.copyfileobj(piece, handle)
        part.unlink()
        have = path.stat().st_size
        done = have - began_at
        log(f"{path.name}: {have / 2**20:.0f} / {wanted / 2**20:.0f} MB ({done / 2**20 / max(time.time() - began, 0.001):.1f} MB/s)")
    # the prefix ends in the middle of a line: drop that line, so a later run reads a clean JSONL file
    with path.open("rb") as handle:
        start = max(path.stat().st_size - 2**20, 0)
        handle.seek(start)
        cut = handle.read().rfind(b"\n")
    if cut < 0:
        raise OSError("no line break in the last MB: not a JSONL file?")
    with path.open("r+b") as handle:
        handle.truncate(start + cut + 1)


def _number(value):
    try:
        number = float(value)
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def listing(record: dict, snapshot: str) -> dict | None:
    title = str(record.get("title") or "").strip()
    if not title or title.lower() == "nan":
        return None
    features = " ".join(item for item in (str(part).strip() for part in (record.get("features") or [])) if item.lower() not in NOT_A_FEATURE)
    raw = record.get("details")
    details = {key: str(value)[:120] for key, value in raw.items() if key in DETAILS and value} if isinstance(raw, dict) else {}
    return {"asin": str(record.get("parent_asin") or record.get("asin") or "")[:16], "title": title[:300], "store": str(record.get("store") or "")[:80],
            "price": _number(record.get("price")), "rating": _number(record.get("average_rating")),
            "rating_number": int(_number(record.get("rating_number")) or 0), "features": features[:700],
            "main_category": str(record.get("main_category") or "")[:60], "details": json.dumps(details, ensure_ascii=False) if details else None,
            "snapshot": snapshot}


def compact(lines, snapshot: str, out: Path) -> pd.DataFrame:
    rows = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue  # a damaged line is left out; the count of kept listings is in the provenance note
        row = listing(record, snapshot) if isinstance(record, dict) else None
        if row:
            rows.append(row)
    frame = pd.DataFrame(rows, columns=COLUMNS)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(frame, schema=SCHEMA, preserve_index=False), out, compression="zstd", row_group_size=20_000)
    return frame


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(2**20), b""):
            digest.update(block)
    return digest.hexdigest()


def record_checksum(path: Path) -> None:
    """One line per compact file, in the format scripts/verify_checksums.py reads: the hash and the path inside the dataset."""
    target = ROOT / "data" / "meta" / "sha256" / f"{DATASET}.txt"
    relative = path.name
    lines = [line for line in (target.read_text(encoding="utf-8").split("\n") if target.exists() else []) if line.strip() and not line.endswith(f"  {relative}")]
    target.write_text("\n".join(sorted([*lines, f"{sha256(path)}  {relative}"])) + "\n", encoding="utf-8")


def save(folder: Path, name: str, provenance: dict, frame: pd.DataFrame, out: Path) -> None:
    provenance.update(rows=int(len(frame)), rows_with_price=int(frame["price"].notna().sum()),
                      rows_with_date=int(frame["details"].fillna("").str.contains("Date First Available").sum()),
                      fetched_at=time.strftime("%Y-%m-%d"),
                      licence="Amazon Reviews 2023 is released for research use; read the dataset card before any other use.")
    record_checksum(out)
    notes = folder / "PROVENANCE.json"
    history = json.loads(notes.read_text(encoding="utf-8")) if notes.exists() else {}
    history[name] = provenance
    notes.write_text(json.dumps(history, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"{name}: {len(frame):,} listings, {provenance['rows_with_price']:,} with a price, {provenance['rows_with_date']:,} with a first-available date, "
        f"{out.stat().st_size / 2**20:.1f} MB parquet")


def record_source(folder: Path) -> None:
    """What scripts/build_manifest.py measures a downloaded dataset by (file count, bytes, time, revision), written from the
    folder as it lies so the manifest can be rebuilt without downloading anything again."""
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    notes = json.loads((folder / "PROVENANCE.json").read_text(encoding="utf-8")) if (folder / "PROVENANCE.json").exists() else {}
    checksums = ROOT / "data" / "meta" / "sha256" / f"{DATASET}.txt"
    hashes = dict((line.split("  ", 1)[1], line.split("  ", 1)[0]) for line in checksums.read_text(encoding="utf-8").split("\n") if line.strip()) if checksums.exists() else {}
    newest = max((path.stat().st_mtime for path in files), default=time.time())
    record = {"repo_id": REPO, "endpoint": ENDPOINT, "revision": next((note.get("revision") for note in notes.values() if note.get("revision")), None),
              "include": "raw/meta_categories: the first bytes of two category files; all_beauty from the copy already on this machine",
              "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(newest)), "n_files": len(files),
              "total_bytes": sum(path.stat().st_size for path in files), "by": "scripts/fetch_selection_snapshots.py",
              "integrity": "the compact tables were hashed after they were written (data/meta/sha256); the raw prefixes are kept beside them",
              "local_dir": str(folder),
              "files": [{"path": path.relative_to(folder).as_posix(), "size": path.stat().st_size, **({"sha256": hashes[path.name]} if path.name in hashes else {})}
                        for path in files]}
    (ROOT / "data" / "meta" / "sources" / f"{DATASET}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")


def record_profile(folder: Path) -> None:
    """A field profile in the shape scripts/build_manifest.py reads row counts from (rows: **N** under a ### heading)."""
    import pyarrow.parquet as pq

    tables = sorted(folder.glob("*.parquet"))
    if not tables:
        return
    lines = [f"# {DATASET}", "", f"Path: `{folder}`", "", "## Files", "",
             f"{len(tables)} compact tables; the raw prefixes and their .done markers are kept beside them under raw/", ""]
    lines += [f"- `{path.name}` ({path.stat().st_size / 2**20:.1f}MB)" for path in tables] + ["", "## Data files", ""]
    for path in tables:
        meta, schema = pq.ParquetFile(path), pq.read_schema(path)
        lines += [f"### `{path.name}` ({path.stat().st_size / 2**20:.1f}MB)", "",
                  f"- rows: **{meta.metadata.num_rows:,}**, row groups: {meta.metadata.num_row_groups}",
                  "- columns: " + ", ".join(f"`{field.name}`:{field.type}" for field in schema), ""]
    (ROOT / "data" / "meta" / "profiles" / f"{DATASET}.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch competitor-listing snapshots for 选品调研.")
    parser.add_argument("--only", choices=[*TARGETS, "home"], action="append", help="fetch only these (home = the two downloaded categories)")
    parser.add_argument("--bytes", type=int, default=320 * 2**20, help="how many bytes of each remote file to take")
    parser.add_argument("--recopy", action="store_true", help="rebuild the compact tables from the raw files without downloading")
    parser.add_argument("--record-only", action="store_true", help="write the manifest records (sources, profile) from the folder as it is: no download, no re-copy")
    args = parser.parse_args()
    folder = DATA_RAW_DIR / DATASET
    if args.record_only:
        record_source(folder)
        record_profile(folder)
        return 0
    order = []
    for name in args.only or list(TARGETS):
        order += [TARGETS["home"], TARGETS["tools"]] if name == "home" else [TARGETS[name]]
    folder = DATA_RAW_DIR / DATASET
    for target in order:
        name, out = target["name"], folder / f"{target['name']}.parquet"
        if target.get("local"):
            source = LOREAL_RAW_DIR / target["local"]
            if not source.exists():
                log(f"{name}: local file missing ({source}); skipped")
                continue
            log(f"{name}: compacting {source.name}")
            with gzip.open(source, "rt", encoding="utf-8") as handle:
                frame = compact(handle, name, out)
            save(folder, name, {"snapshot": name, "category": target["category"], "market": "US", "platform": "amazon", "source": str(source),
                                "origin": "McAuley Lab, Amazon Reviews 2023 (All_Beauty metadata): the copy already on this machine",
                                "coverage": "the whole category"}, frame, out)
            continue
        raw, done = folder / "raw" / f"{target['category']}.prefix.jsonl", folder / "raw" / f"{target['category']}.done"
        remote = None
        if not (args.recopy and raw.exists()) and not done.exists():
            remote = remote_file(target["category"])
            log(f"{name}: downloading the first {args.bytes / 2**20:.0f} MB of {remote['bytes'] / 2**30:.2f} GB")
            fetch_prefix(remote["url"], raw, args.bytes)
            done.touch()
        if not raw.exists():
            log(f"{name}: nothing on disk and the download did not run; skipped")
            continue
        with raw.open("r", encoding="utf-8", errors="replace") as handle:
            frame = compact(handle, name, out)
        if remote is None:  # a re-copy: only the size of the whole file is needed, for the coverage ratio
            try:
                remote = remote_file(target["category"])
            except (OSError, ValueError) as error:
                log(f"{name}: could not read the remote size ({type(error).__name__})")
                remote = {"bytes": 0}
        size = remote["bytes"]
        save(folder, name, {"snapshot": name, "category": target["category"], "market": "US", "platform": "amazon",
                            "origin": "McAuley Lab, Amazon Reviews 2023, raw/meta_categories (item metadata)",
                            "source": f"{ENDPOINT}/datasets/{REPO}/tree/main/raw/meta_categories", "revision": remote.get("revision"),
                            "file_bytes": size or None, "prefix_bytes": raw.stat().st_size,
                            "coverage": f"the first {raw.stat().st_size / size * 100:.1f}% of the category file, which is not ordered: close to a random sample"
                            if size else "a prefix of the category file"}, frame, out)
    record_source(folder)
    record_profile(folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
