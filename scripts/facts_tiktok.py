"""What the TikTok metadata actually contains: languages, regions, dates, ads, hashtags.

Usage:
  python -I scripts/facts_tiktok.py --raw-dir data/raw

Tells whether this set can serve the "content going global" step at all. Counting only.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

BEAUTY_WORDS = ("beauty", "skincare", "makeup", "cosmetic", "skin", "hair", "nail", "perfume")


def as_json(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    if hasattr(value, "as_py"):  # pyarrow scalar
        return value.as_py()
    if isinstance(value, (list, dict)):
        return value
    try:  # numpy array
        return list(value)
    except TypeError:
        return None


def main() -> int:
    sys.stdout.reconfigure(encoding="ascii", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw-dir", required=True, type=Path)
    args = ap.parse_args()
    path = args.raw_dir.resolve() / "Shofo__shofo-tiktok-general-small__metadata" / "metadata.parquet"
    pf = pq.ParquetFile(path)
    print(f"rows {pf.metadata.num_rows:,}")
    print("columns: " + ", ".join(f"{f.name}:{f.type}" for f in pf.schema_arrow))
    wanted = [c for c in ("language", "is_ad", "is_ai_generated", "date_posted", "hashtags", "duration_ms", "transcript", "description") if c in pf.schema_arrow.names]
    table = pf.read(columns=wanted).to_pylist()

    region, desc_lang, author_region = (collections.Counter() for _ in range(3))
    ad, ai = collections.Counter(), collections.Counter()
    dates, hashtags, transcripts, durations = [], collections.Counter(), 0, []
    for row in table:
        lang = as_json(row.get("language")) or {}
        region[lang.get("region")] += 1
        desc_lang[lang.get("desc_language")] += 1
        author_region[lang.get("author_region")] += 1
        ad[row.get("is_ad")] += 1
        ai[row.get("is_ai_generated")] += 1
        if row.get("date_posted") is not None:
            dates.append(str(row["date_posted"]))
        tags = as_json(row.get("hashtags")) or []
        hashtags.update(str(h).lower() for h in tags)
        transcripts += row.get("transcript") is not None
        if row.get("duration_ms") is not None:
            durations.append(row["duration_ms"])

    for label, counter in (("region", region), ("description language", desc_lang), ("author region", author_region), ("is_ad", ad), ("is_ai_generated", ai)):
        print(f"{label}: " + ", ".join(f"{k}={v:,}" for k, v in counter.most_common(10)))
    if dates:
        print(f"date range: {min(dates)[:10]} -> {max(dates)[:10]}")
    print(f"transcripts present: {transcripts:,}")
    if durations:
        durations.sort()
        print(f"duration median: {durations[len(durations) // 2] / 1000:.0f}s")
    print("top hashtags: " + ", ".join(f"#{k}={v:,}" for k, v in hashtags.most_common(30)))
    beauty = sum(v for k, v in hashtags.items() if any(w in k for w in BEAUTY_WORDS))
    print(f"beauty-related hashtag mentions: {beauty:,} across {sum(1 for k in hashtags if any(w in k for w in BEAUTY_WORDS)):,} distinct tags")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
