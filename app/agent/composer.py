"""Writing the report from what the tools found.

Two writers, one validator:
  deterministic_report()  reads the tool results and writes every sentence from a template. Always available.
  llm_report()            asks the configured model to write the same sections from the tool summaries.
  validate_report()       every citation must resolve in the ledger; every substantive paragraph must cite
                          something; every percentage must be a number some tool produced.

The model's report is accepted only if it validates. If not, the model gets one rewrite with the list of
problems; if that fails too the deterministic report is used, and the audit trail says why.

The wording of every scenario comes from the task's labels (app/scenario.py): who the receiver is, how the
sender side is called, what the card and the copy are called.
"""
from __future__ import annotations

import json
import re

from app import selection
from app.agent.evidence import EvidenceLedger, citations_in
from app.llm import LLMClient, LLMError

UNCITED_SECTIONS = {"limits"}  # the limitations section talks about the system, not the market
# A paragraph that says in so many words that nothing was found makes no claim, so it need not cite. Rule 3 of
# the writer's instructions asks for "本次没有证据，无法判断"; models paraphrase it, so the net is cast a little wider.
NO_EVIDENCE = re.compile(r"没有证据|没有.{0,12}(?:数据|洞察|依据)|无法(?:判断|给出|回答|确定|下结论)|无直接对应|没有覆盖")


def _pct(value) -> str:
    return "–" if value is None else f"{value * 100:.1f}%"


def _para(text: str) -> dict:
    return {"text": text, "cites": citations_in(text)}


def _cell(entry: dict) -> str:
    return f"{entry['label_zh']}（{_pct(entry['overseas_share'])} 对 {_pct(entry['domestic_share'])}）[{entry['cell_id']}]"


def _named(items: list[dict], cells: dict) -> str:
    """Aspect labels, each followed by the id of its card cell when it has one."""
    return "、".join(item["label_zh"] + (f"[{cells[item['aspect']]}]" if item["aspect"] in cells else "") for item in items)


def _draft_line(draft: dict) -> str:
    """The generated copy on one line, whatever its shape (title and bullets, or subject and body)."""
    head = draft.get("title") or draft.get("subject") or ""
    parts = draft.get("bullets") if isinstance(draft.get("bullets"), list) else draft.get("body") if isinstance(draft.get("body"), list) else []
    return "｜".join([str(head), *(str(part) for part in parts)])


def _selection_report(task: dict, results: dict) -> dict:
    """The headline lines and the section of a 选品调研 run: what the reviews keep saying, then the differentiation
    hypotheses, then the assumptions. Percentages are the tools' own (every share was registered with the ledger)."""
    pains = results.get("selection_pains") or {}
    structure = results.get("selection_structure") or {}
    listings = results.get("selection_listings") or {}
    demand = results.get("selection_demand") or {}
    opportunities = results.get("selection_opportunities") or []
    if task.get("research_goal") != "selection" or not (pains or structure or listings):
        return {"headline": [], "section": None}
    headline = []
    for item in [row for row in opportunities if row.get("kind") in ("gap", "entry")][:2]:
        coverage = item.get("coverage") or {}
        claim = f"前 {coverage['of']} 名竞品里有 {coverage['claiming']} 个在讲（{_pct(coverage['share'])}）" if coverage else "没有可对比的竞品宣称"
        headline.append(f"{item['label_kind']}「{item['direction']}」：相关差评里 {item['count']} 条提到（{_pct(item['share'])}），{claim}。"
                        f"这是待验证的机会假设 [{item['evidence_id']}]。")
    if not headline and (pains.get("families") or []):
        top = pains["families"][0]
        headline.append(f"{pains.get('scope_label') or '差评'}里最常提到的是「{top['label']}」（{top['count']} 条，占 {_pct(top['share'])}）[{top['evidence_id']}]；"
                        + ("没有竞品清单，算不出哪些方向还没被讲透。" if not listings.get("listed") else "差评不够多，没有方向进入机会判断。"))
    if structure.get("summary"):
        headline.append(f"{structure['summary']} [{structure['evidence_id']}]")
    paras = []
    if pains.get("families"):
        paras.append({**_para("发现（" + (pains.get("scope_label") or "差评") + f"，共 {pains.get('negative', 0):,} 条）："), "nocite_ok": True})
        for row in pains["families"][:6]:
            quote = next((q for q in row.get("quotes") or [] if q.get("evidence_id")), None)
            line = f"「{row['label']}」{row['count']} 条，占 {_pct(row['share'])} [{row['evidence_id']}]"
            paras.append(_para(line + (f"。原话：「{quote['text'][:70]}」[{quote['evidence_id']}]" if quote else "") + "。"))
    if opportunities:
        paras.append({**_para("差异化机会（痛点出现次数 × 头部竞品里有多少在讲；都是假设，待验证）："), "nocite_ok": True})
        for item in opportunities:
            coverage = item.get("coverage")
            if coverage:
                said = f"前 {coverage['of']} 名竞品里有 {coverage['claiming']} 个在讲（{_pct(coverage['share'])}）"
                paras.append(_para(f"{item['label_kind']}｜{item['direction']}：差评里 {item['count']} 条提到，{said} [{item['evidence_id']}]。{item['note']}"))
            else:
                paras.append(_para(f"{item['label_kind']}｜{item['direction']}：差评里 {item['count']} 条提到 [{item['evidence_id']}]。{item['note']}"))
    if listings.get("listed"):
        first = listings["listed"][0]
        paras.append(_para(f"竞品清单：价格带 {listings.get('price_text')} 里有 {listings.get('rows')} 个竞品，评论数最多的是「{first['title'][:40]}」"
                           f"（{first['reviews']:,} 条评论）[{first['evidence_id']}]。"))
    assumptions = selection.gaps(task.get("selection") or {}, listings, structure, demand, pains)
    if assumptions:
        paras.append({**_para("口径与缺口：" + " ".join(assumptions[:6])), "nocite_ok": True})
    return {"headline": headline, "section": {"id": "selection", "title": "选品报告：发现与差异化机会", "paragraphs": paras}}


