"""Translate agent evidence into decisions for an export research brief."""
from __future__ import annotations

from app import release
from app.config import MARKETS

GOALS = {
    "positioning": {
        "label": "确定本地卖点",
        "questions": ["目标市场的同类买家讨论什么？", "与国内表达的重点有何差异？", "哪些商品事实能支撑优先卖点？"],
        "metric": "商品页加购率",
        "experiment": "同一市场、渠道、SKU 与价格下，对比前置该卖点的商品页与当前版本，记录各组商品页访问和加购数。",
    },
    "friction": {
        "label": "降低购买顾虑",
        "questions": ["哪些问题出现在低分评论里？", "买家在下单前缺少什么信息？", "哪些担忧能用说明、实拍或问答回应？"],
        "metric": "同类售前问题率",
        "experiment": "加入一条可核实的规格说明或选购问答。记录每组有效访问和同类问题数，并复查原话是否指向同一问题。",
    },
    "distribution": {
        "label": "选择渠道表达",
        "questions": ["需要比较信息还是看到使用过程？", "哪些内容放在商品页，哪些适合短视频？", "如何衡量同一平台的素材表现？"],
        "metric": "同平台素材点击率",
        "experiment": "在同一平台对比两条突出不同卖点的素材，统一受众、投放时段和落地页，记录曝光及点击。",
    },
}

SUPPLIER_CHECKS = {
    "price_quote": "核对对应型号的成本、币种、报价有效期和装运条件。",
    "certification": "请合规同事核对与拟报价型号对应的文件、适用范围和有效期。",
    "lead_time": "请生产与物流分别确认备货和出运时间。",
    "payment_terms": "请财务核对可接受的付款方式和条款。",
    "logistics_terms": "请物流核对买家要求的贸易术语和装运地。",
    "moq": "按目标型号确认最低起订量和买家请求数量。",
}


def build_qualification(task: dict, results: dict, evidence: dict) -> dict:
    """Project the inquiry ledger into a quote-readiness brief, without market-wide buyer claims."""
    gap = results.get("inquiry_gap") or {}
    check = gap.get("check") or {}
    missing = set(gap.get("missing") or [])
    requested = [{"aspect": row["aspect"], "label": row["label_zh"], "evidence_id": row["evidence"],
                  "covered": row["aspect"] not in missing,
                  "next": SUPPLIER_CHECKS.get(row["aspect"], "先核对可提供的资料，再在回复中逐项回应。")}
                 for row in gap.get("asked") or [] if row["evidence"] in evidence]
    terms = [row for row in gap.get("requirements") or [] if row["id"] in evidence]
    questions = [row for row in check.get("missing") or [] if row["id"] in evidence]
    order = {key: rank for rank, key in enumerate(("spec", "timeline", "end_use", "packaging", "target_price"))}
    questions.sort(key=lambda row: order.get(row["key"], len(order)))
    comparison = results.get("mismatch") or {}
    if comparison.get("overseas_market") != task["market"]:
        comparison = {}
    context = [{"label": row["label_zh"], "target": row.get("overseas_share"), "domestic": row.get("domestic_share"),
                "evidence_id": row["cell_id"]}
               for row in comparison.get("only_overseas") or [] if row.get("cell_id") in evidence][:3]
    reply = None
    followup = None
    if task.get("inquiry") and gap:
        body = ["Thank you for your inquiry. We have noted your request and will review the details before issuing a quotation."]
        order_terms = [row for row in terms if row["kind"] in {"quantity", "incoterm"}]
        if order_terms:
            body.append("We have recorded the requested order terms: " + "; ".join(
                f"{row['value']} [{row['id']}]" for row in order_terms) + ".")
        if "certification" in {row["aspect"] for row in requested}:
            body.append("We will check which certification documents apply once the exact model is confirmed.")
        body.append("We will confirm pricing, delivery and payment details after reviewing the requirements.")
        body.extend(row["ask_en"] + f" [{row['id']}]" for row in questions[:3])
        reply = {"subject": "Your inquiry and quotation details", "greeting": "Dear Purchasing Team,", "body": body}
        if questions:
            first = questions[0]
            followup = {"subject": "Follow-up on your quotation request", "greeting": "Dear Purchasing Team,",
                        "body": ["I am following up on your inquiry so we can prepare a quotation for the right specification.",
                                 first["ask_en"] + f" [{first['id']}]"], "evidence_id": first["id"]}
    return {"goal": "qualification", "decision": "判断报价准备度", "question": task["question"],
            "grade": check.get("grade"), "grade_label": check.get("grade_label"), "grade_reason": check.get("grade_reason"),
            "requested": requested, "requirements": terms, "clarifications": questions,
            "context": context, "basis": comparison.get("basis_label"),
            "target_rows": comparison.get("receiver_rows"), "domestic_rows": comparison.get("domestic_rows"),
            "target_source": (comparison.get("receiver_source") or {}).get("label"),
            "domestic_source": (comparison.get("domestic_source") or {}).get("label"),
            "reply": reply, "followup": followup}


