"""Rewriting a draft on the user's say-so, without running the whole agent again.

The first draft comes out of the agent's run. What follows is between the person and the model: "lead with the
scent", "my product has no card slots", "this bullet does not apply to my product". revise() gives the model the same
context the first draft had (the evidence, the strategy, the claim rules, the wording notes, the culture notes),
taken from content.generate() with the model switched off, and lets the same validator decide whether the rewrite
stands. So a rewrite can never cite something the run did not establish.

localize() is the smaller tool for a run that could not write a draft at all because nothing about the receiver side
could be established. It changes the language and the sayings of the user's own copy and nothing else. The model has
to point every sentence back at the words of the source it came from, and those pointers are checked: a sentence
whose origin is not in the source is an addition, shown next to the original and marked for the person to decide on;
clauses of the source that no sentence came from are listed too. Since 2026-12-01 the copy step of the agent calls it
by itself when a model is configured and no card could be built (before, it was only a button on the result page);
the button stays for runs that had the model switched off. Either way its output is labelled as not supported by
evidence about the receiver, and the report only says that it was done, never quotes it as a finding.
"""
from __future__ import annotations

import json
import re
import time

from app import content
from app.config import MARKETS
from app.llm import LLMClient, LLMError
from app.preflight import GENERIC_SUBJECT, NUMBER, _normal, _value, numbers_in

REVISION_RULES = """这次不是从头写，而是在用户已有的稿子上改。在原有规则之外再守四条：
1. 以用户的意见为准：意见让改的，照改；意见没有提到的句子保持原样，除非它违反其他规则。
2. 「产品事实」是关于这一件商品（或这一项服务）唯一可信的描述。稿子里关于它本身的说法只能来自产品事实和原文案；产品事实写明没有的，不能写。
3. 「不适用的证据」里的编号一个都不能再用，依赖它们的要点要删掉，或换成有其他证据支撑的说法。
4. 输出格式不变，仍然只输出一个 JSON 对象。"""

LOCALIZE_SYSTEM = """你是{language}的本地化编辑，服务{reader}。把用户给的文案逐句改写成{language}。
只做两件事：换成{language}和当地日常的说法；按「用语提示」改掉有问题的说法。
不做的事：不增加原文没有的事实、数字、承诺和卖点；不删原文的事实。
每一个内容字段都写成句子对照的数组，每一项是 {{"from": 原文里的那一句（照抄，一个字不改）, "to": 改写成{language}后的那一句}}。原文里的每一句都要出现在某一处 from 里，顺序照原文。
标题把原文的意思连成一句；要点（bullets）是原文的各个短句各成一条，每条的 from 指向那一句，原文只有一句时写空数组；正文把原文各句连成一段。不要为了凑条数补内容，也不要在同一处重复同一句。
只输出一个 JSON 对象：{shape}
"to" 全部用{language}书写，"from" 照抄原文。"""

# [对照] is an array of {"from", "to"} pairs. The model is asked to point every sentence back at the source so that
# additions can be told from rewordings by looking the `from` up, instead of trusting a mark the model gives itself.
LOCALIZE_SHAPES = {
    "listing": '{"title": [对照], "bullets": [对照], "description": [对照], "hashtags": [三到六个字符串]}',
    "reply": '{"subject": [对照], "greeting": [对照], "body": [对照]}',
    "post": '{"title": [对照], "bullets": [对照], "body": [对照], "hashtags": [三到八个字符串]}',
}
CLAUSE = re.compile(r"[^，。；！？、,!?;\n]+")
STRATEGY_KEYS = ("lead_with", "add_points", "de_emphasize", "address_pain_points", "copy_touches_complained_aspects", "must_answer")


def _candidate_text(draft: dict) -> str:
    return " ".join(str(part) for key, value in draft.items() if key not in content.META_FIELDS for part in (value if isinstance(value, list) else [value]))


def _compact(evidence: dict) -> dict:
    return {key: {"kind": value["kind"], "label": value["label"], "terms": value["terms"], "quotes": [q["text"] for q in value["quotes"][:2]]} for key, value in evidence.items()}


