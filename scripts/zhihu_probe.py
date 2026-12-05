"""Check that the configured Zhihu Access Secret can call each open capability, with real requests.

Usage:
  python scripts/zhihu_probe.py                      every check
  python scripts/zhihu_probe.py --skip hot answer    named checks to skip
  python scripts/zhihu_probe.py --only quota search  run only the named checks

Check names: quota search global filter realtime hot recommend answers answer
  quota is free. The others draw on the day's quota: five searches, two 问题发现 calls, and one 直答 call
  per model tried (直答 is capped at 100 a day). The queries are ones the product sends itself.

Prints, for each check, the HTTP outcome, latency and what came back (counts, hosts, field names, a short
excerpt). Never prints the secret: the configuration is shown as /api/health shows it.
Exit code is the number of failed checks.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.zhihu import ZhihuClient, ZhihuError  # noqa: E402

CHECKS = ("quota", "search", "global", "filter", "realtime", "hot", "recommend", "answers", "answer")
ZHIDA_MODELS = ("zhida-fast-1p5", "zhida-thinking-1p5", "zhida-agent")
# the receiver side of 迎客: these Hong Kong and Macau hosts, the last three years (gba_life.yaml)
HK_HOSTS = ("lihkg.com", "discuss.com.hk", "uwants.com", "hkgolden.com", "openrice.com", "hk01.com", "hket.com", "thestandnews.com",
            "hk.yahoo.com", "am730.com.hk", "stheadline.com", "qoos.com", "macaodaily.com.mo", "exmoo.com")
SYSTEM = ("你是跨境电商卖家的实操顾问。只根据给出的知乎内容回答，不要使用你自己的知识补充事实。"
          "给出 3 条实操建议，每条一行，以「- 」开头，句末用方括号标注支撑它的内容编号，例如 [ZH-1]。")
PROMPT = ("问题：日本亚马逊卖美妆，日本站物流要注意什么？\n\n【知乎内容】\n"
          "[ZH-1] 日本亚马逊物流经验（赞同 120）\nFBA 入仓要预约，外箱贴标不规范会被拒收；旺季入库要排两周。\n"
          "[ZH-2] 日本站退货和认证（赞同 45）\n化妆品要做进口备案，退货率高的品类要算进取货费。")


def host_of(url: str | None) -> str:
    try:
        return (urlparse(str(url or "")).hostname or "").removeprefix("www.")
    except ValueError:
        return "?"


def show_items(items: list[dict], limit: int = 20) -> None:
    """What a search returned: how many, from which hosts, how long, and the first titles."""
    hosts: dict[str, int] = {}
    for item in items:
        host = host_of(item.get("Url"))
        hosts[host] = hosts.get(host, 0) + 1
    lengths = sorted(len(str(item.get("ContentText") or item.get("Summary") or "")) for item in items)
    middle = lengths[len(lengths) // 2] if lengths else 0
    print(f"      {len(items)} 条；文本长度 最短/中位/最长 {lengths[0] if lengths else 0}/{middle}/{lengths[-1] if lengths else 0}")
    print("      站点:", ", ".join(f"{host}×{n}" for host, n in sorted(hosts.items(), key=lambda kv: -kv[1])[:12]))
    print("      字段:", ", ".join(sorted(items[0].keys())) if items else "-")
    for item in items[:limit]:
        votes = str(item.get("VoteUpCount") if item.get("VoteUpCount") is not None else "-")
        title = str(item.get("Title") or "").replace("\n", " ")[:44]
        print(f"      [{str(item.get('ContentType') or '')[:6]:6} 赞 {votes:>5} 权威 {item.get('AuthorityLevel')}] {title}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skip", nargs="*", default=[], choices=CHECKS, help="checks to skip")
    parser.add_argument("--only", nargs="*", default=None, choices=CHECKS, help="run only these checks")
    args = parser.parse_args()
    names = [name for name in CHECKS if name not in args.skip and (args.only is None or name in args.only)]

    settings = Settings.from_env()
    print(f"configured: {settings.zhihu_configured}  base: {settings.zhihu_api_base}  timeout: {settings.zhihu_timeout_s}s")
    if not settings.zhihu_configured:
        print("not configured: set ZHIHU_ACCESS_SECRET in .env (create one at https://developer.zhihu.com/profile)")
        return 1
    client = ZhihuClient(settings, cache=_NoCache(), transport=_timed_transport())
    failures = 0

    def check(name: str, call, ok, describe=None):
        nonlocal failures
        started = time.time()
        try:
            result = call()
        except ZhihuError as error:
            failures += 1
            print(f"[BAD] {name}  {time.time() - started:.1f}s  {error}")
            return None
        except requests.RequestException as error:
            failures += 1
            print(f"[BAD] {name}  {time.time() - started:.1f}s  {type(error).__name__}: {str(error)[:160]}")
            return None
        passed = ok(result)
        failures += 0 if passed else 1
        print(f"[{'ok ' if passed else 'BAD'}] {name}  {time.time() - started:.1f}s  cached={result.get('cached')}")
        if describe:
            describe(result)
        return result

    if "quota" in names:
        def quota_table(result):
            for row in result.get("data") or []:
                print(f"      {str(row.get('APIName')):<8} {str(row.get('APIID')):<20} 总 {str(row.get('TotalQuota')):>6}"
                      f"  已用 {str(row.get('TotalUsed')):>5}  剩 {str(row.get('RemainingQuota')):>6}")
        check("quota", client.quota, lambda r: isinstance(r.get("data"), list) and bool(r["data"]), quota_table)

    def has_items(result) -> bool:
        return bool((result.get("data") or {}).get("Items"))

    if "search" in names:
        def search_ok(result):
            items = (result.get("data") or {}).get("Items") or []
            show_items(items)
            return len(items) > 0 and all(item.get("ContentText") and item.get("Url") and item.get("ContentID") for item in items)
        check("zhihu_search", lambda: client.search_zhihu("护肤品 使用感受"), search_ok)

    if "global" in names:
        def global_ok(result):
            data = result.get("data") or {}
            items = data.get("Items") or []
            show_items(items)
            print("      HasMore:", data.get("HasMore"))
            return len(items) > 0 and all(item.get("ContentText") and item.get("Url") for item in items)
        check("global_search", lambda: client.global_search("how to vet LED lighting suppliers in China", 20), global_ok)

    if "filter" in names:
        # 10001 here would mean the API rejected the Filter expression; the product then widens to the whole web.
        since = int(time.time()) - 1095 * 86400
        expression = "(" + " OR ".join(f'host=="{host}"' for host in HK_HOSTS) + f") AND publish_time>={since - since % 86400}"
        def filter_ok(result):
            data = result.get("data") or {}
            items = data.get("Items") or []
            show_items(items)
            outside = sorted({host_of(item.get("Url")) for item in items if host_of(item.get("Url")) not in HK_HOSTS})
            print(f"      HasMore: {data.get('HasMore')}  不在名单里的站点: {len(outside)} {outside[:5]}")
            return len(items) > 0
        check("global_search + Filter（港澳本地站点，近三年）", lambda: client.global_search("北上消費 牙科 好唔好", 20, expression), filter_ok)

    if "realtime" in names:
        def realtime_ok(result):
            show_items((result.get("data") or {}).get("Items") or [])
            return has_items(result)
        check("global_search SearchDB=realtime", lambda: client.global_search("深圳 港客 北上消费", 20, None, "realtime"), realtime_ok)

    if "hot" in names:
        def hot_ok(result):
            data = result.get("data") or {}
            items = data.get("Items") or []
            print(f"      Total {data.get('Total')}；前三个: " + " | ".join(str(item.get("Title"))[:24] for item in items[:3]))
            return len(items) > 0 and all(item.get("Url") for item in items)
        check("hot_list", lambda: client.hot(5), hot_ok)

    question_url = None
    if "recommend" in names:
        def recommend_ok(result):
            nonlocal question_url
            items = (result.get("data") or {}).get("Items") or []
            print("      字段:", ", ".join(sorted(items[0].keys())) if items else "-")
            for item in items[:5]:
                print(f"      {str(item.get('Title'))[:50]}  {item.get('Url')}")
            questions = [str(item.get("Url")) for item in items if "/question/" in str(item.get("Url"))]
            question_url = questions[0] if questions else None
            return len(items) > 0 and all(item.get("Title") and item.get("Url") for item in items)
        check("question_recommendations（主题模式）", lambda: client.question_recommendations("跨境电商", 5), recommend_ok)

    if "answers" in names:
        def first_question():
            """The question whose answers are fetched: the first one recommended, or the first one a search returns."""
            nonlocal question_url
            if not question_url:
                result = client.search_zhihu("跨境电商 经验")
                question_url = next((str(item.get("Url")).split("?")[0] for item in (result.get("data") or {}).get("Items") or [] if "/question/" in str(item.get("Url"))), None)
            return question_url
        def answers_ok(result):
            data = result.get("data") or {}
            items = data.get("Items") or []
            show_items(items, limit=5)
            print(f"      Paging: {data.get('Paging')}")
            return isinstance(data.get("Paging"), dict) and isinstance(items, list)
        try:
            url = first_question()
        except ZhihuError as error:
            url = None
            print(f"[BAD] question_answers  could not find a question: {error}")
            failures += 1
        if url:
            print(f"      问题: {url}")
            check("question_answers", lambda: client.question_answers(url, 0, 20), answers_ok)
        elif "answers" in names and failures == 0:
            failures += 1
            print("[BAD] question_answers  no question to fetch answers for")

    if "answer" in names:
        for model in ZHIDA_MODELS:
            # the API notes name zhida-fast and zhida-thinking as the models that take role/content context
            messages = [{"role": "user", "content": PROMPT}] if model == "zhida-agent" else [{"role": "system", "content": SYSTEM}, {"role": "user", "content": PROMPT}]
            def answer_ok(result):
                content = result.get("content") or ""
                reasoning = len(result.get("reasoning") or "")
                print(f"      思考过程 {'有，' + str(reasoning) + ' 字' if reasoning else '无'}；正文 {len(content)} 字")
                for line in content.splitlines()[:5]:
                    print("      | " + line[:110])
                return bool(content.strip())
            check(f"直答 {model}", lambda m=messages, name=model: client.answer(m, name), answer_ok)

    print(f"\n{failures} failed" if failures else "\nall checks ok")
    return failures


class _NoCache:
    """The probe always calls the API for real."""

    @staticmethod
    def key(*parts):
        return "probe"

    def get(self, key, ttl):
        return None

    def put(self, key, value, ttl):
        return None

    def delete(self, key):
        return None


def _timed_transport():
    def transport(method, url, headers, params, body, timeout):
        started = time.time()
        response = requests.request(method, url, headers=headers, params=params, json=body, timeout=timeout)
        try:
            payload = response.json()
        except ValueError:
            payload = {"Code": response.status_code, "Message": response.text[:200]}
        code = payload.get("Code", payload.get("code")) if isinstance(payload, dict) else None
        failed = not isinstance(payload, dict) or code not in (0, "0", None) or "error" in payload
        print(f"      -> {method} {urlparse(url).path}  http {response.status_code}  {time.time() - started:.1f}s  Code={code}"
              + (f"  {str(payload.get('Message') or payload.get('error'))[:160]}" if failed else ""))
        return response.status_code, payload

    return transport


if __name__ == "__main__":
    raise SystemExit(main())