def qualification_content(content: dict | None, study: dict) -> dict:
    """Use the same fact-constrained reply in the report and in the copy workspace."""
    return {**(content or {}), "draft": study["reply"], "mode": "research", "validation": None}


OPEN_GOALS = {
    "pricing": {"label": "定价参考区间", "questions": ["当地同类商品标价落在什么区间？", "零售价和批发进货价差多少？", "过来人怎么定首发价和促销价？"],
                "metric": "同价位转化率",
                "experiment": "同一商品页挂两档价格（区间下四分位附近和中位附近）各测一周，记录访问、加购和下单。"},
    "compliance": {"label": "上架前合规清单", "questions": ["这个市场、这个品类要哪些认证和登记？", "文案里哪些说法有风险？", "过来人办认证踩过哪些坑？"],
                   "metric": "类目审核一次通过",
                   "experiment": "按清单逐项准备资料，提交平台类目审核前对照官方入口核一遍，记录被退回的原因。"},
    "open": {"label": "开放市场调研", "questions": ["这个市场有哪些关于这件商品的讨论？谁在说？", "当地标价大概多少？", "上架前要查哪些认证？"],
             "metric": "当地语言证据条数",
             "experiment": "在目标平台搜同款，收集 20 条以上当地语言的买家评价，再回来做卖点调研。"},
}


def build_compare(task: dict, results: dict, evidence: dict) -> dict:
    """Which market first: the ranking, why the leader leads, what is missing, and what to do next in each."""
    compare = results.get("compare") or {}
    rows = {row["market"]: row for row in compare.get("rows") or []}
    dims = compare.get("dimensions") or {}
    actions = []
    if rows:
        lead = rows[compare["leader"]]
        strong = [dims[k]["label"] for k, v in lead["scores"].items() if v is not None and k not in (compare.get("flat") or []) and v == max((r["scores"][k] for r in rows.values() if r["scores"][k] is not None), default=-1)]
        actions.append({"title": f"先做{lead['name']}" if compare.get("decided") else f"{lead['name']}略高，和第二名难分先后" if compare.get("close") else f"暂时排不出先后（{lead['name']}分数最高）", "text": f"综合 {lead['total']} 分，领先在{'、'.join(strong) or '综合'}。{'；'.join(lead['facts'][:3])}。",
                        "evidence_id": f"MKT-{lead['market']}" if f"MKT-{lead['market']}" in evidence else None})
        if lead["corpus_rows"]:
            actions.append({"title": f"接着在{lead['name']}做卖点调研", "text": "这个市场有评论库：下一步跑「选本地卖点」，出错位卡和改写稿。", "evidence_id": f"CORPUS-{lead['market']}-{task['category']}"
                            if f"CORPUS-{lead['market']}-{task['category']}" in evidence else None})
        else:
            actions.append({"title": f"接着现查{lead['name']}", "text": "没有评论库：下一步跑开放市场调研，补当地语言的买家证据，再定卖点。", "evidence_id": lead["page_ids"][0] if lead["page_ids"] else None})
        runner_up = [rows[m] for m in compare["ranking"][1:2]]
        for row in runner_up:
            weak = [dims[k]["label"] for k, v in row["scores"].items() if v is not None and k not in (compare.get("flat") or []) and v < (lead["scores"].get(k) or 0)]
            actions.append({"title": f"{row['name']}排第二", "text": (f"落后在{'、'.join(weak)}。" if weak else "") + "可以作为第二站，先留着同一套证据。",
                            "evidence_id": f"MKT-{row['market']}" if f"MKT-{row['market']}" in evidence else None})
        if compare.get("thin"):
            actions.append({"title": "有的市场证据不全", "text": f"{'、'.join(compare['thin'])}查到的维度不到六成权重，排名只能参考；换当地叫法再查，或直接在当地平台搜同款。", "evidence_id": None})
        if not compare.get("has_cost"):
            actions.append({"title": "填上单件成本再比一次", "text": "现在「毛利空间」只看标价高低。在任务里写「成本 35 元、重 0.3kg」，每个市场会按税、佣金、运费、关税算毛利区间。", "evidence_id": None})
    return {"goal": "market_select", "decision": "先去哪个市场", "decided": bool(compare.get("decided")), "close": bool(compare.get("close")), "question": task["question"], "market_name": "、".join(task.get("candidate_names") or []),
            "subject": task["category_name"], "actions": actions, "compare": compare or None,
            "metric": "首月当地语言评价数与毛利率", "experiment": "排名第一的市场先小批量上架 4 周，同期在第二名市场只做内容测试，对比评价增长和实际毛利。",
            "open_market": False, "open_subject": task.get("open_subject"), "findings": [], "veterans_mode": (results.get("veterans") or {}).get("mode")}


