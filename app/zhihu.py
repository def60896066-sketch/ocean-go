"""Zhihu open-platform client: the domestic side of "listen to both markets", and the grounded-answer call.

The contract follows references/http-api.md of the official zhihu-cli skill:
    auth    Authorization: Bearer <Access Secret>   plus   X-Request-Timestamp: <unix seconds>
    errors  Code 0 = ok, 10001 parameter, 20001 auth, 30001 rate limit / quota exhausted, 90001 internal
    quota   per user per day. Always confirm with quota(); the numbers are not a promise.

Frequency limits, measured against the live API on 2026-12-02 (docs/知乎接入说明_20261202.md):
    - The limit is per API. Right after one API answers 30001 the others still answer.
    - 知乎搜索, 问题发现 (question_answers, question_recommendations) and 直答 answer 30001 to the third
      call in a row; a 全网搜索 that carries a Filter to the fourth. An unfiltered 全网搜索 took sixty in a row.
    - One call every two seconds never tripped any of them, and a tripped API accepts calls again within
      fifteen seconds.
    - 30001 is also what a spent daily quota looks like, so before giving up the client asks the free
      quota API which of the two it is.
So every call waits for its API's interval, and a 30001 is waited out and tried once more unless the day's
quota is gone. The skill's error-handling notes forbid retrying in a loop: this is one retry, never more.

Every call goes through a file cache keyed by its parameters. The hackathon rules ask for caching and
request de-duplication, and a demo shown to a room of judges would otherwise drain the 直答 quota.
Without a configured secret every method returns {"configured": False} instead of raising.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

import requests

from app.config import BUILD_DIR, CACHE_DIR, Settings

DEFAULT_TTL = {"zhihu_search": 6 * 3600, "global_search": 6 * 3600, "hot_list": 3600, "quota": 300, "question_answers": 86400, "answer": 86400, "question_recommendations": 86400}
# Which quota bucket each call draws from (http-api.md, 额度查询). The frequency limit follows the same groups.
QUOTA_GROUP = {"zhihu_search": "zhihu_search", "global_search": "global_search", "hot_list": "hot_list", "question_answers": "question_discovery", "question_recommendations": "question_discovery", "answer": "zhida_openai", "quota": None}
# The groups that tripped at the third call in a row. The others (全网搜索 without a Filter, 热榜, 额度) did not
# trip in sixty; they get a shorter interval so that a long collection still stays polite.
STRICT_GROUPS = ("zhihu_search", "question_discovery", "zhida_openai")
LOOSE_SECONDS = 1.0
# After a 30001 a group is left alone for this long: ten minutes when the day's quota is spent, half a minute
# when it was only the frequency (the API takes calls again within fifteen seconds).
EXHAUSTED_BREAKER_SECONDS = 600
FREQUENCY_BREAKER_SECONDS = 30
EMPHASIS = re.compile(r"</?em>")


class ZhihuError(RuntimeError):
    def __init__(self, code, message: str):
        super().__init__(f"zhihu api error {code}: {message}")
        self.code = code
        self.message = message

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


def default_transport(method: str, url: str, headers: dict, params: dict | None, body: dict | None, timeout: int):
    response = requests.request(method, url, headers=headers, params=params, json=body, timeout=timeout)
    try:
        payload = response.json()
    except ValueError:
        payload = {"Code": response.status_code, "Message": response.text[:200]}
    return response.status_code, payload


class FileCache:
    """JSON entries on disk. Small, process-independent, and good enough for one demo instance."""

    def __init__(self, directory: Path):
        self.directory = directory

    @staticmethod
    def key(*parts) -> str:
        return hashlib.sha1(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()

    def get(self, key: str, ttl: int):
        path = self.directory / f"{key}.json"
        if not path.exists():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None
        if time.time() - entry.get("stored", 0) > ttl:
            return None
        return entry.get("value")

    def put(self, key: str, value, ttl: int) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / f"{key}.json").write_text(json.dumps({"stored": time.time(), "ttl": ttl, "value": value}, ensure_ascii=False), encoding="utf-8")

    def delete(self, key: str) -> None:
        (self.directory / f"{key}.json").unlink(missing_ok=True)


class ZhihuClient:
    NOT_CONFIGURED = {
        "configured": False,
        "next_step": "在项目根目录的 .env 里设置 ZHIHU_ACCESS_SECRET（在 developer.zhihu.com/profile 创建），然后重启服务",
    }

    def __init__(self, settings: Settings | None = None, cache: FileCache | None = None, transport=default_transport, clock=time.time, sleep=time.sleep):
        """clock and sleep are parameters so that tests can run pacing without waiting."""
        self.settings = settings or Settings.from_env()
        self.cache = cache or FileCache(CACHE_DIR / "zhihu")
        self.transport = transport
        self._clock, self._sleep = clock, sleep
        self._tripped: dict[str, tuple[float, bool]] = {}  # quota group -> (quiet until, because the day's quota is spent)
        self._last_call: dict[str, float] = {}             # quota group -> time of its last call
        self._turns: dict[str, threading.Lock] = {}        # one turn-taking lock per quota group

    @property
    def configured(self) -> bool:
        return self.settings.zhihu_configured

    # ---------- frequency limits ----------
    def tripped(self, name: str) -> bool:
        group = QUOTA_GROUP.get(name)
        quiet = self._tripped.get(group) if group else None
        return bool(quiet) and self._clock() < quiet[0]

    def _interval(self, name: str, filtered: bool) -> float:
        """Seconds to leave after the previous call to the same group; 0 when pacing is off."""
        base = self.settings.zhihu_min_interval_s
        if not base:
            return 0.0
        group = QUOTA_GROUP.get(name)
        return base if filtered or group in STRICT_GROUPS else LOOSE_SECONDS

    def _wait_turn(self, group: str, seconds: float) -> None:
        """Hold this call until `seconds` have passed since the group's last one. Threads wanting the same
        group take turns; other groups are not held up."""
        if seconds <= 0:
            return
        with self._turns.setdefault(group, threading.Lock()):
            wait = self._last_call.get(group, 0) + seconds - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._last_call[group] = self._clock()

    def _remaining(self, group: str) -> int | None:
        """The group's remaining quota today, by the free quota API; None when it could not say."""
        try:
            result = self._call("quota", "GET", "/api/v1/quota", {"APIIDs": group}, cache=False)
        except ZhihuError:
            return None
        rows = result.get("data")
        for row in rows if isinstance(rows, list) else []:
            if str(row.get("APIID")) == group:
                try:
                    return int(row.get("RemainingQuota"))
                except (TypeError, ValueError):
                    return None
        return None

    def _quiet_reason(self, name: str) -> str:
        until, exhausted = self._tripped[QUOTA_GROUP[name]]
        left = max(1, int(round(until - self._clock())))
        if exhausted:
            return f"{QUOTA_GROUP[name]} 今天的额度已用完，{left // 60 + 1} 分钟内不再请求"
        return f"{QUOTA_GROUP[name]} 刚触发过频率限制，{left} 秒内不再请求"

    # ---------- the call ----------
    @staticmethod
    def _error_of(payload: dict, status: int) -> ZhihuError:
        if isinstance(payload.get("error"), dict):  # 直答 uses the OpenAI error shape
            error = payload["error"]
            return ZhihuError(error.get("code") or status, error.get("message") or f"http {status}")
        return ZhihuError(payload.get("Code", payload.get("code", status)), payload.get("Message", payload.get("message", f"http {status}")))

    def _send(self, name: str, method: str, path: str, params: dict | None, body: dict | None):
        """One HTTP round trip, after the group's interval: (status, payload)."""
        self._wait_turn(QUOTA_GROUP.get(name) or name, self._interval(name, bool((params or {}).get("Filter"))))
        headers = {
            "Authorization": f"Bearer {self.settings.zhihu_access_secret}",
            "X-Request-Timestamp": str(int(self._clock())),
            "Content-Type": "application/json",
        }
        status, payload = self.transport(method, self.settings.zhihu_api_base + path, headers, params, body, self.settings.zhihu_timeout_s)
        return status, payload if isinstance(payload, dict) else {"Message": str(payload)[:200]}

    def _call(self, name: str, method: str, path: str, params: dict | None = None, body: dict | None = None, cache: bool = True) -> dict:
        if not self.configured:
            return dict(self.NOT_CONFIGURED)
        ttl = DEFAULT_TTL[name]
        key = self.cache.key(name, params, body)
        if cache:
            hit = self.cache.get(key, ttl)
            if hit is not None:
                return {**hit, "cached": True}
        group = QUOTA_GROUP.get(name)
        if self.tripped(name):
            raise ZhihuError(30001, self._quiet_reason(name))
        retried = False
        while True:
            status, payload = self._send(name, method, path, params, body)
            code = payload.get("Code", payload.get("code", 0))
            if status == 200 and code in (0, "0", None):
                break
            error = self._error_of(payload, status)
            if str(error.code) != "30001" or not group:
                raise error
            remaining = self._remaining(group)  # free, and on its own API: not held by the one that tripped
            if remaining != 0 and not retried and self.settings.zhihu_retry_wait_s > 0:
                retried = True
                self._sleep(self.settings.zhihu_retry_wait_s)
                continue
            self._tripped[group] = (self._clock() + (EXHAUSTED_BREAKER_SECONDS if remaining == 0 else FREQUENCY_BREAKER_SECONDS), remaining == 0)
            raise error
        result = {"configured": True, "cached": False, "api": name, "data": payload.get("Data", payload)}
        if cache:
            self.cache.put(key, result, ttl)
        return result

    def search_zhihu(self, query: str, count: int = 10) -> dict:
        """知乎站内搜索. Returns up to 10 items (the API caps Count at 10)."""
        return self._call("zhihu_search", "GET", "/api/v1/content/zhihu_search", {"Query": query, "Count": min(max(count, 1), 10)})

    def global_search(self, query: str, count: int = 10, filter_expression: str | None = None, search_db: str = "all") -> dict:
        """全网搜索: news, official sites and public pages outside Zhihu. Count caps at 20.

        A Filter (host=="www.example.com" AND publish_time>=…) is matched on the exact hostname, www.
        included, and such calls trip the frequency limit at the fourth in a row. The product filters hosts
        and dates itself (app/zhihu_voice.py) and sends no Filter; the parameter stays for one-off queries.
        """
        params = {"Query": query, "Count": min(max(count, 1), 20), "SearchDB": search_db}
        if filter_expression:
            params["Filter"] = filter_expression
        return self._call("global_search", "GET", "/api/v1/content/global_search", params)

    def hot(self, limit: int = 30) -> dict:
        return self._call("hot_list", "GET", "/api/v1/content/hot_list", {"Limit": min(max(limit, 1), 30)})

    def quota(self) -> dict:
        """Remaining daily quota. The call itself is free."""
        return self._call("quota", "GET", "/api/v1/quota")

    def question_answers(self, question_url: str, offset: int = 0, limit: int = 20) -> dict:
        return self._call("question_answers", "GET", "/api/v1/content/question_answers", {"QuestionUrl": question_url, "Offset": offset, "Limit": min(max(limit, 1), 50)})

    def question_recommendations(self, query: str, count: int = 5) -> dict:
        """Questions on a topic (主题模式). Shares the question_discovery quota with question_answers."""
        return self._call("question_recommendations", "GET", "/api/v1/user/question_recommendations", {"Query": query, "Count": min(max(count, 1), 20)})

    def answer(self, messages: list[dict], model: str = "zhida-fast-1p5") -> dict:
        """知乎直答 (OpenAI-compatible chat completions). Cached for a day and never retried on its own,
        as the skill's error-handling notes require."""
        result = self._call("answer", "POST", "/v1/chat/completions", None, {"model": model, "messages": messages, "stream": False})
        if not result.get("configured"):
            return result
        choices = (result.get("data") or {}).get("choices") or []
        message = choices[0].get("message", {}) if choices else {}
        result["content"] = message.get("content")
        result["reasoning"] = message.get("reasoning_content")
        return result


