"""Data access for 选品调研: the competitor-listing snapshots and Bing's search suggestions.

    load_snapshot(name)           one compact listing table, read once per process
    tables_for(subject)           which tables hold a product's competitors
    listing_table(market, names)  those tables joined, one row per ASIN
    provenance(name)              where a table came from and how much of its category it covers
    suggestions(query)            Bing's autosuggest for a query, cached for seven days

The tables are written by scripts/fetch_selection_snapshots.py and live in data/raw/ (not in git), so every function here
degrades to an empty table or an unavailable status, and the tools then report 未获取.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

from app.config import CACHE_DIR, DATA_RAW_DIR
from app.zhihu import FileCache

DATASET = "McAuley-Lab__Amazon-Reviews-2023__meta-prefix"
SNAPSHOT_DIR = DATA_RAW_DIR / DATASET
COLUMNS = ["asin", "title", "store", "price", "rating", "rating_number", "features", "main_category", "details", "snapshot"]
HOME = ("home_and_kitchen", "tools_and_home_improvement")
BEAUTY = ("all_beauty",)
TABLES_FOR = {"home": HOME, "home_improvement": HOME, "kitchen": HOME, "furniture": HOME, "lawn_and_garden": HOME, "beauty": BEAUTY, "drugstore": BEAUTY}
EVERY_TABLE = (*HOME, *BEAUTY)
SNAPSHOT_MARKET = "US"  # the only marketplace whose listings are on disk

BING_URL = "https://api.bing.com/qsonhs.aspx"  # autosuggest, undocumented and free; the one form that answered on 2026-12-05
SUGGEST_TTL = 7 * 24 * 3600
SUGGEST_LIMIT = 12
_frames: dict[str, pd.DataFrame] = {}
_notes: dict | None = None
_cache = FileCache(CACHE_DIR / "selection")


def _fetch(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=8) as response:
        return response.read().decode("utf-8", errors="replace")


def live() -> bool:
    """False turns off every network call (tests set SELECTION_LIVE=0); the cache is still read."""
    return os.environ.get("SELECTION_LIVE", "1").strip().lower() not in ("0", "false", "no", "off")


def parse_suggest(payload: str) -> list[str]:
    """The suggestions out of Bing's reply, in Bing's order. The reply is wrapped (if(typeof cb == 'function') cb({...}));
    the first complete JSON object in it is the answer, whatever the wrapper. An empty list for anything else."""
    start = (payload or "").find("{")
    if start < 0:
        return []
    try:
        data, _ = json.JSONDecoder().raw_decode(payload[start:])
    except ValueError:
        return []
    rows = []
    for section in ((data.get("AS") or {}).get("Results") or []) if isinstance(data, dict) else []:
        rows += [str(item.get("Txt") or "").strip() for item in (section or {}).get("Suggests") or []]
    return [row for row in rows if row]


def suggestions(query: str, fetch=None) -> dict:
    """Bing's autosuggest for `query`, in Bing's own order. It shows what people type into Bing, not what they search on
    Amazon, and it carries no volume."""
    query = (query or "").strip()
    base = {"source": "必应联想词", "query": query, "suggestions": [],
            "note": "联想词来自必应搜索框的补全，按必应给出的顺序排；它不是亚马逊站内搜索量。搜索量没有接入关键词工具。"}
    if len(query) < 2:
        return {**base, "status": "unavailable", "reason": "没有可用的检索词"}
    key = FileCache.key("bing", query)
    cached = _cache.get(key, SUGGEST_TTL)
    if cached is not None:
        return {**base, "status": "ok", "suggestions": cached, "cached": True}
    if not live():
        return {**base, "status": "unavailable", "reason": "离线模式：不访问必应"}
    url = f"{BING_URL}?type=cb&cb=cb&q={urllib.parse.quote(query)}&cvid=1"
    try:
        rows = parse_suggest((fetch or _fetch)(url))
    except OSError as error:  # urllib.error.URLError and HTTPError are OSError subclasses
        return {**base, "status": "unavailable", "reason": f"必应联想接口没有返回（{type(error).__name__}）"}
    if not rows:
        return {**base, "status": "unavailable", "reason": "必应没有给这个检索词返回联想词"}
    rows = [{"term": term, "rank": rank} for rank, term in enumerate(dict.fromkeys(rows), 1)][:SUGGEST_LIMIT]
    _cache.put(key, rows, SUGGEST_TTL)
    return {**base, "status": "ok", "suggestions": rows, "cached": False}


def load_snapshot(name: str) -> pd.DataFrame:
    """One listing table; empty (with the right columns) when it is not on disk."""
    if name not in _frames:
        path = SNAPSHOT_DIR / f"{name}.parquet"
        _frames[name] = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=COLUMNS)
    return _frames[name]


def tables_for(subject: str | None) -> tuple[str, ...]:
    """The tables that hold a product's competitors; every table when the category is unknown."""
    return TABLES_FOR.get(subject or "", EVERY_TABLE)


def listing_table(market: str, names) -> tuple[pd.DataFrame, list[str]]:
    """The tables of one marketplace joined, one row per ASIN, and the names of those that are on disk."""
    present = [name for name in names if (SNAPSHOT_DIR / f"{name}.parquet").exists()] if market == SNAPSHOT_MARKET else []
    if not present:
        return pd.DataFrame(columns=COLUMNS), []
    return pd.concat([load_snapshot(name) for name in present], ignore_index=True).drop_duplicates("asin"), present


def _all_notes() -> dict:
    global _notes
    if _notes is None:
        path = SNAPSHOT_DIR / "PROVENANCE.json"
        try:
            _notes = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            _notes = {}
    return _notes


def provenance(name: str) -> dict:
    """What is known about one table: its origin, when it was fetched, how many rows carry a price, and how much of the
    category file it covers (a prefix of a file that is not ordered, so close to a random sample)."""
    entry = dict(_all_notes().get(name) or {})
    prefix, size = entry.get("prefix_bytes") or 0, entry.get("file_bytes") or 0
    entry["snapshot"] = name
    entry["coverage_share"] = round(prefix / size, 4) if size else 1.0
    return entry