def build_open(task: dict, results: dict, evidence: dict) -> dict:
    """The brief for an open market, a free-text product, or a pricing or compliance question. Every line points at
    an evidence id the run registered; what is missing is said, not filled in."""
    goal = task.get("research_goal")
    kind = goal if goal in ("pricing", "compliance") else "open"
    plan = OPEN_GOALS[kind]
    found = results.get("open_research") or {}
    prices = results.get("price_scan") or {}
    rules = results.get("compliance") or {}
    veterans = results.get("veterans") or {}
    actions = []
    by_voice = found.get("by_voice") or {}
    if found:
        if not by_voice.get("local"):
            actions.append({"title": "先补当地语言的买家证据",
                            "text": f"这次没有找到{task['market_name']}当地语言、讲到这件商品的页面；手上的是英文页和中文行业、卖家视角。先在目标平台搜同款收集当地评价。",
                            "evidence_id": next((p["id"] for p in found.get("pages") or [] if p["id"] in evidence), None)})
        for row in (found.get("findings") or [])[:1]:  # the rest are listed with their quotes under 现查
            if row["source_id"] in evidence:
                actions.append({"title": row["observation"], "text": row.get("next") or "", "evidence_id": row["source_id"], "voice": row.get("voice_label")})
        top = next((row for row in found.get("aspects") or [] if row["examples"] and row["examples"][0] in evidence), None)
        if top:
            actions.append({"title": f"页面里最常讲到「{top['label_zh']}」",
                            "text": f"{top['pages']} / {found.get('readable')} 个可读页面讲到它。是谁在讲要看页面类型，先打开来源核对。", "evidence_id": top["examples"][0]})
    retail = prices.get("retail")
    if retail:
        from app.open_world import fmt_amount
        first = next((row["source_id"] for row in prices.get("prices") or [] if not row["b2b"] and row["source_id"] in evidence), None)
        actions.append({"title": f"测试价可以先放在 {fmt_amount(retail['p25'], prices['currency'])} 到 {fmt_amount(retail['p75'], prices['currency'])} 之间",
                        "text": f"这是 {retail['n']} 个网页标价的四分位区间，中位 {fmt_amount(retail['median'], prices['currency'])}。上架前在平台上按同款同规格再核一遍。",
                        "evidence_id": first})
    elif prices:
        actions.append({"title": "没有读到足够的当地零售标价", "text": "直接在目标平台按同款搜，记 10 个以上标价再定测试价。", "evidence_id": None})
    items = [row for row in rules.get("items") or [] if row["id"] in evidence]
    if items:
        category_items = [row for row in items if row["scope"] == "品类"] or items
        actions.append({"title": f"上架前先核对 {len(items)} 项认证与法规", "text": f"从「{category_items[0]['name']}」开始：{category_items[0]['what']}",
                        "evidence_id": category_items[0]["id"]})
    cost = results.get("landed_cost") or {}
    if cost.get("margin_rate_range"):
        low, high = cost["margin_rate_range"]
        actions.append({"title": f"按这个价，单件毛利率约 {low * 100:.0f}% 至 {high * 100:.0f}%",
                        "text": f"税、{(cost.get('platform') or {}).get('name', '平台')}佣金、小包运费和关税都按参考区间扣掉之后。" + ("最乐观也是亏的，先降成本或换渠道。" if high < 0 else ""),
                        "evidence_id": cost.get("cost_id")})
    claims = [flag for flag in rules.get("claims") or [] if f"RULE-{flag['rule_id']}" in evidence]
    if claims:
        actions.append({"title": "文案里的说法先改或补依据", "text": "、".join(f"「{flag['match']}」（{flag['title']}）" for flag in claims[:3])
                        + " 在上架审核和广告规则里都要有依据，拿不出依据就删掉或改写。", "evidence_id": f"RULE-{claims[0]['rule_id']}"})
    return {"goal": kind, "decision": plan["label"], "questions": plan["questions"], "question": task["question"],
            "market_name": task["market_name"], "subject": task["category_name"], "open_market": task.get("open_market"),
            "open_subject": task.get("open_subject"), "actions": actions, "metric": plan["metric"], "experiment": plan["experiment"],
            "open_research": found or None, "price_scan": prices or None, "compliance": rules or None,
            "landed_cost": results.get("landed_cost") or None, "open_draft": results.get("open_draft") or None,
            "veterans_mode": veterans.get("mode"), "findings": []}


