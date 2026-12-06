"""Understanding the task and planning the tool calls.

parse_task() turns a one-sentence request (plus any explicit fields) into scenario, market, subject, copy,
inquiry and question. It is rule-based on purpose: the agent must work with no model configured, and every
reading it makes is reported back ("从文本识别" / "默认值") so the user can see and correct it.

The scenario comes first: it decides which markets and subjects exist, what counts as a copy to rewrite, and
which end of the card comes from where.

deterministic_plan() is the plan used without an LLM, and the safety net with one: whatever the model
decides, the steps marked `required` here are run before the report is written.
"""
from __future__ import annotations

import re

from app.config import MARKETS
from app import selection
from app.landed_cost import read_numbers
from app.open_world import guess_subject, is_open_subject
from app.scenario import Scenario, load_scenarios

CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
QUOTED = re.compile(r"[「“\"『]([^」”\"』]{6,})[」”\"』]")
COPY_AFTER = re.compile(r"(?:文案|商品描述|商品标题|卖点|回复草稿|开发信|草稿)\s*[:：]\s*(.+)$", re.S)
FACTS_AFTER = re.compile(r"(?:产品事实|商品事实|产品信息|商品信息)\s*[:：]\s*([^。？?\n」”]+)")
QUESTION_HINT = re.compile(r"[？?]|怎么|如何|哪些|要不要|能不能|需不需要|注意什么|有什么坑")
# "日本、韩国、美国先做哪个": two or more markets and one of these words make it a choice between markets
SELECT_WORDS = re.compile(r"先做哪|先去哪|先进哪|先上哪|先打哪|选哪|哪个市场|哪个国家|哪个站|哪一个|对比|比较|还是|哪个更|优先做|优先进")


def _extend_noun(text: str, word: str) -> str:
    """The subject word with the noun that follows it in the sentence: 蓝牙 + 耳机 -> 蓝牙耳机, 蓝牙 + 音箱 -> 蓝牙音箱.
    jieba (MIT) segments; anything that is not a noun right after the word leaves it as it is."""
    try:
        import jieba.posseg
    except ImportError:
        return word
    start = text.find(word.lower())
    if start < 0:
        return word
    tokens = list(jieba.posseg.cut(text[start:start + 16]))
    joined = ""
    for index, token in enumerate(tokens):
        joined += token.word
        if len(joined) >= len(word):
            following = tokens[index + 1] if index + 1 < len(tokens) else None
            if joined == word.lower() and following and following.flag.startswith("n") and following.flag != "ns" and len(word + following.word) <= 10:
                return word + following.word
            return word
    return word


def _all_markets(text: str, scenario: Scenario) -> list[str]:
    """Every market the sentence names, in the order it names them."""
    hits = sorted((text.find(word), market) for market, words in scenario.market_words.items() for word in words if word and word in text)
    return list(dict.fromkeys(market for _, market in hits if scenario.accepts(market)))


def _first_hit(text: str, table: dict[str, tuple[str, ...]]) -> tuple[str | None, bool]:
    """The key whose word appears earliest in the text (lower-case both), and whether anything was found."""
    hits = [(text.find(word), key) for key, words in table.items() for word in words if word in text]
    return (min(hits)[1], True) if hits else (None, False)


def _scenario_id(payload: dict, text: str, scenarios: dict[str, Scenario]) -> tuple[str, str]:
    explicit = str(payload.get("scenario") or "").strip().lower()
    if explicit in scenarios:
        return explicit, "字段"
    hits = [(text.find(word), sid) for sid, scenario in scenarios.items() for word in scenario.trigger_words if word in text]
    if hits:  # the scenario whose word comes first; 卖货 has no trigger words because it is the default
        return min(hits)[1], "从文本识别"
    return "ecommerce", "默认值"


