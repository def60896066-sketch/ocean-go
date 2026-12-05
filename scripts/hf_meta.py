"""Query hf-mirror.com for dataset metadata before downloading anything.

Two modes:

  python -I scripts/hf_meta.py ids  --out-dir data/meta <repo_id> [<repo_id> ...]
  python -I scripts/hf_meta.py find --out-dir data/meta "<query>" [<query> ...]

`ids` writes one JSON per dataset (license, gating, every file with its size) and
prints an ASCII-only summary. `find` lists the most-downloaded datasets matching a
query. Raw API responses are kept as untrusted data: this script only parses JSON
and never executes or imports anything from a dataset repository.

Stdlib only, so it runs under `python -I` with no project packages installed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://hf-mirror.com"
TIMEOUT = 40
RETRIES = 3
PAUSE = 0.4  # seconds between requests; be polite to the mirror


def get_json(url: str) -> dict | list:
    """GET a JSON document with simple retry/backoff. Raises the last error."""
    last: Exception | None = None
    for attempt in range(1, RETRIES + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dataset-metadata-check/1.0"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:  # 404 / 401 / 403 are answers, not failures
            if e.code in (400, 401, 403, 404):
                raise
            last = e
        except Exception as e:  # network hiccup, malformed body, timeout
            last = e
        time.sleep(1.5 * attempt)
    assert last is not None
    raise last


def ascii_print(text: str = "") -> None:
    """Console code pages vary; keep stdout ASCII and leave Unicode to the JSON files."""
    sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}TB"


def file_size(sib: dict) -> int:
    lfs = sib.get("lfs") or {}
    return int(lfs.get("size") or sib.get("size") or 0)


def safe_name(repo_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", repo_id)


def describe(repo_id: str, out_dir: Path, top: int) -> dict:
    url = f"{ENDPOINT}/api/datasets/{urllib.parse.quote(repo_id, safe='/')}?blobs=true"
    record: dict = {"id": repo_id, "endpoint": ENDPOINT, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        meta = get_json(url)
    except urllib.error.HTTPError as e:
        record["status"] = f"http_{e.code}"
        return record
    except Exception as e:  # noqa: BLE001 - report, do not hide
        record["status"] = f"error_{type(e).__name__}"
        record["error"] = str(e)[:300]
        return record

    siblings = meta.get("siblings") or []
    files = [
        {"path": s.get("rfilename"), "size": file_size(s), "lfs_sha256": (s.get("lfs") or {}).get("sha256")}
        for s in siblings
    ]
    license_tags = sorted(t.split(":", 1)[1] for t in meta.get("tags", []) if t.startswith("license:"))
    card = meta.get("cardData") or {}
    record.update(
        {
            "status": "ok",
            "private": meta.get("private"),
            "gated": meta.get("gated"),
            "disabled": meta.get("disabled"),
            "sha": meta.get("sha"),
            "lastModified": meta.get("lastModified"),
            "downloads": meta.get("downloads"),
            "likes": meta.get("likes"),
            "license_card": card.get("license"),
            "license_tags": license_tags,
            "language": card.get("language"),
            "size_category": [t.split(":", 1)[1] for t in meta.get("tags", []) if t.startswith("size_categories:")],
            "task_categories": card.get("task_categories"),
            "usedStorage": meta.get("usedStorage"),
            "card_description": meta.get("description"),
            "n_files": len(files),
            "total_bytes": sum(f["size"] for f in files),
            "files": files,
        }
    )
    (out_dir / f"{safe_name(repo_id)}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")

    ascii_print(
        f"{repo_id} | license={record['license_card'] or '/'.join(license_tags) or 'NONE'}"
        f" | gated={record['gated']} | files={len(files)} | total={human(record['total_bytes'])}"
        f" | storage={human(record['usedStorage'] or 0)} | dl={record['downloads']} | modified={str(record['lastModified'])[:10]}"
    )
    biggest = sorted((f for f in files if f["size"]), key=lambda f: -f["size"])[:top]
    for f in biggest:
        ascii_print(f"    {human(f['size']):>10}  {f['path']}")
    return record


def search(query: str, limit: int) -> list[dict]:
    url = f"{ENDPOINT}/api/datasets?{urllib.parse.urlencode({'search': query, 'limit': limit, 'sort': 'downloads', 'direction': -1})}"
    try:
        return list(get_json(url))
    except Exception as e:  # noqa: BLE001
        ascii_print(f"[find] {query!r} failed: {type(e).__name__}: {str(e)[:120]}")
        return []


def main() -> int:
    sys.stdout.reconfigure(encoding="ascii", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["ids", "find"])
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("items", nargs="+", help="repo ids (ids mode) or search queries (find mode)")
    ap.add_argument("--top", type=int, default=6, help="files to list per dataset (ids mode)")
    ap.add_argument("--limit", type=int, default=12, help="results per query (find mode)")
    ap.add_argument("--pause", type=float, default=PAUSE)
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "ids":
        records = []
        for repo_id in args.items:
            records.append(describe(repo_id, args.out_dir, args.top))
            time.sleep(args.pause)
        missing = [r["id"] for r in records if r.get("status") != "ok"]
        ascii_print(f"\n{sum(r.get('status') == 'ok' for r in records)}/{len(records)} resolved; unresolved: {missing}")
        return 0

    hits: dict[str, dict] = {}
    for query in args.items:
        results = search(query, args.limit)
        ascii_print(f"\n[find] {query} -> {len(results)}")
        for r in results:
            lic = [t.split(":", 1)[1] for t in r.get("tags", []) if t.startswith("license:")]
            size = [t.split(":", 1)[1] for t in r.get("tags", []) if t.startswith("size_categories:")]
            ascii_print(f"  {r.get('downloads', 0):>8} dl {r.get('likes', 0):>5} likes | {'/'.join(lic) or 'NONE':<22} | {size[0] if size else '-':<14} | {r.get('id')}")
            hits.setdefault(r["id"], r)
    (args.out_dir / "_search_results.json").write_text(
        json.dumps({"queries": args.items, "hits": list(hits.values())}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