SELECTION_QUESTIONS = ["价格带里的竞品是什么格局？", "同类商品的差评里反复出现哪些问题？", "哪些问题还没被头部竞品讲透？"]
SELECTION_EXPERIMENT = ("从空白点和可切入的方向里挑一到两个，各做一版测试款上架；同一价格带、同一渠道，跑 4 周，"
                        "记录各版的访问、加购和差评里对应问题的占比。")


def build_selection(task: dict, results: dict, evidence) -> dict:
    """The selection brief (step 3): what the negative reviews keep saying, which directions are open, what had to be
    assumed or is missing, and what the next link of the chain receives. Every finding points at an evidence id the run
    registered; what is missing is said, not filled in (selection.gaps)."""
    from app import selection  # imported here: app.launch (needed below) sits beside this module's other users
    from app.launch import LISTING_MARKETS

    brief = task.get("selection") or {}
    listings, structure, demand, pains = (results.get(key) or {} for key in ("selection_listings", "selection_structure", "selection_demand", "selection_pains"))
    families = [row for row in pains.get("families") or [] if row.get("evidence_id") in evidence]
    for row in families:
        row["quotes"] = [quote for quote in row.get("quotes") or [] if quote.get("evidence_id") in evidence]
    opportunities = [row for row in results.get("selection_opportunities") or [] if row.get("evidence_id") in evidence]
    return {"goal": "selection", "decision": "选品调研", "questions": SELECTION_QUESTIONS, "question": task["question"],
            "market_name": task["market_name"], "subject": task["category_name"], "brief": brief,
            "scope": pains.get("scope_label") or "", "scope_rows": pains.get("negative") or 0, "findings": families,
            "opportunities": opportunities, "listings": listings or None, "structure": structure or None, "demand": demand or None, "pains": pains or None,
            "gaps": selection.gaps(brief, listings, structure, demand, pains), "handoff": selection.handoff(brief, opportunities, LISTING_MARKETS),
            "metric": "首批测试款的加购率", "experiment": SELECTION_EXPERIMENT, "veterans_mode": (results.get("veterans") or {}).get("mode"),
            "open_market": task.get("open_market"), "open_subject": task.get("open_subject")}


