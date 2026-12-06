"""The agent's tools. Each one wraps an existing stage of the pipeline or one Zhihu capability.

A tool takes the run context plus JSON arguments and returns a ToolResult:
    status    ok | degraded (worked, but on a fallback) | skipped (a dependency is not configured) | error
    summary   short Chinese text: what the model sees as the tool reply, and what the step list shows
    data      the full structured result the workbench renders
    evidence  ids registered in the ledger by this call
    note      why it degraded or was skipped, in words a user can act on

Tools never raise for expected conditions (no secret, quota, no data); they return skipped/degraded.

The run's scenario (ctx.scenario) decides what a tool means: which lexicon, which claim rules, which
channels, and where the receiver side comes from (a review corpus, or 全网搜索). An argument the planner
leaves out falls back to what the task already says.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from app import audience, content, distribution, product_research, revise
from app.agent.evidence import EvidenceLedger, citations_in
from app.config import MARKETS
from app.llm import LLMClient, LLMError
from app.scenario import Scenario
from app.zhihu import ZhihuError
from app.zhihu_voice import clean, evidence_id as zhihu_evidence_id

ZHIDA_MODEL = "zhida-fast-1p5"
SIDE_STATUS = {"live": "实时", "partial": "实时，部分查询失败", "snapshot": "离线快照", "unavailable": "不可用"}


@dataclass
class ToolResult:
    status: str
    summary: str
    data: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    note: str | None = None


@dataclass
class RunContext:
    store: object
    ledger: EvidenceLedger
    llm: LLMClient | None
    task: dict
    results: dict = field(default_factory=dict)  # tool name -> last ToolResult.data, for later tools and the composer
    scenario: Scenario | None = None  # the run's scenario; the runner sets it from the task
    research_llm: LLMClient | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    parameters: dict
    run: Callable[..., ToolResult]
    zhihu: bool = False  # uses a Zhihu open capability (shown in the UI and the plan document)
    scenarios: tuple[str, ...] = ()  # empty: every scenario

    def schema(self, scenario: Scenario) -> dict:
        """The function-calling schema for one scenario: its markets and subjects are the enums."""
        subjects = list(scenario.subjects)
        properties = {
            key: ({"type": "string", "enum": [*scenario.markets, *scenario.open_markets], "description": "收信方市场代码"} if key == "market"
                  else {"type": "string", "enum": subjects, "description": f"{scenario.subject_label}代码，如 {'、'.join(subjects[:4])}"} if key == "category"
                  else value)
            for key, value in self.parameters["properties"].items()
        }
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": {**self.parameters, "properties": properties}}}


def _market_name(market: str) -> str:
    return MARKETS.get(market, {}).get("name", market)


def _pct(value) -> str:
    return "–" if value is None else f"{value * 100:.1f}%"


def _resolve(ctx: RunContext, market: str | None, category: str | None):
    """The market and subject a tool call is about: what the planner passed, else what the task says."""
    return market or ctx.task["market"], ctx.scenario.subject(category or ctx.task["category"])


def _open_reason(ctx: RunContext, market: str, subject) -> str | None:
    """Why a corpus-backed step cannot run for this market or subject: an open market has neither a review corpus nor
    receiver queries in its language, and a free-text subject has no precomputed insight. None when it can run."""
    from app.open_world import is_open_subject
    if ctx.scenario.is_open(market):
        return f"{_market_name(market)}是开放市场：没有评论库，也没有当地语言的查询词，这一步由开放调研代替"
    if ctx.scenario.id == "ecommerce" and is_open_subject(subject.id, ctx.scenario):
        return f"「{subject.name}」不在评论库的品类里，这一步由开放调研代替"
    return None


def _rule_source(ctx: RunContext, rule_id: str) -> str:
    base = {rule["id"] for rule in ctx.store.claims.rules}
    return "app/rules/claims_rules.yaml" if rule_id in base else f"app/rules/scenarios/{ctx.scenario.id}.yaml"


# ---------------------------------------------------------------- market_insight
def market_insight(ctx: RunContext, market: str | None = None, category: str | None = None) -> ToolResult:
    market, subject = _resolve(ctx, market, category)
    labels = ctx.task["labels"]
    reason = _open_reason(ctx, market, subject)
    if reason:
        return ToolResult("skipped", reason + "。", {}, [], reason)
    if ctx.scenario.uses_web(market) and ctx.scenario.id != "ecommerce":
        return ToolResult("skipped", f"{labels['scenario_name']}没有评论库，{labels['receiver']}一侧由全网搜索提供（见下一步）。", {}, [], "这个场景的收信方一侧不是评论")
    insight = ctx.store.insight(market, subject.id, domestic=None)
    ledger = ctx.ledger
    overview = insight.get("overview") or {}
    for key in ("rows_consumer", "neg_share_of_rated"):
        ledger.register_number(overview.get(key))
    for aspect in insight.get("aspects") or []:
        ledger.register_number(aspect["share"])
        ledger.register_number(aspect["neg_share"])
    ids = []
    focused = None
    product = None
    if (market, subject.id) == (ctx.task["market"], ctx.task["category"]):
        focus = audience.focus_for(ctx.scenario, ctx.task, market, subject.id)
        if focus:
            focused = audience.scoped_audience(ctx.store.frame(market, subject.id), ctx.scenario.detector, focus, ledger)
            ctx.results["audience_focus"] = focused
            ids.extend(item["evidence_id"] for item in focused["insights"])
        if ctx.task.get("research_goal") and ctx.task.get("product_text") and not (focused or {}).get("insights"):
            product = product_research.search_product(ctx.task, ctx.store.zhihu, ctx.research_llm, ledger)
            ctx.results["product_research"] = product
            ids.extend(row["id"] for row in product["sources"])
    for kind, key in (("pain", "pain_points"), ("sell", "selling_points")):
        for cluster in insight.get(key) or []:
            label = "、".join(a["label_zh"] for a in cluster.get("aspects", [])) or "未归类"
            quote = (cluster.get("quotes") or [{}])[0]
            ids.append(ledger.add(cluster["insight_id"], "cluster", f"{'痛点' if kind == 'pain' else '卖点'}：{label}（{cluster['rows']:,} 条）",
                                  quote.get("text", ""), quote.get("url"), "评论聚类", terms=cluster.get("terms", [])[:6], rows=cluster["rows"], polarity=kind))
            ledger.register_number(cluster["share"])
            for q in cluster.get("quotes") or []:
                ledger.add(q["voice_id"], "quote", f"{_market_name(market)}评论原话", q["text"], q.get("url"), "评论", rating=q.get("rating"))
    aspects = insight.get("aspects") or []
    if insight.get("profile") == "seller_language":
        terms = insight.get("seller_terms") or []
        ids.append(ledger.add(f"SELLER-{market}-{subject.id}", "seller_terms", f"{_market_name(market)}卖家商品文案高频词（{overview.get('rows_listing', 0):,} 条文案）",
                              "、".join(f"{t['term']}（{t['docs']:,}）" for t in terms[:15]), None, "Tiki 越南语商品文案" if market == "VN" else "商品文案"))
        summary = (f"{_market_name(market)}/{subject.name}没有消费者评论，只有 {overview.get('rows_listing', 0):,} 条卖家商品文案；"
                   f"高频词：{'、'.join(t['term'] for t in terms[:8])} [SELLER-{market}-{subject.id}]。海外消费者一侧需要全网搜索补充。")
        status = "degraded"
    else:
        top = "；".join(f"{a['label_zh']} 提及 {_pct(a['share'])}，负面 {_pct(a['neg_share'])}" for a in aspects[:5])
        pains = "；".join(f"[{c['insight_id']}] {'、'.join(a['label_zh'] for a in c.get('aspects', [])) or '未归类'} {c['rows']:,} 条" for c in (insight.get("pain_points") or [])[:3])
        sells = "；".join(f"[{c['insight_id']}] {'、'.join(a['label_zh'] for a in c.get('aspects', [])) or '未归类'} {c['rows']:,} 条" for c in (insight.get("selling_points") or [])[:3])
        summary = (f"{overview.get('rows_consumer', 0):,} 条{_market_name(market)}消费者文本，有明确倾向的里负面占 {_pct(overview.get('neg_share_of_rated'))}。"
                   f"维度：{top}。痛点：{pains}。卖点：{sells}。")
        if focused:
            match_summary = f"{focused['label']}：筛得 {focused['matched']} 条相关评论。"
            summary = match_summary + "".join(f"{item['label']}在 {item['mentions']} 条里提到 [{item['evidence_id']}]。" for item in focused["insights"]) + "品类背景：" + summary
        status = "ok"
    data = {k: insight.get(k) for k in ("market", "market_name", "category", "category_name", "language", "profile", "overview", "aspects", "pain_points", "selling_points", "seller_terms", "limitations")}
    ctx.results["insight"] = insight
    if product:
        note = product.get("reason")
        if product["sources"]:
            sources = " ".join(f"[{row['id']}]" for row in product["sources"][:3])
            summary = f"找到明确提到该商品的网页摘要，可查看来源 {sources}。品类背景：{summary}"
            status, note = "ok", None
        elif note:
            summary, status = f"{note} 品类背景：{summary}", "degraded"
        return ToolResult(status, summary, data, ids, note)
    return ToolResult(status, summary, data, ids, None if status == "ok" else "这个市场只有卖家文案，没有消费者声音")


# ---------------------------------------------------------------- mismatch_card
def mismatch_card(ctx: RunContext, market: str | None = None, category: str | None = None, domestic_source: str = "auto") -> ToolResult:
    market, subject = _resolve(ctx, market, category)
    labels = ctx.task["labels"]
    receiver_name, sender_name, card_name = labels["receiver"], labels["sender"], labels["card_name"]
    reason = _open_reason(ctx, market, subject)
    if reason:
        ctx.results["mismatch"] = {"status": "unavailable", "reason": reason}
        return ToolResult("skipped", f"没有出错位卡：{reason}。", {"status": "unavailable", "reason": reason}, [], reason)
    from_web = ctx.scenario.uses_web(market)
    if from_web:
        card = ctx.store.web_card(ctx.scenario.id, market, subject.id)
        if card.get("status") != "ok":
            ctx.results["mismatch"] = card  # the report says there is no card, and why
            return ToolResult("skipped", f"没有出错位卡：{card.get('reason')}。", card, [], card.get("reason"))
        source = card["domestic_source"]
    else:
        insight = ctx.results.get("insight") if (ctx.results.get("insight") or {}).get("market") == market else ctx.store.insight(market, subject.id)
        if insight.get("profile") == "seller_language":
            return ToolResult("skipped", f"{_market_name(market)}没有消费者评论，不能和国内一端对齐。", {}, [], "错位卡需要目标市场的消费者声音")
        card = ctx.store.mismatch_card(insight, subject.id, domestic_source)
        source = card["domestic_source"]
    ledger = ctx.ledger
    ids = []
    titles = {"both_care": "双端都在意", "only_overseas": f"只有{receiver_name}在意", "only_domestic": f"只有{sender_name}在意"}
    lines = []
    for bucket, title in titles.items():
        names = []
        for entry in card.get(bucket) or []:
            for value in (entry["overseas_share"], entry["domestic_share"]):
                ledger.register_number(value)
            ledger.register_number(entry["ratio"])
            domestic_refs, overseas_refs = [], []
            for example in entry.get("domestic_evidence") or []:
                if example.get("source") == "zhihu":
                    domestic_refs.append(ledger.add(example["evidence_id"], "zhihu", example.get("title") or "知乎内容", example.get("excerpt", ""), example.get("url"), "知乎",
                                                    votes=example.get("votes"), authority=example.get("authority")))
                else:
                    domestic_refs.append(ledger.add(example["evidence_id"], "quote", f"{sender_name}一侧原话", example.get("excerpt", ""), example.get("url"), "中文亚马逊评论"))
            for e in entry.get("overseas_evidence") or []:
                if e.get("source") == "web":
                    overseas_refs.append(ledger.add(e["evidence_id"], "web", e.get("title") or "全网搜索结果", e.get("excerpt", ""), e.get("url"), "全网搜索"))
                else:  # the cluster, then the quote in it that is about this aspect
                    overseas_refs += [ref for ref in (e["evidence_id"], e.get("voice_id")) if ref and ref in ledger]
            ids.append(ledger.add(entry["cell_id"], "cell", f"{card_name}·{title}·{entry['label_zh']}",
                                  f"{receiver_name} {_pct(entry['overseas_share'])} 对 {sender_name} {_pct(entry['domestic_share'])}，比值 {entry['ratio']}"
                                  + ("（发信方样本少）" if entry.get("low_sample") else ""),
                                  None, "错位卡", refs=overseas_refs + domestic_refs, bucket=bucket, aspect=entry["aspect"]))
            names.append(f"{entry['label_zh']}（{_pct(entry['overseas_share'])} 对 {_pct(entry['domestic_share'])}）[{entry['cell_id']}]")
        lines.append(f"{title}：{'、'.join(names) or '无'}")
    basis = card.get("basis_label", "提及率")
    if from_web:
        receiver_source = card["receiver_source"]
        summary = (f"{receiver_name}一侧：全网搜索{_scope(receiver_source)}，{card.get('receiver_rows') or 0:,} 条（{SIDE_STATUS.get(receiver_source.get('status'), receiver_source.get('status'))}）。"
                   f"{sender_name}一侧：{source.get('label')}，{card.get('domestic_rows') or 0:,} 条（{SIDE_STATUS.get(source.get('status'), source.get('status'))}）。"
                   + "；".join(lines) + "。")
    else:
        summary = f"{sender_name}一端：{source['label']}（{card.get('domestic_rows') or 0:,} 条，口径：{basis}）。" + "；".join(lines) + "。"
    status = "degraded" if source.get("downgraded") or (from_web and card["receiver_source"].get("downgraded")) else "ok"
    note = source.get("fallback_reason") if source.get("source") != "zhihu" else source.get("zhihu", source).get("reason")
    ctx.results["mismatch"] = card
    return ToolResult(status, summary, card, ids, note)


# ---------------------------------------------------------------- claim_check / culture_norms
def claim_check(ctx: RunContext, text: str | None = None, market: str | None = None) -> ToolResult:
    text = text or ctx.task.get("product_text")
    market = market or ctx.task["market"]
    if not text:
        return ToolResult("skipped", "没有可检查的文案。", {}, [], "这个任务没有文案")
    flags = ctx.store.claims_for(ctx.scenario.id).check(text, market)
    notes = ctx.store.notes_for(ctx.scenario.id).check(text, market)
    ids = [ctx.ledger.add(f"RULE-{f['rule_id']}", "rule", f"宣称风险·{f['title']}（{f['severity']}）", f"命中「{f['match']}」。{f.get('note') or ''}", None,
                          _rule_source(ctx, f["rule_id"])) for f in flags]
    ids += [ctx.ledger.add(f"NOTE-{n['rule_id']}", "note", f"用语提示·{n['title']}", f"命中「{n['match']}」。{n.get('note') or ''}", None,
                           f"app/rules/scenarios/{ctx.scenario.id}.yaml") for n in notes]
    summary = "；".join(f"[RULE-{f['rule_id']}] {f['title']} ← 「{f['match']}」（{f['severity']}）" for f in flags) or "没有命中宣称风险规则（不等于安全）"
    if notes:
        summary += "。用语提示（经验提示，由人判断）：" + "；".join(f"「{n['match']}」{n['title']}[NOTE-{n['rule_id']}]" for n in notes)
    ctx.results["claims"] = flags
    return ToolResult("ok", summary, {"flags": flags, "notes": notes, "caveat": "命中只是提示，不等于违规；发布前按目标市场现行法规人工复核"}, ids)


def culture_norms(ctx: RunContext, text: str | None = None, market: str | None = None) -> ToolResult:
    text = text or ctx.task.get("product_text") or ""
    if ctx.scenario.id == "foreign_trade" and ctx.task.get("inquiry"):
        text = text + "\n" + ctx.task["inquiry"]  # the buyer's own wording tells topics too
    market = market or ctx.task["market"]
    result = ctx.store.culture.retrieve(text, MARKETS.get(market, {}).get("iso3"))
    ids = [ctx.ledger.add(n["norm_id"], "norm", f"{_market_name(market)}文化规范·{n['topic_zh']}", n["norm"], None, "CultureLens（CC BY-NC 4.0）") for n in result.get("norms", [])]
    if result["status"] == "ok":
        summary = "；".join(f"[{n['norm_id']}] {n['norm'][:80]}" for n in result["norms"])
    else:
        summary = f"未发现依据：{result.get('reason')}"
    ctx.results["culture"] = result
    return ToolResult("ok", summary, result, ids)


# ---------------------------------------------------------------- inquiry_gap (接单)
def _inquiry_evidence(ctx: RunContext, row: dict) -> str:
    """Register one thing the inquiry asks for. An aspect carries the words that matched; a requirement (INQ-Rn)
    carries the stretch of the inquiry it was read from."""
    if "matches" in row:
        return ctx.ledger.add(row["evidence"], "inquiry", f"询盘·{row['label_zh']}", "命中：" + "、".join(row["matches"]) + "\n" + "\n".join(row["context"]), None, "询盘原文")
    return ctx.ledger.add(row["id"], "inquiry", f"询盘要素·{row['label']} {row['value']}", row["context"], None, "询盘原文")


def inquiry_gap(ctx: RunContext, inquiry: str | None = None, text: str | None = None) -> ToolResult:
    """询盘解析: the buyer's inquiry against the reply draft, aspect by aspect and requirement by requirement;
    since 2026-12-02 also the inquiry check (what kind of inquiry it is, how firm a quote can be, what to ask
    back before quoting)."""
    inquiry = inquiry or ctx.task.get("inquiry")
    gap = content.inquiry_gap(ctx.scenario.detector, inquiry, ctx.task.get("product_text") if text is None else text, ctx.scenario.raw.get("quote_elements"))
    if not gap:
        return ToolResult("skipped", "没有采购商询盘，无法解析。", {}, [], "这个任务没有询盘")
    ctx.results["inquiry_gap"] = gap
    ids = [_inquiry_evidence(ctx, row) for row in gap["asked"] + gap["requirements"]]
    for row in gap["requirements"]:  # "30% deposit" is a figure the tool read; let the report quote it
        for percent in re.findall(r"(\d{1,3})\s?%", row["value"]):
            ctx.ledger.register_number(int(percent))
    check = gap.get("check") or {}
    for row in check.get("missing") or []:  # what the inquiry left out: a question the reply has to ask
        ids.append(ctx.ledger.add(row["id"], "inquiry", f"询盘待确认·{row['label']}", f"询盘里没有说明。回信时建议问：{row['ask_en']}", None, "询盘体检"))
    head = ""
    if check:
        head = (f"询盘体检：{check['grade']} 级（{check['grade_label']}），{check['kind_label']}（{check['kind_reason']}）。{check['grade_reason']}。"
                + (f"署名 {check['name']}" if check.get("name") else "") + (f"，公司 {check['company']}" if check.get("company") else "") + "。")
        if check.get("missing"):
            head += "报价前要问清（询盘里没有说）：" + "、".join(f"{row['label']}[{row['id']}]" for row in check["missing"][:5]) + "。"
    if not gap["asked"] and not gap["requirements"]:
        note = None if check.get("missing") else "词典和规则没覆盖询盘的用词"
        return ToolResult("ok" if check.get("missing") else "degraded", head + f"询盘里没有识别到词典内的方面，也没有写明数量、认证、付款这类要素。{gap['caveat']}。", gap, ids, note)
    names = {row["aspect"]: row["label_zh"] for row in gap["asked"]}
    summary = head
    if gap["asked"]:
        summary += "采购商问到的方面：" + "、".join(f"{row['label_zh']}（{'、'.join(row['matches'])}）[{row['evidence']}]" for row in gap["asked"]) + "。"
        summary += (f"回复草稿答了：{'、'.join(names[a] for a in gap['answered'])}。" if gap["answered"] else "回复草稿一个方面都没答到。")
        summary += (f"没有答：{'、'.join(names[a] for a in gap['missing'])}。" if gap["missing"] else "问到的方面都答了。")
    if gap["requirements"]:
        met = [row for row in gap["requirements"] if row["answered"]]
        summary += "询盘里写明的要素：" + "、".join(f"{row['value']}[{row['id']}]" for row in gap["requirements"]) + "。"
        summary += (f"回复草稿提到了：{'、'.join(row['value'] for row in met)}。" if met else "这些要素回复草稿一个都没提到。")
        if gap["open"]:
            summary += "没有提到：" + "、".join(row["value"] for row in gap["open"]) + "。"
    return ToolResult("ok", summary + f" {gap['caveat']}。", gap, ids, None)


# ---------------------------------------------------------------- localize_copy
def localize_copy(ctx: RunContext, market: str | None = None, product_text: str | None = None, category: str | None = None,
                  product_facts: str | None = None) -> ToolResult:
    product_text = product_text or ctx.task.get("product_text")
    product_facts = product_facts or ctx.task.get("product_facts")
    if not product_text:
        return ToolResult("skipped", "没有可改写的文案。", {}, [], "这个任务没有文案")
    market, subject = _resolve(ctx, market, category)
    reason = _open_reason(ctx, market, subject)
    if reason:
        # the copy is written on the strength of a card; without one, a target-language draft would be guesswork
        return ToolResult("skipped", f"没有改写：{reason}，还没有可以支撑改写的错位卡。先看开放调研和合规清单补证据。", {}, [],
                          "开放市场和词典外商品暂不生成目标语言稿")
    inquiry = ctx.task.get("inquiry") if ctx.scenario.id == "foreign_trade" else None
    result = content.generate(ctx.store, market, subject.id, product_text, use_llm=ctx.llm is not None and ctx.llm.configured, scenario_id=ctx.scenario.id,
                              inquiry=inquiry, gap=ctx.results.get("inquiry_gap"), facts=product_facts, llm=ctx.llm)
    strategy = result["strategy"]
    for raw in re.findall(r"(\d+(?:\.\d+)?)\s*[%％]", product_facts or ""):  # the person's own figures may be quoted back
        ctx.ledger.numbers.update({f"{float(raw):.0f}", f"{float(raw):.1f}"})
    for flag in result["claim_flags"]:
        ctx.ledger.add(f"RULE-{flag['rule_id']}", "rule", f"宣称风险·{flag['title']}（{flag['severity']}）", f"命中「{flag['match']}」。{flag.get('note') or ''}", None,
                       _rule_source(ctx, flag["rule_id"]))
    for norm in result["culture"].get("norms", []):
        ctx.ledger.add(norm["norm_id"], "norm", f"{_market_name(market)}文化规范·{norm['topic_zh']}", norm["norm"], None, "CultureLens（CC BY-NC 4.0）")
    asked = {row["aspect"]: row for row in (result.get("inquiry_gap") or {}).get("asked") or []}
    for row in strategy.get("must_answer") or []:  # the same inquiry evidence the 询盘解析 step registered
        if row["aspect"] in asked:
            _inquiry_evidence(ctx, asked[row["aspect"]])
    requirements = {row["id"]: row for row in (result.get("inquiry_gap") or {}).get("requirements") or []}
    for row in strategy.get("open_requirements") or []:
        if row["id"] in requirements:
            _inquiry_evidence(ctx, requirements[row["id"]])
    for note in result.get("copy_notes") or []:
        ctx.ledger.add(f"NOTE-{note['rule_id']}", "note", f"用语提示·{note['title']}", f"命中「{note['match']}」。{note.get('note') or ''}", None,
                       f"app/rules/scenarios/{ctx.scenario.id}.yaml")
    for evidence_id in (result.get("validation") or {}).get("cited") or []:
        # whatever the generated copy cited must resolve when the report quotes the copy, even if the planner
        # never called the step that would have registered it
        item = result["evidence"].get(evidence_id)
        if item and evidence_id not in ctx.ledger:
            ctx.ledger.add(evidence_id, "praise" if item.get("kind") == "好评" else "cluster", item.get("label", evidence_id), "；".join(q.get("text", "") for q in item.get("quotes", [])[:2]), None, "评论证据")
    for key in ("lead_with", "add_points"):
        for item in strategy[key]:
            for evidence_id in item.get("evidence") or []:
                praise = result["evidence"].get(evidence_id) if "-praise-" in evidence_id else None
                if praise and evidence_id not in ctx.ledger:  # the aspect's own praise: the report cites it next to the line
                    first = (praise.get("quotes") or [{}])[0]
                    ctx.ledger.add(evidence_id, "praise", praise["label"], "；".join(q.get("text", "")[:120] for q in praise["quotes"][:2]), first.get("url"), "评论证据（好评）",
                                   quotes=praise["quotes"])
                if evidence_id.startswith("MM-"):
                    ctx.ledger.add(evidence_id, "cell", f"{ctx.task['labels']['card_name']}·{item['label_zh']}", "见错位卡一步", None, "错位卡")
    lead = "、".join(f"{i['label_zh']}{'（文案已有）' if i['already_in_copy'] else ''}" + (f"[{i['evidence'][0]}]" if i["evidence"] else "") for i in strategy["lead_with"]) or "证据不足"
    add = "、".join(f"{i['label_zh']}" for i in strategy["add_points"] if not i["in_copy"]) or "无"
    hide = "、".join(f"{i['label_zh']}{'（文案正在强调）' if i['in_copy'] else ''}" for i in strategy["de_emphasize"]) or "无"
    pains = "、".join(f"[{p['insight_id']}] {p['label']}" for p in strategy["address_pain_points"]) or "无"
    must = "、".join(f"{i['label_zh']}[{i['evidence'][0]}]" for i in strategy.get("must_answer") or [])
    open_requirements = "、".join(f"{i['value']}[{i['id']}]" for i in strategy.get("open_requirements") or [])
    notes = "、".join(f"「{n['match']}」{n['title']}[NOTE-{n['rule_id']}]" for n in result.get("copy_notes") or [])
    wording = "；".join(f"{w['term']} → {w['suggest']}" for w in result.get("wording") or [])
    mode = {"llm": "大模型已生成目标语言文案并通过引用校验", "template": "模板模式：输出中文策略稿"}[result["mode"]]
    problems = (result.get("validation") or {}).get("problems") or []
    not_asked = (result.get("validation") or {}).get("skipped")
    summary = f"前置：{lead}。补上：{add}。收起：{hide}。" + (f"回应痛点：{pains}。" if strategy["address_pain_points"] else "")
    summary += (f"客户问了、草稿没答：{must}。" if must else "") + (f"必须写进回复的要素：{open_requirements}。" if open_requirements else "")
    summary += (f"用语提示：{notes}。" if notes else "") + f"{mode}"
    summary += (f"（用词建议：{wording}）" if wording else "") + (f"（大模型输出未通过校验：{'；'.join(problems)[:120]}）" if problems else "") + "。"
    status = "ok" if result["mode"] == "llm" or not result["llm"]["configured"] else "degraded"
    note = None if status == "ok" else (not_asked or "大模型输出没有通过校验，已退回模板")
    if not result["llm"]["configured"]:
        note = "大模型未配置：只输出中文策略稿，没有生成目标语言文案"
    if result["llm"]["configured"] and result["mode"] != "llm" and not result.get("has_card"):
        # The receiver side could not be built, so there is nothing to write a draft *from*. What can still be done
        # without claiming anything about the receiver is the language and the sayings of the person's own copy,
        # every sentence pointed back at the source and checked. It goes out labelled as not supported by evidence.
        localized = revise.localize(ctx.store, market, subject.id, product_text, ctx.scenario.id, inquiry)
        result["localized"] = localized
        if localized.get("ok"):
            added = localized.get("added") or 0
            summary += (f"收信方一侧没有建起来，改为只做语言和用语本地化：逐句对回原文"
                        + (f"，{added} 句找不到出处已标出" if added else "，每句都能对回原文") + "。")
            note = "收信方一侧没有建起来：稿子只做了语言和用语本地化，没有收信方的证据支撑，发布前逐句核对"
            status = "degraded"
        else:
            summary += f"只做语言本地化也没有通过检查：{(localized.get('error') or '；'.join((localized.get('validation') or {}).get('problems') or []))[:100]}。"
    ctx.results["content"] = result
    return ToolResult(status, summary, result, [], note)


# ---------------------------------------------------------------- market_signals (全网搜索)
def market_signals(ctx: RunContext, market: str | None = None, category: str | None = None) -> ToolResult:
    """Builds the receiver side with 全网搜索, in the receiver's language. The only source of that side where
    there is no review corpus."""
    market, subject = _resolve(ctx, market, category)
    zhihu = ctx.store.zhihu
    labels = ctx.task["labels"]
    if ctx.scenario.is_open(market):
        reason = _open_reason(ctx, market, subject)
        return ToolResult("skipped", reason + "。", {}, [], reason)
    queries = ctx.scenario.receiver_queries(market, subject)
    if not zhihu.configured:
        return ToolResult("skipped", f"全网搜索未执行：知乎 Access Secret 未配置。查询词本来是：{'；'.join(queries)}。", {"queries": queries}, [],
                          "配置 ZHIHU_ACCESS_SECRET 后，用全网搜索补收信方一侧的当地语言内容")
    try:
        side = ctx.store.receiver_side(ctx.scenario.id, market, subject.id)
    except ZhihuError as error:  # the collector handles the API's own errors; this is for anything unexpected
        return ToolResult("degraded", f"全网搜索失败（{error.code}）：{error.message}。这一块隐藏，不影响其他结论。", {"queries": queries, "error": error.as_dict()}, [], "额度或频率限制时不重试")
    ids, items = [], []
    for aspect, rows in (side.get("examples") or {}).items():
        for row in rows:
            ids.append(ctx.ledger.add(row["evidence_id"], "web", row.get("title") or "全网搜索结果", (row.get("excerpt") or "")[:300], row.get("url"), "全网搜索"))
            items.append({"id": row["evidence_id"], "title": row.get("title"), "excerpt": (row.get("excerpt") or "")[:200], "url": row.get("url"), "aspect": aspect})
    aspects = side.get("aspects") or []
    for aspect in aspects:
        ctx.ledger.register_number(aspect["share"])
    ctx.results["signals"] = items
    ctx.results["receiver"] = side
    if not side.get("available"):
        return ToolResult("degraded", f"全网搜索没有建起{labels['receiver']}一侧：{side.get('reason')}。这一块隐藏，不影响其他结论。", {"queries": queries, "items": items}, ids, side.get("reason"))
    top = "；".join(f"{a['label_zh']} {_pct(a['share'])}" for a in aspects[:5])
    status = "ok" if side["status"] == "live" and not side.get("relaxed") else "degraded"
    where = _scope(side)
    return ToolResult(status, f"{labels['receiver']}一侧：全网搜索{where}，{len(queries)} 个查询词，{side['rows']} 条可用内容（{SIDE_STATUS.get(side['status'], side['status'])}）。最常提到：{top}。"
                      + (f" 例：[{ids[0]}] {(items[0].get('title') or '')[:40]}。" if items else ""), {"queries": queries, "items": items, "rows": side["rows"]}, ids,
                      None if status == "ok" else side.get("reason"))


def _scope(side: dict) -> str:
    """How the receiver side was searched, in words: the receiver's own hosts only, or the whole web after
    they turned out to be thin; and how many fetched pages were left out, and of what kind."""
    if side.get("relaxed"):
        text = f"（本地站点只找到 {side.get('local_rows', 0)} 条，已放宽到全网"
    else:
        text = "（限本地站点" if any(p.get("scope") == "本地站点" for p in side.get("passes") or []) else ""
    if side.get("left_out"):  # the side's own words for what it fetched and did not count
        text += "；" + side["left_out"].removeprefix("；")
    return text + "）" if text else ""


# ---------------------------------------------------------------- ask_veterans (问过来人)
def veteran_system(labels: dict) -> str:
    return f"""你是{labels['reader']}的实操顾问。只根据给出的知乎内容回答，不要使用你自己的知识补充事实。
