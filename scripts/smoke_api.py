"""Smoke-test every endpoint of a running service and print what matters from each response.

Usage:
  python scripts/smoke_api.py [--base http://127.0.0.1:8180]

Exit code is the number of endpoints that failed. Output is UTF-8; Chinese text is printed as is.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def call(base: str, method: str, path: str, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read().decode("utf-8"))
        except ValueError:
            return error.code, {}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8180")
    parser.add_argument("--market", default="JP")
    parser.add_argument("--category", default="beauty")
    args = parser.parse_args()
    failures = 0

    def check(label: str, status: int, body: dict, ok) -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"[{'ok ' if ok else 'BAD'}] {label}  http {status}")

    status, health = call(args.base, "GET", "/api/health")
    check("health", status, health, status == 200 and health.get("built") and len(health.get("sentiment_models", {})) == 6)
    print(f"      rows={health.get('voice_rows'):,}  llm={'on' if health['llm']['configured'] else 'off'}  zhihu={'on' if health['zhihu']['configured'] else 'off'}")

    status, catalog = call(args.base, "GET", "/api/catalog")
    check("catalog", status, catalog, status == 200 and len(catalog.get("markets", [])) >= 6)
    print("      markets:", ", ".join(f"{m['market']}={m['rows']:,}" for m in catalog.get("markets", [])))

    status, loop = call(args.base, "GET", "/api/loop")
    check("loop", status, loop, status == 200 and [s["id"] for s in loop.get("stages", [])] == ["load", "model", "insight", "content", "distribute", "serve", "agent"])
    print("      stages:", " > ".join(s["name"] for s in loop.get("stages", [])))

    status, packs = call(args.base, "GET", "/api/scenarios")
    scenarios = packs.get("scenarios", [])
    check("scenarios", status, packs, status == 200 and {s["id"] for s in scenarios} == {"ecommerce", "foreign_trade", "gba_life"} and all(s["examples"] for s in scenarios))
    print("      scenarios:", " | ".join(f"{s['verb']}（{s['official']}）: {'/'.join(m['name'] for m in s['markets'])}" for s in scenarios))

    m, c = args.market, args.category
    status, insight = call(args.base, "GET", f"/api/insights?market={m}&category={c}")
    overview = insight.get("overview", {})
    seller_language = insight.get("profile") == "seller_language"
    check("insights", status, insight, status == 200 and (overview.get("rows_consumer", 0) > 0 and insight.get("aspects") or seller_language and insight.get("seller_terms")))
    print(f"      {m}/{c}: profile={insight.get('profile')} rows={overview.get('rows_consumer'):,} sentiment={overview.get('sentiment')} neg_share_of_rated={overview.get('neg_share_of_rated')}")
    if seller_language:
        print("      卖家常用词:", "、".join(f"{t['term']}({t['docs']})" for t in insight.get("seller_terms", [])[:10]))
    for aspect in insight.get("aspects", [])[:4]:
        print(f"        {aspect['label_zh']:<6} 提及 {aspect['share']:.1%}  负面占比 {aspect['neg_share']}")
    for cluster in insight.get("pain_points", [])[:3]:
        print(f"        痛点 {cluster['insight_id']}  {cluster['rows']} 条  {'、'.join(a['label_zh'] for a in cluster['aspects'])}  {cluster['terms'][:5]}  原话 {len(cluster['quotes'])} 条")
    mismatch = insight.get("mismatch") or {}
    if mismatch.get("method"):
        print("      错位: 双端都在意", [e["label_zh"] for e in mismatch.get("both_care", [])], "| 只有海外在意", [e["label_zh"] for e in mismatch.get("only_overseas", [])], "| 只有国内在意", [e["label_zh"] for e in mismatch.get("only_domestic", [])])
    elif mismatch:
        print("      错位:", mismatch.get("status"), mismatch.get("reason", ""))

    status, compared = call(args.base, "GET", f"/api/compare?category={c}&markets=JP,DE,US,CN")
    check("compare", status, compared, status == 200 and len(compared.get("table", [])) >= 5)
    print(f"      {len(compared.get('table', []))} 个维度 × {len(compared.get('markets', []))} 个市场")

    status, generated = call(args.base, "POST", "/api/content/generate", {"market": m, "category": c, "product_text": "烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一，送礼首选"})
    check("content/generate", status, generated, status == 200 and generated.get("mode") in {"template", "llm"} and generated.get("template"))
    print(f"      mode={generated.get('mode')}  seconds={generated.get('seconds')}")
    print("      宣称风险:", [f"{f['rule_id']}←{f['match']}" for f in generated.get("claim_flags", [])])
    culture = generated.get("culture", {})
    print(f"      文化提示: {culture.get('status')}  {len(culture.get('norms', []))} 条  {culture.get('reason', '')}")
    strategy = generated.get("strategy", {})
    print("      前置卖点:", [f"{i['label_zh']}{'(文案已提到)' if i['already_in_copy'] else ''}" for i in strategy.get("lead_with", [])] or "证据不足")
    print("      回应痛点:", [f"{i['label']}[{i['insight_id']}]" for i in strategy.get("address_pain_points", [])])
    print("      收起:", [i["label_zh"] for i in strategy.get("de_emphasize", [])], " 补充:", [i["label_zh"] for i in strategy.get("add_points", [])])
    print("      可引用证据:", list(generated.get("evidence", {}).keys()))

    status, plan = call(args.base, "GET", f"/api/distribution?market={m}&category={c}")
    check("distribution", status, plan, status == 200 and plan.get("platforms") and plan.get("zhihu_idea"))
    print(f"      platforms={[p['id'] for p in plan.get('platforms', [])]}  hashtags={plan['hashtag_candidates']['tags'][:6]}")
    print("      知乎想法首行:", plan["zhihu_idea"]["text"].splitlines()[0])

    status, search = call(args.base, "GET", "/api/zhihu/search?q=" + urllib.request.quote("美妆 出海"))
    check("zhihu/search", status, search, status == 200 and "configured" in search)
    print(f"      configured={search.get('configured')}  {search.get('next_step') or ''}")
    status, quota = call(args.base, "GET", "/api/zhihu/quota")
    check("zhihu/quota", status, quota, status == 200 and "configured" in quota)

    status, answer = call(args.base, "POST", "/api/zhihu/answer", {"question": "日本美妆市场怎么进"})
    check("zhihu/answer", status, answer, status == 200 and "configured" in answer)

    status, _ = call(args.base, "GET", "/api/compare?markets=,")
    check("compare rejects empty markets with 400", status, {}, status == 400)

    status, domestic = call(args.base, "GET", f"/api/zhihu/domestic?category={c}")
    check("zhihu/domestic", status, domestic, status == 200 and "status" in domestic)
    print(f"      zhihu side: {domestic.get('status')}  {domestic.get('reason') or ''}")
    status, tools = call(args.base, "GET", "/api/agent/tools")
    check("agent/tools", status, tools, status == 200 and len(tools.get("tools", [])) >= 9)
    status, final = call(args.base, "POST", "/api/agent/run", {"task": "我在日本亚马逊卖美妆，文案「烟酰胺美白淡斑精华 30ml，临床验证 7 天见效，销量第一，送礼首选」，日本站物流要注意什么？"})
    check("agent/run 卖货", status, final, status == 200 and final.get("type") == "final" and final["validation"]["ok"] and final["task"]["scenario"] == "ecommerce")
    for scenario in scenarios:
        if scenario["id"] == "ecommerce":
            continue
        status, other = call(args.base, "POST", "/api/agent/run", {"scenario": scenario["id"], "task": scenario["examples"][0]["task"]})
        check(f"agent/run {scenario['verb']}", status, other, status == 200 and other.get("type") == "final" and other["validation"]["ok"] and other["task"]["scenario"] == scenario["id"])
        if status == 200:
            print(f"      {other['task']['market_name']}/{other['task']['category_name']}  citations={other['stats']['citations']}  tools={other['stats']['tool_calls']}  degraded={other['stats']['degraded']}  {other['seconds']}s")
            print("      章节:", " | ".join(section["title"] for section in other["report"]["sections"]))
    if status == 200 and final.get("run_id"):
        print(f"      writer={final['report']['writer']}  citations={final['stats']['citations']}  tools={final['stats']['tool_calls']}  degraded={final['stats']['degraded']}  {final['seconds']}s")
        status, trace = call(args.base, "GET", f"/api/agent/runs/{final['run_id']}")
        check("agent/runs/<id>", status, trace, status == 200 and trace.get("run_id") == final["run_id"])

    with urllib.request.urlopen(args.base + "/", timeout=30) as response:
        html = response.read().decode("utf-8")
    check("index page", response.status, {}, "Ocean go" in html and "/static/app.js" in html)
    for asset in ("/static/app.js", "/static/style.css"):
        with urllib.request.urlopen(args.base + asset, timeout=30) as response:
            check(asset, response.status, {}, response.status == 200)

    print(f"\n{failures} failed" if failures else "\nall endpoints ok")
    return failures


if __name__ == "__main__":
    raise SystemExit(main())
