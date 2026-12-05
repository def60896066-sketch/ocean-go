"""Choose the mixed-band thresholds from data instead of guessing.

Usage:
  python scripts/calibrate_band.py --lang ja

For one trained language, prints how the decisive share, accuracy on decisive rows and the share of
real three-star reviews landing in the mixed band change with the band width. Read-only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import joblib
import numpy as np
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import VOICE_PATH  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lang", required=True)
    parser.add_argument("--rows", type=int, default=6000)
    args = parser.parse_args()
    pipeline = joblib.load(ROOT / "build" / "models" / f"sentiment_{args.lang}.joblib")
    frame = pq.read_table(
        VOICE_PATH, columns=["source", "language", "split", "sentiment", "text"],
        filters=[("source", "=", "amazon"), ("language", "=", args.lang), ("split", "=", "test")],
    ).to_pandas()
    rated = frame[frame["sentiment"].isin(["neg", "pos"])]
    neutral = frame[frame["sentiment"] == "neu"]
    rated = rated.sample(n=min(args.rows, len(rated)), random_state=0)
    neutral = neutral.sample(n=min(args.rows, len(neutral)), random_state=0)
    cut = lambda s: s.str.slice(0, 300)  # noqa: E731
    p_rated = pipeline.predict_proba(cut(rated["text"]))[:, 1]
    y_rated = (rated["sentiment"] == "pos").to_numpy()
    p_neutral = pipeline.predict_proba(cut(neutral["text"]))[:, 1]

    print(f"lang={args.lang}  rated test rows={len(p_rated)}  three-star rows={len(p_neutral)}")
    print(" band        decisive  acc(decisive)  3-star in band  3-star as pos  3-star as neg")
    for low, high in ((0.4, 0.6), (0.35, 0.65), (0.3, 0.7), (0.25, 0.75), (0.2, 0.8)):
        decisive = (p_rated >= high) | (p_rated <= low)
        predicted = p_rated >= 0.5
        accuracy = (predicted[decisive] == y_rated[decisive]).mean() if decisive.any() else float("nan")
        in_band = ((p_neutral > low) & (p_neutral < high)).mean()
        as_pos = (p_neutral >= high).mean()
        as_neg = (p_neutral <= low).mean()
        print(f" {low:.2f}-{high:.2f}   {decisive.mean():7.1%}   {accuracy:12.3f}     {in_band:13.1%}     {as_pos:12.1%}     {as_neg:11.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