规则：
1. 给出 3 到 5 条实操建议，每条一行，以"- "开头。
2. 每条建议句末用方括号标注支撑它的内容编号，例如 [ZH-123]，可以标多个；编号只能来自给出的列表。
3. 知乎内容没有覆盖的方面，写一行"- 知乎内容没有覆盖：……"，不要编。
4. 不写开场白和总结。"""


def veteran_prompt(question: str, market: str, subject_label: str, subject_name: str, snippets: list[tuple[str, str, int, str]]) -> str:
    """The user message: the question, the recalled Zhihu content with its ids, and then the format.

    The format comes last, with one example line built from the first snippet, because that is what made
    知乎直答 follow it. Told only in the system message it wrote a titled, bolded essay with no citation and
    facts of its own (live API, 2026-12-02); with the format repeated after the content and one example it
    returned five cited bullets in two seconds, each readable off the snippet it cites."""
    context = "\n\n".join(f"[{eid}] {title}（赞同 {votes}）\n{text[:300]}" for eid, title, votes, text in snippets)
    first_id = snippets[0][0]
    example = re.split(r"[。；;，,\n]", snippets[0][3].strip())[0][:30] or "这里写一条建议"  # one clause of the first snippet
    return f"""问题：{question}
目标市场：{market}；{subject_label}：{subject_name}

