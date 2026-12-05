"""Reflection: after each step, look at what came back and decide whether the plan should change.

The plan is made before any evidence is in. Some of what the evidence says should change it:

    the receiver side could not be built (越南 almost always: the index holds few Vietnamese pages)
        -> 换一条路: open_research with Chinese and English pages, labelled as such
    a product-specific search in the review market found nothing, or the product is outside the corpus
        -> open_research on the product
    问过来人 recalled nothing
        -> ask again with a broader question (the market and the subject only)
    the card has a clear gap on the receiver's side
        -> 问过来人 gets that gap as its focus (one more Zhihu search for it), before it runs
    the copy hits a high-severity claim rule
        -> compliance_checklist for that market (rules only, no API call)
    a local price came back and the task names a unit cost (round 3)
        -> landed_cost at that price
    the market comparison has a leader (round 3)
        -> 问过来人 is asked about the leading market, with its weakest dimension as the focus

Each rule returns either steps to add or a change to a step still in the plan, with the reason in words. The
runner emits a "reflect" event for each, writes it into the run's audit, and caps the extra steps at MAX_EXTRA.
Rules only: the model-planned loop gets the same review once its own calls are done.
"""
from __future__ import annotations

MAX_EXTRA = 3


def _done(steps: list[dict], tool: str, **args) -> bool:
    return any(s["tool"] == tool and all(s["args"].get(k) == v for k, v in args.items()) for s in steps)


def _pending(queue: list[dict], tool: str) -> dict | None:
    return next((item for item in queue if item["tool"] == tool), None)


def review(ctx, step: dict, steps: list[dict], queue: list[dict]) -> list[dict]:
    """Decisions after `step`. Each is {"action": "add"|"focus", "why": ..., "item": plan item, "after": tool}."""
    task, results = ctx.task, ctx.results
    zhihu = ctx.store.zhihu.configured
    market, category = task["market"], task["category"]
    args = {"market": market, "category": category}
    decisions: list[dict] = []
    name, status = step["tool"], step["status"]

    def add(tool: str, item_args: dict, why: str, reason: str) -> None:
        if _done(steps, tool, **item_args) or any(d["item"]["tool"] == tool for d in decisions) or _pending(queue, tool):
            return
        decisions.append({"action": "add", "after": name, "reason": reason,
                          "item": {"tool": tool, "args": item_args, "why": why + "（边做边调整）", "required": False}})

    # 1) the receiver side did not come up: search more widely, and say whose voice that is
    if name in ("market_signals", "mismatch_card") and status in ("degraded", "skipped") and zhihu and not task.get("open_market"):
        side = results.get("receiver") or {}
        card = results.get("mismatch") or {}
        if (name == "market_signals" and not side.get("available")) or (name == "mismatch_card" and card.get("status") not in (None, "ok") and ctx.scenario.uses_web(market)):
            add("open_research", {**args, "question": task["question"], "angle": "consumer"},
                "换一条路：用中英文页面补收信方一侧的线索",
                f"「{step['title']}」没建起来（{(step.get('note') or step['summary'])[:60]}），换一条路：开放调研，结果按页面语言标明是谁在说")

    # 2) a product the corpus has no reviews of
    if name == "market_insight" and zhihu:
        product = results.get("product_research") or {}
        focus = results.get("audience_focus") or {}
        thin = product and not product.get("sources")
        if thin or (focus and focus.get("matched", 0) < 30 and task.get("research_goal")):
            add("open_research", {**args, "question": task["question"], "angle": "consumer"},
                "同类评论太少：现查这件商品",
                "评论库里讲到这件商品的评论太少" + (f"（只有 {focus.get('matched')} 条）" if focus else "，商品检索也没找到来源"))

    # 3) 问过来人 found nothing: one broader question
    if name == "ask_veterans" and status == "degraded" and zhihu and not (results.get("veterans") or {}).get("evidence"):
        broader = f"{task['market_name']} {task['category_name']} 跨境 卖家 经验"
        if step["args"].get("question") != broader:
            item_args = {**args, "question": broader}
            if not _done(steps, "ask_veterans", question=broader):
                decisions.append({"action": "add", "after": name, "reason": "知乎上没有召回和原问题相关的回答，换一个更宽的问法再问一次",
                                  "item": {"tool": "ask_veterans", "args": item_args, "why": "放宽问题再问过来人（边做边调整）", "required": False}})

    # 4) the card shows what the receiver cares about and the sender does not: ask the veterans about that
    if name == "mismatch_card" and status in ("ok", "degraded"):
        gaps = (results.get("mismatch") or {}).get("only_overseas") or []
        pending = _pending(queue, "ask_veterans")
        if gaps and pending and not pending["args"].get("focus"):
            top = max(gaps, key=lambda row: row.get("ratio") or 0)
            decisions.append({"action": "focus", "after": name, "item": pending, "focus": top["label_zh"],
                              "reason": f"错位卡里差距最大的是「{top['label_zh']}」（{task['labels']['receiver']}更常提到，[{top['cell_id']}]），问过来人时单独追问这一项"})

    # 5) high-severity claims: what this market requires before listing
    if name == "claim_check" and any(flag.get("severity") == "high" for flag in results.get("claims") or []):
        if ctx.scenario.id == "ecommerce":
            add("compliance_checklist", args, "文案命中高风险宣称：补一份上架前合规清单",
                "文案命中高风险宣称（" + "、".join(f["title"] for f in results["claims"] if f.get("severity") == "high")[:40] + "），补查目标市场的准入与宣称规则")
    # 6) a price came back and the person said what it costs: work out the margin at that price
    if name == "price_scan" and status == "ok" and (task.get("cost_inputs") or {}).get("unit_cost") and ctx.scenario.id == "ecommerce":
        retail = (results.get("price_scan") or {}).get("retail") or {}
        if retail and not _done(steps, "landed_cost"):
            add("landed_cost", args, "读到了当地标价、你也给了成本：算到手毛利",
                f"价格扫描读到 {retail.get('n')} 个当地零售价，任务里有单件成本，补算税、佣金、运费和关税之后的毛利")

    # 7) the comparison has a leader: ask the veterans about that market, and about what it is weakest on
    if name == "market_compare" and status in ("ok", "degraded"):
        compare = results.get("compare") or {}
        pending = _pending(queue, "ask_veterans")
        rows = {row["market"]: row for row in compare.get("rows") or []}
        if pending and compare.get("leader") in rows and not pending["args"].get("focus"):
            lead = rows[compare["leader"]]
            known = {k: v for k, v in lead["scores"].items() if v is not None and k not in (compare.get("flat") or [])}
            weakest = min(known, key=known.get) if known else None
            label = (compare.get("dimensions") or {}).get(weakest, {}).get("label") if weakest else None
            focus = label or "经验"
            pending["args"] = {**pending["args"], "market": lead["market"]}  # the veterans of the leading market
            decisions.append({"action": "focus", "after": name, "item": pending, "focus": focus,
                              "reason": f"对比里{lead['name']}分最高 [MKT-{lead['market']}]" + (f"，最弱的一项是「{label}」" if label else "") + "，问过来人时单独追问这一项"})
    return decisions


__all__ = ["MAX_EXTRA", "review"]
