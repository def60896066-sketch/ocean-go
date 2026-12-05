"""Build data/DATA_MANIFEST.md and .json from measured records plus a hand-written catalog.

Usage:
  python -I scripts/build_manifest.py --catalog scripts/catalog.json --meta-dir data/meta --out-dir data

Measured facts come from what the other scripts wrote:
  meta/sources/NAME.json     provenance written by hf_download.py (files, bytes, time)
  meta/sha256/NAME.txt       per-file SHA-256
  meta/NAME.json             licence and file list from the mirror API (hf_meta.py)
  meta/profiles/NAME.md      row counts and columns (inspect_data.py)
Judgement (intended use, licence reading, usage limits, why something was skipped)
lives in the catalog file so it stays reviewable in one place.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

COMMERCIAL_LABEL = {
    "commercial_ok": "可商用",
    "non_commercial": "仅非商用",
    "custom_terms": "自定义条款",
    "unknown": "无许可声明",
}
STATUS_LABEL = {
    "downloaded": "已下载",
    "downloaded_partial": "已下载（子集）",
    "local_reference": "本机已有",
    "not_downloaded": "未下载",
}
ROWS_RE = re.compile(r"(?:rows:?\s*(?:\(newline count minus header, approximate\))?:?|length:)\s*\*\*([\d,]+)\*\*")
SECTION_RE = re.compile(r"^### `([^`]+)`")
SKIP_TOP_LEVELS = {".cache"}


def human(n: float) -> str:
    """Binary units, labelled as such: 1024-based sizes are what file managers show on Windows."""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}GB"


def rows_from_profile(path: Path) -> list[tuple[str, int]]:
    """(file, rows) for the data files a profile managed to count, largest first."""
    found: list[tuple[str, int]] = []
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        m = SECTION_RE.match(line)
        if m:
            current = m.group(1)
            continue
        if current:
            r = ROWS_RE.search(line)
            if r:
                found.append((current, int(r.group(1).replace(",", ""))))
                current = None
    return sorted(found, key=lambda t: -t[1])


def dir_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_TOP_LEVELS))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--catalog", required=True, type=Path)
    ap.add_argument("--meta-dir", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    args = ap.parse_args()
    meta = args.meta_dir.resolve()
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    plan_tiers = {d["name"]: d.get("tier") for d in json.loads((Path(__file__).resolve().parent / "download_plan.json").read_text(encoding="utf-8"))["datasets"]}

    records = []
    for entry in catalog["datasets"]:
        name = entry["name"]
        rec = dict(entry)
        rec["tier"] = entry.get("tier") or plan_tiers.get(name) or "-"
        if entry["status"] in ("downloaded", "downloaded_partial"):
            src = meta / "sources" / f"{name}.json"
            if not src.exists():
                rec["status"] = "not_downloaded"
                rec.setdefault("reason", "队列里排了但没有完成下载的记录")
            else:
                s = json.loads(src.read_text(encoding="utf-8"))
                rec["n_files"] = s["n_files"]
                rec["total_bytes"] = s["total_bytes"]
                rec["downloaded_at"] = s["downloaded_at"]
                rec["revision"] = s.get("revision") or s.get("revision_requested")
                rec["sha256_file"] = f"meta/sha256/{name}.txt"
                rec["dir"] = f"raw/{name}"
                prof = meta / "profiles" / f"{name}.md"
                rec["rows"] = rows_from_profile(prof) if prof.exists() else []
                rec["profile"] = f"meta/profiles/{name}.md" if prof.exists() else None
        elif entry["status"] == "local_reference":
            root = Path(entry["path"])
            files = dir_files(root) if root.exists() else []
            rec["n_files"] = len(files)
            rec["total_bytes"] = sum(p.stat().st_size for p in files)
        records.append(rec)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "DATA_MANIFEST.json").write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")

    out = [
        "# 数据清单",
        "",
        f"生成时间：{__import__('time').strftime('%Y-%m-%d %H:%M')}。由 `scripts/build_manifest.py` 从实测记录生成，文件数、体积、行数都来自本机测量；用途、许可判读和使用边界写在 `scripts/catalog.json`。",
        "",
        "目录约定：每个数据集一个独立目录（`data/raw/<所有者__名称>/`），校验值在 `data/meta/sha256/`，字段画像在 `data/meta/profiles/`。体积按 1024 进位。",
        "",
    ]
    totals = [r for r in records if r["status"] in ("downloaded", "downloaded_partial")]
    out += [
        f"已下载 {len(totals)} 个数据集，共 {sum(r.get('n_files', 0) for r in totals):,} 个文件、{human(sum(r.get('total_bytes', 0) for r in totals))}"
        f"（{sum(r.get('total_bytes', 0) for r in totals):,} 字节）。全部文件在下载后重算过 SHA-256，LFS 文件逐一比对了镜像站公布的哈希；复跑 `scripts/verify_checksums.py` 可再次校验。",
        "",
        "## 许可判读",
        "",
        "| 标记 | 含义 |",
        "|---|---|",
    ]
    meaning = {
        "commercial_ok": "Apache-2.0、MIT、CC BY 4.0、CC0 或公有领域。黑客松演示和后续产品化都可以用，注意署名。",
        "non_commercial": "CC BY-NC 系列或 Amazon 研究专用条款。演示和比赛可以用，不能商用；Amazon 条款连付费实习场景都排除。",
        "custom_terms": "发布者写了自有条款。用之前读目录里的 LICENSE 或 README 的 Terms 段。",
        "unknown": "页面没有许可声明。默认不使用，除非能确认来源授权。",
    }
    for key in ("commercial_ok", "non_commercial", "custom_terms", "unknown"):
        out.append(f"| {COMMERCIAL_LABEL[key]} | {meaning[key]} |")

    for tier, title in (("core", "核心数据（主线产品）"), ("pivot", "备胎与扩展（询盘、单证、港澳）"), ("-", "其他")):
        group = [r for r in records if r["tier"] == tier]
        if not group:
            continue
        out += ["", f"## {title}", ""]
        for r in group:
            status = STATUS_LABEL.get(r["status"], r["status"])
            out.append(f"### {r.get('title', r['name'])}　·　{COMMERCIAL_LABEL.get(r.get('commercial', 'unknown'), r.get('commercial'))}　·　{status}")
            out.append("")
            if r.get("source") == "huggingface":
                out.append(f"- 来源：`{r['repo']}`（<https://huggingface.co/datasets/{r['repo']}>）")
            elif r.get("url"):
                out.append(f"- 来源：{r['url']}")
            if r.get("dir"):
                out.append(f"- 位置：`data/{r['dir']}`")
            if r.get("path"):
                out.append(f"- 位置：`{r['path']}`（旧项目已有，未复制）")
            if r.get("n_files") is not None:
                size = f"，{human(r['total_bytes'])}" if r.get("total_bytes") is not None else ""
                out.append(f"- 规模：{r['n_files']:,} 个文件{size}")
            if r.get("rows"):
                shown = "；".join(f"`{f}` {n:,} 行" for f, n in r["rows"][:4])
                more = f"；另 {len(r['rows']) - 4} 个文件见画像" if len(r["rows"]) > 4 else ""
                out.append(f"- 行数：{shown}{more}")
            if r.get("license"):
                out.append(f"- 许可：{r['license']}")
            if r.get("sha256_file"):
                out.append(f"- 校验：`data/{r['sha256_file']}`")
            if r.get("profile"):
                out.append(f"- 画像：`data/{r['profile']}`")
            for label, key in (("用途", "use"), ("使用边界", "limits"), ("说明", "reason")):
                if r.get(key) and r.get(key) != "-":
                    out.append(f"- {label}：{r[key]}")
            out.append("")

    (args.out_dir / "DATA_MANIFEST.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    sys.stdout.write(f"manifest written: {len(records)} entries, {len(totals)} downloaded\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