def deterministic_report(task: dict, results: dict, steps: list[dict]) -> dict:
    market_name, category_name = task["market_name"], task["category_name"]
    labels = task.get("labels") or {}
    receiver, sender = labels.get("receiver", f"{market_name}消费者"), labels.get("sender", "国内")
    copy_label, card_name, copy_step = labels.get("copy_label", "文案"), labels.get("card_name", "卖点错位卡"), labels.get("copy_step_title", "改文案")
    insight = results.get("insight") or {}
    card = results.get("mismatch") or {}
    unavailable = card.get("reason") if card.get("status") == "unavailable" else None  # a card that could not be built: said in the headline, not drawn
    card = card if card.get("method") else {}
    content = results.get("content")
    veterans = results.get("veterans")
    plan = results.get("distribution")
    signals = results.get("signals")
    receiver_side = results.get("receiver") or {}
    gap = results.get("inquiry_gap")
    sections = []

    # 1. headline
    headline = []
    product = results.get("product_research") or {}
    if product.get("sources"):
        cites = " ".join(f"[{row['id']}]" for row in product["sources"][:3])
        headline.append(f"按商品检索找到了相关网页摘要，调研页列出来源和待验证的发现 {cites}。")
    if card.get("only_overseas"):
        top = card["only_overseas"][0]
        headline.append(f"{receiver}比{sender}更在意「{top['label_zh']}」：{_pct(top['overseas_share'])} 对 {_pct(top['domestic_share'])}，这是{copy_label}最该补的地方 [{top['cell_id']}]。")
    if card.get("only_domestic"):
        emphasized = [e for e in card["only_domestic"] if content and e["aspect"] in content["strategy"]["aspects_in_copy"]]
        top = (emphasized or card["only_domestic"])[0]
        headline.append(f"「{top['label_zh']}」主要是{sender}在讲（{_pct(top['domestic_share'])} 对 {receiver} {_pct(top['overseas_share'])}）" + ("，而你的文案正在强调它，建议收起" if emphasized else "，文案里可以往后放") + f" [{top['cell_id']}]。")
    pains = insight.get("pain_points") or []
    if pains:
        p = pains[0]
        label = "、".join(a["label_zh"] for a in p.get("aspects", [])) or "未归类"
        headline.append(f"{market_name}差评里最大的一簇是「{label}」，{p['rows']:,} 条，详情页要正面回应 [{p['insight_id']}]。")
    if content and content["claim_flags"]:
        headline.append("文案命中 " + "、".join(f"{f['title']}「{f['match']}」[RULE-{f['rule_id']}]" for f in content["claim_flags"]) + "，发布前人工复核。")
    if gap and gap.get("missing"):
        headline.append("采购商问到了，回复草稿没有答：" + "、".join(f"{row['label_zh']} [{row['evidence']}]" for row in gap["asked"] if row["aspect"] in gap["missing"]) + "。")
    if gap and gap.get("open"):
        headline.append(f"询盘写明了 {len(gap['requirements'])} 项要素，回复草稿没有提到：" + "、".join(f"{row['value']} [{row['id']}]" for row in gap["open"]) + "。")
    if insight.get("profile") == "seller_language":
        terms = "、".join(t["term"] for t in (insight.get("seller_terms") or [])[:6])
        headline.append(f"{market_name}没有消费者评论库，海外一侧只能看卖家怎么写：当地卖家文案最常写的是 {terms} [SELLER-{task['market']}-{task['category']}]。这反映卖家怎么写，不反映消费者怎么想。")
        if not signals:
            headline.append({"text": "消费者一侧要靠全网搜索补当地语言的实时内容，本次没有拿到（见局限与降级），所以不出错位卡。", "nocite_ok": True})
    if unavailable:
        headline.append({"text": f"没有出错位卡：{unavailable}（见局限与降级）。", "nocite_ok": True})
    found = results.get("open_research") or {}
    if found.get("pages"):
        by_voice = found.get("by_voice") or {}
        top = (found.get("aspects") or [None])[0]
        headline.append(f"现查到 {len(found['pages'])} 个讲{market_name}{category_name}的页面（当地语言 {by_voice.get('local', 0)}、英文 {by_voice.get('en', 0)}、中文行业与卖家 {by_voice.get('zh', 0)}" + (f"、批发与供应商 {by_voice['b2b']}" if by_voice.get("b2b") else "") + "）"
                        + (f"，最常讲到「{top['label_zh']}」[{top['examples'][0]}]" if top else f" [{found['pages'][0]['id']}]")
                        + ("。没有当地语言页，这些是行业和卖家视角，先补当地买家原话再定卖点。" if not by_voice.get("local") else "。"))
    prices = results.get("price_scan") or {}
    if prices.get("retail"):
        from app.open_world import fmt_amount
        band, currency = prices["retail"], prices["currency"]
        cite = next(row["source_id"] for row in prices["prices"] if not row["b2b"])
        headline.append(f"网页标价的四分位区间是 {fmt_amount(band['p25'], currency)} 至 {fmt_amount(band['p75'], currency)}（{band['n']} 个价格），可以当测试价的范围 [{cite}]。")
    rules = results.get("compliance") or {}
    if rules.get("items"):
        first = next((row for row in rules["items"] if row["scope"] == "品类"), rules["items"][0])
        headline.append(f"上架前要查 {len(rules['items'])} 项认证与法规，先从「{first['name']}」开始 [{first['id']}]。")
    compare = results.get("compare") or {}
    if compare.get("rows"):
        by = {row["market"]: row for row in compare["rows"]}
        lead = by[compare["leader"]]
        order = " > ".join(f"{by[m]['name']} {by[m]['total'] if by[m]['total'] is not None else '–'}" for m in compare["ranking"])
        if compare.get("decided"):
            headline.append(f"{len(compare['rows'])} 个候选市场里先做{lead['name']}：综合 {order}（0 到 100 的相对分）[MKT-{lead['market']}]。"
                            + (f"{'、'.join(compare['thin'])}的证据不全，排名只能参考。" if compare.get("thin") else ""))
        elif compare.get("close"):
            second = by[compare["ranking"][1]]
            headline.append(f"{lead['name']}和{second['name']}难分先后：{lead['name']}只高 {compare['gap']} 分（综合 {order}，0 到 100 的相对分）[MKT-{lead['market']}][MKT-{second['market']}]。"
                            "看下面各维度，按你更在意的一项选。")
        else:
            headline.append(f"{len(compare['rows'])} 个候选市场暂时排不出先后：查到的维度不够（综合 {order}，0 到 100 的相对分）[MKT-{lead['market']}]。先补齐证据再选。")
    cost = results.get("landed_cost") or {}
    if cost.get("margin_rate_range"):
        low, high = cost["margin_rate_range"]
        headline.append(f"按{cost['price_source']}算，{cost['market_name']}单件毛利率约 {low * 100:.0f}% 至 {high * 100:.0f}%（费率取参考区间）[{cost['cost_id']}]。")
    draft = results.get("open_draft") or {}
    if draft.get("mode") == "llm":
        flagged = sum(1 for line in draft["lines"] if line["status"] == "check")
        known = {row["id"] for row in draft.get("facts") or []} | {item["id"] for item in draft.get("material") or []}
        cite = next((c for line in draft["lines"] for c in line["cites"] if c in known), None)
        headline.append({"text": f"写了一版{draft['language_name']}稿，{len(draft['lines'])} 行里 {flagged} 行标「待核」，发布前逐行改或删" + (f" [{cite}]" if cite else "") + "。", "nocite_ok": True})
    selection_report = _selection_report(task, results)
    headline += selection_report["headline"]
    paragraphs = [{**_para(t["text"]), "nocite_ok": True} if isinstance(t, dict) else _para(t) for t in headline]
    sections.append({"id": "summary", "title": "结论先行", "paragraphs": paragraphs or [{**_para("证据不足，没有可下的结论。"), "nocite_ok": True}]})

    # 2. both sides
    voices = []
    overview = insight.get("overview") or {}
    if insight.get("profile") == "consumer_voice":
        aspects = insight.get("aspects") or []
        voices.append(_para(f"海外一侧：{overview.get('rows_consumer', 0):,} 条{market_name}{category_name}评论，有明确倾向的评论里负面占 {_pct(overview.get('neg_share_of_rated'))}。"
                            f"最常谈的是 " + "、".join(f"{a['label_zh']}（{_pct(a['share'])}）" for a in aspects[:4]) + "。"
                            + (" 卖点簇：" + "、".join(f"{'、'.join(a['label_zh'] for a in c.get('aspects', [])) or '未归类'}[{c['insight_id']}]" for c in (insight.get("selling_points") or [])[:3]) + "。" if insight.get("selling_points") else "")))
        complained = sorted((a for a in aspects if a.get("neg_share") and a["mentions"] >= 30), key=lambda a: -a["neg_share"])[:3]
        if complained and pains:
            voices.append(_para("一提就是抱怨的方面：" + "、".join(f"{a['label_zh']}（负面 {_pct(a['neg_share'])}）" for a in complained) + "。痛点簇："
                                + "、".join(f"{'、'.join(a['label_zh'] for a in c.get('aspects', [])) or '未归类'} {c['rows']:,} 条[{c['insight_id']}]" for c in pains[:3]) + "。"))
    elif insight.get("profile") == "seller_language":
        voices.append(_para(f"海外一侧：{overview.get('rows_listing', 0):,} 条{market_name}卖家商品文案 [SELLER-{task['market']}-{task['category']}]。"
                            + ("全网搜索补到的当地内容：" + "；".join(f"{s['title'][:40]}[{s['id']}]" for s in signals[:5]) + "。" if signals else "")))
    if receiver_side.get("available"):
        aspects = receiver_side.get("aspects") or []
        examples = receiver_side.get("examples") or {}
        cites = [row["evidence_id"] for a in aspects[:3] for row in (examples.get(a["aspect"]) or [])[:1]]
        # how the side was searched, when that is worth knowing: local hosts only, widened, pages left out
        scope = "本地站点不足，已放宽到全网；" if receiver_side.get("relaxed") else ("限本地站点；" if any(p.get("scope") == "本地站点" for p in receiver_side.get("passes") or []) else "")
        scope += f"另有 {receiver_side['dropped']} 条简体页面未计入；" if receiver_side.get("dropped") else ""
        voices.append(_para(f"{receiver}一侧（全网搜索，{scope}{len(receiver_side.get('queries') or [])} 个查询词，{receiver_side['rows']} 条可用内容）：最常提到 "
                            + "、".join(f"{a['label_zh']}（{_pct(a['share'])}）" for a in aspects[:4]) + "。" + ("".join(f"[{c}]" for c in cites[:3]) if cites else "")))
    source = card.get("domestic_source") or {}
    if source:
        refs = [e["evidence_id"] for bucket in ("both_care", "only_overseas", "only_domestic") for entry in card.get(bucket) or [] for e in entry.get("domestic_evidence") or []][:4]
        voices.append(_para(f"{sender}一侧：{source.get('label')}，{card.get('domestic_rows') or 0:,} 条" + ("" if source.get("source") == "zhihu" else f"。知乎一端未启用：{source.get('fallback_reason') or '未配置'}") + "。"
                            + (" 代表内容 " + "".join(f"[{r}]" for r in refs) if refs else "")))
    if voices:
        sections.append({"id": "voices", "title": "听两边", "paragraphs": voices})

    # 3. mismatch
    if card.get("method"):
        rows = [
            _para(f"双端都在意（核心，保留并前置）：{'、'.join(_cell(e) for e in card.get('both_care') or []) or '无'}。" if card.get("both_care") else "双端都在意：无。"),
            _para(f"只有{receiver}在意（{sender}没讲，补上）：{'、'.join(_cell(e) for e in card.get('only_overseas') or [])}。" if card.get("only_overseas") else f"只有{receiver}在意：无。"),
            _para(f"只有{sender}在意（{receiver}无感，收起来）：{'、'.join(_cell(e) for e in card.get('only_domestic') or [])}。" if card.get("only_domestic") else f"只有{sender}在意：无。"),
        ]
        rows = [r if r["cites"] else {**r, "nocite_ok": True} for r in rows]
        rows.append({**_para(f"判定口径：{card.get('basis_label')}；{card['method']}。"), "nocite_ok": True})
        sections.append({"id": "mismatch", "title": f"照镜子：{card_name}", "paragraphs": rows})

    # 4. copy
    if content:
        s = content["strategy"]
        paras = []
        if s["lead_with"]:
            paras.append(_para("前置：" + "、".join(f"{i['label_zh']}{'（文案已有）' if i['already_in_copy'] else '（文案没写）'}" + "".join(f"[{e}]" for e in i["evidence"][:1]) for i in s["lead_with"]) + "。"))
        missing = [i for i in s["add_points"] if not i["in_copy"]]
        if missing:
            paras.append(_para("补上：" + _named(missing, {e["aspect"]: e["cell_id"] for e in card.get("only_overseas") or []}) + "。"))
        hidden = [i for i in s["de_emphasize"] if i["in_copy"]]
        if hidden:
            paras.append(_para("收起：文案强调的 " + _named(hidden, {e["aspect"]: e["cell_id"] for e in card.get("only_domestic") or []}) + " 在目标市场不是主要关注点。"))
        if s["address_pain_points"]:
            paras.append(_para("回应痛点：" + "、".join(f"{p['label']}（{p['rows']:,} 条）[{p['insight_id']}]" for p in s["address_pain_points"]) + "。"))
        if s.get("must_answer"):
            paras.append(_para("补答（采购商问了、草稿没答）：" + "、".join(f"{i['label_zh']} [{i['evidence'][0]}]" for i in s["must_answer"]) + "。"))
        if s.get("open_requirements"):
            paras.append(_para("必须写进回复的要素（询盘里写明的）：" + "、".join(f"{i['value']} [{i['id']}]" for i in s["open_requirements"]) + "。"))
        if s.get("ask_back"):
            paras.append(_para("回信时要问清（询盘里没有说的，稿子里已问到）：" + "、".join(f"{i['label']} [{i['id']}]" for i in s["ask_back"]) + "。"))
        notes = content.get("copy_notes") or []
        if notes:
            paras.append(_para("用语提示（经验提示，由人判断）：" + "；".join(f"「{n['match']}」{n['title']}：{(n.get('note') or '')[:60]}[NOTE-{n['rule_id']}]" for n in notes) + "。"))
        if content["claim_flags"]:
            paras.append(_para("宣称风险：" + "；".join(f"「{f['match']}」{f['title']}[RULE-{f['rule_id']}]" for f in content["claim_flags"]) + "。命中只是提示，不等于违规。"))
        norms = content["culture"].get("norms") or []
        if norms:
            paras.append(_para("文化提示：" + "；".join(f"{n['norm'][:60]}[{n['norm_id']}]" for n in norms[:3]) + "。规范是常见期望，是否适用由人判断。"))
        else:
            paras.append({**_para(f"文化提示：未发现依据（{content['culture'].get('reason')}）。"), "nocite_ok": True})
        if content.get("mode") == "llm" and content.get("draft"):
            # A model may keep its citations in the cites list only; the line then carries them itself, so the
            # template report, which must always validate, never ends up with an uncited draft line.
            line = f"目标语言草稿：{_draft_line(content['draft'])}"
            paragraph = _para(line)
            if not paragraph["cites"]:
                listed = [str(c) for c in content["draft"].get("cites") or []][:3]
                paragraph = _para(" ".join([line, *(f"[{c}]" for c in listed)])) if listed else {**paragraph, "nocite_ok": True}
            paras.append(paragraph)
        elif (content.get("localized") or {}).get("ok"):
            localized = content["localized"]
            added = localized.get("added") or 0
            paras.append({**_para("目标语言文案：收信方一侧没有建起来，只做了语言和用语本地化，不补卖点、不推断对方在意什么；每句都标出来自原文哪一句"
                                  + (f"，{added} 句在原文里找不到出处，已标出请核对" if added else "，每句都能对回原文") + "。这版稿子没有收信方的证据支撑，发布前逐句核对。"), "nocite_ok": True})
        else:
            paras.append({**_para("目标语言文案：" + ("大模型未配置，本次只给中文策略。" if not content["llm"]["configured"] else "大模型输出没有通过引用校验，已退回策略稿。")), "nocite_ok": True})
        if content.get("product_facts"):
            paras.append({**_para(f"产品事实（用户提供）：{content['product_facts'][:120]}。写稿时关于这件商品本身的说法只用它和原文案。"), "nocite_ok": True})
        if content.get("wording"):  # words the model used that the receiver phrases differently: advice, not a failure
            paras.append({**_para("模型用词建议：" + "；".join(f"{w['term']}，当地多说 {w['suggest']}" for w in content["wording"]) + "。"), "nocite_ok": True})
        sections.append({"id": "copy", "title": copy_step, "paragraphs": paras})

    # 4b. the open world: searched pages, prices, the compliance list
    if found:
        paras = []
        if found.get("pages"):
            groups = {}
            for page in found["pages"]:
                groups.setdefault(page["voice_label"], []).append(page)
            for label, pages in groups.items():
                paras.append(_para(f"{label} {len(pages)} 个：" + "；".join(f"{(p.get('title') or p['host'])[:36]}[{p['id']}]" for p in pages[:4]) + "。"))
            if found.get("aspects"):
                paras.append(_para("页面里讲到的方面（按场景词典数页面）：" + "、".join(f"{a['label_zh']} {a['pages']}/{found['readable']} 页[{a['examples'][0]}]" for a in found["aspects"][:5]) + "。"))
            for row in found.get("findings") or []:
                paras.append(_para(f"{row['observation']}（{row.get('voice_label', '')}）[{row['source_id']}]"))
            paras.append({**_para(f"查询词：{'；'.join(found['queries'])}。只有当地语言页可能是当地买家的说法；英文页多是测评与指南，中文页是国内卖家和行业的看法。"), "nocite_ok": True})
        else:
            paras.append({**_para(f"开放调研没有找到可用页面（查询词：{'；'.join(found.get('queries') or [])}）。"), "nocite_ok": True})
        sections.append({"id": "open", "title": f"现查：{market_name}·{category_name}（开放调研）", "paragraphs": paras})
    if prices:
        from app.open_world import fmt_amount
        paras = []
        currency = prices.get("currency")
        for key, label in (("retail", "零售与测评页"), ("b2b", "批发与供应商页")):
            band = prices.get(key)
            if band:
                cite = next(row["source_id"] for row in prices["prices"] if row["b2b"] == (key == "b2b"))
                paras.append(_para(f"{label}：{band['n']} 个价格，四分位 {fmt_amount(band['p25'], currency)} 至 {fmt_amount(band['p75'], currency)}，中位 {fmt_amount(band['median'], currency)} [{cite}]。"))
        paras.append({**_para(prices.get("caveat") or ""), "nocite_ok": True})
        if not (prices.get("retail") or prices.get("b2b")):
            paras.insert(0, {**_para(f"没有读到以{prices.get('currency_name')}标价的相关页面。"), "nocite_ok": True})
        sections.append({"id": "price", "title": f"当地标价（{prices.get('currency_name') or ''}）", "paragraphs": paras})
    if rules:
        paras = [_para(f"{row['name']}：{row['what']}（{row['who']}）[{row['id']}]") for row in rules.get("items") or []]
        paras += [_para(f"{row['name']}：{row['what']} [{row['id']}]") for row in rules.get("fallback") or []]
        if rules.get("claims"):
            paras.append(_para("文案命中宣称风险：" + "；".join(f"「{f['match']}」{f['title']}[RULE-{f['rule_id']}]" for f in rules["claims"]) + "。"))
        paras.append({**_para(rules.get("caveat") or ""), "nocite_ok": True})
        sections.append({"id": "compliance", "title": "上架前合规清单", "paragraphs": paras})

    # 4c. round 3: the choice between markets, landed cost, a draft without a card
    if compare.get("rows"):
        dims = compare["dimensions"]
        paras = []
        for market in compare["ranking"]:
            row = next(r for r in compare["rows"] if r["market"] == market)
            parts = "、".join(f"{dims[k]['label']} {v}" for k, v in row["scores"].items() if v is not None)
            missing = "、".join(dims[k]["label"] for k, v in row["scores"].items() if v is None)
            paras.append(_para(f"{row['name']}：综合 {row['total'] if row['total'] is not None else '–'}（{parts or '没有可打分的维度'}"
                               + (f"；未打分：{missing}" if missing else "") + f"）。{'；'.join(row['facts'])} [MKT-{market}]。"))
        paras.append({**_para("口径：" + "；".join(f"{d['label']}权重 {d['weight']:g}" for d in dims.values())
                              + "。讨论热度、毛利空间、过来人经验、合规门槛是候选之间的相对分；当地证据按评论库 100、当地语言页 3 个以上 60、有 30、无 0；合规门槛按清单收录的品类条目数，条目少也可能是清单收录不全。" + compare["caveat"]), "nocite_ok": True})
        sections.append({"id": "compare", "title": f"先去哪：{compare['subject']}的 {len(compare['rows'])} 个候选市场", "paragraphs": paras})
    if cost:
        from app.open_world import fmt_amount
        paras = [_para(f"费率假设：{(cost.get('platform') or {}).get('name', '平台')}，" + ("标价含税" if cost["price_includes_tax"] else "标价不含税") + f" [{cost['cost_id']}]。")]
        if cost.get("unit_cost") is not None:
            if cost.get("break_even_local"):
                paras.append(_para(f"单件成本 {cost['unit_cost']:g} 元、重 {cost['weight_kg']:g}kg" + ("（默认值）" if cost["weight_assumed"] else "")
                                   + f"：盈亏平衡售价 {fmt_amount(min(cost['break_even_local']), cost['currency'])} 至 {fmt_amount(max(cost['break_even_local']), cost['currency'])} [{cost['cost_id']}]。"))
            if cost.get("margin_range"):
                paras.append(_para(f"按{cost['price_source']} {fmt_amount(cost['price_local'], cost['currency'])} 算：单件毛利 {cost['margin_range'][0]:,.0f} 至 {cost['margin_range'][1]:,.0f} 元 [{cost.get('price_id') or cost['cost_id']}]。"))
        else:
            paras.append({**_para("没有单件成本：在任务里写「成本 35 元、重 0.3kg」即可算毛利。"), "nocite_ok": True})
        paras.append({**_para(cost.get("caveat") or ""), "nocite_ok": True})
        sections.append({"id": "cost", "title": f"落地成本：{cost['market_name']}", "paragraphs": paras})
    if draft.get("lines"):
        known = {row["id"] for row in draft.get("facts") or []} | {item["id"] for item in draft.get("material") or []} | {f"RULE-{f['rule_id']}" for f in draft.get("avoid") or []}
        paras = []
        for line in draft["lines"]:
            cites = "".join(f"[{c}]" for c in line["cites"] if c in known)
            mark = "" if line["status"] == "ok" else f"（待核：{'；'.join(line['problems'])[:80]}）"
            if line.get("masked"):
                paras.append({**_para(f"（这一行写了产品事实里没有的数字，没有收进报告，原文见工作台出稿区：{'；'.join(line['problems'])[:60]}）"), "nocite_ok": True})
                continue
            text = f"{line['text']}" + (f"｜{line['zh']}" if line.get("zh") else "") + mark + (f" {cites}" if cites else "")
            paras.append(_para(text) if cites else {**_para(text), "nocite_ok": True})
        paras.append({**_para(draft["caveat"]), "nocite_ok": True})
        sections.append({"id": "draft", "title": f"目标语言稿（{draft['language_name']}，开放市场）" if draft["mode"] == "llm" else "出稿提纲（未配置大模型）", "paragraphs": paras})

    # 4d. 选品调研 (2026-12-05): findings, differentiation hypotheses, assumptions
    if selection_report["section"]:
        sections.append(selection_report["section"])

    # 5. veterans
    if veterans is not None:
        if veterans.get("advice"):
            lines = [line.strip()[1:].strip() for line in veterans["advice"].splitlines() if line.strip().startswith("-")]
            paras = [{**_para(line), "nocite_ok": True} if "没有覆盖" in line else _para(line) for line in lines]
            paras.append({**_para("以上由" + ("知乎直答" if veterans["mode"] == "zhida" else "大模型（非直答）") + "根据召回的知乎内容生成，每条都通过了引用校验。"), "nocite_ok": True})
        else:
            paras = [_para(f"知乎内容：{'；'.join(f'[{e}]' for e in veterans.get('evidence') or [])}。直答与大模型都不可用或未通过校验，只列证据，不生成建议。")] if veterans.get("evidence") else []
        sections.append({"id": "veterans", "title": f"问过来人：{veterans.get('question')}", "paragraphs": paras})
    else:
        step = next((s for s in steps if s["tool"] == "ask_veterans"), None)
        if step:
            sections.append({"id": "veterans", "title": "问过来人", "paragraphs": [{**_para(step.get("note") or step["summary"]), "nocite_ok": True}]})

    # 6. distribution
    if plan:
        sections.append({"id": "distribution", "title": "怎么发", "paragraphs": [
            _para("渠道：" + "、".join(f"{p.get('name', p['id'])}[PF-{p['id']}]" for p in plan["platforms"]) + "。"),
            {**_para("发布前检查：" + "；".join(c["title"] for c in plan["checks"]) + "。"), "nocite_ok": True},
        ]})

    # 6b. how the plan changed while the agent worked
    adjusted = results.get("reflections") or []
    if adjusted:
        sections.append({"id": "adjust", "title": "边做边调整", "paragraphs": [
            {**_para(f"{row['reason']} → {'加一步' if row['action'] == 'add' else '调整'}「{row['title']}」。"), "nocite_ok": True} for row in adjusted]})

    # 7. limits
    limits = [f"{s['title']}：{s['note']}" for s in steps if s.get("note") and s["status"] in ("degraded", "skipped", "error")]
    limits += (insight.get("limitations") or [])[:2]
    limits += task.get("limitations") or []  # what the scenario itself says it cannot do (a thin scenario says more)
    sections.append({"id": "limits", "title": "局限与降级", "paragraphs": [_para(t) for t in limits] or [_para("无。")]})
    return {"writer": "template", "sections": sections}


