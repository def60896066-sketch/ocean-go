"""Stage 4, content production.

Input : the sender's copy (and, for 接单, the buyer's inquiry); the two ends of the card; the claim rules; the
        scenario's wording notes; the culture retriever; optionally an LLM
Process: 1. run the claim-risk check, the wording notes and the culture retrieval on the copy
         2. build a content strategy purely from evidence: what to lead with (praised there, or cared about by
            both sides), what to de-emphasize (only the sender's side cares), which pain points to address,
            what to add (only the receiver's side cares; for 接单 also what the inquiry asked and the draft
            did not answer, aspect by aspect and requirement by requirement)
         3. with an LLM: generate the target-language copy in the scenario's artifact shape; it must cite
            existing evidence ids and pass the language check; on any failure fall back to the template. Words
            the scenario would rather see phrased another way are reported as suggestions, never as failures
Output: one JSON document: strategy, flags, notes, culture notes, template brief, optional draft, validation

The scenario decides the artifact (a listing for 卖货, a reply for 接单, a post for 迎客), the language, and
where the card's ends come from. With a review market the evidence is the pain and selling-point clusters;
with a web market it is the card's cells, each carrying the receiver's own words.
"""
from __future__ import annotations

import json
import re
import time

from app.config import MARKETS
from app.inquiry import check_inquiry, inquiry_gap  # noqa: F401 - re-exported: tools.py and the tests import it from here
from app.llm import LLMClient, LLMError
from app.rule_engine import ClaimRuleEngine, SIMPLIFIED_ONLY, copy_language
from app.scenario import Scenario, load_scenarios

LANGUAGE_NAMES = {"ja": "日语", "de": "德语", "fr": "法语", "es": "西班牙语", "en": "英语", "vi": "越南语", "zh": "中文", "yue": "繁体中文"}
KANA = re.compile(r"[\u3040-\u30ff]")
IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")
CITATION = re.compile(r"\[([A-Za-z0-9_\-]+)\]")
META_FIELDS = ("cites", "hashtags", "notes", "to_confirm")  # what a draft carries besides its copy: never language-checked
ARTIFACTS = {
    # fields: what the model must return (cites included); every string field but hashtags/notes is language-checked
    "listing": {"label": "商品页", "fields": ("title", "bullets", "description", "cites"), "title_suffix": "站", "hashtags": True},
    "reply": {"label": "询盘回复", "fields": ("subject", "greeting", "body", "cites"), "title_suffix": "的回复", "hashtags": False},
    "post": {"label": "推广帖", "fields": ("title", "bullets", "body", "cites"), "title_suffix": "推广帖", "hashtags": True},
}

LISTING_SYSTEM = """你是跨境电商本地化文案专家。根据给到的目标市场评论证据，为一件商品写目标市场的商品文案。
硬性规则：
1. 卖点的顺序和措辞重点只能来自"评论证据"，不得编造证据里没有的功效、数据或评价。评论证据来自同一品类里的各种商品，不一定是这一件：只借用"哪一方面受称赞"（例如质地、外观、容量），不要把别的商品的细节（尺寸、配件、用途）写成这件商品的卖点。
2. 因为证据而前置或强调某个方面的句子，句末用方括号标注支撑它的证据编号，例如 [JP-beauty-praise-texture_feel] 或 [JP-beauty-sell-1]，可以标多个。优先引用「好评·某方面」这类证据：它的原话就是在夸这个方面。只是照原文案或产品事实写商品事实的句子，不需要编号。
3. 证据只说明目标市场的顾客在意、称赞哪些方面，不说明这件商品在这些方面是什么样，也不是这件商品自己的评价。所以：
   (a) 原文案和"产品事实"里没写的方面，不要替这件商品编出具体说法（例如原文没写质地，就不要写「なめらか」「轻薄易吸收」），也不要换个说法暗示；只把这个方面的中文名列进 to_confirm，由卖家补上事实后再写。列进 to_confirm 的方面，正文里一个字都不要提。
   (b) 不要写「好评」「顾客都说」「广受好评」「評価されています」「customers love」这类话：评论不是这件商品的。
   (c) 价格划算、外观好看、做工结实、容量合适、发货快，都是关于这件商品的说法，原文案没写就不要写。
   (d) 原文案写了的方面，按证据决定先后和措辞重点，可以用当地顾客常用的说法。
4. "需要回避的表述"列出的词和说法不得出现在输出里。
5. "文化提示"是目标市场的常见期望，不是规则。与文案直接相关的，在措辞上体现，并在 notes 里说明你怎么处理的。
6. 只输出一个 JSON 对象：{"title": 字符串, "bullets": [三条字符串], "description": 字符串, "hashtags": [三到六个字符串], "cites": [用到的证据编号], "to_confirm": [策略要你前置或补上、但原文案和产品事实没写的方面，中文名], "notes": 字符串}。
正文全部用指定语言书写，证据编号和 hashtags 除外。"""

