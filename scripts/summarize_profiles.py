"""One line per dataset: file count, size, and the row counts of its largest data files.

Usage:
  python -I scripts/summarize_profiles.py --meta-dir data/meta

Reads the profiles written by inspect_data.py, so it only reports what was measured.
ASCII output; open the profile itself for columns and samples.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SIZE_RE = re.compile(r"^(\d+) files, ([\d.]+[KMG]?B)$")
SECTION_RE = re.compile(r"^### `([^`]+)` \(([\d.]+[KMG]?B)\)")
ROWS_RE = re.compile(r"rows:?\s*(?:\(newline count minus header, approximate\))?:?\s*\*\*([\d,]+)\*\*")
UNITS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3}


def to_bytes(text: str) -> int:
    m = re.match(r"([\d.]+)([KMG]?B)", text)
    return int(float(m.group(1)) * UNITS[m.group(2)]) if m else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--meta-dir", required=True, type=Path)
    ap.add_argument("--top", type=int, default=4)
    args = ap.parse_args()
    for path in sorted((args.meta_dir.resolve() / "profiles").glob("*.md")):
        files = "?"
        size = ""
        rows: list[tuple[str, int]] = []
        current = None
        for line in path.read_text(encoding="utf-8").splitlines():
            m = SIZE_RE.match(line)
            if m and files == "?":
                files, size = m.group(1), m.group(2)
            s = SECTION_RE.match(line)
            if s:
                current = (s.group(1), to_bytes(s.group(2)))
                continue
            r = ROWS_RE.search(line)
            if r and current:
                rows.append((f"{current[0]} ({current[1] // 1024:,} KB)", int(r.group(1).replace(",", ""))))
                current = None
        rows.sort(key=lambda t: -t[1])
        total = sum(n for _, n in rows)
        print(f"{path.stem}")
        print(f"    files={files} size={size} counted_rows_total={total:,} data_files_with_rows={len(rows)}")
        for name, n in rows[: args.top]:
            print(f"    {n:>12,}  {name.encode('ascii', 'replace').decode('ascii')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