def parse_task(payload: dict) -> dict:
    scenarios = load_scenarios()
    text = str(payload.get("task") or "").strip()
    lowered = text.lower()
    readings: dict = {}

    scenario_id, readings["scenario"] = _scenario_id(payload, lowered, scenarios)
    scenario = scenarios[scenario_id]

    market = str(payload.get("market") or "").upper() or None
    readings["market"] = "字段" if market else None
    if not market:
        market, found = _first_hit(lowered, scenario.market_words)
        readings["market"] = "从文本识别" if found else "默认值"
    if not scenario.accepts(market):
        market = scenario.default_market
        readings["market"] = "默认值（给的市场不在这个场景里）" if readings["market"] == "字段" else "默认值"

    # several candidate markets: a choice between them (多市场选品对比),卖货 only
    candidates = [str(m).upper() for m in payload.get("markets") or [] if m]
    candidates = [m for m in dict.fromkeys(candidates) if scenario.accepts(m)]
    readings["candidate_markets"] = "字段" if candidates else None
    goal = payload.get("research_goal")
    if scenario.id == "ecommerce" and not candidates:
        named = _all_markets(lowered, scenario)
        if len(named) >= 2 and (goal == "market_select" or SELECT_WORDS.search(lowered)):
            candidates, readings["candidate_markets"] = named, "从文本识别"
    if scenario.id == "ecommerce" and len(candidates) >= 2 and goal in (None, "", "market_select"):
        goal = "market_select"
        if readings["market"] != "字段" or market not in candidates:
            market, readings["market"] = candidates[0], "候选市场的第一个"
    elif goal == "market_select":
        goal = None  # a choice needs two markets; with one it is an ordinary run
        readings["research_goal"] = "需要至少两个候选市场，按普通任务处理"

    # 选品调研: the sentence is a selection task, read by app/selection.py field by field (market, product, price band,
    # review category, focus), each reading reported the same way as the ones above
    brief = None
    if scenario.id == "ecommerce" and goal == "selection":
        brief = selection.parse_brief(text, scenario, payload.get("selection_edits") or None)
        market, readings["market"] = brief["market"], "选品任务卡"
        candidates, readings["candidate_markets"] = [], None

    # what the person says about this one product (it has / has not): the only source for claims about the item itself
    product_facts = str(payload.get("product_facts") or "").strip() or None
    readings["product_facts"] = "字段" if product_facts else None
    facts_match = FACTS_AFTER.search(text)
    text_rest = text
    if facts_match:
        # the facts run to the end of the sentence, except for trailing clauses that are the question
        clauses = re.split(r"(?<=[，,；;])", facts_match.group(1))
        while clauses and QUESTION_HINT.search(clauses[-1]):
            clauses.pop()
        said = "".join(clauses)
        text_rest = (text[:facts_match.start()] + text[facts_match.start(1) + len(said):]).strip()
        if not product_facts and said.strip(" ，,；;"):
            product_facts, readings["product_facts"] = said.strip(" ，,；;"), "从文本识别"
    if not product_facts:
        readings["product_facts"] = "未提供"

    # the copy to rewrite, and for 接单 the buyer's inquiry it answers
    product_text = str(payload.get("product_text") or "").strip() or None
    readings["product_text"] = "字段" if product_text else None
    inquiry = str(payload.get("inquiry") or "").strip() or None
    readings["inquiry"] = "字段" if inquiry else None
    blocks = [{"text": match.group(1).strip(), "foreign": not CJK.search(match.group(1))} for match in QUOTED.finditer(text_rest)]
    foreign = [block for block in blocks if block["foreign"]]
    chinese = [block for block in blocks if not block["foreign"]]
    inquiry_block = None
    if scenario.id == "foreign_trade" and not inquiry and foreign and (chinese or len(foreign) > 1 or "询盘" in text):
        inquiry_block = foreign[0]
        inquiry = inquiry_block["text"]  # an English quotation next to a Chinese one, to another English one, or to the word 询盘, is the buyer's
        readings["inquiry"] = "从文本识别"
    if not product_text:
        if scenario.id == "foreign_trade":
            rest = [block for block in blocks if block is not inquiry_block]
            pick = [block for block in rest if not block["foreign"]] or rest  # the reply draft is normally Chinese; an English one comes after the inquiry
        else:
            pick = blocks
        after = COPY_AFTER.search(text_rest)
        if pick:
            product_text, readings["product_text"] = pick[0]["text"], "从文本识别"
        elif after:
            product_text, readings["product_text"] = after.group(1).strip(), "从文本识别"
    if not readings["product_text"]:
        readings["product_text"] = "未提供"

    category = str(payload.get("category") or payload.get("subject") or "").strip() or None
    readings["category"] = "字段" if category else None
    if not category:
        haystack = " ".join(part for part in (lowered, (product_text or "").lower(), (inquiry or "").lower()))
        words = {code: tuple(word.lower() for word in subject.words) for code, subject in scenario.subjects.items()}
        category, found = _first_hit(haystack, words)
        readings["category"] = "从文本识别" if found else "默认值"
        if not found:
            # a product the table does not know ("在韩国卖宠物烘干箱"): kept as free text instead of becoming 美妆
            named = guess_subject(text_rest)
            if named:
                category, readings["category"] = named, "从文本识别（词典外商品）"
    subject = scenario.subject(category)
    # 其他品类 in an open market, or for a price or compliance question, says nothing a search can use: the product
    # itself names what to look for ("声波电动牙刷 IPX7 防水" -> 声波电动牙刷)
    if (subject.id in ("other", "all") and product_text and scenario.id == "ecommerce"
            and (scenario.is_open(market) or payload.get("research_goal") in ("pricing", "compliance"))):
        named = re.split(r"[\s,，、;；/|（(【\[]", product_text.strip())[0][:16]
        if len(named) >= 2:
            subject, readings["category"] = scenario.subject(named), "从商品识别"
    if brief is not None:  # the review category the brief chose (else the product's own name), so the review tools know where to look
        category = brief.get("subject") or brief.get("product") or "other"
        readings["category"] = "选品任务卡"
        subject = scenario.subject(category)

    # Attach the example's own data only when the task and product copy still match it.
    if not product_facts:
        example = next((item for item in scenario.examples if item.get("product_facts") and item["task"] == text
                        and item.get("product_text") == product_text and item.get("market") == market
                        and item.get("category") == subject.id), None)
        if example:
            product_facts = example["product_facts"]
            readings["product_facts"] = "示例资料"

    # the product itself, as narrow as the sentence names it ("蓝牙耳机", not the category 无线与数码配件): searches
    # across markets use it, so a page about earbuds is not lost for not saying "数码配件"
    product_name = None
    if subject.name and len(subject.words) and subject.id in scenario.subjects:
        haystack = " ".join(part for part in (text.lower(), (product_text or "").lower()))
        hits = sorted((haystack.find(word.lower()), -len(word), word) for word in subject.words if len(word) >= 2 and word.lower() in haystack)
        if hits and re.search(r"[一-鿿]", hits[0][2]):
            product_name = hits[0][2]
            # the copy's first phrase often names the product more narrowly ("蓝牙耳机 主动降噪" -> 蓝牙耳机, not 蓝牙)
            head = re.split(r"[\s,，、;；/|（(【\[]", (product_text or "").strip())[0]
            if product_name in head and 2 <= len(head) <= 10:
                product_name = head
            else:
                product_name = _extend_noun(haystack, product_name)
    if not product_name and subject.id not in scenario.subjects:
        product_name = subject.name
    if not product_name:
        named = guess_subject(text_rest)
        product_name = named if named and named != subject.name else None
    if brief is not None:
        product_name = brief.get("product")

    # what the person says it costs and weighs (落地成本)
    cost_inputs = read_numbers(text, product_facts, product_text)
    for key in ("unit_cost", "weight_kg"):
        try:
            if payload.get(key) not in (None, "") and float(payload[key]) > 0:
                cost_inputs[key] = float(payload[key])
        except (TypeError, ValueError):
            pass
    try:
        if payload.get("sell_price") not in (None, "") and float(payload["sell_price"]) > 0:
            from app.config import MARKET_CURRENCY
            cost_inputs["sell_price"] = {"value": float(payload["sell_price"]), "currency": MARKET_CURRENCY.get(market)}
    except (TypeError, ValueError):
        pass

    question = str(payload.get("question") or "").strip() or None
    readings["question"] = "字段" if question else None
    if not question and text:
        remainder = QUOTED.sub(" ", text_rest.replace(product_text or "\0", " "))
        sentences = [s.strip() for s in re.split(r"[。！!\n；;，,]", remainder) if len(s.strip()) >= 4]
        asked = [s for s in sentences if QUESTION_HINT.search(s)]
        question = asked[0] if asked else None
        readings["question"] = "从文本识别" if question else None
    if not question:
        question = scenario.default_question.format(**scenario.values(market, subject))
        readings["question"] = "默认问题"
    if brief is not None:
        named = brief.get("product") or brief.get("subject_name") or "这个类目"
        question = (f"{named}在{MARKETS[market]['name']}站{brief['price_text']}这个价格带，竞品是什么格局、差评里反复出现哪些问题、"
                    "哪些方向还没被竞品讲透？")
        readings["question"] = "选品任务"
    return {
        "task": text,
        "scenario": scenario.id,
        "scenario_name": scenario.name,
        "market": market,
        "market_name": MARKETS[market]["name"],
        "category": subject.id,
        "category_name": subject.name,
        "product_text": product_text,
        "inquiry": inquiry,
        "product_facts": product_facts,
        "question": question,
        "research_goal": goal,
        "selection": brief,
        "candidate_markets": candidates if goal == "market_select" else [],
        "candidate_names": [MARKETS[m]["name"] for m in candidates] if goal == "market_select" else [],
        "cost_inputs": cost_inputs,
        "product_name": product_name,
        "readings": readings,
        "has_reviews": not scenario.uses_web(market) and not (scenario.id == "ecommerce" and is_open_subject(subject.id, scenario)),
        "open_market": scenario.is_open(market),
        "open_subject": scenario.id == "ecommerce" and is_open_subject(subject.id, scenario),
        "labels": scenario.labels(market),
        "limitations": list(scenario.limitations),
    }