REPLY_SYSTEM = """你是外贸函电助手，服务{reader}。根据采购商一侧的在意点证据和错位卡，把中文的回复草稿改写成英文的询盘回复或开发信。
硬性规则：
1. 结构和重点只能来自"内容策略"和"证据"：采购商在意而草稿没写的方面要补上；草稿强调而采购商不在意的方面往后放。
2. "必须回应"里的每个方面、"必须写进回复的要素"里的每一项都要在正文里回应到。询盘和草稿里没有的事实（认证、交期、价格、产能、付款条件）不要编造，写 "to be confirmed"。
3. "回信时要问清的事"里的每一项都要在正文里问到：用编号列出这些问题（最多五条），每条问句句末标注它的编号，例如 [INQ-Q1]。这些是询盘里没有说、报价前要确认的事，问得具体、简短。
4. 每段正文句末用方括号标注支撑它的证据编号，例如 [MM-only_overseas-certification]、[INQ-moq] 或 [INQ-R1]。没有证据支撑的句子不要写。
5. "需要回避的表述"列出的词和说法不得出现在输出里；也不要写换个公司名谁都成立的套话（万能称呼、流水账自我介绍、空泛结尾）。
6. "文化提示"是目标市场商务沟通的常见期望，不是规则，在语气上体现。
7. 只输出一个 JSON 对象：{{"subject": 英文邮件主题（写明产品或要确认的事，不写空泛的 Follow up）, "greeting": 称呼一行（询盘里有署名就用署名，例如 Dear Mr Smith,；没有署名就用 Hello,，不要用 Dear Sir or Madam、Dear Purchasing Manager 这类万能称呼）, "body": [三到五段字符串], "cites": [用到的证据编号], "notes": 字符串}}。
正文全部用英文书写，证据编号除外。"""

POST_SYSTEM = """你是面向港澳顾客的本地化文案助手，服务{reader}。根据顾客一侧的在意点证据和错位卡，把简体中文的推广文案改写成繁体中文的推广帖。
硬性规则：
1. 重点只能来自"内容策略"和"证据"：顾客在意而文案没写的方面要补上；文案强调而顾客不在意的方面往后放。
2. 文案里没有的事实（价格、资质、优惠）不要编造，也不要写疗效保证。
3. 每条要点句末用方括号标注支撑它的证据编号，例如 [MM-only_overseas-credential]。没有证据支撑的句子不要写。
4. "需要回避的表述"列出的词和说法不得出现在输出里。
5. "用语提示"指出原文案里港澳顾客未必适用的说法（内地平台、内地证件、内地医保等），改写时按提示处理，并在 notes 里说明。
6. "文化提示"是常见期望，不是规则，在措辞上体现。
7. 只输出一个 JSON 对象：{{"title": 繁体标题, "bullets": [三到五条繁体要点], "body": 繁体正文, "hashtags": [三到八个繁体或粤语标签], "cites": [用到的证据编号], "notes": 字符串}}。
正文全部用繁体中文书写，用香港日常的说法，可以带轻度粤语口语，证据编号除外。"""

SYSTEM_PROMPT = LISTING_SYSTEM  # kept under its old name

# When the person says what this one product is, has and has not, that is the only source for claims about the item
# itself; the reviews still decide which aspects to lead with. Written once, used by the first draft and the rewrite.
FACTS_RULE = ("【产品事实的用法】产品事实是关于这一件商品（或这一项服务）唯一可信的描述。稿子里关于它本身的说法（规格、配件、功能、材质、服务内容）"
              "只能来自产品事实和原文案；产品事实写明没有的，不能写，评论证据里别的商品有也不能写。产品事实不是证据编号，不写进方括号。")


def system_prompt(scenario: Scenario) -> str:
    reader = scenario.reader
    return {"listing": LISTING_SYSTEM, "reply": REPLY_SYSTEM.format(reader=reader), "post": POST_SYSTEM.format(reader=reader)}[scenario.artifact]


def output_language(scenario: Scenario, market: str) -> str | None:
    return scenario.output_language or MARKETS.get(market, {}).get("language")


def evidence_index(insight: dict) -> dict:
    """insight_id -> what the cluster is and the quotes behind it. This is the only thing an LLM may cite."""
    index = {}
    for kind, clusters in ((kind, insight.get(key) or []) for kind, key in CLUSTER_KEYS.items()):
        for cluster in clusters:
            index[cluster["insight_id"]] = {
                "kind": kind,
                "label": "、".join(aspect["label_zh"] for aspect in cluster.get("aspects", [])) or "未归类",
                "terms": cluster.get("terms", [])[:8],
                "rows": cluster["rows"],
                "share": cluster["share"],
                "quotes": [{"voice_id": quote["voice_id"], "text": quote["text"], "url": quote.get("url")} for quote in cluster.get("quotes", [])],
            }
    return index


CLUSTER_KEYS = {"pain": "pain_points", "sell": "selling_points"}


def praise_id(market: str, category: str, aspect: str) -> str:
    return f"{market}-{category}-praise-{aspect}"


