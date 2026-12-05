"""Stage 1, data loading: normalise the raw datasets into one table of consumer voice.

Input : the datasets under data/raw (config.DATASETS) and, when present, the old project's Amazon Beauty file
Process: map every row to one schema and to a market; keep review / comment / listing apart;
         sort by market and category so later reads only touch the row groups they need
Output: build/voice.parquet (the voice table) and build/catalog.json (what is in it, and from which dataset revision)

Run: python -m app.data_loader            (rebuilds both files)
"""
from __future__ import annotations

import argparse
import gzip
import json
import time
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.config import BUILD_DIR, CATALOG_PATH, DATASETS, LANGUAGE_TO_MARKET, LOREAL_RAW_DIR, VOICE_PATH

SCHEMA = pa.schema(
    [
        ("voice_id", pa.string()),
        ("market", pa.string()),
        ("source", pa.string()),
        ("kind", pa.string()),  # review | comment | listing | snippet
        ("language", pa.string()),
        ("category", pa.string()),
        ("text", pa.string()),
        ("rating", pa.float64()),
        ("sentiment", pa.string()),  # neg | neu | pos, only where a star rating exists
        ("likes", pa.int64()),
        ("url", pa.string()),
        ("date", pa.string()),
        ("split", pa.string()),  # MARC's own train / validation / test split
    ]
)
COLUMNS = [field.name for field in SCHEMA]


def stars_to_sentiment(rating) -> str | None:
    if rating is None or pd.isna(rating):
        return None
    rating = float(rating)
    if rating >= 4:
        return "pos"
    if rating == 3:
        return "neu"
    return "neg"


def _frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=COLUMNS)


def load_marc() -> pd.DataFrame:
    """Multilingual Amazon reviews: six languages, each mapped to its marketplace's market."""
    frames = []
    for split in ("train", "validation", "test"):
        path = next((DATASETS["marc"] / "data").glob(f"{split}-*.parquet"))
        frame = pq.read_table(path, columns=["review_id", "language", "product_category", "stars", "review_title", "review_body"]).to_pandas()
        frame["split"] = split
        frames.append(frame)
    frame = pd.concat(frames, ignore_index=True)
    title = frame["review_title"].fillna("").str.strip()
    body = frame["review_body"].fillna("").str.strip()
    text = title.where(title == "", title + ". ") + body
    return _frame(
        [
            {
                "voice_id": f"marc:{review_id}",
                "market": LANGUAGE_TO_MARKET.get(language),
                "source": "amazon",
                "kind": "review",
                "language": language,
                "category": category,
                "text": review_text,
                "rating": stars,
                "split": split,
            }
            for review_id, language, category, review_text, stars, split in zip(
                frame["review_id"], frame["language"], frame["product_category"], text, frame["stars"], frame["split"]
            )
        ]
    )


def load_amazon_beauty_local(sample_every: int) -> pd.DataFrame | None:
    """The old L'Oréal project's Amazon Beauty 2023 file, newer US reviews. Optional and sampled."""
    path = LOREAL_RAW_DIR / "amazon_beauty_reviews.jsonl.gz"
    if not path.exists():
        return None
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if index % sample_every:
                continue
            record = json.loads(line)
            title = (record.get("title") or "").strip()
            body = (record.get("text") or "").strip()
            text = f"{title}. {body}" if title and body else title or body
            if len(text) < 20:
                continue
            stamp = record.get("timestamp")
            rows.append(
                {
                    "voice_id": f"amazon2023:{index}",
                    "market": "US",
                    "source": "amazon_beauty_2023",
                    "kind": "review",
                    "language": "en",
                    "category": "beauty",
                    "text": text,
                    "rating": record.get("rating"),
                    "date": pd.Timestamp(int(stamp), unit="ms").strftime("%Y-%m-%d") if stamp else None,
                }
            )
    return _frame(rows) if rows else None


def load_tiktok() -> pd.DataFrame | None:
    """TikTok beauty comments with their video links. The audience is global, so market is GLOBAL."""
    comments_path = DATASETS["tiktok"] / "comments.parquet"
    if not comments_path.exists():
        return None
    comments = pq.read_table(comments_path).to_pandas()
    videos = pq.read_table(DATASETS["tiktok"] / "videos.parquet", columns=["video_id", "url"]).to_pandas()
    frame = comments.merge(videos, on="video_id", how="left")
    return _frame(
        [
            {
                "voice_id": f"tiktok:{comment_id}",
                "market": "GLOBAL",
                "source": "tiktok",
                "kind": "comment",
                "language": str(language) if language else None,
                "category": "beauty",
                "text": text,
                "likes": int(likes) if likes is not None else None,
                "url": url,
                "date": str(date)[:10] if date else None,
            }
            for comment_id, text, language, likes, url, date in zip(
                frame["comment_id"], frame["comment_text"], frame["comment_lang"], frame["comment_likes"], frame["url"], frame["comment_date"]
            )
        ]
    )


