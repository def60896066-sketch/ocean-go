"""Profile downloaded datasets without executing anything inside them.

Usage:
  python -I scripts/inspect_data.py --raw-dir data/raw --meta-dir data/meta [NAME ...]

For every dataset directory under <raw-dir> (or the names given) this writes
<meta-dir>/profiles/NAME.md with: file inventory, row counts, columns and dtypes,
cheap distinct-value counts for small categorical columns, and three truncated
sample rows. Parquet is read with pyarrow, delimited text and JSON with pandas.
The output is UTF-8 Markdown; open it in an editor rather than the console.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

# Government CSVs can carry remarks far beyond the csv module's 128KB default field size.
csv.field_size_limit(2**31 - 1)

TEXT_SUFFIXES = {".csv", ".tsv", ".json", ".jsonl", ".txt", ".md"}
SAMPLE_ROWS = 3
CELL_CHARS = 220
MAX_CATEGORICAL_ROWS = 300_000
MAX_CATEGORICAL_UNIQUE = 40
MAX_FULL_READ_BYTES = 300 * (1 << 20)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}GB"


def clip(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= CELL_CHARS else text[:CELL_CHARS] + "…"


def frame_block(df: pd.DataFrame, max_rows: int = SAMPLE_ROWS) -> list[str]:
    lines = ["| " + " | ".join(map(str, df.columns)) + " |", "|" + "---|" * len(df.columns)]
    for _, row in df.head(max_rows).iterrows():
        lines.append("| " + " | ".join(clip(v).replace("|", "\\|") for v in row.values) + " |")
    return lines


def categorical_summary(df: pd.DataFrame) -> list[str]:
    """Distinct values for low-cardinality text columns; what you need to see first."""
    lines: list[str] = []
    if len(df) > MAX_CATEGORICAL_ROWS:
        return lines
    for col in df.columns:
        series = df[col]
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series) or pd.api.types.is_bool_dtype(series)):
            continue
        values = series.dropna()
        if values.map(lambda v: isinstance(v, str) and len(v) > 80 or not isinstance(v, (str, bool))).any():
            continue
        counts = values.astype(str).value_counts()
        if 1 < len(counts) <= MAX_CATEGORICAL_UNIQUE:
            top = ", ".join(f"{clip(k)}={v:,}" for k, v in counts.head(12).items())
            lines.append(f"- `{col}` ({len(counts)} distinct): {top}")
    return lines


def profile_parquet(path: Path) -> list[str]:
    pf = pq.ParquetFile(path)
    lines = [f"- rows: **{pf.metadata.num_rows:,}**, row groups: {pf.metadata.num_row_groups}"]
    names = pf.schema_arrow.names
    lines.append("- columns: " + ", ".join(f"`{n}`:{pf.schema_arrow.field(n).type}" for n in names))
    head = next(pf.iter_batches(batch_size=SAMPLE_ROWS)).to_pandas()
    lines += ["", *frame_block(head)]
    if pf.metadata.num_rows <= MAX_CATEGORICAL_ROWS:
        lines += ["", "Low-cardinality text columns:"] + categorical_summary(pf.read().to_pandas())
    return lines


def profile_delimited(path: Path) -> list[str]:
    sep = "\t" if path.suffix == ".tsv" else ","
    common = dict(sep=sep, dtype=str, keep_default_na=False, encoding="utf-8", engine="python")
    head = pd.read_csv(path, nrows=SAMPLE_ROWS, **common)
    lines = [f"- delimiter: {'TAB' if sep == chr(9) else 'comma'}", "", *frame_block(head)]
    if path.stat().st_size <= MAX_FULL_READ_BYTES:
        # Count through the parser: quoted fields may contain newlines, so counting b"\n" would be wrong.
        full = pd.read_csv(path, **common)
        lines.insert(0, f"- rows: **{len(full):,}**")
        lines += ["", "Low-cardinality text columns:"] + categorical_summary(full)
    else:
        with path.open("rb") as fh:
            rows = max(sum(buf.count(b"\n") for buf in iter(lambda: fh.read(1 << 20), b"")) - 1, 0)
        lines.insert(0, f"- rows (newline count minus header, approximate): **{rows:,}**")
    return lines


def profile_jsonl(path: Path) -> list[str]:
    rows = []
    count = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            count += 1
            if len(rows) < SAMPLE_ROWS:
                rows.append(json.loads(line))
            elif path.stat().st_size > MAX_FULL_READ_BYTES:
                break
    return [f"- one JSON object per line; rows: **{count:,}**"] + [f"- sample {i + 1}: `{clip(r)}`" for i, r in enumerate(rows)]


def profile_json(path: Path) -> list[str]:
    if path.stat().st_size > 400 * (1 << 20):
        return ["- JSON larger than 400MB: not parsed by the profiler"]
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        text = fh.read(4096)
    first_line = text.split("\n", 1)[0]
    try:
        json.loads(first_line)
        multi_line = len(text.split("\n", 1)) > 1 and text.split("\n", 1)[1].strip().startswith("{")
    except json.JSONDecodeError:
        multi_line = False
    if multi_line:
        # A .json name but one object per line: profile it as JSONL and say so.
        return ["- named .json but holds one JSON object per line"] + profile_jsonl(path)
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        data = json.load(fh)
    lines = [f"- top-level type: {type(data).__name__}", f"- length: **{len(data):,}**" if hasattr(data, "__len__") else ""]
    items = data if isinstance(data, list) else (list(data.values()) if isinstance(data, dict) else [data])
    for i, item in enumerate(items[:SAMPLE_ROWS]):
        if isinstance(item, dict):
            keys = list(item.keys())
            lines.append(f"- item {i + 1} keys: {keys}")
            lines.append(f"  - `{clip(item)}`")
        else:
            lines.append(f"- item {i + 1}: `{clip(item)}`")
    return [ln for ln in lines if ln is not None and ln != ""]


def profile_dataset(raw: Path, meta: Path, name: str) -> Path:
    root = raw / name
    files = sorted(p for p in root.rglob("*") if p.is_file() and ".cache" not in p.relative_to(root).parts)
    lines = [f"# {name}", "", f"Path: `{root}`", "", "## Files", "", f"{len(files)} files, {human(sum(p.stat().st_size for p in files))}", ""]
    for p in files[:60]:
        lines.append(f"- `{p.relative_to(root).as_posix()}` ({human(p.stat().st_size)})")
    if len(files) > 60:
        lines.append(f"- … and {len(files) - 60} more")

    data_files = [p for p in files if p.suffix.lower() in {".parquet", ".csv", ".tsv", ".json", ".jsonl"}]
    lines += ["", "## Data files", ""]
    for p in data_files[:40]:
        rel = p.relative_to(root).as_posix()
        lines += [f"### `{rel}` ({human(p.stat().st_size)})", ""]
        try:
            if p.suffix.lower() == ".parquet":
                lines += profile_parquet(p)
            elif p.suffix.lower() in {".csv", ".tsv"}:
                lines += profile_delimited(p)
            elif p.suffix.lower() == ".jsonl":
                lines += profile_jsonl(p)
            else:
                lines += profile_json(p)
        except Exception as e:  # noqa: BLE001 - a broken file must not stop the other profiles
            lines.append(f"- **could not read**: {type(e).__name__}: {str(e)[:200]}")
        lines.append("")
    if len(data_files) > 40:
        lines += ["", f"… {len(data_files) - 40} more data files not profiled."]

    out = meta / "profiles" / f"{name}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw-dir", required=True, type=Path)
    ap.add_argument("--meta-dir", required=True, type=Path)
    ap.add_argument("names", nargs="*", help="dataset directory names; default = every directory under raw-dir")
    args = ap.parse_args()
    raw = args.raw_dir.resolve()
    meta = args.meta_dir.resolve()
    names = args.names or sorted(p.name for p in raw.iterdir() if p.is_dir())
    for name in names:
        if not (raw / name).is_dir():
            print(f"[skip] no directory named {name}")
            continue
        out = profile_dataset(raw, meta, name)
        print(f"[profile] {name} -> {out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