def deterministic_plan(task: dict) -> list[dict]:
    scenario_id, market, category = task["scenario"], task["market"], task["category"]
    labels = task["labels"]
    receiver, copy_label = labels["receiver"], labels["copy_label"]
    plan = []
    goal = task.get("research_goal")
    if goal == "market_select":
        return compare_plan(task)
    if goal == "selection":
        return selection_plan(task)
    if goal in ("pricing", "compliance") or task.get("open_market") or task.get("open_subject"):
        return open_plan(task)
    if scenario_id == "ecommerce" and goal == "positioning":
        args = {"market": market, "category": category}
        plan.append({"tool": "market_insight", "args": args, "why": "查找当地同类商品的买家评论", "required": True})
        if task["has_reviews"] and category != "other":
            plan.append({"tool": "mismatch_card", "args": {**args, "domestic_source": "auto"},
                         "why": "补充国内讨论，供核对差异", "required": False})
        # 知乎过来人: what sellers who already launched here say to check first; optional, so a missing secret only skips it.
        veteran_question = f"在{task['market_name']}站上新{task['category_name']}商品，{task['question']}国内卖家有哪些实操经验和踩过的坑？"
        plan.append({"tool": "ask_veterans", "args": {**args, "question": veteran_question},
                     "why": "问知乎过来人：上新前先核对什么", "required": False})
        return plan
    if task["has_reviews"]:
        plan.append({"tool": "market_insight", "args": {"market": market, "category": category}, "why": f"先听{receiver}：目标市场消费者在意什么、抱怨什么", "required": True})
        plan.append({"tool": "mismatch_card", "args": {"market": market, "category": category, "domestic_source": "auto"}, "why": "照镜子：和国内一端（优先知乎）对齐，找出卖点错位", "required": True})
    else:
        if scenario_id == "ecommerce":  # 越南：没有消费者评论，但卖家文案还能听
            plan.append({"tool": "market_insight", "args": {"market": market, "category": category}, "why": "这个市场没有消费者评论，先看当地卖家文案怎么写", "required": True})
        plan.append({"tool": "market_signals", "args": {"market": market, "category": category}, "why": f"这个场景没有评论库，用全网搜索取{receiver}一侧的当地语言内容", "required": True})
        plan.append({"tool": "mismatch_card", "args": {"market": market, "category": category}, "why": f"照镜子：{receiver}一侧（全网搜索）对齐发信方一侧（知乎）", "required": True})
        if task.get("inquiry"):
            plan.append({"tool": "inquiry_gap", "args": {"inquiry": task["inquiry"], "text": task.get("product_text")}, "why": "询盘解析：采购商问到了哪些方面，回复草稿答了哪些", "required": True})
    if task.get("product_text"):
        plan += [
            {"tool": "claim_check", "args": {"text": task["product_text"], "market": market}, "why": f"{copy_label}里有没有宣称风险", "required": True},
            {"tool": "culture_norms", "args": {"text": task["product_text"], "market": market}, "why": f"{copy_label}触及的主题在目标市场有哪些文化规范", "required": False},
            {"tool": "localize_copy", "args": {"market": market, "category": category, "product_text": task["product_text"], **({"product_facts": task["product_facts"]} if task.get("product_facts") else {})},
             "why": "按错位卡改写：前置、补上、收起、回应痛点" + ("；关于这件商品本身只用用户给的产品事实" if task.get("product_facts") else ""), "required": True},
        ]
    # the person's own question may ask for more than the card: a price band, or what to certify before listing
    if COMPLIANCE_WORDS.search(task["question"] or "") and scenario_id == "ecommerce":
        plan.append({"tool": "compliance_checklist", "args": {"market": market, "category": category}, "why": "问题问到认证与合规：列上架前要查的认证与法规", "required": False})
    if PRICE_WORDS.search(task["question"] or "") and scenario_id == "ecommerce":
        plan.append({"tool": "price_scan", "args": {"market": market, "category": category}, "why": "问题问到价格：读当地标价区间", "required": False})
    if scenario_id == "ecommerce" and (COST_WORDS.search(task["question"] or "") or (task.get("cost_inputs") or {}).get("unit_cost")):
        plan.append({"tool": "landed_cost", "args": {"market": market, "category": category}, "why": "算一算税、佣金、运费和关税之后还剩多少", "required": False})
    plan.append({"tool": "ask_veterans", "args": {"question": task["question"], "market": market, "category": category}, "why": "问过来人：知乎上做过这个市场的人怎么说", "required": True})
    plan.append({"tool": "distribution_plan", "args": {"market": market, "category": category}, "why": "发到哪、怎么发、发布前查什么", "required": False})
    return plan