def _without(strategy: dict, exclude: set[str]) -> dict:
    """The strategy minus every item that rested only on evidence the person marked as not applying."""
    kept = dict(strategy)
    for key in STRATEGY_KEYS:
        rows = []
        for item in strategy.get(key) or []:
            evidence = [e for e in (item.get("evidence") or []) if e not in exclude]
            if (item.get("evidence") and not evidence) or item.get("insight_id") in exclude:
                continue
            rows.append({**item, "evidence": evidence} if item.get("evidence") else item)
        kept[key] = rows
    return kept


def _squash(text: str | None) -> str:
    """A text for matching: spaces and citation brackets off, full-width digits and letters in ASCII."""
    return _normal(text).replace(" ", "").replace("\u3000", "").strip()


LIST_FIELDS = {"listing": {"bullets"}, "reply": {"body"}, "post": {"bullets"}}  # the fields an artifact keeps as lists; the others are joined into one string


def _align(candidate: dict, source: str, list_fields: set[str] = frozenset()) -> tuple[dict, dict, list[dict], list[str]]:
    """The clean draft in the artifact's own shape, the sentence-by-sentence alignment, the additions and the omissions.
    A pair is "kept" when its `from` really stands in the source; otherwise it is an addition. Additions are marked,
    never dropped: the person sees each one next to the original and decides. Clauses of the source that no pair
    points at are omissions, listed for the same reason."""
    clean: dict = {"hashtags": candidate.get("hashtags") or []}
    marks: dict = {}
    covered: list[str] = []
    added: list[dict] = []
    for key, value in candidate.items():
        if key in ("hashtags", "cites", "notes"):
            continue
        pairs = []
        for item in (value if isinstance(value, list) else [value]):
            if isinstance(item, dict) and str(item.get("to") or "").strip():
                pairs.append({"from": str(item.get("from") or "").strip(), "to": str(item["to"]).strip()})
            elif isinstance(item, str) and item.strip():
                pairs.append({"from": "", "to": item.strip()})  # a bare sentence: the model did not say where it came from
        for pair in pairs:
            pair["mark"] = "kept" if pair["from"] and _squash(pair["from"]) in _squash(source) else "added"
            covered.append(_squash(pair["from"])) if pair["mark"] == "kept" else added.append(pair)
        tos = [pair["to"] for pair in pairs]
        if key in list_fields:
            clean[key] = tos
        else:  # sentences of one string field run together in Chinese, with spaces between them otherwise
            cjk = any("\u3400" <= ch <= "\u9fff" for to in tos for ch in to)
            clean[key] = ("" if cjk else " ").join(tos)
        marks[key] = pairs
    joined = "\n".join(covered)
    omitted = [clause.strip() for clause in CLAUSE.findall(source) if _squash(clause) and _squash(clause) not in joined]
    return clean, marks, added, omitted


def _language_name(language: str | None) -> str:
    return content.LANGUAGE_NAMES.get(language, language or "目标语言")


class _Context:
    """What the first draft was written from, rebuilt without a model call."""

    def __init__(self, store, market: str, category: str, product_text: str, scenario_id: str, inquiry: str | None):
        self.store = store
        self.scenario = store.scenario(scenario_id)
        self.market = market.upper()
        self.product_text = product_text
        self.result = content.generate(store, self.market, category, product_text, use_llm=False, scenario_id=scenario_id, inquiry=inquiry)
        self.language = content.output_language(self.scenario, self.market)
        self.fields = content.ARTIFACTS[self.scenario.artifact]["fields"]
        self.claims = store.claims_for(scenario_id)
        self.wording = self.scenario.raw.get("output_wording") or ()
        self.japanese = store.japanese_vocabulary() if self.language == "ja" else None
        self.has_card = bool(self.result["strategy"].get("add_points") or self.result["strategy"].get("de_emphasize")) or any(key.startswith("MM-") for key in self.result["evidence"])

    def head(self) -> list[str]:
        return [f"目标市场：{MARKETS.get(self.market, {}).get('name', self.market)}（{self.scenario.receiver_label(self.market)}）",
                f"{self.scenario.subject_label}：{self.scenario.subject(self.result['category']).name}",
                f"指定语言：{_language_name(self.language)}"]

    def inquiry_blocks(self) -> list[str]:
        gap, strategy = self.result.get("inquiry_gap") or {}, self.result["strategy"]
        blocks = []
        if self.result.get("inquiry"):
            blocks.append(f"【采购商询盘原文】\n{self.result['inquiry']}")
        blocks.append("【必须回应（询盘问到、草稿没答的方面）】" + ("、".join(f"{i['label_zh']}[{i['evidence'][0]}]" for i in strategy.get("must_answer") or []) or "无"))
        blocks.append("【必须写进回复的要素（询盘里写明的）】" + ("、".join(f"{i['label']} {i['value']}[{i['id']}]" for i in strategy.get("open_requirements") or []) or "无"))
        if strategy.get("ask_back"):
            blocks.append("【回信时要问清的事（询盘里没有说、报价前要确认的，稿子里要问到）】\n" + "\n".join(f"- [{q['id']}] {q['label']}：{q['ask_en']}" for q in strategy["ask_back"]))
        return blocks