def build(task: dict, results: dict, evidence: dict, *, question_aspects: tuple[str, ...] = ()) -> dict | None:
    goal = task.get("research_goal")
    if goal == "selection" and task["scenario"] == "ecommerce":
        return build_selection(task, results, evidence)
    if goal == "qualification" and task["scenario"] == "foreign_trade":
        return build_qualification(task, results, evidence)
    if goal == "market_select" and task["scenario"] == "ecommerce":
        return build_compare(task, results, evidence)
    if task["scenario"] == "ecommerce" and (goal in ("pricing", "compliance") or task.get("open_market") or task.get("open_subject")):
        return build_open(task, results, evidence)
    if goal not in GOALS or task["scenario"] != "ecommerce":
        return None
    plan = GOALS[goal]
    insight = results.get("insight") or {}
    if (insight.get("market"), insight.get("category")) != (task["market"], task["category"]):
        insight = {}
    focus = results.get("audience_focus") or {}
    overview = insight.get("overview") or {}
    scope_rows = focus.get("matched") or overview.get("rows_consumer") or 0
    scoped = bool(focus.get("matched"))
    scope = focus["label"] if scoped else f"{task['market_name']} · {task['category_name']}品类"
    mismatch = results.get("mismatch") or {}
    if mismatch.get("overseas_market") not in (None, task["market"]):
        mismatch = {}
    comparison = {}
    for key, label in (("both_care", "两侧都常提到"), ("only_overseas", "目标市场相对更常提到"), ("only_domestic", "国内样本相对更常提到")):
        for row in mismatch.get(key) or []:
            comparison[row.get("aspect")] = {"label": label, "target": row.get("overseas_share"), "domestic": row.get("domestic_share"),
                                              "small_sample": row.get("low_sample", False),
                                              "evidence_id": row.get("cell_id") if row.get("cell_id") in evidence else None}

    aspects = {row["aspect"]: row for row in insight.get("aspects") or []}
    strategy = (results.get("content") or {}).get("strategy") or {}
    options = {}
    for row in [*(strategy.get("lead_with") or []), *(strategy.get("add_points") or [])]:
        aspect = row.get("aspect")
        cite = next((i for i in row.get("evidence") or [] if i in evidence and evidence[i].get("kind") in {"cell", "cluster", "praise"}), None)
        if aspect and cite:
            options.setdefault(aspect, cite)
    items = []
    if scoped:
        for row in focus.get("insights") or []:
            items.append({**row, "negative": row.get("low_star_reviews"), "denominator": row.get("rated_reviews"),
                          "negative_label": "1–2 星评论", "release_id": row["id"] if row["evidence_id"] in evidence else None})
    else:
        for row in aspects.values():
            quote = next(iter(row.get("examples") or []), {})
            label = row["label_zh"]
            items.append({"aspect": row["aspect"], "label": label, "mentions": row["mentions"],
                          "negative": row.get("neg"), "denominator": row.get("decisive_rows"), "negative_label": "负面评论",
                          "quote": quote.get("text"), "voice_id": quote.get("voice_id"), "url": quote.get("url"),
                          "action": f"在商品页解释与{label}有关、且可独立核实的商品信息。",
                          "question": f"是否有能在当地渠道展示的{label}说明、图片或实拍？", "release_id": options.get(row["aspect"])})
    for row in items:
        row["question_match"] = row["aspect"] in question_aspects
    items.sort(key=lambda row: (not row["question_match"],
                                -(row.get("negative") or 0) if goal == "friction" else -row["mentions"],
                                -row["mentions"], row["aspect"]))
    for row in items:
        row["comparison"] = comparison.get(row["aspect"])
        row["hypothesis"] = ({"positioning": f"把「{row['label']}」作为本地商品页候选卖点。",
                               "friction": f"在下单前补足「{row['label']}」相关信息，验证是否减少疑问。",
                               "distribution": f"围绕「{row['label']}」制作两种表达，在当地渠道分别验证。"})[goal]
    return {"goal": goal, "decision": plan["label"], "questions": plan["questions"], "question": task["question"],
            "scope": scope, "scope_rows": scope_rows, "scoped": scoped, "category_rows": overview.get("rows_consumer"),
            "scanned": focus.get("scanned") if scoped else (overview.get("sample") or {}).get("input_rows"),
            "source": focus.get("source_label") if scoped else "、".join((overview.get("analysis_sources") or {}).keys()),
            "date_range": overview.get("date_range"), "method": focus.get("method"), "findings": items[:6],
            "basis": mismatch.get("basis_label"), "domestic": (mismatch.get("domestic_source") or {}).get("label"),
            "metric": plan["metric"], "experiment": plan["experiment"], "product_research": results.get("product_research")}