def praise_evidence(store, insight: dict, market: str, category: str) -> dict:
    """Per aspect: positive reviews (four or five stars where rated) that name the aspect. A line that says "lead with
    texture" cites these, so the quotes behind it are about texture. Since 2026-12-01; the evaluation in
    scripts/eval_copy.py found that cluster quotes supported only 27% of the sentences that cited them."""
    side_of = getattr(store, "side", None)
    if side_of is None:
        return {}
    try:
        examples = side_of(market, category).get("examples_pos") or {}
    except Exception:  # noqa: BLE001 - the praise is an addition; the clusters still stand without it
        return {}
    labels = {a["aspect"]: a for a in insight.get("aspects") or []}
    index = {}
    for aspect, rows in examples.items():
        if not rows or aspect not in labels:
            continue
        row = labels[aspect]
        index[praise_id(market, category, aspect)] = {
            "kind": "好评", "label": f"好评·{row['label_zh']}", "terms": [row["label_zh"], f"好评 {row.get('pos', 0)} 条"], "rows": row.get("pos", 0),
            "quotes": [{"voice_id": r["evidence_id"], "text": r["excerpt"], "url": r.get("url")} for r in rows],
        }
    return index


def _aspect_evidence(insight: dict, kind: str) -> dict[str, list[str]]:
    mapping: dict[str, list[str]] = {}
    for cluster in insight.get(CLUSTER_KEYS[kind]) or []:
        for aspect in cluster.get("aspects", []):
            mapping.setdefault(aspect["aspect"], []).append(cluster["insight_id"])
    return mapping


def web_evidence(card: dict, receiver: str, sender: str, gap: dict | None = None) -> dict:
    """What a model may cite when the receiver side comes from 全网搜索: the card's cells, each with that side's
    own words, plus what the inquiry asked about. Same shape as evidence_index()."""
    index: dict = {}
    for bucket in ("both_care", "only_overseas", "only_domestic"):
        for entry in card.get(bucket) or []:
            rows = (entry.get("domestic_evidence") if bucket == "only_domestic" else entry.get("overseas_evidence")) or []
            index[entry["cell_id"]] = {
                "kind": {"both_care": "双端都在意", "only_overseas": f"只有{receiver}在意", "only_domestic": f"只有{sender}在意"}[bucket],
                "label": entry["label_zh"],
                "terms": [f"{receiver} {entry['overseas_share']:.0%}", f"{sender} {entry['domestic_share']:.0%}"],
                "quotes": [{"text": "：".join(part for part in (row.get("title"), row.get("excerpt")) if part)} for row in rows[:2]],
            }
    gap = gap or {}
    for item in gap.get("asked") or []:
        index[item["evidence"]] = {"kind": "询盘问到", "label": item["label_zh"], "terms": item["matches"], "quotes": [{"text": text} for text in item["context"][:2]]}
    for row in gap.get("requirements") or []:
        index[row["id"]] = {"kind": "询盘要素", "label": f"{row['label']} {row['value']}", "terms": [row["value"]], "quotes": [{"text": row["context"]}]}
    for row in ((gap.get("check") or {}).get("missing") or []):  # what the inquiry left out: citable when the reply asks it
        index[row["id"]] = {"kind": "询盘待确认", "label": f"询盘没有说明：{row['label']}", "terms": [row["label"]], "quotes": [{"text": row["ask_en"]}]}
    return index


def build_strategy(product_text: str, insight: dict, detector) -> dict:
    """Everything below is read off the insights; nothing is invented here.

    With a review market the lead comes from the praised aspects and is evidenced by selling-point clusters.
    With a web market there is no praise count, so the lead is what the card says both sides care about, or
    only the receiver cares about, evidenced by the card's cells."""
    aspects = insight.get("aspects") or []
    in_copy = detector.detect(product_text, copy_language(product_text, detector))
    sell_evidence = _aspect_evidence(insight, "sell")
    pain_evidence = _aspect_evidence(insight, "pain")
    mismatch = insight.get("mismatch") or {}
    cells = {e["aspect"]: e["cell_id"] for bucket in ("both_care", "only_overseas") for e in mismatch.get(bucket) or [] if e.get("cell_id")}
    praised = sorted((a for a in aspects if (a.get("pos") or 0) >= 20), key=lambda a: (-(a.get("pos") or 0), a["neg_share"] or 0))
    from_reviews = bool(praised)

    def evidence_for(aspect: str) -> list[str]:
        if from_reviews:
            return sell_evidence.get(aspect, [])[:2]
        return [cells[aspect]] if aspect in cells else []

    lead = praised[:4] if from_reviews else sorted((a for a in aspects if a["aspect"] in cells), key=lambda a: -a["share"])[:4]
    lead_with = [
        {
            "aspect": a["aspect"], "label_zh": a["label_zh"], "share": a["share"], "pos": a.get("pos", 0), "neg_share": a["neg_share"],
            "already_in_copy": a["aspect"] in in_copy, "evidence": evidence_for(a["aspect"]),
        }
        for a in lead
    ]
    add_points = [
        {
            "aspect": e["aspect"], "label_zh": e["label_zh"], "overseas_share": e["overseas_share"], "domestic_share": e["domestic_share"],
            "in_copy": e["aspect"] in in_copy, "evidence": evidence_for(e["aspect"]),
        }
        for e in mismatch.get("only_overseas", [])
    ]
    de_emphasize = [
        {"aspect": e["aspect"], "label_zh": e["label_zh"], "overseas_share": e["overseas_share"], "domestic_share": e["domestic_share"], "in_copy": e["aspect"] in in_copy}
        for e in mismatch.get("only_domestic", [])
    ]
    address = [
        {"insight_id": c["insight_id"], "label": "、".join(a["label_zh"] for a in c.get("aspects", [])) or "未归类", "terms": c.get("terms", [])[:6], "rows": c["rows"], "share": c["share"]}
        for c in sorted(insight.get("pain_points") or [], key=lambda c: -c["rows"])[:3]
    ]
    risky = [
        {"aspect": a["aspect"], "label_zh": a["label_zh"], "neg_share": a["neg_share"], "evidence": pain_evidence.get(a["aspect"], [])[:2]}
        for a in aspects if a["aspect"] in in_copy and (a["neg_share"] or 0) >= 0.5
    ]
    return {"aspects_in_copy": in_copy, "lead_with": lead_with, "add_points": add_points, "de_emphasize": de_emphasize, "address_pain_points": address,
            "copy_touches_complained_aspects": risky}