PRICE_WORDS = re.compile(r"价格|定价|售价|价位|价格带|卖多少钱|多少钱|price|pricing")
COST_WORDS = re.compile(r"利润|毛利|成本|关税|运费|佣金|赚不赚|能赚|会亏|到手|落地价|margin|landed", re.I)
COMPLIANCE_WORDS = re.compile(r"认证|合规|准入|法规|资质|备案|注册|标签|标志|ce\b|fcc|pse|kc\b|ukca|mocra|gpsr", re.I)


def selection_plan(task: dict) -> list[dict]:
    """Step 2 of 选品调研: the listing snapshot first (the other tools count what it found), then search demand, the
    negative reviews (which also carry step 3's hypotheses), and the veterans on the category. Rules and tables only."""
    brief = task.get("selection") or {}
    args = {"market": task["market"], "product": brief.get("product") or task["category"], "category": task["category"], "band": brief.get("price_text")}
    named = brief.get("product") or brief.get("subject_name") or task["category_name"]
    question = f"{task['market_name']}站卖{named}，{brief.get('price_text') or '不限价格'}这个价格带好做吗？选品和避坑的经验有哪些？"
    return [
        {"tool": "competitor_listings", "args": args, "why": "第二步·取数：从商品表快照里筛出价格带内的竞品", "required": True},
        {"tool": "market_structure", "args": args, "why": "第二步·算结构：竞品数量、价格分布、评分、集中度、新上架", "required": True},
        {"tool": "search_demand", "args": args, "why": "第二步·看需求：必应联想词和竞品标题里的高频词", "required": True},
        {"tool": "review_pain_points", "args": args, "why": "第二步·读差评：同类商品差评里反复出现的问题，并据此提出差异化机会假设", "required": True},
        {"tool": "ask_veterans", "args": {"market": task["market"], "category": task["category"], "question": question},
         "why": "问知乎过来人：这个类目的选品与避坑经验", "required": False},
    ]