def positioning_decision(study: dict, task: dict, store) -> dict:
    """Choose one testable finding using the same fact checks as the channel draft."""
    candidates = [row for row in study["findings"] if row.get("quote") and row.get("release_id")] if study["scoped"] else []
    focused = [row for row in study["findings"] if row["question_match"]]
    if focused:
        candidates = [row for row in candidates if row["question_match"]]
    if not candidates:
        product = study.get("product_research") or {}
        if product.get("findings"):
            return {"status": "web_hypothesis", "title": "从公开来源提出测试假设",
                    "next": "根据下面的来源核实商品信息，再选定要验证的卖点。"}
        if product.get("sources"):
            return {"status": "web_sources", "title": "找到相关商品来源，待核实买家反馈",
                    "next": "打开下方来源，核实是否包含与你的问题相关的当地买家体验。"}
        return {"status": "needs_evidence", "title": "先补当地同类买家证据",
                "next": "核对用途和价带相近的当地商品，优先补与研究问题相关的买家原话。品类材料可用作背景。"}

    scenario = store.scenarios["ecommerce"]
    market = task["market"]
    language = MARKETS.get(market, {}).get("language")
    platforms = (scenario.channels.get("markets") or {}).get(market, {}).get("platforms") or []
    facts = release.review_facts(task.get("product_facts") or "", scenario, store.claims_for("ecommerce"), market, language)
    usable = [fact for fact in facts if fact["status"] != "needs_review"]
    known = {}
    for fact in usable:
        for aspect in fact["aspects"]:
            known.setdefault(aspect, fact["text"])
    chosen = next((row for row in candidates if row["aspect"] in known), candidates[0])
    alternative = next((row for row in candidates if row["aspect"] != chosen["aspect"]), None)
    result = {"aspect": chosen["aspect"], "release_id": chosen["release_id"], "fact": known.get(chosen["aspect"]),
              "alternative": alternative["aspect"] if alternative else None}
    label = chosen["label"]
    if not result["fact"] or "identity" not in known:
        return {**result, "status": "needs_facts", "title": f"先核实「{label}」的商品资料",
                "next": chosen["question"] if not result["fact"] else "在已确认商品事实中添加「商品名称：…」。"}
    if "amazon_listing" not in platforms or language not in release.SOCIAL_COPY:
        return {**result, "status": "manual_test", "title": f"可手动验证「{label}」", "next": chosen["action"]}
    return {**result, "status": "ready_for_test", "title": f"建议先测「{label}」", "next": chosen["action"]}


def assess_positioning(study: dict, aspect: str, outcome: str) -> dict:
    """Turn the operator's observed outcome into the next decision for the same finding."""
    decision = study.get("recommendation") or {}
    finding = next((row for row in study.get("findings") or [] if row["aspect"] == aspect), None)
    if not finding or decision.get("aspect") != aspect or decision.get("status") not in {"ready_for_test", "manual_test"}:
        raise ValueError("请从本次调研已确认的测试卖点回填结果。")
    label = finding["label"]
    titles = {"pending": "继续收集", "mixed": "继续收集", "supported": "保留建议", "rejected": "调整建议"}
    actions = {
        "pending": f"完成「{label}」的单项测试，记录两组数据后再判断。",
        "mixed": f"暂保留原商品页。先核对「{label}」的两组流量和测试时段是否可比，再补齐访问和加购数据。",
        "supported": f"在本次站点、商品和测试条件下，暂时保留「{label}」作为优先卖点。",
        "rejected": f"先撤回「{label}」的前置改动。复核用户顾虑和商品事实，再选下一条可测试的卖点。",
    }
    return {"aspect": aspect, "outcome": outcome, "title": titles[outcome], "action": actions[outcome]}
