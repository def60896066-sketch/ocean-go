"""Sample what an aspect lexicon actually matches, so a bad keyword is seen rather than guessed at.

Usage:
  python scripts/lexicon_sample.py --lang zh [--scenario ecommerce] [--category beauty] [--rows 3000] [--aspect scent]
  python scripts/lexicon_sample.py --lang yue --scenario gba_life --file build/web/snapshots/gba_life__HK__dental.jsonl

Without --file, samples the review table (卖货 only, the only scenario with a local corpus). With --file,
samples that file instead: one text per line, or a .jsonl snapshot written by the snippet collectors
(title and text fields). For one language, prints every aspect's share of the sampled rows and two matched
snippets (trimmed around the match). Read-only; exit code 0 always, because the judgement is yours.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import VOICE_PATH  # noqa: E402
from app.scenario import load_scenarios  # noqa: E402


def load_texts(path: Path) -> list[str]:
    texts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if path.suffix == ".jsonl":
            try:
                row = json.loads(line)
            except ValueError:
                continue
            texts.append(str(row.get("title") or "") + "。" + str(row.get("text") or ""))
        else:
            texts.append(line)
    return [text for text in texts if len(text) >= 15]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lang", required=True)
    parser.add_argument("--scenario", default="ecommerce", help="whose lexicon to check (default: ecommerce)")
    parser.add_argument("--file", default=None, help="sample this file instead of the review table")
    parser.add_argument("--category", default=None)
    parser.add_argument("--rows", type=int, default=3000)
    parser.add_argument("--aspect", default=None)
    parser.add_argument("--snippets", type=int, default=2, help="matched snippets to print per aspect")
    parser.add_argument("--out", default=None, help="write the report here as UTF-8 instead of to the console")
    args = parser.parse_args()
    detector = load_scenarios()[args.scenario].detector
    if args.lang not in detector.languages:
        print(f"the {args.scenario} lexicon has no '{args.lang}' keywords: it has {', '.join(detector.languages)}")
        return 0
    if args.file:
        texts = load_texts(Path(args.file))
        if len(texts) > args.rows:
            texts = texts[: args.rows]
        frame = pd.DataFrame({"text": texts, "language": args.lang})
        source = args.file
    else:
        filters = [("language", "=", args.lang), ("kind", "=", "review")]
        if args.category:
            filters.append(("category", "=", args.category))
        frame = pq.read_table(VOICE_PATH, columns=["text", "language"], filters=filters).to_pandas()
        if len(frame) > args.rows:
            frame = frame.sample(n=args.rows, random_state=1)
        frame = frame[frame["text"].str.len() >= 15].reset_index(drop=True)
        source = f"review table, category={args.category or 'all'}"
    matrix = detector.matrix(frame["text"], frame["language"])
    aspects = [args.aspect] if args.aspect else list(matrix.columns)
    out = [] if args.out else sys.stdout
    emit = out.append if args.out else print
    emit(f"scenario={args.scenario} lang={args.lang} rows={len(frame)} source={source}")
    for aspect in aspects:
        hits = matrix.index[matrix[aspect]]
        share = len(hits) / max(len(frame), 1)
        emit(f"\n{aspect} ({detector.labels[aspect]})  share={share:.1%}  rows={len(hits)}")
        for row in hits[: args.snippets]:
            text = frame["text"].loc[row]
            match = detector._pattern(aspect, args.lang).search(text)
            if match:
                lo, hi = max(0, match.start() - 28), min(len(text), match.end() + 28)
                emit(f"   [{match.group(0)}] …" + text[lo:hi].replace("\n", " ") + "…")
    if args.out:
        Path(args.out).write_text("\n".join(out), encoding="utf-8")
        print(f"wrote {len(out)} lines to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
