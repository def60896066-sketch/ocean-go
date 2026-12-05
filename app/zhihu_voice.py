"""The two ends of the card when a side is built from search snippets rather than a review corpus.

ZhihuVoice  the sender side, in every scenario: what Zhihu talks about
WebVoice     a receiver side without a review corpus: what 全网搜索 returns in the receiver's own language
             (越南 for 卖货; sourcing guides for 接单; 港澳 customers for 迎客)

Input : a scenario (its query templates, its lexicon, the receiver language), the Zhihu client
Process: 1. one search call per query (cached for 6 hours by the client), highlight tags stripped,
            de-duplicated by content id
         2. Zhihu only: for the most up-voted results that sit under a question, one page of 回答摘要 each
         3. every successful collection is merged into an offline snapshot on disk
         4. the snippets go through the scenario's lexicon; the Zhihu side also through the Chinese sentiment
            model. A web side is not scored for sentiment: a sourcing guide is not praise or complaint.
Output: a "side" (aspect table plus per-aspect example snippets with their links), in the same shape
        Store.side() returns for a review market, so mismatch() can take any two of them.

The web side is kept to the receiver's own voice by rules applied here, never by the API's Filter: on the
live API host== matches the full host name only (www. included) and a Filter-carrying call trips the
frequency limit at the fourth in a row. The rules are in WebVoice.

Degradation order, each step labelled in the result: live API -> partial (some queries failed) ->
offline snapshot -> unavailable. A side with fewer than MIN_ROWS usable snippets is reported as unavailable
rather than compared: a share computed on a dozen snippets would be noise presented as a finding.

The key of a side is what its queries depend on: for 卖货's Zhihu side the category alone (as before), for
every other side a (market, subject) pair.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import pandas as pd

from app.config import BUILD_DIR
from app.ids import safe_name, web_id, zhihu_id
from app.insight import aspect_table, fill_sentiment
from app.rule_engine import CJK, IDEOGRAPH, AspectDetector, is_simplified
from app.zhihu import EMPHASIS, ZhihuClient, ZhihuError

MIN_ROWS = 30
MIN_TEXT = 15
SNAPSHOT_DIR = BUILD_DIR / "zhihu" / "snapshots"
WEB_SNAPSHOT_DIR = BUILD_DIR / "web" / "snapshots"
QUESTION_URL = re.compile(r"https?://(?:www\.)?zhihu\.com/question/\d+")
TAGS = re.compile(r"<[^>]+>")


def clean(text) -> str:
    return TAGS.sub("", EMPHASIS.sub("", str(text or ""))).strip()


def host_of(url) -> str:
    """The page's host name, lower-case; '' when there is none."""
    return (urlparse(str(url or "")).hostname or "").lower()


def left_out(collected: dict, script_label: str = "简体") -> str:
    """What was fetched and not counted, in words: pages in another script, Zhihu pages, pages too old or undated."""
    parts = []
    if collected.get("dropped"):
        parts.append(f"{collected['dropped']} 条{script_label}页面")
    excluded = collected.get("excluded") or {}
    if excluded.get("知乎页面"):
        parts.append(f"{excluded['知乎页面']} 条知乎页面")
    dated_out = sum(count for reason, count in excluded.items() if reason != "知乎页面")
    if dated_out:
        parts.append(f"{dated_out} 条过早或没有发布时间的页面")
    return f"；另有 {'、'.join(parts)}未计入" if parts else ""