【知乎内容】
{context}

【怎么写】只写 3 到 5 行，每行一条建议，以"- "开头，一条不超过 60 个字。行尾用方括号标注上面支撑它的内容编号，可以标多个，编号只能用上面出现过的。不要标题、不要加粗、不要编号、不要开场白和总结；知乎内容里没有的事不要写。格式像这样：
- {example} [{first_id}]
知乎内容没有覆盖的方面，写一行"- 知乎内容没有覆盖：……"。"""


def _rank_zhihu(item: dict) -> tuple:
    try:
        authority = int(item.get("AuthorityLevel") or 0)
    except ValueError:
        authority = 0
    return (-authority, -(item.get("VoteUpCount") or 0))


def question_words(question: str) -> list[str]:
    """The words that make a Zhihu result about this task: the key words of the person's own question, cut with
    jieba (MIT). A run about logistics needs the logistics answer even when the category word is not in it."""
    try:
        import jieba.analyse
        return [word.lower() for word in jieba.analyse.extract_tags(question or "", topK=8, allowPOS=()) if len(word) >= 2]
    except Exception:  # noqa: BLE001 - segmentation is a nicety; the subject's own words still apply
        return []


def about(item: dict, words: list[str]) -> bool:
    """Whether a search result is about the task: one of its words in the title or the text. Zhihu search
    matches loosely (a recruitment notice came back for a beauty listing, "在深圳创业经验分享" for a dental
    clinic), and off-topic items gave 问过来人 its fabricated advice on 2026-12-02."""
    text = (str(item.get("Title") or "") + "。" + str(item.get("ContentText") or "")).lower()
    return any(word in text for word in words if word)


QUESTION_URL = re.compile(r"https?://(?:www\.)?zhihu\.com/question/\d+")


def _questions_of(items: dict[str, dict]) -> list[dict]:
    """The questions the recalled answers sit under, most up-voted answer first: where this person could go
    and answer on Zhihu. Passed on to the distribution step."""
    found: dict[str, dict] = {}
    for item in items.values():
        match = QUESTION_URL.search(str(item.get("Url") or ""))
        if not match:
            continue
        title = re.sub(r"\s*-\s*知乎\s*$", "", clean(item.get("Title")))
        votes = int(item.get("VoteUpCount") or 0)
        row = found.setdefault(match.group(0), {"title": title, "url": match.group(0), "votes": 0})
        row["votes"] = max(row["votes"], votes)
    return sorted(found.values(), key=lambda row: -row["votes"])


def _validate_advice(text: str, allowed: set[str]) -> dict:
    cited = citations_in(text)
    lines = [line for line in (text or "").splitlines() if line.strip().startswith("-")]
    uncited = [line for line in lines if not citations_in(line) and "没有覆盖" not in line]
    problems = []
    unknown = sorted({c for c in cited if c not in allowed})
    if unknown:
        problems.append(f"引用了不存在的编号：{unknown}")
    if not cited:
        problems.append("没有任何引用")
    if uncited:
        problems.append(f"{len(uncited)} 条建议没有引用")
    return {"ok": not problems, "problems": problems, "cited": sorted(set(cited) & allowed)}


SUPPORT = (0.45, 0.8)  # a bullet stays when this share of its character pairs can be read off the snippets it cites, and this share of its characters


def _pairs(text: str) -> set[str]:
    text = re.sub(r"\[[^\]]*\]", "", text)  # without its citations: first, and on its own, or the space before the bracket would let the next step eat the bracket
    text = re.sub(r"[\W_]+", "", text)      # ...then without punctuation and spaces
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _grounded(text: str, sources: dict[str, str]) -> tuple[str, list[str]]:
    """Keep the bullets that can be read off the snippets they cite; return them, and the lines that cannot.
    A model's own citation is a claim, not a check: 直答 has been seen to cite a recruitment notice for a
    claim about operations. So this is a pointer the program can verify, in the spirit of revise.localize.
    Two measures, calibrated on a live run: the share of the bullet's character pairs found in the cited
    snippets (faithful condensations scored 0.58 to 0.83, the one fabrication 0.48) and the share of its
    characters found there (0.83 to 1.00 against 0.72)."""
    kept, dropped = [], []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("-"):
            if line:
                dropped.append(line)  # a preamble or a heading is not advice
            continue
        if "没有覆盖" in line:
            kept.append(line)
            continue
        cited = [sources[eid] for eid in citations_in(line) if eid in sources]
        mine = _pairs(line)
        theirs = set().union(*(_pairs(source) for source in cited)) if cited else set()
        characters = re.sub(r"[\W_]+", "", re.sub(r"\[[^\]]*\]", "", line))
        known = mine and len(mine & theirs) / len(mine) >= SUPPORT[0] and len(set(characters) & set("".join(cited))) / len(set(characters)) >= SUPPORT[1]
        if known:
            kept.append(line)
        else:
            dropped.append(line)
    return "\n".join(kept), dropped


def ask_veterans(ctx: RunContext, question: str | None = None, market: str | None = None, category: str | None = None,
                 focus: str | None = None) -> ToolResult:
    market, subject = _resolve(ctx, market, category)
    question = question or ctx.task["question"]
    labels = ctx.task["labels"]
    zhihu = ctx.store.zhihu
    # focus: one thing an earlier step found (the largest gap of the card), searched for on its own as well
    queries = [question] + ([f"{_market_name(market)} {subject.name} {focus}"] if focus else []) + ctx.scenario.veteran_queries(market, subject)[:2]
    if not zhihu.configured:
        return ToolResult("skipped", "问过来人未执行：知乎 Access Secret 未配置，无法召回知乎上的实操经验。", {"question": question, "queries": queries}, [],
                          "配置 ZHIHU_ACCESS_SECRET 后，这一步用知乎搜索召回实操回答，再由直答生成带引用的建议")
    items, errors, off_topic = {}, [], 0
    words = list(dict.fromkeys([subject.name.lower(), *subject.words, *question_words(question), *([focus.lower()] if focus else [])]))
    for query in queries:
        try:
            result = zhihu.search_zhihu(query)
        except ZhihuError as error:
            errors.append({"query": query, **error.as_dict()})
            if str(error.code) == "30001":
                break
            continue
        for item in (result.get("data") or {}).get("Items") or []:
            key = str(item.get("ContentID") or item.get("Url"))
            if not key or key in items or not clean(item.get("ContentText")):
                continue
            if not about(item, words):
                off_topic += 1  # counted and reported, never silently forgotten
                continue
            items[key] = item
    ranked = sorted(items.values(), key=_rank_zhihu)[:8]
    ids = []
    for item in ranked:
        ids.append(ctx.ledger.add(zhihu_evidence_id(item.get("ContentID") or item.get("Url")), "zhihu", clean(item.get("Title")) or "知乎内容",
                                  clean(item.get("ContentText"))[:400], item.get("Url"), "知乎", votes=item.get("VoteUpCount"), authority=item.get("AuthorityLevel")))
    data = {"question": question, "focus": focus, "queries": queries, "errors": errors, "evidence": ids, "mode": "evidence_only", "advice": None, "validation": None, "attempts": [], "unsupported": [],
            "questions": _questions_of(items), "off_topic": off_topic}
    if not ranked:
        return ToolResult("degraded", "知乎上没有召回到相关回答" + (f"（{errors[0]['code']}：{errors[0]['message']}）" if errors else "") + (f"，另有 {off_topic} 条和主题无关，未用" if off_topic else "") + "。", data, [], "没有可引用的知乎内容时不生成建议")

    allowed = set(ids)
    snippets = [(eid, ctx.ledger.items[eid]["title"], ctx.ledger.items[eid].get("votes") or 0, ctx.ledger.items[eid]["text"]) for eid in ids]
    sources = {eid: f"{title}。{text}" for eid, title, _, text in snippets}
    system = veteran_system(labels)
    prompt = veteran_prompt(question, _market_name(market), ctx.scenario.subject_label, subject.name, snippets)
    # 1) 知乎直答  2) the configured LLM, labelled 非直答  3) evidence only
    generators = []
    if not zhihu.tripped("answer"):
        generators.append(("zhida", lambda: zhihu.answer([{"role": "system", "content": system}, {"role": "user", "content": prompt}], ZHIDA_MODEL).get("content") or ""))
    if ctx.llm is not None and ctx.llm.configured:
        generators.append(("llm", lambda: ctx.llm.chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}], temperature=0.2, max_tokens=900)))
    for mode, generate in generators:
        try:
            text = generate()
        except (ZhihuError, LLMError) as error:
            data["attempts"].append({"mode": mode, "ok": False, "problems": [str(error)[:160]]})
            continue
        advice, unsupported = _grounded(text, sources)  # only what its own citations can carry
        validation = _validate_advice(advice, allowed)
        data["attempts"].append({"mode": mode, **validation, "unsupported": unsupported})
        if validation["ok"]:
            data.update(mode=mode, advice=advice, validation=validation, unsupported=unsupported)
            break
    label = {"zhida": "知乎直答已生成带引用的建议", "llm": "直答不可用，由大模型基于同一批知乎内容生成（非直答）", "evidence_only": "只列证据，不生成建议"}[data["mode"]]
    summary = f"召回 {len(ids)} 条知乎内容" + (f"（另有 {off_topic} 条和主题无关，未用）" if off_topic else "") + "：" + "；".join(f"[{eid}] {ctx.ledger.items[eid]['title'][:30]}" for eid in ids[:5]) + f"。{label}"
    summary += f"（有 {len(data['unsupported'])} 行在它引用的内容里找不到依据，已去掉）。" if data.get("unsupported") else "。"
    if data["advice"]:
        summary += "\n" + data["advice"][:600]
    status = "ok" if data["mode"] == "zhida" else "degraded"
    note = None if status == "ok" else ("；".join(p for a in data["attempts"] for p in a.get("problems", []))[:200] or "直答与大模型都不可用")
    ctx.results["veterans"] = data
    return ToolResult(status, summary, data, ids, note)


# ---------------------------------------------------------------- distribution_plan
def distribution_plan(ctx: RunContext, market: str | None = None, category: str | None = None) -> ToolResult:
    market, subject = _resolve(ctx, market, category)
    if market not in ctx.scenario.markets:
        return ToolResult("skipped", f"还没有{_market_name(market)}的分发规则（渠道、形式、发布前检查），这一步跳过。", {}, [], "开放市场先做调研，渠道规则待补")
    recalled = (ctx.results.get("veterans") or {}).get("questions") or []  # the questions 问过来人 found answers under
    plan = distribution.plan(ctx.store, market, subject.id, ctx.scenario.id, recalled_questions=recalled)
    source = f"app/rules/scenarios/{ctx.scenario.id}.yaml"
    ids = [ctx.ledger.add(f"PF-{p['id']}", "platform", f"分发渠道·{p.get('name', p['id'])}", json.dumps({k: v for k, v in p.items() if k != "id"}, ensure_ascii=False)[:300], None, source)
           for p in plan["platforms"]]
    for index, question in enumerate(plan["zhihu_questions"]["questions"], 1):
        ids.append(ctx.ledger.add(f"ZQ-{index}", "zhihu_question", f"知乎问题·{question['title'][:40]}",
                                  f"可以去回答：{question['via']}" + (f"（召回的回答有 {question['votes']} 个赞同）" if question.get("votes") else ""), question["url"], "知乎"))
    tags = plan["hashtag_candidates"]
    asked = plan["zhihu_questions"]
    summary = ("渠道：" + "、".join(f"{p.get('name', p['id'])}[PF-{p['id']}]" for p in plan["platforms"]) + "。"
               + (f"标签候选 {len(tags['tags'])} 个（{tags['source'] or '见说明'}）。" if tags["tags"] else "这个场景没有社媒样本，不给标签候选。")
               + f"发布前检查 {len(plan['checks'])} 项，发布由人完成。"
               + (f"知乎上可以回答的问题 {len(asked['questions'])} 个：{'；'.join(f'[{('ZQ-%d' % (i + 1))}] {q['title'][:28]}' for i, q in enumerate(asked['questions'][:3]))}。"
                  if asked["questions"] else (f"知乎问题推荐：{asked['note']}" if asked["note"] else "")))
    ctx.results["distribution"] = plan
    return ToolResult("ok", summary, plan, ids)


# ---------------------------------------------------------------- registry
def _schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required}


MARKET = {"type": "string", "description": "收信方市场代码"}       # enum filled in per scenario
CATEGORY = {"type": "string", "description": "主题代码"}          # enum filled in per scenario

TOOLS: dict[str, Tool] = {
    tool.name: tool
    for tool in [
        Tool("market_insight", "听海外：目标市场洞察", "读取目标市场某品类的消费者评论洞察：情感分布、维度提及率与负面占比、痛点与卖点聚类（带证据编号）。有评论库的市场都应先调用。",
             _schema({"market": MARKET, "category": CATEGORY}, []), market_insight),
        Tool("mismatch_card", "照镜子：错位卡", "把收信方一侧与发信方一侧（知乎站内讨论，不可用时为中文亚马逊评论）按维度对齐，得到双端都在意、只有收信方在意、只有发信方在意三栏，每格带两侧证据。",
             _schema({"market": MARKET, "category": CATEGORY, "domestic_source": {"type": "string", "enum": ["auto", "zhihu", "amazon_cn"], "description": "发信方一侧的来源，默认 auto"}}, []), mismatch_card, zhihu=True),
        Tool("market_signals", "全网搜索：收信方一侧", "用知乎全网搜索取收信方一侧当地语言的实时内容，按词典统计提及结构。没有评论库的市场（卖货的越南；接单、迎客的全部市场）必须用它。",
             _schema({"market": MARKET, "category": CATEGORY}, []), market_signals, zhihu=True),
        Tool("inquiry_gap", "询盘解析：问了什么、答了什么", "用词典读采购商询盘：问到了哪些方面，回复草稿答了哪些，漏了哪些。每个方面带询盘里的原话。",
             _schema({"inquiry": {"type": "string", "description": "采购商询盘原文"}, "text": {"type": "string", "description": "回复草稿，默认取任务里的草稿"}}, []), inquiry_gap, scenarios=("foreign_trade",)),
        Tool("claim_check", "宣称风险检查", "检查文案里的宣称风险（绝对化用语、医疗宣称、美白祛斑、量化背书，以及场景自己加的规则），命中带规则编号。",
             _schema({"text": {"type": "string", "description": "要检查的文案，默认取任务里的文案"}, "market": MARKET}, []), claim_check),
        Tool("culture_norms", "文化规范检索", "按文案触及的主题（送礼、外貌、饮食、商务礼仪等）检索目标市场的文化规范，没有依据时明确返回未发现依据。",
             _schema({"text": {"type": "string"}, "market": MARKET}, []), culture_norms),
        Tool("localize_copy", "改写：按错位卡出策略与草稿", "以错位卡为条件，给出前置、补上、收起、回应痛点的内容策略；配置大模型时生成带引用校验的目标语言文案。需要文案。",
             _schema({"market": MARKET, "category": CATEGORY, "product_text": {"type": "string", "description": "发信方的文案"},
                      "product_facts": {"type": "string", "description": "用户给的产品事实（这一件是什么、有什么、没有什么），任务信息里有就原样传"}}, ["product_text"]), localize_copy),
        Tool("ask_veterans", "问过来人：知乎实操经验", "用知乎搜索召回做过这个市场的人的回答，再由知乎直答生成每条都带引用的实操建议；不可用时退回只列证据。focus 填前面步骤发现的一个具体方面（如错位卡里差距最大的一项），会单独多搜一次。",
             _schema({"question": {"type": "string"}, "market": MARKET, "category": CATEGORY, "focus": {"type": "string", "description": "要单独追问的一个方面，选填"}}, []), ask_veterans, zhihu=True),
        Tool("distribution_plan", "分发辅助", "给出目标市场的平台与形式建议、标签候选（有社媒样本时）、发布前检查清单、知乎想法草稿，以及知乎上可以回答的真实问题（问过来人召回的问题和接口按主题推荐的问题）。",
             _schema({"market": MARKET, "category": CATEGORY}, []), distribution_plan, zhihu=True),
    ]
}


from app.agent import tools_open  # noqa: E402 - the open-world tools reuse ToolResult, RunContext and _resolve from above

TOOLS.update({
    "open_research": Tool("open_research", "开放调研：现查这个市场", "任何市场、任何商品都能用：全网搜索现查，页面分成当地语言页、英文页、中文行业与卖家页（只有当地语言页可能是当地买家），"
                          "统计各方面被讲到的页面数，配了大模型时归纳带逐字摘录的发现。开放市场（没有评论库）和词典外的商品必须用它。angle 选 consumer 买家关注点、platform 平台与渠道、compliance 准入与认证。",
                          _schema({"market": MARKET, "category": CATEGORY, "question": {"type": "string"},
                                   "angle": {"type": "string", "enum": list(tools_open.ANGLES), "description": "调研角度，默认 consumer"}}, []), tools_open.open_research, zhihu=True,
                          scenarios=("ecommerce", "foreign_trade")),
    "price_scan": Tool("price_scan", "价格扫描：当地标价区间", "从全网搜索的页面里读出目标市场币种的标价，零售与批发分开给四分位区间，每个价格可点回页面。问题涉及定价、售价、价格带时调用。",
                       _schema({"market": MARKET, "category": CATEGORY}, []), tools_open.price_scan, zhihu=True, scenarios=("ecommerce", "foreign_trade")),
    "compliance_checklist": Tool("compliance_checklist", "合规清单：上架前查什么", "按目标市场和品类列出上架前要查的认证与法规（主管机构、官方入口），并列出文案命中的宣称风险。不调用接口。问题涉及认证、准入、合规、法规时调用。",
                                 _schema({"market": MARKET, "category": CATEGORY, "text": {"type": "string", "description": "商品文案，默认取任务里的文案"}}, []), tools_open.compliance_checklist,
                                 scenarios=("ecommerce", "foreign_trade")),
})

from app.agent import tools_plus  # noqa: E402 - round 3 (2026-12-04 evening): compare markets, landed cost, open-market draft

TOOLS.update({
    "market_compare": Tool("market_compare", "多市场对比：先去哪", "同一件商品放进 2 到 5 个候选市场，用同一套方法取证（全网搜索相关页面与当地语言页、页面标价、合规条目数、知乎过来人回答数、"
                           "评论库覆盖、填了成本时的毛利区间），按维度在候选之间打 0 到 100 分并排序，每格带证据编号。用户问“先做哪个市场”“几个市场怎么选”时调用。",
                           _schema({"markets": {"type": "array", "items": {"type": "string"}, "description": "候选市场代码，2 到 5 个"}, "category": CATEGORY}, []),
                           tools_plus.market_compare, zhihu=True, scenarios=("ecommerce",)),
    "landed_cost": Tool("landed_cost", "落地成本：到手毛利", "按单件成本（人民币）、重量和当地售价估算税、佣金、运费、关税之后的毛利区间，给盈亏平衡价和目标毛利价。"
                        "费率是参考区间。用户问利润、毛利、成本、关税、运费、佣金时调用；售价不填时用价格扫描的中位价。",
                        _schema({"market": MARKET, "category": CATEGORY, "unit_cost": {"type": "number", "description": "单件成本，人民币"},
                                 "weight_kg": {"type": "number", "description": "单件重量，公斤"}, "price": {"type": "number", "description": "当地售价，当地货币"}}, []),
                        tools_plus.landed_cost, scenarios=("ecommerce",)),
    "open_draft": Tool("open_draft", "出稿：开放市场目标语言稿", "没有错位卡的市场（开放市场、词典外商品）用开放调研的证据和用户给的产品事实写目标语言标题和卖点；"
                       "每行引用产品事实或页面证据，校验不过的行标“待核”。先调用 open_research 再调用它。",
                       _schema({"market": MARKET, "category": CATEGORY, "product_text": {"type": "string"}, "product_facts": {"type": "string"}}, []),
                       tools_plus.open_draft, scenarios=("ecommerce",)),
})

from app.agent import tools_selection  # noqa: E402 - 选品调研 (2026-12-05): the four data tools of the selection line

TOOLS.update(tools_selection.TOOLS)


def tools_for(scenario: Scenario) -> dict[str, Tool]:
    """The tools a scenario has. 询盘解析 exists for 接单 only. And a scenario with no review market anywhere
    has no use for market_insight: offering it only invites the planner to spend one of its few calls on a
    step that is certain to be skipped."""
    drop = set() if scenario.id == "foreign_trade" else {"inquiry_gap"}
    if set(scenario.web_markets) >= set(scenario.markets):
        drop.add("market_insight")
    drop |= {name for name, tool in TOOLS.items() if tool.scenarios and scenario.id not in tool.scenarios}
    return {name: tool for name, tool in TOOLS.items() if name not in drop}


def run_tool(ctx: RunContext, name: str, arguments: dict) -> tuple[ToolResult, float]:
    """Run one tool with only the arguments it declares. Unexpected exceptions become status=error."""
    tool = TOOLS[name]
    allowed = set(tool.parameters["properties"])
    args = {k: v for k, v in (arguments or {}).items() if k in allowed and v not in (None, "")}
    started = time.time()
    try:
        result = tool.run(ctx, **args)
    except TypeError as error:
        result = ToolResult("error", f"参数不对：{error}", {}, [], "检查必填参数")
    except Exception as error:  # noqa: BLE001 - one failing tool must not end the run; the composer reports it
        result = ToolResult("error", f"{type(error).__name__}: {str(error)[:200]}", {}, [], "这一步失败，报告里相关部分会标注缺失")
    return result, round(time.time() - started, 2)