def load_tiki() -> pd.DataFrame | None:
    """Vietnamese product listings from Tiki. Seller language, not consumer voice, hence kind=listing.
    The dataset's `category` is the crawl keyword's bucket, not the shelf category."""
    path = DATASETS["zhvie"] / "data" / "tiki" / "snapshot" / "tiki_vi.parquet"
    if not path.exists():
        return None
    frame = pq.read_table(path, columns=["product_id", "title_vi", "description_vi", "category", "url"]).to_pandas()
    title = frame["title_vi"].fillna("").str.strip()
    description = frame["description_vi"].fillna("").str.strip().str.slice(0, 300)
    text = title.where(title == "", title + " ") + description.where(description == "", " " + description)
    return _frame(
        [
            {
                "voice_id": f"tiki:{product_id}",
                "market": "VN",
                "source": "tiki",
                "kind": "listing",
                "language": "vi",
                "category": category,
                "text": review_text.strip(),
                "url": url,
            }
            for product_id, category, review_text, url in zip(frame["product_id"], frame["category"], text, frame["url"])
        ]
    )


def load_zhihu_snapshots() -> pd.DataFrame | None:
    """Zhihu search results fetched earlier by app/zhihu.py (only exists once an Access Secret was configured)."""
    path = BUILD_DIR / "zhihu" / "snippets.jsonl"
    if not path.exists():
        return None
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return _frame(
        [
            {
                "voice_id": f"zhihu:{row['content_id']}",
                "market": "CN",
                "source": "zhihu",
                "kind": "snippet",
                "language": "zh",
                "category": row.get("category") or "unspecified",
                "text": row.get("text"),
                "likes": row.get("votes"),
                "url": row.get("url"),
            }
            for row in rows
        ]
    )


def provenance() -> dict:
    """Which dataset revision each source came from, read from the records the download scripts wrote."""
    meta_dir = BUILD_DIR.parent / "data" / "meta" / "sources"
    out = {}
    for path in sorted(meta_dir.glob("*.json")) if meta_dir.is_dir() else []:
        record = json.loads(path.read_text(encoding="utf-8"))
        out[record.get("repo_id") or path.stem] = {"revision": (record.get("revision") or "")[:12], "downloaded_at": record.get("downloaded_at"), "files": record.get("n_files")}
    return out


def build(amazon_sample_every: int = 12) -> dict:
    started = time.time()
    parts = []
    for name, part in (
        ("marc", load_marc()),
        ("amazon_beauty_2023", load_amazon_beauty_local(amazon_sample_every)),
        ("tiktok", load_tiktok()),
        ("tiki", load_tiki()),
        ("zhihu", load_zhihu_snapshots()),
    ):
        if part is None:
            print(f"{name}: not available, skipped")
        else:
            print(f"{name}: {len(part):,} rows")
            parts.append(part)
    voice = pd.concat(parts, ignore_index=True)
    voice["sentiment"] = voice["rating"].map(stars_to_sentiment)
    voice = voice.sort_values(["market", "category", "source", "voice_id"], kind="stable").reset_index(drop=True)
    table = pa.Table.from_pandas(voice[COLUMNS], schema=SCHEMA, preserve_index=False)
    VOICE_PATH.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, VOICE_PATH, row_group_size=50_000, compression="zstd")

    counts = voice.groupby(["market", "source", "kind", "category"], dropna=False).size().rename("rows").reset_index()
    catalog = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "rows": int(len(voice)),
        "with_rating": int(voice["sentiment"].notna().sum()),
        "languages": sorted(voice["language"].dropna().unique().tolist()),
        "counts": counts.to_dict(orient="records"),
        "sources": {source: {"rows": int(n), "date_min": dates.min(), "date_max": dates.max()} for source, group in voice.groupby("source") for n, dates in ((len(group), group["date"].dropna()),)},
        "provenance": provenance(),
        "notes": [
            "Tiki 的 category 是抓取关键词的分组，不是货架品类",
            "MARC 的 en 评论来自美国站，映射为 US 市场",
            "TikTok 样本的受众是全球的，记为 GLOBAL",
            "zhihu 来源只有在配置 Access Secret 并抓取过之后才存在",
        ],
    }
    CATALOG_PATH.write_text(json.dumps(catalog, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"voice.parquet: {len(voice):,} rows, {VOICE_PATH.stat().st_size / 1e6:.0f} MB, {time.time() - started:.0f}s")
    return catalog


def main() -> int:
    parser = argparse.ArgumentParser(description="Build build/voice.parquet and build/catalog.json from the raw datasets.")
    parser.add_argument("--amazon-sample-every", type=int, default=12, help="keep every n-th row of the local Amazon Beauty file")
    args = parser.parse_args()
    build(args.amazon_sample_every)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