def template_draft(market: str, category: str, product_text: str, strategy: dict, flags: list[dict], culture: dict,
                   scenario: Scenario | None = None, subject=None, gap: dict | None = None, notes: list[dict] | None = None,
                   facts: str | None = None) -> dict:
    """The no-LLM output: a structured Chinese brief. It never pretends to be target-language copy."""
    scenario = scenario or load_scenarios()["ecommerce"]
    subject = subject or scenario.subject(category)
    headline = product_text.strip().splitlines()[0][:40] if product_text.strip() else "（未提供文案）"
    lead = "、".join(item["label_zh"] for item in strategy["lead_with"][:3]) or "（证据不足）"
    language_name = LANGUAGE_NAMES.get(output_language(scenario, market), "目标语言")
    return {
        "language": "zh",
        "note": f"模板模式：没有调用大模型。这是中文的内容策略稿，配置 LLM 后才会生成{language_name}{scenario.copy_label}。",
        "working_title": f"{headline[:24]}｜{lead}｜{MARKETS.get(market, {}).get('name', market)}{ARTIFACTS[scenario.artifact]['title_suffix']}",
        "lead_with": strategy["lead_with"],
        "add_points": strategy["add_points"],
        "address_pain_points": strategy["address_pain_points"],
        "de_emphasize": strategy["de_emphasize"],
        "must_answer": strategy.get("must_answer") or [],
        "open_requirements": strategy.get("open_requirements") or [],
        "ask_back": strategy.get("ask_back") or [],
        "avoid": [{"rule_id": f["rule_id"], "title": f["title"], "match": f["match"], "severity": f["severity"]} for f in flags],
        "wording_notes": [{"rule_id": f["rule_id"], "title": f["title"], "match": f["match"], "note": f["note"]} for f in notes or []],
        "culture_notes": [{"norm_id": n["norm_id"], "norm": n["norm"], "topic_zh": n["topic_zh"]} for n in culture.get("norms", [])],
        "category_note": subject.name,
        "category_label": scenario.subject_label,
        "gap_caveat": (gap or {}).get("caveat"),
        "product_facts": facts,
    }


def _language_problems(text: str, language: str | None) -> list[str]:
    if language == "ja" and not KANA.search(text):
        return ["输出不像日语：正文里没有假名"]
    if language in ("en", "de", "fr", "es", "vi") and IDEOGRAPH.search(text):
        return [f"输出里混入了汉字，不是{LANGUAGE_NAMES[language]}"]
    if language == "yue":
        simplified = sorted({ch for ch in text if ch in SIMPLIFIED_ONLY})
        if simplified:
            return [f"输出里混入了简体字：{''.join(simplified[:12])}"]
        if not IDEOGRAPH.search(text):
            return ["输出里没有汉字，不是繁体中文"]
    return []


KANJI = re.compile(r"[\u3400-\u9fff]+")


def kanji_pairs(text: str | None) -> set[str]:
    """Adjacent pairs of kanji: the unit Japanese shares, or does not share, with Chinese."""
    return {run[i:i + 2] for run in KANJI.findall(text or "") for i in range(len(run) - 1)}


def carried_into_japanese(text: str, source: str, vocabulary: set[str]) -> tuple[list[str], list[str]]:
    """Kanji pairs in a Japanese draft that the Japanese reviews never use. Split in two: those that also sit in
    the Chinese input (the copy, a strategy label) were carried over verbatim; the others are merely rare."""
    unseen = sorted(pair for pair in kanji_pairs(text) if pair not in vocabulary)
    from_source = kanji_pairs(source)
    return [pair for pair in unseen if pair in from_source], [pair for pair in unseen if pair not in from_source]