# ------------------------------------------------------------------ revise
def revise(store, market: str, category: str, product_text: str, draft: dict, instruction: str = "", facts: str = "", exclude=(),
           scenario_id: str = "ecommerce", inquiry: str | None = None, llm=None) -> dict:
    started = time.time()
    llm = llm or LLMClient(store.settings)
    exclude = sorted({str(item) for item in exclude or ()})
    if not getattr(llm, "configured", False):
        return {"ok": False, "error": "大模型未配置：按意见改写需要模型。配置方法见 README。", "draft": None}
    if not (instruction.strip() or facts.strip() or exclude):
        return {"ok": False, "error": "写一句意见、填几条产品事实，或者至少把一条要点标成不适用。", "draft": None}
    context = _Context(store, market, category, product_text, scenario_id, inquiry)
    result, strategy = context.result, _without(context.result["strategy"], set(exclude))
    evidence = {key: value for key, value in result["evidence"].items() if key not in exclude}
    if not evidence:
        return {"ok": False, "error": "这次运行没有建立任何可引用的证据，按意见改写没有依据。可以试「只做语言和用语本地化」。", "draft": None}
    current = {key: value for key, value in draft.items() if key not in ("notes", "alignment")}
    shown = {key: value for key, value in strategy.items() if key != "aspects_in_copy"}
    source = " ".join([product_text, facts, instruction, *(item["label_zh"] for key in ("lead_with", "add_points", "de_emphasize") for item in strategy.get(key) or [])])

    blocks = [*context.head(), f"【{context.scenario.sender_side_label}{context.scenario.copy_label}】\n{product_text}", "【当前稿子】\n" + json.dumps(current, ensure_ascii=False, indent=1)]
    if instruction.strip():
        blocks.append(f"【用户的意见】\n{instruction.strip()}")
    if facts.strip():
        blocks.append(f"【产品事实（用户提供的，只说这一件商品）】\n{facts.strip()}")
    if exclude:
        blocks.append(f"【不适用的证据（不要再引用）】{'、'.join(exclude)}")
    if context.result.get("inquiry"):
        blocks += context.inquiry_blocks()
    if context.has_card:
        blocks.append("【内容策略（由证据得出，已去掉不适用的部分）】\n" + json.dumps(shown, ensure_ascii=False, indent=1))
        blocks.append("【改写范围】按内容策略：前置、补上、收起、回应痛点。每条因为策略而写的要点，句末引用支撑它的证据编号。策略里的维度名称是中文标签，只用来理解意思。")
    else:
        blocks.append("【改写范围】本次没有错位卡，收信方一侧没有建起来。所以不补新卖点，不推断对方在意什么。只做两件事：按【需要回避的表述】和【用语提示】改掉有问题的说法；其余内容沿用原文案已有的事实，可以润色语言。因为某条规则或提示而改动的句子，句末引用那条编号。")
    norms = result["culture"].get("norms") or []
    blocks += [
        f"【证据】每条有编号、主题词和代表原话\n{json.dumps(_compact(evidence), ensure_ascii=False, indent=1)}",
        "【需要回避的表述】" + ("、".join(f["match"] for f in result["claim_flags"]) or "无"),
        "【文化提示（目标市场的常见期望，不是规则）】\n" + ("\n".join(f"- {n['norm']}（{n['norm_id']}）" for n in norms) if norms else "未发现与文案相关的规范"),
        "【引用规矩】方括号里只能写上面【证据】一节出现的编号。内容策略里的方面代码不是证据编号，不得写进方括号。",
    ]
    if result.get("copy_notes"):
        blocks.append("【用语提示（经验提示，是否要改由人判断）】\n" + "\n".join(f"- 「{n['match']}」{n['title']}：{n['note']}" for n in result["copy_notes"]))
    if context.language == "ja":
        blocks.append("【日语的写法】中文原文里的词不要原样搬进日文：意思是那个意思，用词要用日语的说法。")
    user = "\n\n".join(blocks)
    system = content.system_prompt(context.scenario) + "\n\n" + REVISION_RULES

    def check(candidate: dict) -> dict:
        validation = content.validate_draft(candidate, evidence, context.language, context.claims, context.market, context.fields, context.wording, context.japanese, source)
        used = sorted(set(content.CITATION.findall(_candidate_text(candidate))) & set(exclude))
        if used:
            validation["problems"].append(f"还引用了被标为不适用的证据：{'、'.join(used)}")
        unasked = content.unasked_questions(candidate, strategy.get("ask_back") or [])  # a rewrite still has to ask what the inquiry left out
        if unasked:
            validation["problems"].append("没有问到询盘里没有说的事：" + "、".join(f"{q['id']} {q['label']}" for q in unasked))
        validation["ok"] = not validation["problems"]
        return validation

    try:
        candidate = llm.chat_json(system, user, max_tokens=2500)
        validation = check(candidate)
        validation["attempts"] = 1
        if not validation["ok"]:
            feedback = "\n\n上一版没有通过校验，问题如下，请改正后重写全文：\n- " + "\n- ".join(validation["problems"])
            candidate = llm.chat_json(system, user + feedback, max_tokens=2500)
            validation = check(candidate)
            validation["attempts"] = 2
    except LLMError as error:
        return {"ok": False, "error": f"模型调用失败：{error}", "draft": None}
    return {"ok": bool(validation["ok"]), "draft": candidate if validation["ok"] else None, "validation": validation, "excluded": exclude,
            "seconds": round(time.time() - started, 2)}


