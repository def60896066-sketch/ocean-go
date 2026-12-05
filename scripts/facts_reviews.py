"""Facts that decide whether the review data can carry the product's "hear the market" step.

Usage:
  python -I scripts/facts_reviews.py --raw-dir data/raw

For the MARC mirror (all splits): rows per language, rows per product category,
beauty rows per language, and the star distribution. Then checks the zh-vi corpus
for how many Chinese-only products exist (demo inputs) and how many zh-vi attribute
pairs (glossary). Counting only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq


def marc(root: Path) -> None:
    frames = []
    for split in ("train", "validation", "test"):
        path = next((root / "data").glob(f"{split}-*.parquet"))
        table = pq.read_table(path, columns=["language", "product_category", "stars"])
        frames.append(table.to_pandas())
    df = pd.concat(frames, ignore_index=True)
    print(f"MARC total rows: {len(df):,}")
    print("  per language: " + ", ".join(f"{k}={v:,}" for k, v in df["language"].value_counts().items()))
    print(f"  product categories: {df['product_category'].nunique()}")
    print("  top categories: " + ", ".join(f"{k}={v:,}" for k, v in df["product_category"].value_counts().head(12).items()))
    beauty = df[df["product_category"] == "beauty"]
    print(f"  beauty rows: {len(beauty):,}; per language: " + ", ".join(f"{k}={v:,}" for k, v in beauty["language"].value_counts().items()))
    print("  stars (all): " + ", ".join(f"{k}={v:,}" for k, v in df["stars"].value_counts().sort_index().items()))
    print("  stars (beauty): " + ", ".join(f"{k}={v:,}" for k, v in beauty["stars"].value_counts().sort_index().items()))
    cats = ["beauty", "health", "baby", "home", "kitchen", "apparel", "sports", "toy", "shoes", "wireless", "electronics", "drugstore", "personal_care"]
    present = [c for c in cats if c in set(df["product_category"])]
    print(f"  categories among the ones the product might show: {present}")


def zhvie(root: Path) -> None:
    titles = pq.read_table(root / "data" / "1688" / "cleaned" / "bilingual_zh_vi_titles_cleaned.parquet", columns=["category", "cleaning_status"]).to_pandas()
    print(f"\nzh-vi 1688 titles: {len(titles):,}; cleaning_status: " + ", ".join(f"{k}={v:,}" for k, v in titles["cleaning_status"].value_counts().items()))
    print("  per category: " + ", ".join(f"{k}={v:,}" for k, v in titles["category"].value_counts().items()))
    mono = pq.read_table(root / "data" / "1688" / "snapshot" / "mono_zh.parquet", columns=["category"]).to_pandas()
    print(f"zh-only 1688 products (no Vietnamese yet, demo inputs): {len(mono):,}")
    pairs = pq.read_table(root / "data" / "1688" / "cleaned" / "bilingual_zh_vi_desc_pairs.parquet", columns=["name_zh", "name_vi"]).to_pandas()
    glossary = pairs.drop_duplicates(["name_zh", "name_vi"])
    print(f"zh-vi attribute pairs: {len(pairs):,}; distinct attribute-name pairs (glossary): {len(glossary):,}; distinct zh names: {glossary['name_zh'].nunique():,}")
    tiki = root / "data" / "tiki" / "snapshot" / "tiki_vi.parquet"
    if tiki.exists():
        t = pq.read_table(tiki, columns=["category"]).to_pandas()
        print(f"Tiki Vietnamese products: {len(t):,}; per category: " + ", ".join(f"{k}={v:,}" for k, v in t["category"].value_counts().items()))


def main() -> int:
    sys.stdout.reconfigure(encoding="ascii", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw-dir", required=True, type=Path)
    args = ap.parse_args()
    raw = args.raw_dir.resolve()
    if (raw / "srvmishra832__multilingual-amazon-reviews-6-languages" / "data").is_dir():
        marc(raw / "srvmishra832__multilingual-amazon-reviews-6-languages")
    if (raw / "ntquang0410__zh-vie_ecom" / "data" / "1688" / "cleaned").is_dir():
        zhvie(raw / "ntquang0410__zh-vie_ecom")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