def validate_report(report: dict, ledger: EvidenceLedger, required: set[str] | None = None) -> dict:
    problems = []
    ids = [section.get("id") for section in report.get("sections") or []]
    for need in sorted(required or set()):
        if need not in ids:
            problems.append(f"缺少章节 {need}")
    cited, uncited, numbers = set(), [], []
    for section in report.get("sections") or []:
        for paragraph in section.get("paragraphs") or []:
            text = paragraph["text"] if isinstance(paragraph, dict) else str(paragraph)
            found = citations_in(text)
            cited.update(found)
            if not found and section.get("id") not in UNCITED_SECTIONS and not (isinstance(paragraph, dict) and paragraph.get("nocite_ok")) and not NO_EVIDENCE.search(text):
                uncited.append(text[:40])
            numbers += ledger.unknown_percentages(text)
    unknown = sorted(c for c in cited if c not in ledger)
    if unknown:
        problems.append(f"引用了不存在的证据：{unknown[:8]}")
    if uncited:
        problems.append(f"{len(uncited)} 段没有引用：{uncited[:3]}")
    if numbers:
        problems.append(f"这些百分比没有出处：{sorted(set(numbers))[:6]}")
    return {"ok": not problems, "problems": problems, "citations": len(cited), "resolved": len(cited) - len(unknown)}