# ------------------------------------------------------------------ the next letter
FOLLOWUP_SYSTEM = """你是外贸函电助手，服务{reader}。上一封回复发出后，现在要写下一封英文邮件：{label}（{when}）。
规则：
1. 只做这个场景该做的事，见【场景规则】。
2. 事实只能来自【证据】和【上一封回复】里已经写过的话。报价、数量档位、交期、认证、付款、售后这类承诺一个都不许替业务员写；要提到就写 to be confirmed，或改成一句提问。
3. 每个有事实内容的句子句末用方括号标注支撑它的编号（证据编号、INQ-Rn 或 INQ-Qn）。没有依据的句子不要写。
4. 正文不超过 {max_words} 个词；问句正好 {questions} 个，而且要对方回一个词或一个数字就能答。
5. 称呼沿用上一封。不要万能称呼，不要流水账自我介绍，不要空泛的结尾。
只输出一个 JSON 对象：{{"subject": 英文邮件主题（写具体的事：要确认的参数、可能的时间风险）, "greeting": 称呼一行, "body": [两到三段字符串], "cites": [用到的证据编号], "notes": 字符串}}。"""
WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def followup(store, market: str, category: str, product_text: str, draft: dict, kind: str, scenario_id: str = "foreign_trade", inquiry: str | None = None,
             facts: str = "", exclude=(), llm=None) -> dict:
    """The next letter after a reply: no answer after the quote, "too expensive", nothing after the sample.
    Since 2026-12-02. The rules of each case come from what Zhihu's exporters say works (the scenario file's
    `followups` table, sources in docs/痛点验证_20261202.md): never a bare "did you get my email", a reason to
    write, one question the buyer answers in a word, and no promise the person has not made. The programme
    counts the words and the questions and runs the same citation and claim checks as the first draft."""
    started = time.time()
    scenario = store.scenario(scenario_id)
    kinds = {str(item["id"]): item for item in scenario.raw.get("followups") or []}
    if kind not in kinds:
        return {"ok": False, "error": f"没有「{kind}」这种下一封信。可选：{'、'.join(k['label'] for k in kinds.values())}。", "draft": None}
    case = kinds[kind]
    llm = llm or LLMClient(store.settings)
    if not getattr(llm, "configured", False):
        return {"ok": False, "error": "大模型未配置：写下一封信需要模型。配置方法见 README。", "draft": None}
    context = _Context(store, market, category, product_text, scenario_id, inquiry)
    result = context.result
    evidence = {key: value for key, value in result["evidence"].items() if key not in set(exclude or ())}
    previous = {key: value for key, value in (draft or {}).items() if key not in ("notes", "alignment")}
    previous_text = _candidate_text(previous)
    max_words, questions = int(case.get("max_words") or 120), int(case.get("questions") or 1)
    blocks = [*context.head(), f"【{scenario.sender_side_label}{scenario.copy_label}】\n{product_text}", "【上一封回复（已经发给对方的）】\n" + json.dumps(previous, ensure_ascii=False, indent=1)]
    if inquiry:
        blocks.append(f"【采购商询盘原文】\n{inquiry}")
    if facts.strip():
        blocks.append(f"【产品事实（用户提供的，只说这一件商品）】\n{facts.strip()}")
    blocks.append(f"【场景】{case['label']}：{case.get('when') or ''}\n【场景规则】\n" + "\n".join(f"{number}. {rule}" for number, rule in enumerate(case.get("rules") or [], 1)))
    if context.has_card:
        blocks.append("【内容策略（由证据得出）】\n" + json.dumps({k: v for k, v in result["strategy"].items() if k != "aspects_in_copy"}, ensure_ascii=False, indent=1))
    blocks += [
        f"【证据】每条有编号、主题词和代表原话\n{json.dumps(_compact(evidence), ensure_ascii=False, indent=1)}",
        "【需要回避的表述】" + ("、".join(f["match"] for f in result["claim_flags"]) or "无"),
        "【引用规矩】方括号里只能写上面【证据】一节出现的编号。",
    ]
    system = FOLLOWUP_SYSTEM.format(reader=scenario.reader, label=case["label"], when=case.get("when") or "", max_words=max_words, questions=questions)
    source = " ".join([product_text, facts, previous_text])
    cliches = list((scenario.raw.get("cliches") or {}).get("en") or [])

    def check(candidate: dict) -> dict:
        problems = [f"缺少字段 {field}" for field in context.fields if field not in candidate]
        if problems:
            return {"ok": False, "problems": problems}
        text = _candidate_text(candidate)
        validation = content.validate_draft(candidate, evidence, context.language, context.claims, context.market, context.fields, (), context.japanese, source)
        problems = list(validation["problems"])
        words = len(WORD.findall(" ".join(str(part) for part in candidate.get("body") or [])))
        if words > max_words:
            problems.append(f"正文 {words} 个词，超过 {max_words} 个词的上限")
        asked = " ".join(str(part) for part in candidate.get("body") or []).count("?")
        if asked != questions:
            problems.append(f"问句有 {asked} 个，这个场景只要 {questions} 个")
        for item in cliches:  # the next letter is where "Did you get my email" shows up
            if re.search(str(item["find"]), text, re.IGNORECASE):
                problems.append(f"套话「{item['find']}」：{item.get('why') or ''}")
        if GENERIC_SUBJECT.match(str(candidate.get("subject") or "")):
            problems.append("主题太空：不写 Follow up、Any update，写要确认的参数或可能的时间风险")
        if content.CITATION.sub("", text).count("to be confirmed") > 2:
            problems.append("to be confirmed 出现太多：没有依据的内容不要写，改成一句提问")
        return {"ok": not problems, "problems": problems, "cited": validation.get("cited", []), "words": words, "questions": asked}

    try:
        candidate = llm.chat_json(system, "\n\n".join(blocks), max_tokens=2000)
        validation = check(candidate)
        validation["attempts"] = 1
        if not validation["ok"]:
            feedback = "\n\n上一版没有通过检查，问题如下，请改正后重写全文：\n- " + "\n- ".join(validation["problems"])
            candidate = llm.chat_json(system, "\n\n".join(blocks) + feedback, max_tokens=2000)
            validation = check(candidate)
            validation["attempts"] = 2
    except LLMError as error:
        return {"ok": False, "error": f"模型调用失败：{error}", "draft": None}
    return {"ok": bool(validation["ok"]), "draft": candidate if validation["ok"] else None, "validation": validation, "kind": kind, "label": case["label"],
            "when": case.get("when") or "", "seconds": round(time.time() - started, 2)}