def search_row(item: dict, query: str) -> dict | None:
    content_id = str(item.get("ContentID") or item.get("Url") or "").strip()
    text = clean(item.get("ContentText"))
    if not content_id or not text:
        return None
    return {
        "content_id": content_id,
        "kind": "search",
        "query": query,
        "title": clean(item.get("Title")),
        "text": text,
        "url": item.get("Url"),
        "votes": item.get("VoteUpCount"),
        "comments": item.get("CommentCount"),
        "author": item.get("AuthorName"),
        "authority": item.get("AuthorityLevel"),
        "content_type": item.get("ContentType"),
        "edit_time": item.get("EditTime"),
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def answer_row(item: dict, question_url: str, title: str) -> dict | None:
    content_id = str(item.get("ContentToken") or item.get("Url") or "").strip()
    text = clean(item.get("Summary"))
    if not content_id or not text:
        return None
    return {
        "content_id": content_id, "kind": "answer_summary", "query": question_url, "title": title, "text": text,
        "url": item.get("Url"), "votes": None, "comments": None, "author": None, "authority": None,
        "content_type": item.get("ContentType"), "edit_time": None, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def web_row(item: dict, query: str) -> dict | None:
    """A 全网搜索 result. There is no content id, so the URL is the identity (and the evidence id is derived from it)."""
    url = str(item.get("Url") or "").strip()
    text = clean(item.get("ContentText"))
    if not url or not text:
        return None
    return {
        "content_id": web_id(url), "kind": "web", "query": query, "title": clean(item.get("Title")) or url, "text": text,
        "url": url, "votes": None, "comments": None, "author": None, "authority": None,
        "content_type": None, "edit_time": item.get("EditTime"), "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


evidence_id = zhihu_id  # the name tools.py imports


class SnippetVoice:
    """One end of the card, built from search snippets. Subclasses say where the snippets come from."""
    source = "zhihu"                 # the side's `source`, also the ledger kind of its snippets
    label = "知乎站内讨论"
    language = "zh"                  # language of the snippets, which selects the lexicon's keyword list
    label_sentiment = True
    empty_reason = "知乎搜索没有返回可用结果"

    def __init__(self, client: ZhihuClient, scenario, sentiment=None, snapshot_dir: Path = SNAPSHOT_DIR, min_rows: int = MIN_ROWS):
        self.client = client
        self.scenario = scenario
        self.detector: AspectDetector = scenario.detector
        self.sentiment = sentiment
        self.snapshot_dir = Path(snapshot_dir)
        self.min_rows = min_rows

    # ---------- what a subclass provides ----------
    def queries(self, key) -> list[str]:
        raise NotImplementedError

    def search(self, query: str, search_filter: str | None = None) -> dict:
        return self.client.search_zhihu(query)  # 知乎站内搜索 has no filter; the argument is for the web side

    def row(self, item: dict, query: str) -> dict | None:
        return search_row(item, query)

    def admits(self, text: str) -> bool:
        """Whether a snippet may speak for this side. The Zhihu side takes everything it is given."""
        return True

    def excluded(self, row: dict) -> str | None:
        """Why a fetched page does not speak for this side (counted and reported), or None when it may."""
        return None

    def expand(self, rows: dict, base: dict) -> dict:
        return {}

    def market(self, key) -> str:
        return "CN"

    def evidence_of(self, row: dict) -> str:
        return zhihu_id(row["content_id"])

    # ---------- snapshot ----------
    def snapshot_path(self, key) -> Path:
        name = key if isinstance(key, str) else f"{self.scenario.id}__{key[0]}__{key[1]}"
        return self.snapshot_dir / f"{safe_name(name)}.jsonl"

    def load_snapshot(self, key) -> list[dict]:
        path = self.snapshot_path(key)
        if not path.exists():
            return []
        rows = []
        # split on newlines only: a U+2028 inside a Zhihu text is not a line end, and splitlines() would cut the row
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
        return rows

    def save_snapshot(self, key, rows: list[dict]) -> int:
        merged = {row["content_id"]: row for row in self.load_snapshot(key)}
        merged.update({row["content_id"]: row for row in rows})
        path = self.snapshot_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in merged.values()), encoding="utf-8")
        temp.replace(path)
        return len(merged)

    # ---------- collection ----------
    def collect(self, key, search_filter: str | None = None) -> dict:
        queries = self.queries(key)
        base = {"scenario": self.scenario.id, "source": self.source, "queries": queries, "errors": [], "api_calls": 0, "cached_calls": 0, "dropped": 0, "excluded": {}}
        if not self.client.configured:
            return self._from_snapshot(key, base, "知乎 Access Secret 未配置")
        rows: dict[str, dict] = {}
        for query in queries:
            try:
                result = self.search(query, search_filter)
            except ZhihuError as error:
                base["errors"].append({"query": query, **error.as_dict()})
                if str(error.code) == "30001":
                    break  # quota or rate limit: stop now, the breaker keeps later calls away too
                continue
            base["api_calls" if not result.get("cached") else "cached_calls"] += 1
            for item in (result.get("data") or {}).get("Items") or []:
                row = self.row(item, query)
                if not row or row["content_id"] in rows:
                    continue
                reason = self.excluded(row)
                if reason:
                    base["excluded"][reason] = base["excluded"].get(reason, 0) + 1
                    continue
                if not self.admits((row.get("title") or "") + "。" + row["text"]):
                    base["dropped"] += 1  # counted and reported, never silently forgotten
                    continue
                rows[row["content_id"]] = row
        rows.update(self.expand(rows, base))
        if not rows:
            reason = self.empty_reason + (f"（{base['errors'][0]['code']}：{base['errors'][0]['message']}）" if base["errors"] else "")
            return self._from_snapshot(key, base, reason)
        total = self.save_snapshot(key, list(rows.values()))
        return {**base, "status": "partial" if base["errors"] else "live", "rows": list(rows.values()), "snapshot_rows": total,
                "reason": None if not base["errors"] else f"{len(base['errors'])} 个查询失败，其余照常使用"}

    def _from_snapshot(self, key, base: dict, reason: str) -> dict:
        rows = [row for row in self.load_snapshot(key) if not self.excluded(row)]  # an older snapshot may hold what is excluded today
        if rows:
            fetched = max((row.get("fetched_at") or "" for row in rows), default="")
            return {**base, "status": "snapshot", "rows": rows, "reason": f"{reason}；使用离线快照（最近抓取 {fetched}）", "snapshot_rows": len(rows)}
        return {**base, "status": "unavailable", "rows": [], "reason": f"{reason}；也没有离线快照"}

    # ---------- side ----------
    def frame(self, rows: list[dict]) -> pd.DataFrame:
        # likes and authority as object columns: a list with None in it would otherwise become float NaN, and
        # "NaN" is what json.dumps writes for it, which no browser can parse (a live run broke on it, 2026-12-02)
        return pd.DataFrame(
            {
                "voice_id": [self.evidence_of(row) for row in rows],
                "text": [((row.get("title") or "") + "。" + row["text"]).strip("。") for row in rows],
                "language": self.language,
                "rating": np.nan,
                "sentiment": None,
                "likes": pd.Series([row.get("votes") for row in rows], dtype="object"),
                "url": [row.get("url") for row in rows],
                "title": [row.get("title") for row in rows],
                "authority": pd.Series([row.get("authority") for row in rows], dtype="object"),
            }
        )

    def left_out(self, collected: dict) -> str:
        return left_out(collected)

    def side(self, key) -> dict:
        collected = self.collect(key)
        info = {k: collected.get(k) for k in ("status", "reason", "queries", "errors", "api_calls", "cached_calls", "snapshot_rows", "dropped", "excluded", "relaxed", "local_rows", "passes")}
        rows = collected["rows"]
        base = {"market": self.market(key), "source": self.source, **info, "left_out": self.left_out(collected)}
        dropped = base["left_out"]
        if not rows:
            return {"available": False, **base, "reason": ((info.get("reason") or "") + dropped) or None}
        frame = self.frame(rows)
        frame = frame[frame["text"].str.len() >= MIN_TEXT]
        if len(frame) < self.min_rows:
            return {**base, "available": False, "rows": int(len(frame)),
                    "reason": f"只收集到 {len(frame)} 条可用的{self.label}内容，少于 {self.min_rows} 条，不足以计算占比" + (f"；{info['reason']}" if info.get("reason") else "") + dropped}
        frame = frame.reset_index(drop=True)
        if self.label_sentiment and self.sentiment is not None:
            frame = fill_sentiment(frame, self.sentiment)
        matrix = self.detector.matrix(frame["text"], frame["language"])
        # a side that had to be widened beyond the scenario's local hosts is less surely the receiver's own voice;
        # whatever else is true of it (a snapshot, failed queries) stays in the reason
        note = info.get("reason")
        if collected.get("relaxed"):
            note = f"本地站点只找到 {collected['local_rows']} 条，已放宽到全网" + (f"；{note}" if note else "")
        return {**base, "available": True, "rows": int(len(frame)), "reason": note, "aspects": aspect_table(frame, matrix, self.detector), "examples": self.examples(frame, matrix)}

    def examples(self, frame: pd.DataFrame, matrix: pd.DataFrame, per_aspect: int = 3) -> dict[str, list[dict]]:
        """For each aspect, the most up-voted snippets that mention it, with a window around the match."""
        votes = pd.to_numeric(frame["likes"], errors="coerce").fillna(0)
        result: dict[str, list[dict]] = {}
        for aspect in matrix.columns:
            hits = frame[matrix[aspect]]
            if hits.empty:
                continue
            pattern = self.detector._pattern(aspect, self.language)
            picked = []
            for index in votes[hits.index].sort_values(ascending=False).index[:per_aspect]:
                text = frame.at[index, "text"]
                match = pattern.search(text) if pattern else None
                start = max(0, (match.start() if match else 0) - 40)
                picked.append({
                    "evidence_id": frame.at[index, "voice_id"],
                    "title": frame.at[index, "title"],
                    "excerpt": ("…" if start else "") + text[start:start + 120],
                    "url": frame.at[index, "url"],
                    "votes": int(votes[index]),
                    "authority": frame.at[index, "authority"],
                    "source": self.source,
                })
            result[aspect] = picked
        return result


class ZhihuVoice(SnippetVoice):
    """The sender side: Zhihu search plus 回答摘要 under the top questions. Key: the category (卖货) or (market, subject)."""
    source, label, language = "zhihu", "知乎站内讨论", "zh"
    expand_questions = 3  # how many of the top questions get one page of answer summaries

    def queries(self, key) -> list[str]:
        market, subject = self._unpack(key)
        return self.scenario.sender_queries(market, self.scenario.subject(subject))

    def _unpack(self, key) -> tuple[str, str]:
        if isinstance(key, str):
            return self.scenario.default_market, key
        return key[0], key[1]

    def expand(self, rows: dict, base: dict) -> dict:
        """One page of answer summaries under the most up-voted questions found by search."""
        added: dict[str, dict] = {}
        questions: dict[str, tuple[int, str]] = {}
        for row in rows.values():
            match = QUESTION_URL.search(str(row.get("url") or ""))
            if match:
                votes = int(row.get("votes") or 0)
                if votes > questions.get(match.group(0), (-1, ""))[0]:
                    questions[match.group(0)] = (votes, row.get("title") or "")
        limit = self.expand_questions
        for url, (_, title) in sorted(questions.items(), key=lambda kv: -kv[1][0])[:limit]:
            try:
                result = self.client.question_answers(url, 0, 20)
            except ZhihuError as error:
                base["errors"].append({"question_url": url, **error.as_dict()})
                if str(error.code) == "30001":
                    break
                continue
            base["api_calls" if not result.get("cached") else "cached_calls"] += 1
            for item in (result.get("data") or {}).get("Items") or []:
                row = answer_row(item, url, title)
                if row and row["content_id"] not in rows:
                    added[row["content_id"]] = row
        return added


class WebVoice(SnippetVoice):
    """A receiver side from 全网搜索. Key: (market, subject). No sentiment: web content is not rated and not a review.

    Four rules keep this side the receiver's own voice. All are applied here to what one unfiltered search
    returns, because the API's Filter turned out to be unusable for it (see Scenario.local_hosts):
      script    where the receiver writes in another script (receiver_script: traditional, for 港澳),
                simplified-script pages are not counted at all: a simplified page about 港澳顾客 is the
                mainland talking about them, not them talking
      language  a receiver who does not write in Chinese, Japanese or Korean (receiver_language en or vi):
                a page that does is likewise someone else talking about them
      zhihu     Zhihu pages are the sender side's source by construction (zhihu_search), so they never
                count here, whatever script they are in: Shenzhen clinics write marketing in traditional too
      recency   receiver_since_days: only pages published within that many days (EditTime); a page without
                a date cannot show that it is recent, and is left out too
    And the scenario may name the hosts that carry the receiver's own voice (receiver_hosts). Pages on them
    are counted first: the side is built from them alone when there are at least twice the minimum, and
    otherwise from every admitted page, labelled as widened (relaxed) with the local count in its reason."""
    source, label = "web", "全网搜索"
    label_sentiment = False
    empty_reason = "全网搜索没有返回可用结果"
    CJK_LANGUAGES = ("zh", "yue", "ja", "ko")
    ZHIHU_HOST = "zhihu.com"

    def __init__(self, client: ZhihuClient, scenario, snapshot_dir: Path = WEB_SNAPSHOT_DIR, min_rows: int = MIN_ROWS):
        super().__init__(client, scenario, None, snapshot_dir, min_rows)
        self.language = scenario.receiver_language or "en"
        self.script = scenario.raw.get("receiver_script")
        self.hosts = scenario.local_hosts()
        self.since = None
        if scenario.raw.get("receiver_since_days"):
            cutoff = int(time.time()) - int(scenario.raw["receiver_since_days"]) * 86400
            self.since = cutoff - cutoff % 86400  # the start of the day, so the rule does not change within a day

    def admits(self, text: str) -> bool:
        """May this text speak for the side? See the class docstring for the two rules."""
        if self.script == "traditional":
            return bool(IDEOGRAPH.search(text)) and not is_simplified(text)
        if self.language not in self.CJK_LANGUAGES and CJK.search(text):
            return False
        return True

    def excluded(self, row: dict) -> str | None:
        host = host_of(row.get("url"))
        if host == self.ZHIHU_HOST or host.endswith("." + self.ZHIHU_HOST):
            return "知乎页面"
        if self.since is not None:
            try:
                stamp = int(row.get("edit_time"))
            except (TypeError, ValueError):
                return "没有发布时间"
            if stamp < self.since:
                return "发布太早"
        return None

    def is_local(self, row: dict) -> bool:
        host = host_of(row.get("url"))
        return any(host == suffix or host.endswith("." + suffix) for suffix in self.hosts)

    def left_out(self, collected: dict) -> str:
        return left_out(collected, "简体" if self.script == "traditional" else "中文")

    def queries(self, key) -> list[str]:
        market, subject = key
        return self.scenario.receiver_queries(market, self.scenario.subject(subject))

    def search(self, query: str, search_filter: str | None = None) -> dict:
        return self.client.global_search(query, 20)

    def collect(self, key) -> dict:
        """One unfiltered pass; its pages are then split into the receiver's own hosts and the rest of the web.
        The result says how many of each there are and which of the two the side is built from."""
        result = super().collect(key)
        local = [row for row in result["rows"] if self.is_local(row)]
        result["local_rows"] = len(local)
        if not self.hosts:
            passes = [{"scope": "全网", "rows": len(result["rows"])}]
        elif len(local) >= self.min_rows * 2:
            result["rows"] = local
            passes = [{"scope": "本地站点", "rows": len(local)}]
        else:
            passes = [{"scope": "本地站点", "rows": len(local)}, {"scope": "全网", "rows": len(result["rows"])}]
        return {**result, "relaxed": bool(self.hosts) and passes[-1]["scope"] == "全网", "passes": passes}

    def row(self, item: dict, query: str) -> dict | None:
        return web_row(item, query)

    def market(self, key) -> str:
        return key[0]

    def evidence_of(self, row: dict) -> str:
        return row["content_id"]