def report_system(labels: dict) -> str:
    """The report writer's instructions. Three of the rules exist because thin evidence tempts a model: with
    one citation available it pads every paragraph with it, and with none it invents one. So cite only what
    supports the sentence, cite a step's own state for sentences about that step, and write less when there
    is less."""
    copy_label, copy_step = labels.get("copy_label", "文案"), labels.get("copy_step_title", "改文案")
    reader, card_name = labels.get("reader", "中国中小跨境卖家"), labels.get("card_name", "卖点错位卡")
    return f"""你是「Ocean go」的报告撰写人，读者是{reader}。根据工具结果写一份简短的出海诊断报告。
硬性规则：
1. 只能使用工具结果里的事实。一句话说到了某个事实，就在句末用方括号引用支撑它的证据编号，编号必须来自"证据列表"；只引用真正支撑这句话的证据，不要拿不相关的编号来凑。
2. 说明某一步返回了什么、被跳过或被降级的句子，引用那一步的编号，形如 [STEP-localize_copy]、[STEP-market_signals]。
3. 没有证据支撑的判断不要写成结论；需要时直接写"本次没有证据，无法判断"。
4. 百分比只能照抄工具结果里出现过的数字，不要自己计算新的百分比。
5. 章节按需写：summary（结论先行）和 limits（局限与降级）必须写；voices（听两边）、mismatch（{card_name}）、copy（{copy_step}）、veterans（问过来人）、distribution（怎么发）只在有对应结果时才写。没有错位卡就不写 mismatch，原因写进 limits。
6. 证据少的时候报告就短：某一步没做成，在 limits 里说一次即可，不要铺陈成多段。
7. 短句、结论前置，不写客套话。
只输出 JSON：{{"sections": [{{"id": 字符串, "title": 字符串, "paragraphs": [字符串, ...]}}]}}"""