def open_plan(task: dict) -> list[dict]:
    """The plan for what has no corpus or card behind it: an open market, a free-text product, or a pricing or
    compliance question. Searched evidence first, rules next, Zhihu veterans last; nothing here needs a model."""
    market, category, goal = task["market"], task["category"], task.get("research_goal")
    args = {"market": market, "category": category}
    question = task["question"]
    plan = []
    if goal == "pricing":
        if task["has_reviews"]:
            plan.append({"tool": "market_insight", "args": args, "why": "评论里有多少人提到价格、其中多少是抱怨", "required": False})
        plan.append({"tool": "price_scan", "args": args, "why": "从网页读当地标价：零售与批发分开，给区间", "required": True})
        plan.append({"tool": "landed_cost", "args": args, "why": "按标价倒推：税、佣金、运费、关税之后的毛利与盈亏平衡价", "required": False})
        plan.append({"tool": "ask_veterans", "args": {**args, "question": f"{task['market_name']}卖{task['category_name']}怎么定价？{question}"},
                     "why": "问知乎过来人：定价、促销和利润怎么算", "required": False})
        return plan
    if goal == "compliance":
        plan.append({"tool": "compliance_checklist", "args": args, "why": "按市场和品类列上架前要查的认证与法规", "required": True})
        if task["open_market"] or task["open_subject"]:
            plan.append({"tool": "open_research", "args": {**args, "angle": "compliance", "question": question},
                         "why": "现查这个市场和商品的准入讨论", "required": False})
        plan.append({"tool": "ask_veterans", "args": {**args, "question": f"{task['market_name']}上架{task['category_name']}要办哪些认证？{question}"},
                     "why": "问知乎过来人：认证怎么办、踩过哪些坑", "required": False})
        return plan
    # an open market or a free-text product, whatever the goal
    plan.append({"tool": "open_research", "args": {**args, "question": question, "angle": "consumer"},
                 "why": "没有评论库可读：用全网搜索现查这个市场和商品，按页面语言分清是谁在说", "required": True})
    costs = (task.get("cost_inputs") or {}).get("unit_cost") or COST_WORDS.search(question or "")
    if PRICE_WORDS.search(question or "") or task.get("research_goal") or costs:
        plan.append({"tool": "price_scan", "args": args, "why": "顺带读一遍当地标价", "required": False})
    if costs:
        plan.append({"tool": "landed_cost", "args": args, "why": "按标价算税、佣金、运费、关税之后的毛利", "required": False})
    plan.append({"tool": "compliance_checklist", "args": args, "why": "上架前要查的认证与法规", "required": False})
    if task.get("product_text"):
        plan.append({"tool": "claim_check", "args": {"text": task["product_text"], "market": market}, "why": "文案里有没有宣称风险", "required": True})
        plan.append({"tool": "culture_norms", "args": {"text": task["product_text"], "market": market}, "why": "文案触及的主题在目标市场有哪些文化规范", "required": False})
        if task.get("scenario") == "ecommerce":
            plan.append({"tool": "open_draft", "args": args, "why": "没有错位卡：只用产品事实和现查到的页面写目标语言稿，对不上的行标待核", "required": False})
    plan.append({"tool": "ask_veterans", "args": {**args, "question": question}, "why": "问过来人：知乎上做过这个市场的人怎么说", "required": True})
    return plan


