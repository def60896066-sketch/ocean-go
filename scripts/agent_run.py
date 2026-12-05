"""Run the agent once from the command line, with whatever .env configures, and print what each step returned.

Usage:
  python scripts/agent_run.py --example --scenario gba_life          the first example of a scenario
  python scripts/agent_run.py --example 2 --scenario gba_life        its second example
  python scripts/agent_run.py "我在日本亚马逊卖美妆……" --scenario ecommerce --market JP --category beauty
  python scripts/agent_run.py ... --no-llm                           the rule planner and the template report

With a Zhihu secret and a model in .env this spends both quotas: about forty Zhihu calls on a cold cache
(the file cache serves them for six hours afterwards) and five to eight model calls. The run is saved under
build/agent_runs like any other and shows up in the workbench's history. Prints each step's status, summary
and timing, then the report and the views. Never prints the secret. Redirect to a file and read it as UTF-8.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent import Agent  # noqa: E402
from app.agent.tools import TOOLS  # noqa: E402
from app.config import BUILD_DIR  # noqa: E402
from app.store import Store  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", nargs="?", help="the task in one sentence")
    parser.add_argument("--scenario", default=None)
    parser.add_argument("--market", default=None)
    parser.add_argument("--category", default=None)
    parser.add_argument("--product-text", default=None, help="发信方的文案")
    parser.add_argument("--inquiry", default=None, help="采购商的询盘原文（接单）")
    parser.add_argument("--question", default=None)
    parser.add_argument("--facts", default=None, help="产品事实")
    parser.add_argument("--example", nargs="?", const="1", default=None, help="run a scenario's example by number (default 1)")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--full", action="store_true", help="print the whole report and the card")
    args = parser.parse_args()

    store = Store()
    payload = {k: v for k, v in {"task": args.task, "scenario": args.scenario, "market": args.market, "category": args.category, "product_text": args.product_text,
                                 "inquiry": args.inquiry, "question": args.question, "product_facts": args.facts}.items() if v}
    if args.example is not None:
        scenario = store.scenario(args.scenario or "ecommerce")
        payload["scenario"] = scenario.id
        payload["task"] = scenario.examples[int(args.example) - 1]["task"]
    if not payload.get("task"):
        parser.error("give a task or --example")
    settings = store.settings
    print(f"zhihu configured={settings.zhihu_configured} (interval {settings.zhihu_min_interval_s}s, retry wait {settings.zhihu_retry_wait_s}s)  "
          f"model={settings.llm_public()['model']}  use_llm={not args.no_llm}")
    print("task:", payload["task"])
    started = time.time()
    final = Agent(store).run_to_end(payload, use_llm=not args.no_llm)
    task = final["task"]
    print(f"\nrun {final['run_id']}  {final['seconds']}s  scenario={task['scenario']} market={task['market']} category={task['category']}  brain={'llm' if settings.llm_configured and not args.no_llm else 'rules'}")

    trace = json.loads((BUILD_DIR / "agent_runs" / f"{final['run_id']}.json").read_text(encoding="utf-8"))
    print("\n== steps ==")
    for step in trace["steps"]:
        print(f"[{step['status']:<8}] {step['title']:<22} {step['seconds']:>6.1f}s  {step['summary'][:400].replace(chr(10), ' / ')}" + (f"\n          note: {step['note']}" if step.get("note") else ""))
    print("\n== validation ==", json.dumps(final["validation"], ensure_ascii=False)[:600])
    print("writer:", final["report"]["writer"])
    for section in final["report"]["sections"]:
        print(f"\n-- {section['title']} --")
        for paragraph in section["paragraphs"][: (99 if args.full else 3)]:
            print("  " + paragraph["text"][: (4000 if args.full else 500)])

    views = final["views"]
    card = views.get("mismatch")
    if card:
        print("\n== card ==", card.get("status"), "|", card.get("method") or card.get("reason"))
        for key in ("receiver_source", "domestic_source"):
            source = card.get(key) or {}
            print(f"  {key}: " + json.dumps({k: source.get(k) for k in ("source", "label", "scope", "status", "rows", "api_calls", "cached_calls", "snapshot_rows", "dropped", "excluded", "left_out", "relaxed", "local_rows", "passes", "reason") if source.get(k) is not None}, ensure_ascii=False)[:700])
        for bucket in ("both_care", "only_overseas", "only_domestic"):
            print(f"  {bucket}: " + "；".join(f"{e['label_zh']}({e['overseas_share']:.0%} vs {e['domestic_share']:.0%})" for e in card.get(bucket) or []))
    if views.get("receiver"):
        side = views["receiver"]
        print("\n== receiver side ==", json.dumps({k: side.get(k) for k in ("available", "rows", "status", "relaxed", "local_rows", "passes", "dropped", "excluded", "left_out", "reason", "api_calls", "cached_calls")}, ensure_ascii=False)[:800])
        print("  aspects: " + "；".join(f"{a['label_zh']} {a['share']:.0%}" for a in (side.get("aspects") or [])[:12]))
    if views.get("veterans"):
        veterans = views["veterans"]
        print("\n== veterans ==", f"mode={veterans['mode']} evidence={len(veterans['evidence'])} unsupported={len(veterans.get('unsupported') or [])} attempts={json.dumps(veterans['attempts'], ensure_ascii=False)[:300]}")
        print((veterans.get("advice") or "").strip())
        print("  questions:", json.dumps(veterans.get("questions"), ensure_ascii=False)[:500])
    if views.get("distribution"):
        asked = views["distribution"]["zhihu_questions"]
        print("\n== zhihu questions ==", json.dumps(asked, ensure_ascii=False)[:900])
    content = views.get("content")
    if content:
        print("\n== content ==", content["mode"], "| strategy:", json.dumps({k: content["strategy"].get(k) for k in ("lead_with", "add_points", "de_emphasize", "address_pain_points", "must_answer")}, ensure_ascii=False)[:500])
        if content.get("draft"):
            print(json.dumps(content["draft"], ensure_ascii=False)[:1500])
    print(f"\n== totals == evidence {final['stats']['evidence']}  citations {final['stats']['citations']}  zhihu steps {final['stats']['zhihu_calls']}  wall {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
