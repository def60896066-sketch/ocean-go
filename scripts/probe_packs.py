"""Read-only probe: what the datasets behind a 湾区外贸 pack and a 粤港澳双城 pack actually contain.

Usage: python -I scripts/probe_packs.py <project root> <utf-8 output file>
Prints nothing but a status line; the Chinese text goes to the output file.
"""
import collections
import json
import sys
from pathlib import Path

import pandas as pd

root = Path(sys.argv[1])
out_path = Path(sys.argv[2])
raw = root / "data" / "raw"
lines = []


def show(title):
    lines.extend(["", "## " + title])


def jsonl_head(path, limit=None):
    rows = []
    with path.open(encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
            if limit and len(rows) >= limit:
                break
    return rows


# ---------------------------------------------------------------- 1. CultureLens
show("CultureLens")
cl_dir = raw / "sameearif__CultureLens" / "data"
norms, seen = [], set()
for split in ("train", "validation", "test_seen", "test_unseen"):
    path = cl_dir / f"{split}.json"
    if path.exists():
        for item in json.loads(path.read_text(encoding="utf-8")):
            if item.get("norm") and item.get("norm_id") not in seen:
                seen.add(item["norm_id"])
                norms.append(item)
lines.append(f"norms={len(norms)}; item keys={sorted(norms[0].keys())}")
by_code = collections.Counter(n["norm_id"].split("__")[0] for n in norms)
lines.append(f"countries={len(by_code)}; top 12: " + ", ".join(f"{c}={v}" for c, v in by_code.most_common(12)))
lines.append("codes starting with H or M: " + ", ".join(sorted(c for c in by_code if c[:1] in "HM")))
for code in sorted(c for c in by_code if c.upper() in ("HKG", "HK", "MAC", "MO", "TWN", "SGP")):
    subset = [n for n in norms if n["norm_id"].split("__")[0] == code]
    topics = collections.Counter(n["norm_id"].split("__")[1] for n in subset)
    lines.append(f"{code}: {len(subset)} norms; topics: " + ", ".join(f"{t}={v}" for t, v in topics.most_common()))
    for n in subset[:6]:
        lines.append(f"  {n['norm_id']}: {n['norm'][:140]}")

# ---------------------------------------------------------------- 2. Cantonese corpora
for folder, limit in (("raptorkwok__cantonese-chinese-parallel-corpus-base", None), ("HKAllen__cantonese-chinese-parallel-corpus", 3000)):
    show(folder)
    for path in sorted((raw / folder).rglob("*.json"))[:4]:
        rows = jsonl_head(path, limit)
        if not rows:
            continue
        lines.append(f"{path.relative_to(raw / folder)}: >= {len(rows)} rows; keys={list(rows[0].keys())}")
        for row in rows[:3]:
            lines.append("  " + json.dumps(row, ensure_ascii=False)[:260])

# ---------------------------------------------------------------- 3. Trade emails
show("lablup synthetic trade emails")
for path in sorted((raw / "lablup__tariff_trade_domain.synthetic_trade_email_sum_tag_kr").rglob("*.parquet")):
    frame = pd.read_parquet(path)
    lines.append(f"{path.name}: shape={frame.shape}; columns={list(frame.columns)}")
    row = frame.iloc[0].to_dict()
    for key, value in row.items():
        text = str(value).replace("\n", " ")
        lines.append(f"  {key}: {text[:220]}")

# ---------------------------------------------------------------- 4. HS6 profiles
show("HS6 trade profiles")
for path in sorted((raw / "yugalinks__import-export-product-profile-series-v1").rglob("*.parquet")):
    frame = pd.read_parquet(path)
    lines.append(f"{path.name}: shape={frame.shape}; columns={list(frame.columns)}")
    lines.append("  dtypes: " + ", ".join(f"{c}:{frame[c].dtype}" for c in frame.columns))
    lines.append("  head: " + frame.head(3).to_json(orient="records", force_ascii=False)[:700])
    text_columns = [c for c in frame.columns if frame[c].dtype == object]
    words = ("drone", "air conditioner", "furniture", "lamp", "cosmetic", "telephone", "laptop", "electric vehicle", "lamp")
    for column in text_columns:
        sample = frame[column].astype(str).head(40000)
        for word in words:
            hits = sample[sample.str.contains(word, case=False, na=False)]
            if len(hits):
                lines.append(f"  '{word}' in column {column}: {len(hits)} of first 40,000 (e.g. {hits.iloc[0][:80]})")

out_path.write_text("\n".join(lines), encoding="utf-8")
print(f"wrote {len(lines)} lines to {out_path}")