# Phrases that present the reviews as this product's own reputation. The reviews are about the category, so a
# listing that says "customers love it" is borrowing praise it never received.
BORROWED_PRAISE = {
    "ja": ("好評", "評価されて", "支持されて", "口コミで", "レビューで", "お客様から", "愛用者", "人気の", "大人気"),
    "en": ("customers love", "customers say", "highly rated", "top rated", "top-rated", "reviewers", "rave reviews", "loved by"),
    "de": ("kunden lieben", "kunden sagen", "bestbewertet", "beliebt bei", "begeisterte kunden", "laut kunden"),
    "fr": ("les clients adorent", "plébiscité", "adoré par", "selon nos clients", "très apprécié"),
    "es": ("los clientes adoran", "muy valorad", "según nuestros clientes", "encanta a", "favorito de"),
    "zh": ("好评", "广受", "顾客都说", "口碑"), "yue": ("好評", "口碑", "人人都讚"),
}


def honesty_problems(draft: dict, language: str | None, detector=None, labels: dict | None = None, stated: set[str] | None = None) -> tuple[list[str], list[str]]:
    """Ways a listing can say more than the evidence, as (problems, warnings).

    A problem fails the draft: borrowing the category's praise as the product's own ("customers love"), found by a
    phrase list, so it is precise. A warning goes to the person: an aspect the strategy wants that the copy and the
    product facts do not state, written anyway; or an aspect listed in to_confirm and written anyway. Both rest on the
    lexicon reading the copy, which misses words (香薰蜡烛 "留香" is scent, the Chinese list does not have it), so they
    ask for a look instead of throwing the draft away."""
    text = CITATION.sub("", " ".join(str(part) for key, value in draft.items() if key not in META_FIELDS for part in (value if isinstance(value, list) else [value])))
    problems, warnings = [], []
    borrowed = [phrase for phrase in BORROWED_PRAISE.get(language or "", ()) if phrase.lower() in text.lower()]
    if borrowed:
        problems.append(f"把品类评论说成了这件商品自己的评价：{'、'.join(borrowed[:4])}。评论不是这件商品的，删掉这类说法")
    if detector is None or not labels or not language:
        return problems, warnings
    written = set(detector.detect(text, language))
    asked = [str(t) for t in draft.get("to_confirm") or []]
    both = sorted(labels[a] for a in written if a in labels and any(labels[a] in t or t in labels[a] for t in asked))
    if both:
        warnings.append(f"稿子把「{'、'.join(both)}」列为待补事实，正文里却写到了，请核对这几句是不是替商品编的")
    if stated is not None:
        unstated = sorted(labels[a] for a in written if a in labels and a not in stated and labels[a] not in both)
        if unstated:
            warnings.append(f"正文写到了「{'、'.join(unstated)}」，原文案和产品事实里没读到这些方面，请核对是不是替商品编的")
    return problems, warnings


def unasked_questions(draft: dict, ask_back: list[dict]) -> list[dict]:
    """Of the questions the inquiry check said to ask before quoting, the ones the reply does not ask (no citation
    of the question's id anywhere in the draft). Since 2026-12-02: Zhihu's exporters answer the inquiry and ask
    back what it left out; a reply that only quotes is the "问答题" that goes nowhere."""
    text = " ".join(str(part) for key, value in (draft or {}).items() if key not in ("notes", "to_confirm") for part in (value if isinstance(value, list) else [value]))
    cited = set(CITATION.findall(text))
    return [question for question in ask_back or [] if question["id"] not in cited]


def validate_draft(draft: dict, evidence: dict, language: str | None, claims: ClaimRuleEngine, market: str,
                   fields: tuple[str, ...] = ARTIFACTS["listing"]["fields"], wording: tuple[dict, ...] | list[dict] = (),
                   japanese: set[str] | None = None, source: str = "") -> dict:
    """A generated draft is accepted when it cites only existing evidence, is in the target language, and (for
    Japanese, given the reviews' kanji vocabulary) carries no Chinese word over verbatim. Words the scenario
    would phrase differently, and kanji pairs Japanese reviews never use, come back as suggestions, not failures."""
    problems = []
    for field in fields:
        if field not in draft:
            problems.append(f"缺少字段 {field}")
    if problems:
        return {"ok": False, "problems": problems}
    text = " ".join(str(part) for key, value in draft.items() if key not in META_FIELDS for part in (value if isinstance(value, list) else [value]))
    cited = set(CITATION.findall(text)) | {str(c) for c in draft.get("cites") or []}
    unknown = sorted(c for c in cited if c not in evidence)
    if unknown:
        problems.append(f"引用了不存在的证据编号：{unknown}")
    if not cited:
        problems.append("没有任何证据引用")
    problems += _language_problems(text, language)
    suggestions = [{"term": item["term"], "suggest": item.get("suggest", "")} for item in wording or [] if item["term"] in text]
    if language == "ja" and japanese is not None:
        carried, rare = carried_into_japanese(text, source, japanese)
        if carried:
            problems.append(f"这些汉字词是从中文原文或策略标签里直接搬过来的，日语里不这么说：{'、'.join(carried[:8])}")
        suggestions += [{"term": pair, "suggest": "日语评论里没有出现过这个词，请核对是不是日语"} for pair in rare[:8]]
    return {"ok": not problems, "problems": problems, "cited": sorted(cited), "claim_flags_on_output": claims.check(text, market), "wording": suggestions}