def ingest(client: ZhihuClient, queries: list[tuple[str, str]], target: Path = BUILD_DIR / "zhihu" / "snippets.jsonl") -> dict:
    """Fetch Zhihu search results for (query, category) pairs and store them for the voice table.
    Input: queries; Process: search, strip highlight tags, de-duplicate by content id; Output: snippets.jsonl."""
    if not client.configured:
        return {"ok": False, **client.NOT_CONFIGURED}
    existing = {}
    if target.exists():
        for line in target.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                existing[row["content_id"]] = row
    added = 0
    fetched = 0
    for query, category in queries:
        result = client.search_zhihu(query)
        items = (result.get("data") or {}).get("Items") or []
        fetched += len(items)
        for item in items:
            content_id = str(item.get("ContentID") or item.get("Url"))
            if content_id in existing:
                continue
            existing[content_id] = {
                "content_id": content_id,
                "query": query,
                "category": category,
                "title": item.get("Title"),
                "text": EMPHASIS.sub("", item.get("ContentText") or ""),
                "votes": item.get("VoteUpCount"),
                "comments": item.get("CommentCount"),
                "author": item.get("AuthorName"),
                "authority": item.get("AuthorityLevel"),
                "edit_time": item.get("EditTime"),
                "url": item.get("Url"),
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            added += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for row in existing.values():
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": True, "queries": len(queries), "items_seen": fetched, "added": added, "total": len(existing), "path": str(target)}