def llm_report(llm: LLMClient, task: dict, steps: list[dict], ledger: EvidenceLedger, required: set[str]) -> tuple[dict | None, list[dict]]:
    """Returns (report or None, attempts). At most two model calls: a draft and one rewrite."""
    tool_block = "\n\n".join(f"【{s['title']}】状态：{s['status']}{('；' + s['note']) if s.get('note') else ''}\n{s['summary']}" for s in steps)
    shown = {k: task[k] for k in ("task", "scenario_name", "market_name", "category_name", "product_text", "inquiry", "question") if task.get(k)}
    user = (f"任务：{json.dumps(shown, ensure_ascii=False)}\n\n"
            f"【工具结果】\n{tool_block}\n\n【证据列表】\n{json.dumps(ledger.compact(), ensure_ascii=False)}")
    attempts = []
    feedback = ""
    system = report_system(task.get("labels") or {})
    for attempt in range(2):
        try:
            raw = llm.chat_json(system, user + feedback, temperature=0.2, max_tokens=2500)
        except LLMError as error:
            attempts.append({"attempt": attempt + 1, "ok": False, "problems": [str(error)[:200]]})
            break
        report = {"writer": "llm", "sections": [
            {"id": str(s.get("id")), "title": str(s.get("title") or s.get("id")), "paragraphs": [_para(str(p)) for p in s.get("paragraphs") or []]}
            for s in raw.get("sections") or [] if isinstance(s, dict)
        ]}
        validation = validate_report(report, ledger, required)
        attempts.append({"attempt": attempt + 1, **validation})
        if validation["ok"]:
            return report, attempts
        feedback = "\n\n上一版没有通过校验，问题如下，请逐条改正后重写全文：\n- " + "\n- ".join(validation["problems"])
    return None, attempts