def llm_draft(llm: LLMClient, market: str, product_text: str, insight: dict, strategy: dict, evidence: dict, flags: list[dict], culture: dict, claims: ClaimRuleEngine,
              scenario: Scenario | None = None, subject=None, inquiry: str | None = None, notes: list[dict] | None = None,
              japanese: set[str] | None = None, facts: str | None = None) -> tuple[dict, dict]:
    """One LLM call, then validation; if that fails, one rewrite told what was wrong. Raises LLMError on transport
    or JSON problems. The returned validation records how many attempts were made."""
    scenario = scenario or load_scenarios()["ecommerce"]
    subject = subject or scenario.subject(insight.get("category"))
    language = output_language(scenario, market)
    compact_evidence = {key: {"kind": value["kind"], "label": value["label"], "terms": value["terms"], "quotes": [q["text"] for q in value["quotes"][:2]]} for key, value in evidence.items()}
    norms = culture.get("norms") or []
    culture_block = "【文化提示（目标市场的常见期望，不是规则）】\n" + "\n".join(f"- {n['norm']}（{n['norm_id']}）" for n in norms) if norms else "【文化提示】未发现与文案相关的规范"
    avoid = "、".join(f["match"] for f in flags) or "无"
    must_answer = "、".join(f"{item['label_zh']}[{item['evidence'][0]}]" for item in strategy.get("must_answer") or []) or "无"
    blocks = [
        f"目标市场：{MARKETS.get(market, {}).get('name', market)}（{scenario.receiver_label(market)}）",
        f"{scenario.subject_label}：{subject.name}",
        f"指定语言：{LANGUAGE_NAMES.get(language, language)}",
        f"【{scenario.sender_side_label}{scenario.copy_label}】\n{product_text}",
    ]
    if facts:
        blocks.append(f"【产品事实（用户提供的，只说这一件商品）】\n{facts}")
        blocks.append(FACTS_RULE)
    if notes:
        blocks.append("【用语提示（经验提示，是否要改由人判断）】\n" + "\n".join(f"- 「{n['match']}」{n['title']}：{n['note']}" for n in notes))
    if inquiry:
        blocks.append(f"【采购商询盘原文】\n{inquiry}")
        blocks.append(f"【必须回应（询盘问到、草稿没答的方面）】{must_answer}")
        open_requirements = "、".join(f"{item['label']} {item['value']}[{item['id']}]" for item in strategy.get("open_requirements") or []) or "无"
        blocks.append(f"【必须写进回复的要素（询盘里写明的，草稿没有提到同样的内容）】{open_requirements}")
        ask_back = strategy.get("ask_back") or []
        if ask_back:
            blocks.append("【回信时要问清的事（询盘里没有说、报价前要确认的）】\n" + "\n".join(f"- [{question['id']}] {question['label']}：{question['ask_en']}" for question in ask_back)
                          + "\n正文里用编号列出这些问题，每条问句句末标注它的编号。")
    if (insight.get("mismatch") or {}).get("method"):  # the card exists, whether it came from reviews or from 全网搜索
        shown = {key: value for key, value in strategy.items() if key != "aspects_in_copy"}  # aspect codes are not evidence ids
        blocks.append(f"【内容策略（由证据得出）】\n{json.dumps(shown, ensure_ascii=False, indent=1)}")
        blocks.append("【改写范围】按内容策略：前置、补上、收起、回应痛点。每条因为策略而写的要点，句末引用支撑它的证据编号。"
                      "策略里的维度名称是中文标签，只用来理解意思，写成目标语言时用当地的说法。")
    else:
        # No card (the receiver side could not be built): the model must not guess what the receiver cares about.
        # What it may still do is what the rules and notes on the copy itself justify.
        blocks.append("【改写范围】本次没有错位卡，收信方一侧没有建起来。所以不补新卖点，不推断对方在意什么。只做两件事："
                      "按下面【需要回避的表述】和【用语提示】改掉有问题的说法；其余内容沿用原文案已有的事实，可以润色语言。"
                      "因为某条规则或提示而改动的句子，句末引用那条编号；直接沿用原文案的句子不需要引用。")
    blocks += [
        f"【证据】每条有编号、主题词和代表原话\n{json.dumps(compact_evidence, ensure_ascii=False, indent=1)}",
        f"【需要回避的表述】{avoid}",
        culture_block,
        "【引用规矩】方括号里只能写上面【证据】一节出现的编号。内容策略里的方面代码（例如 booking、price_quote）不是证据编号，不得写进方括号。",
    ]
    if language == "ja":
        blocks.append("【日语的写法】中文原文里的词不要原样搬进日文：意思是那个意思，用词要用日语的说法（例如「怡人」说「心地よい」，「质地」说「使用感」「テクスチャー」）。")
    user = "\n\n".join(blocks)
    system = system_prompt(scenario)
    wording = scenario.raw.get("output_wording") or ()
    # the Chinese the model was shown: a kanji pair in a Japanese draft that occurs here and never in Japanese
    # reviews was carried over
    source = " ".join([product_text, facts or "", *(item["label_zh"] for key in ("lead_with", "add_points", "de_emphasize") for item in strategy.get(key) or [])])

    labels = {item["aspect"]: item["label_zh"] for key in ("lead_with", "add_points", "de_emphasize") for item in strategy.get(key) or []}
    # what the seller's own words cover: the copy and the facts, read with the source lexicon and with the target one
    # (a "30ml" is a size in Japanese but not a word of the Chinese size list)
    seller = " ".join(part for part in (product_text, facts or "") if part)
    stated = set(strategy.get("aspects_in_copy") or []) | set(scenario.detector.detect(seller, copy_language(seller, scenario.detector)))
    if language:
        stated |= set(scenario.detector.detect(seller, language))
    from app.preflight import numbers_in  # a stated volume, weight or count ("30ml", "3 件套") is a stated size
    if "size_quantity" in labels and any(token["family"] in ("volume", "mass", "count") for token in numbers_in(seller, "原文")):
        stated.add("size_quantity")

    def check(draft: dict) -> dict:
        validation = validate_draft(draft, evidence, language, claims, market, ARTIFACTS[scenario.artifact]["fields"], wording, japanese, source)
        if scenario.artifact == "listing" and "problems" in validation:
            if draft.get("to_confirm") and "没有任何证据引用" in validation["problems"]:
                # nothing praised is stated in the copy: an honest draft restates the copy and defers the rest
                validation["problems"].remove("没有任何证据引用")
            extra, warnings = honesty_problems(draft, language, scenario.detector, labels, stated)
            validation["problems"] += extra
            validation["honesty"] = warnings
        if "problems" in validation:  # the reply has to ask back what the inquiry left out, each question with its id
            unasked = unasked_questions(draft, strategy.get("ask_back") or [])
            if unasked:
                validation["problems"].append("没有问到询盘里没有说的事：" + "、".join(f"{q['id']} {q['label']}" for q in unasked) + "。每条问句句末标注它的编号")
        if "problems" in validation and scenario.artifact == "reply":
            from app.preflight import cliches_in
            worn = cliches_in(scenario, " ".join(str(part) for key, value in draft.items() if key not in META_FIELDS for part in (value if isinstance(value, list) else [value])))
            if worn:
                validation["problems"].append("套话，换个公司名谁都成立，删掉或改成只有这家才成立的话：" + "、".join(w["find"] for w in worn[:5]))  # the greeting "Dear Sir or Madam" included
        if "problems" in validation:
            validation["ok"] = not validation["problems"]
        return validation

    draft = llm.chat_json(system, user, max_tokens=2500)
    validation = check(draft)
    validation["attempts"] = 1
    if not validation["ok"] or validation.get("honesty"):
        # a failed draft is rewritten; a passing one that writes about aspects the copy never stated gets one chance
        # to take them out, and the rewrite is kept only if it still passes and says less that nobody stated
        feedback = "\n\n上一版" + ("没有通过校验" if not validation["ok"] else "通过了校验，但有几处要改") + "，问题如下，请改正后重写全文：\n- " + "\n- ".join(validation["problems"] + validation.get("honesty", []))
        second = llm.chat_json(system, user + feedback, max_tokens=2500)
        checked = check(second)
        checked["attempts"] = 2
        if not validation["ok"] or (checked["ok"] and len(checked.get("honesty") or []) < len(validation["honesty"])):
            draft, validation = second, checked
        else:
            validation["attempts"] = 2
    return draft, validation