def compare_plan(task: dict) -> list[dict]:
    """Which market first: the same evidence for every candidate, then the veterans on the choice itself."""
    names = "、".join(task["candidate_names"])
    plan = [{"tool": "market_compare", "args": {"markets": task["candidate_markets"], "category": task["category"]},
             "why": f"同一件商品放进 {names}，用同一套方法取证、按维度打分排序", "required": True}]
    plan.append({"tool": "ask_veterans", "args": {"market": task["market"], "category": task["category"],
                                                  "question": f"{task.get('product_name') or task['category_name']}出海，{names}先做哪个市场？各自的坑是什么？"},
                 "why": "问知乎过来人：几个市场怎么选、各有什么坑", "required": False})
    return plan


def planner_system(scenario: Scenario) -> str:
    """The planner's instructions, one variant per scenario: which end of the card comes from where, what not to
    call when Zhihu is not configured, and the one tool that is specific to the scenario (询盘解析 for 接单)."""
    receiver = scenario.receiver_template.replace("{market}", "目标市场")
    reviews_everywhere = scenario.id == "ecommerce"
    rules = ["第一步调用 market_insight，目标市场有评论库时接着调用 mismatch_card" if reviews_everywhere else
             "第一步调用 market_signals：这个场景没有评论库，收信方一侧由它用全网搜索取得，然后调用 mismatch_card（没有 market_insight 这个工具）"]
    if reviews_everywhere:
        rules.append("越南等没有评论库的市场，调用 market_signals 补当地语言的实时内容，再调用 mismatch_card")
    if scenario.id == "foreign_trade":
        rules.append("用户给了采购商询盘时，调用 inquiry_gap 看采购商问到了什么、回复草稿答了什么")
    rules += [
        f"用户给了{scenario.copy_label}时，调用 claim_check、culture_norms，然后调用 localize_copy；任务信息里有 product_facts 时原样传给 localize_copy",
        "调用 ask_veterans 回答用户的实操问题；问题要具体，可以根据前面工具的发现改写得更聚焦（例如针对最大的痛点）",
    ]
    rules.append("任务信息里 zhihu_configured 为 false 时，知乎接口不可用：不要调用 ask_veterans 和 market_signals，它们只会被跳过"
                 + ("；mismatch_card 仍可调用，国内一端会回落到中文亚马逊评论" if reviews_everywhere else "，mismatch_card 也不要调用，它的两端都建不起来")
                 + "。直接做不依赖知乎的步骤")
    rules += [
        "任务信息里 open_market 或 open_subject 为 true 时（没有评论库的市场，或词典外的商品）：不要调用 market_insight、mismatch_card、market_signals、localize_copy，"
        "第一步调用 open_research，再按问题调用 price_scan、compliance_checklist 和 ask_veterans",
        "用户问到定价、售价、价格带时调用 price_scan；问到认证、准入、合规、法规时调用 compliance_checklist；问到利润、毛利、成本、关税、运费时调用 landed_cost（有 price_scan 时放在它之后）",
        "开放市场或词典外商品、又给了文案时，open_research 之后调用 open_draft 出目标语言稿",
        "前面的工具发现了一个突出的方面（例如错位卡里只有收信方在意、差距最大的一项）时，调用 ask_veterans 并把这个方面填进 focus",
        "同一个工具同样的参数只调用一次。总调用次数不超过 8 次",
        "证据够了就停止调用工具，用一两句话说明你为什么这样规划、下一步报告应该突出什么",
    ]
    return (
        f"你是「Ocean go」智能体的规划器，服务{scenario.reader}，当前场景是{scenario.name}（{scenario.sender}面对{receiver}）。"
        "你的工作是决定调用哪些工具、以什么参数调用，收集足够证据。你不写最终报告，报告由另一个步骤根据工具结果撰写。\n\n规则：\n"
        + "\n".join(f"{index}. {rule}" for index, rule in enumerate(rules, 1))
    )


__all__ = ["COMPLIANCE_WORDS", "COST_WORDS", "PRICE_WORDS", "compare_plan", "deterministic_plan", "open_plan", "parse_task", "planner_system",
           "selection_plan"]