# ------------------------------------------------------------------ localize
def localize(store, market: str, category: str, product_text: str, scenario_id: str = "ecommerce", inquiry: str | None = None, llm=None) -> dict:
    started = time.time()
    llm = llm or LLMClient(store.settings)
    if not getattr(llm, "configured", False):
        return {"ok": False, "error": "大模型未配置：本地化需要模型。配置方法见 README。", "draft": None}
    context = _Context(store, market, category, product_text, scenario_id, inquiry)
    language = context.language
    source = " ".join([product_text, inquiry or ""])
    wanted = [field for field in context.fields if field != "cites"]  # nothing about the receiver is claimed, so there is nothing to cite
    blocks = [*context.head(), f"【{context.scenario.sender_side_label}{context.scenario.copy_label}】\n{product_text}"]
    if context.result.get("copy_notes"):
        blocks.append("【用语提示（经验提示）】\n" + "\n".join(f"- 「{n['match']}」{n['title']}：{n['note']}" for n in context.result["copy_notes"]))
    if context.wording:
        blocks.append("【当地的讲法】" + "；".join(f"不说「{w['term']}」，多说「{w.get('suggest', '')}」" for w in context.wording))
    blocks.append("【要求】每一句都给出 from（照抄原文）和 to（本地化后）；不增加原文没有的事实、数字、承诺和卖点；不删原文的事实。")
    system = LOCALIZE_SYSTEM.format(language=_language_name(language), reader=context.scenario.reader, shape=LOCALIZE_SHAPES[context.scenario.artifact])
    allowed = {token["value"] for token in numbers_in(source, "原文")}
    source_rules = {flag["rule_id"] for flag in context.claims.check(source, context.market)}

    def check(candidate: dict) -> dict:
        problems = [f"缺少字段 {field}" for field in wanted if field not in candidate]
        if problems:
            return {"ok": False, "problems": problems, "added": [], "omitted": []}
        clean, alignment, added, omitted = _align(candidate, source, LIST_FIELDS[context.scenario.artifact])
        text = " ".join(str(part) for key, value in clean.items() if key != "hashtags" for part in (value if isinstance(value, list) else [value]))
        if not text.strip():
            problems.append("稿子是空的")
        if text.strip() and not any(pair["mark"] == "kept" for pairs in alignment.values() for pair in pairs):
            problems.append("没有一句能对回原文")
        extra = sorted({_value(match.group(0)) for match in NUMBER.finditer(_normal(text))} - allowed, key=lambda value: (len(value), value))
        if extra:
            problems.append(f"出现了原文没有的数字：{'、'.join(extra[:8])}")
        flagged = [flag for flag in context.claims.check(text, context.market) if flag["severity"] in ("high", "medium")]
        new = [flag for flag in flagged if flag["rule_id"] not in source_rules]
        if new:
            problems.append("带进了原文没有的宣称：" + "、".join(f"「{flag['match']}」" for flag in new))
        problems += content._language_problems(text, language)
        return {"ok": not problems, "problems": problems, "added": added, "omitted": omitted, "numbers_extra": extra, "claim_flags_on_output": flagged}

    try:
        candidate = llm.chat_json(system, "\n\n".join(blocks), max_tokens=2500)
        validation = check(candidate)
        validation["attempts"] = 1
        if not validation["ok"]:
            feedback = "\n\n上一版没有通过检查，问题如下，请改正后重写全文：\n- " + "\n- ".join(validation["problems"])
            if validation["added"]:
                feedback += "\n- 这些句子在原文里找不到对应的部分，不要写原文没有的内容：" + "；".join(f"{pair['to'][:30]}（它声称来自「{pair['from'][:20]}」）" for pair in validation["added"][:5])
            candidate = llm.chat_json(system, "\n\n".join(blocks) + feedback, max_tokens=2500)
            validation = check(candidate)
            validation["attempts"] = 2
    except LLMError as error:
        return {"ok": False, "error": f"模型调用失败：{error}", "draft": None}
    clean, alignment, added, omitted = _align(candidate, source, LIST_FIELDS[context.scenario.artifact]) if validation["ok"] else (None, None, [], [])
    return {"ok": bool(validation["ok"]), "draft": clean, "alignment": alignment, "added": len(added), "omitted": omitted, "validation": validation, "unsupported": True,
            "seconds": round(time.time() - started, 2)}