def generate(store, market: str, category: str, product_text: str, use_llm: bool = True, scenario_id: str = "ecommerce", inquiry: str | None = None,
             gap: dict | None = None, facts: str | None = None, *, llm: LLMClient | None = None) -> dict:
    started = time.time()
    scenario = store.scenarios[scenario_id]
    subject = scenario.subject(category)
    flags = store.claims_for(scenario_id).check(product_text, market)
    notes = store.notes_for(scenario_id).check(product_text, market)
    culture_text = product_text if not inquiry else product_text + "\n" + inquiry
    culture = store.culture.retrieve(culture_text, MARKETS.get(market, {}).get("iso3"))
    llm = (llm or LLMClient(store.settings)) if use_llm else None

    gap = gap if gap is not None else inquiry_gap(scenario.detector, inquiry, product_text, scenario.raw.get("quote_elements"))
    if inquiry and gap is not None and "check" not in gap:  # a gap computed before the inquiry check existed
        gap["check"] = check_inquiry(inquiry, scenario.raw.get("quote_elements"))
    if scenario.uses_web(market):
        card = store.web_card(scenario_id, market, subject.id)
        receiver = store.receiver_side(scenario_id, market, subject.id)
        aspects = (receiver.get("aspects") if receiver.get("available") else []) or []
        insight = {
            "market": market, "market_name": MARKETS.get(market, {}).get("name", market), "category": subject.id, "category_name": subject.name,
            "language": scenario.receiver_language,
            "overview": {"rows_consumer": receiver.get("rows") or 0, "sources": {"web": receiver.get("rows") or 0},
                         "sentiment": {"pos": 0, "neu": 0, "mixed": 0, "neg": 0}, "neg_share_of_rated": None},
            "aspects": aspects, "pain_points": [], "selling_points": [], "mismatch": card if card.get("status") == "ok" else {},
        }
        evidence = web_evidence(card if card.get("status") == "ok" else {}, scenario.receiver_label(market), scenario.sender_side_label, gap)
        limitations = list(scenario.limitations) + ([] if card.get("status") == "ok" else [f"没有出错位卡：{card.get('reason')}"])
    else:
        insight = store.insight(market, subject.id)
        evidence = evidence_index(insight)
        evidence.update(praise_evidence(store, insight, market, subject.id))
        limitations = list(insight.get("limitations") or [])
    # What the rules found in the copy is citable too: a sentence rewritten because of a rule or a note cites it.
    # Without a card these are the only grounds the model has for changing anything.
    for flag in flags:
        evidence.setdefault(f"RULE-{flag['rule_id']}", {"kind": "宣称风险", "label": flag["title"], "terms": [flag["match"]], "quotes": [{"text": flag.get("note") or ""}]})
    for note in notes:
        evidence.setdefault(f"NOTE-{note['rule_id']}", {"kind": "用语提示", "label": note["title"], "terms": [note["match"]], "quotes": [{"text": note.get("note") or ""}]})
    has_card = bool((insight.get("mismatch") or {}).get("method"))
    facts = (facts or "").strip() or None
    strategy = build_strategy(product_text, insight, scenario.detector)
    for key in ("lead_with", "add_points"):  # the aspect's own praise first, the cluster after it
        for item in strategy[key]:
            praise = praise_id(market, subject.id, item["aspect"])
            if praise in evidence:
                item["evidence"] = [praise, *[e for e in item.get("evidence") or [] if e != praise]][:3]
    strategy["must_answer"] = [{"aspect": row["aspect"], "label_zh": row["label_zh"], "evidence": [row["evidence"]]} for row in (gap or {}).get("asked") or [] if row["aspect"] in gap["missing"]] if gap else []
    strategy["open_requirements"] = [{k: row[k] for k in ("id", "kind", "label", "value")} for row in (gap or {}).get("open") or []]
    # what the inquiry left out that a quotation needs: the reply asks it back, at most five, in the table's order
    strategy["ask_back"] = [{k: row[k] for k in ("id", "label", "ask_en", "why")} for row in (((gap or {}).get("check") or {}).get("missing") or [])][:5] if scenario.artifact == "reply" else []

    result = {
        "market": market,
        "market_name": MARKETS.get(market, {}).get("name", market),
        "category": subject.id,
        "category_name": subject.name,
        "scenario": scenario.id,
        "scenario_name": scenario.name,
        "receiver": scenario.receiver_label(market),
        "inquiry": inquiry,
        "inquiry_gap": gap,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "product_text": product_text,
        "product_facts": facts,
        "has_card": has_card,
        "claim_flags": flags,
        "copy_notes": notes,
        "claim_caveat": "命中只是提示，不等于违规；发布前按目标市场现行法规人工复核",
        "culture": culture,
        "strategy": strategy,
        "evidence": evidence,
        "insight_summary": {k: insight["overview"][k] for k in ("rows_consumer", "sources", "sentiment", "neg_share_of_rated")} if insight.get("overview") else None,
        "limitations": limitations,
        "template": template_draft(market, subject.id, product_text, strategy, flags, culture, scenario, subject, gap, notes, facts),
        "llm": {"configured": bool(llm and llm.configured), "model": store.settings.llm_model or None, "base_url": store.settings.llm_base_url or None},
        "draft": None,
        "validation": None,
        "wording": [],
        "mode": "template",
    }
    if llm is not None and llm.configured and not evidence:
        # Nothing citable: no card, no inquiry requirement, no rule hit. A model asked to rewrite "on the
        # strength of the evidence" would either cite nothing or invent ids, so it is not asked.
        result["validation"] = {"ok": False, "problems": [], "skipped": "没有可引用的证据：错位卡没有建起来，文案也没有命中任何规则。没有做模型改写，只给中文策略稿"}
    elif llm is not None and llm.configured:
        language = output_language(scenario, market)
        japanese = store.japanese_vocabulary() if language == "ja" else None  # what kanji pairs Japanese reviews use
        try:
            draft, validation = llm_draft(llm, market, product_text, insight, strategy, evidence, flags, culture, store.claims_for(scenario_id), scenario, subject, inquiry, notes, japanese, facts)
            result["draft"], result["validation"] = draft, validation
            result["mode"] = "llm" if validation["ok"] else "template"
            result["wording"] = validation["wording"]
        except LLMError as error:
            result["validation"] = {"ok": False, "problems": [str(error)]}
    result["seconds"] = round(time.time() - started, 2)
    return result
