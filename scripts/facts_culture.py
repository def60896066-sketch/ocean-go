"""Quick coverage facts for the culture datasets: how many items per target market.

Usage:
  python -I scripts/facts_culture.py --raw-dir data/raw

Prints, for CultureLens and CulturalBench, the item count per country and the
count for the markets the product targets first. Pure counting; no judgement.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

# ISO3 codes of the first target markets and a few neighbours for context.
TARGETS = ["VNM", "JPN", "HKG", "MAC", "CHN", "TWN", "KOR", "IDN", "THA", "SGP", "MYS", "PHL", "DEU", "ARB"]
ISO3_TO_NAME = {
    "VNM": "Vietnam", "JPN": "Japan", "HKG": "Hong Kong", "MAC": "Macau", "CHN": "China", "TWN": "Taiwan", "KOR": "South Korea",
    "IDN": "Indonesia", "THA": "Thailand", "SGP": "Singapore", "MYS": "Malaysia", "PHL": "Philippines", "DEU": "Germany", "ARB": "Arab region",
}


def culturelens(root: Path) -> None:
    counts: Counter = Counter()
    topics: Counter = Counter()
    values: Counter = Counter()
    per_split = {}
    for split in ("train", "validation", "test_seen", "test_unseen"):
        items = json.loads((root / "data" / f"{split}.json").read_text(encoding="utf-8"))
        per_split[split] = len(items)
        for it in items:
            country, topic = it["norm_id"].split("__")[:2]
            counts[country] += 1
            topics[topic] += 1
            for v in it.get("values") or []:
                values[v] += 1
    print(f"CultureLens splits: {per_split}  total={sum(per_split.values()):,}  countries={len(counts)}")
    print("  targets: " + ", ".join(f"{ISO3_TO_NAME.get(c, c)}={counts.get(c, 0)}" for c in TARGETS))
    print("  top countries: " + ", ".join(f"{c}={n}" for c, n in counts.most_common(12)))
    print(f"  topics ({len(topics)}): " + ", ".join(f"{t}={n}" for t, n in topics.most_common(25)))
    print(f"  value tags ({len(values)}): " + ", ".join(f"{t}={n}" for t, n in values.most_common(12)))


def culturalbench(root: Path) -> None:
    df = pd.read_csv(root / "CulturalBench-Easy.csv")
    counts = Counter(df["country"])
    print(f"\nCulturalBench questions: {len(df):,}  countries={len(counts)}")
    names = ["Vietnam", "Japan", "Hong Kong", "China", "Taiwan", "South Korea", "Indonesia", "Thailand", "Singapore", "Malaysia", "Germany"]
    print("  targets: " + ", ".join(f"{n}={counts.get(n, 0)}" for n in names))
    print("  top countries: " + ", ".join(f"{c}={n}" for c, n in counts.most_common(12)))


def main() -> int:
    sys.stdout.reconfigure(encoding="ascii", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw-dir", required=True, type=Path)
    args = ap.parse_args()
    raw = args.raw_dir.resolve()
    if (raw / "sameearif__CultureLens" / "data").is_dir():
        culturelens(raw / "sameearif__CultureLens")
    if (raw / "kellycyy__CulturalBench" / "CulturalBench-Easy.csv").exists():
        culturalbench(raw / "kellycyy__CulturalBench")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
