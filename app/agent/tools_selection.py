"""The data tools of 选品调研 (step 2 of the chain). Each reads something the machine already has and returns counts it can
point at. A model is used only to translate a product name the glossary does not know, or to tag reviews the lexicons missed,
and whatever it says is kept only with a verbatim quote.

    competitor_listings   the listing snapshot -> the competitors in the price band (price, rating, reviews, estimated units)
    market_structure      counted from that list: price quartiles, ratings, review tiers, concentration, new listings
    search_demand         Bing's autosuggest for the product words + the words in the competitors' titles
    review_pain_points    1–2 star reviews about the product (else similar products, else the category) -> problem families,
                          and from them the differentiation hypotheses of step 3

What could not be had is reported as such (未获取 / 样本不足) with the reason; it is never a zero.
"""
from __future__ import annotations

import pandas as pd

from app import selection, selection_data
from app.agent.tools import MARKET, RunContext, Tool, ToolResult, _schema
from app.llm import LLMError
from app.open_world import fmt_amount

LISTING_SOURCE = "商品表快照（McAuley Lab, Amazon Reviews 2023 商品元数据，仅研究用途）"
REVIEW_SOURCE = "本项目评论库（MARC 多语言亚马逊评论、亚马逊全美妆评论）"
# What a reader must know before trusting a count (checked by sampling: docs/选品调研链路说明_20261205.md)
PAIN_CAVEAT = ("痛点来自评论库里同类商品的差评，不是上面这些竞品自己的评论；评论库是平台公开评论的研究样本，不是全量。"
               "归类按关键词：一条差评里出现相关词就算提到，所以每个问题簇的条数是上限，先看排序再看条数；"
               "原话优先挑只抱怨这一类问题的差评，比条数准。")
ENGLISH_MARKETS = ("US", "GB", "AU", "CA", "PH")
MAX_SUGGESTIONS = 24
MODEL_TAG_BATCH = 80
ARGS = {"market": MARKET, "product": {"type": "string", "description": "商品名，中文或英文；默认取任务里认出的商品"},
        "category": {"type": "string", "description": "评论库的类目代码，默认取任务里认出的类目"},
        "band": {"type": "string", "description": "价格带，如 15–35 美元；默认取任务里的价格带"}}
SCOPE_LABELS = {"product": "提到这件商品的差评", "similar": "提到同类商品的差评（只按主体词匹配，范围更宽）", "category": "整个类目的差评"}


def _brief(ctx: RunContext, args: dict) -> dict:
    """The task's brief; outside a selection run one is rebuilt from the tool's arguments."""
    if ctx.task.get("selection"):
        return ctx.task["selection"]
    return selection.parse_brief("", ctx.scenario, edits={"market": args.get("market"), "product": args.get("product"),
                                                          "band": args.get("band"), "subject": args.get("category")})


def _register(ledger, *values) -> None:
    for value in values:
        ledger.register_number(value)


def _model_terms(llm, product: str, language: str) -> list[str]:
    """Search words, in `language`, for a Chinese product name the glossary does not have."""
    system = ("你是跨境电商选品助手。把中文商品名翻译成目标市场的买家在亚马逊上搜索时会用的词。"
              "只输出 JSON：{\"terms\": [\"...\"]}，给 3 到 6 个，小写，单词或短语，不要解释。")
    try:
        answer = llm.chat_json(system, f"商品名：{product}\n目标语言代码：{language}", temperature=0.2, max_tokens=200)
    except LLMError:
        return []
    return selection.verified_terms(answer.get("terms") if isinstance(answer, dict) else answer, language)


def _terms(ctx: RunContext, brief: dict, rules: dict) -> dict:
    """The product's search words, found once per run. English ones are for the listing table and Bing (the glossary, else
    a model translation). The reviews are read in the marketplace's own language: the same words when that is English,
    a model translation otherwise, and None without one (the search then starts at the category)."""
    done = ctx.results.get("selection_terms")
    if done:
        return done
    language = "en" if brief["market"] in ENGLISH_MARKETS else (brief.get("language") or "en")
    english = selection.term_groups(brief.get("product"), rules)
    source = "词表" if english else None
    local = english if language == "en" else None
    if brief.get("product") and ctx.research_llm is not None:
        if english is None:
            words = _model_terms(ctx.research_llm, brief["product"], "en")
            if words:
                english, source = {"head": words, "must": [], "not": [], "left": ""}, "大模型翻译"
        if language != "en":
            words = _model_terms(ctx.research_llm, brief["product"], language)
            local = {"head": words, "must": [], "not": [], "left": ""} if words else None
    ctx.results["selection_terms"] = {"english": english, "local": local, "language": language, "source": source,
                                      "model_used": source == "大模型翻译" or (language != "en" and local is not None)}
    return ctx.results["selection_terms"]


def _competitors(ctx: RunContext, brief: dict, rules: dict) -> dict:
    """The competitors in the price band, found once per run: the listing, structure, demand and pain tools all count them.
    `rows` are the best-reviewed of them with the selling points their title and bullets claim."""
    cached = ctx.results.get("_selection_competitors")
    if cached:
        return cached
    limits = rules["sample"]
    table, present = selection_data.listing_table(brief["market"], selection_data.tables_for(brief.get("subject")))
    found = {"present": present, "tables": [selection_data.provenance(name) for name in present], "status": "ok", "reason": None,
             "pattern": None, "words": [], "frame": table.iloc[0:0], "rows": [], "matched": 0, "with_price": 0, "in_band": 0, "outside_band": 0}
    if not present:
        found["status"] = "unavailable"
        found["reason"] = (f"{brief['market_name']}没有竞品商品表：商品表快照目前只有美国站（家居厨房、工具与家装、全美妆）。"
                           "其他市场可以接入卖家精灵等工具的导出，这次没做。")
    else:
        terms = _terms(ctx, brief, rules)
        pattern = None if brief.get("whole_category") else selection.terms_pattern(terms["english"])
        found["pattern"], found["words"] = pattern, selection.search_words(terms["english"])
        if pattern or brief.get("whole_category"):
            found.update(selection.filter_listings(table, pattern, brief))
            found["rows"] = selection.listing_rows(found["frame"].head(max(int(limits["top_competitors"]), int(limits["max_listed"]))), brief["market"], rules,
                                                   selection.family_set(brief.get("subject"), rules))
            if not found["in_band"]:
                found["status"] = "empty"
                found["reason"] = f"价格带 {brief['price_text']} 里按标题词没有筛到竞品：放宽价格带，或换一个更宽的商品名"
        else:
            found["status"] = "unavailable"
            found["reason"] = f"认不出「{brief.get('product')}」的英文检索词：词表里没有，也没有可用的大模型翻译"
    size = sum(note.get("file_bytes") or 0 for note in found["tables"])
    found["coverage"] = (sum(note.get("prefix_bytes") or 0 for note in found["tables"]) / size) if size else 1.0
    found["price_coverage"] = (found["with_price"] / found["matched"]) if found["matched"] else None
    ctx.results["_selection_competitors"] = found
    return found


def _base(brief: dict) -> dict:
    return {"market": brief["market"], "market_name": brief["market_name"], "product": brief.get("product"), "whole_category": bool(brief.get("whole_category")),
            "price_text": brief["price_text"], "currency": brief["currency"]}


# ---------------------------------------------------------------- the four tools
def competitor_listings(ctx: RunContext, market=None, product=None, category=None, band=None) -> ToolResult:
    brief = _brief(ctx, {"market": market, "product": product, "category": category, "band": band})
    rules = selection.load_rules()
    limits = rules["sample"]
    found = _competitors(ctx, brief, rules)
    ledger, key = ctx.ledger, f"LISTINGS-{brief['market']}"
    base = {**_base(brief), "source": LISTING_SOURCE, "tables": found["tables"], "words": found["words"], "pattern": found["pattern"],
            "terms_source": (ctx.results.get("selection_terms") or {}).get("source"), "estimate": rules["estimate"]["note"],
            "claim_labels": rules.get("claim_labels") or {}}
    if found["status"] == "unavailable":
        data = {**base, "status": "unavailable", "reason": found["reason"], "rows": 0, "listed": []}
        ctx.results["selection_listings"] = data
        return ToolResult("skipped", f"竞品清单未获取：{found['reason']}", data,
                          [ledger.add(key, "listings", "竞品清单", found["reason"], None, "未获取")], found["reason"])
    listed = found["rows"][: int(limits["max_listed"])]
    _register(ledger, found["coverage"], found["price_coverage"], *rules["estimate"]["review_rate"])  # the rates the units estimate assumes
    status = "ok" if found["in_band"] >= limits["min_in_band"] else ("empty" if not found["in_band"] else "small")
    data = {**base, "status": status, "reason": found["reason"], "rows": found["in_band"], "matched": found["matched"],
            "with_price": found["with_price"], "outside_band": found["outside_band"], "coverage": round(found["coverage"], 4),
            "price_coverage": round(found["price_coverage"], 3) if found["price_coverage"] is not None else None, "listed": listed}
    words = "、".join(found["words"]) or "全类目"
    ids = [ledger.add(key, "listings", "竞品清单",
                      f"{brief['market_name']}站价格带 {brief['price_text']} 里有 {found['in_band']} 个竞品（按标题词 {words} 筛出；样本是类目的 {found['coverage']:.0%}）",
                      None, LISTING_SOURCE)]
    for row in listed:
        ids.append(ledger.add(row["evidence_id"], "listing", row["title"][:100],
                              f"{fmt_amount(row['price'], brief['currency'])}，评分 {row['rating']}，{row['reviews']:,} 条评论；"
                              f"预估累计销量 {row['est_units'][0]:,}–{row['est_units'][1]:,} 件（估算）", row["url"], LISTING_SOURCE))
    ctx.results["selection_listings"] = data
    where = "、".join(note["snapshot"] for note in found["tables"])
    summary = f"{brief['market_name']}站价格带 {brief['price_text']}内有 {found['in_band']} 个竞品（{words}）；商品表 {where}，样本是类目的 {found['coverage']:.0%}。"
    note = None
    if status == "small":
        note = f"价格带里只有 {found['in_band']} 个竞品（要有 {limits['min_in_band']} 个才下结论）。"
    elif status == "empty":
        note = found["reason"] + "。"
    return ToolResult("ok" if status == "ok" else "degraded", summary, data, ids, note)


def market_structure(ctx: RunContext, market=None, product=None, category=None, band=None) -> ToolResult:
    brief = _brief(ctx, {"market": market, "product": product, "category": category, "band": band})
    rules = selection.load_rules()
    found = _competitors(ctx, brief, rules)
    ledger, key = ctx.ledger, f"STRUCTURE-{brief['market']}"
    base = {**_base(brief), "source": LISTING_SOURCE}
    if found["status"] == "unavailable":
        data = {**base, "status": "unavailable", "reason": found["reason"], "n": 0}
        ctx.results["selection_structure"] = data
        return ToolResult("skipped", f"市场结构未获取：{found['reason']}", data,
                          [ledger.add(key, "structure", "市场结构", found["reason"], None, "未获取")], found["reason"])
    structure = selection.structure(found["frame"], brief, rules, found["coverage"], found["price_coverage"])
    _register(ledger, found["coverage"], found["price_coverage"], (structure.get("top10") or {}).get("review_share"),
              (structure.get("new_listings") or {}).get("share"))
    data = {**base, **structure}
    ctx.results["selection_structure"] = data
    ids = [ledger.add(key, "structure", "市场结构", structure["summary"] or found["reason"], None, LISTING_SOURCE)]
    if structure["status"] == "empty":
        return ToolResult("degraded", "价格带里没有竞品，市场结构算不出来。", data, ids, found["reason"] + "。")
    return ToolResult("ok" if structure["status"] == "ok" else "degraded", structure["summary"], data, ids, structure["note"] or None)


def _seeds(terms: dict, brief: dict) -> list[str]:
    """Up to two queries for Bing, in the marketplace's own language: the product's head with its first modifiers
    (wall shelf, floating shelf), else the head. None when there are no words in that language."""
    groups = terms.get("local")
    if not groups or brief.get("whole_category"):
        return []
    seeds = [f"{modifier} {head}" for group in groups["must"][:1] for modifier in group[:2] for head in groups["head"][:1]]
    return list(dict.fromkeys([*seeds, *groups["head"][:1]]))[:2]


def search_demand(ctx: RunContext, market=None, product=None, category=None, band=None) -> ToolResult:
    brief = _brief(ctx, {"market": market, "product": product, "category": category, "band": band})
    rules = selection.load_rules()
    terms = _terms(ctx, brief, rules)
    found = _competitors(ctx, brief, rules)
    ledger, key = ctx.ledger, f"KW-{brief['market']}"
    seeds = _seeds(terms, brief)
    rows, errors, calls = [], [], 0
    for seed in seeds:
        answer = selection_data.suggestions(seed)
        calls += 1
        if answer["status"] == "ok":
            rows += [{**item, "seed": seed} for item in answer["suggestions"]]
        else:
            errors.append(answer["reason"])
    if rows:  # one level deeper: what Bing suggests once someone has typed its first completion
        answer = selection_data.suggestions(rows[0]["term"])
        calls += 1
        if answer["status"] == "ok":
            rows += [{**item, "seed": rows[0]["term"]} for item in answer["suggestions"]]
    suggestions = list({row["term"]: row for row in rows}.values())[:MAX_SUGGESTIONS]
    skip = [word for word in found["words"]] + [word.rstrip("s") for word in found["words"]]
    titles = selection.title_terms(found["frame"], skip, rules) if found["in_band"] else []
    _register(ledger, *(row["share"] for row in titles))
    status = "ok" if suggestions and not errors else ("degraded" if suggestions or titles else "skipped")
    reason = "；".join(dict.fromkeys(errors))
    data = {**_base(brief), "status": status, "reason": reason or None, "seeds": seeds, "suggestions": suggestions, "title_terms": titles,
            "rows": len(suggestions), "calls": calls, "volume": None, "volume_note": "搜索量没有接入关键词工具（卖家精灵、Helium 10 等的导出这次没做）",
            "source": "必应联想词（非官方接口，缓存 7 天）+ 竞品标题词频", "title_basis": int(rules["structure"]["title_terms"]),
            "note": "联想词是必应搜索框的补全，按必应给出的顺序排，没有搜索量；它不是亚马逊站内搜索。标题高频词来自评论数最多的 200 个竞品。"}
    ids, note = [], None
    if suggestions or titles:
        text = "联想词：" + "、".join(row["term"] for row in suggestions[:12]) + "。标题高频词：" + "、".join(f"{row['term']}" for row in titles[:8])
        ids.append(ledger.add(key, "keywords", "搜索需求", text, None, data["source"]))
        summary = f"必应联想词 {len(suggestions)} 个（检索词：{'、'.join(seeds) or '无'}）；竞品标题高频词：" + "、".join(row["term"] for row in titles[:6]) + "。"
        if status == "degraded":
            note = (f"必应联想词没有拿到（{reason}）：只给了竞品标题里的高频词。" if seeds
                    else "研究的是整个类目，没有单独的检索词，联想词没有查：只给了竞品标题里的高频词。")
    else:
        missing = "既没有检索词，也没有竞品标题" if terms["language"] == "en" else f"没有{brief['market_name']}当地语言的检索词（词表只有英文，大模型也没给出），也没有竞品标题"
        note = f"搜索需求未获取：{reason or missing}。"
        ids.append(ledger.add(key, "keywords", "搜索需求", note, None, "未获取"))
        summary = "搜索需求未获取。"
    ctx.results["selection_demand"] = data
    return ToolResult(status, summary, data, ids, note)


def _model_tags(llm, rows: list[dict], labels: dict[str, str]) -> tuple[list[dict], int]:
    """Tags for the reviews no lexicon understood: (those kept, how many the model proposed). A tag is kept only when its
    family is one of ours and its quote is verbatim in one of the reviews it was given (selection.verified_model_tags)."""
    system = ("你是跨境电商选品助手。下面是同一类商品的差评。判断每条差评在抱怨哪些问题，只能用给出的问题清单里的项。"
              "只输出 JSON：{\"tags\": [{\"id\": \"问题编号\", \"quote\": \"从那条差评里逐字照抄的一小段原文，至少 8 个字\"}]}。"
              "quote 必须和原文完全一致，对不上的标签会被丢掉；没有可归类的就不用输出。")
    listing = "\n".join(f"{index + 1}. {row['text'][:300]}" for index, row in enumerate(rows))
    user = "问题清单：\n" + "\n".join(f"{fid}：{label}" for fid, label in labels.items()) + "\n\n差评：\n" + listing
    try:
        answer = llm.chat_json(system, user, temperature=0.2, max_tokens=1500)
    except LLMError:
        return [], 0
    proposed = answer.get("tags") if isinstance(answer, dict) else answer
    kept = selection.verified_model_tags(proposed, rows, list(labels))
    return kept, len(proposed) if isinstance(proposed, list) else 0


def _reviews(ctx: RunContext, brief: dict) -> tuple[pd.DataFrame | None, list[str], str | None]:
    """The review-library rows that may hold this product's reviews (its category and the categories like it), or the reason
    there are none."""
    if not brief.get("subject"):
        return None, [], "认不出这件商品属于哪个评论类目"
    if ctx.scenario.uses_web(brief["market"]) or ctx.scenario.is_open(brief["market"]):
        return None, [], f"{brief['market_name']}没有评论库"
    have = {row["category"] for row in ctx.store.categories(brief["market"])}
    categories = [code for code in selection.RELATED.get(brief["subject"], (brief["subject"],)) if code in have]
    if not categories:
        return None, [], f"评论库里没有{brief['subject_name']}这个类目"
    return pd.concat([ctx.store.frame(brief["market"], code) for code in categories], ignore_index=True), categories, None


def _with_model_tags(ctx: RunContext, brief: dict, pains: dict, lexicons: dict, families: dict, limits: dict) -> dict:
    """Let the model classify the negative reviews no lexicon understood, then fold what survives verification into the
    families. Returns what the page says about it: how many reviews were offered, how many tags kept and dropped."""
    model = {"configured": ctx.research_llm is not None, "offered": 0, "kept": 0, "dropped": 0}
    if ctx.research_llm is None or not pains.get("untagged_rows"):
        return model
    labels = {fid: lexicons["rule"].labels[fid] for fid in families["rule"] if fid in lexicons["rule"].labels}
    labels.update({fid: lexicons["lexicon"].labels[fid] for fid in families["lexicon"] if fid in lexicons["lexicon"].labels})
    kept, proposed = _model_tags(ctx.research_llm, pains["untagged_rows"], labels)
    model.update(offered=len(pains["untagged_rows"]), kept=len(kept), dropped=max(0, proposed - len(kept)))
    by_family: dict[str, list[dict]] = {}
    for item in kept:
        by_family.setdefault(item["family"], []).append(item)
    for fid, items in by_family.items():
        entry = next((row for row in pains["families"] if row["id"] == fid), None)
        if entry is None:
            entry = {"id": fid, "label": labels[fid], "source": "model", "count": 0, "of": pains["negative"], "share": 0.0, "praise": 0,
                     "praise_share": None, "terms": [], "quotes": [], "llm_tagged": 0, "evidence_id": f"PAIN-{fid}"}
            pains["families"].append(entry)
        shown = {quote["evidence_id"] for quote in entry["quotes"]}
        entry["quotes"] = (entry["quotes"] + [{"evidence_id": item["row"]["evidence_id"], "text": item["row"]["text"][:360], "rating": item["row"]["rating"],
                                               "url": item["row"].get("url"), "language": item["row"].get("language")} for item in items
                                              if item["row"]["evidence_id"] not in shown])[: int(limits["max_quotes"])]
        entry["count"] += len(items)
        entry["llm_tagged"] += len(items)
        entry["share"] = round(entry["count"] / pains["negative"], 3)
    pains["families"].sort(key=lambda row: -row["count"])
    placed = {item["row"]["evidence_id"] for item in kept}  # a review the model placed is no longer "unclassified"
    pains["untagged_rows"] = [row for row in pains["untagged_rows"] if row["evidence_id"] not in placed]
    pains["untagged"] = len(pains["untagged_rows"])
    return model


def review_pain_points(ctx: RunContext, market=None, product=None, category=None, band=None) -> ToolResult:
    brief = _brief(ctx, {"market": market, "product": product, "category": category, "band": band})
    rules = selection.load_rules()
    found = _competitors(ctx, brief, rules)
    ledger, limits = ctx.ledger, rules["sample"]
    base = {**_base(brief), "source": REVIEW_SOURCE, "subject": brief.get("subject"), "subject_name": brief.get("subject_name"), "caveat": PAIN_CAVEAT}
    reviews, categories, reason = _reviews(ctx, brief)
    if reviews is None:
        data = {**base, "status": "unavailable", "reason": reason, "families": [], "negative": 0, "opportunities": []}
        ctx.results["selection_pains"], ctx.results["selection_opportunities"] = data, []
        return ToolResult("skipped", f"差评痛点未获取：{reason}。", data, [ledger.add(f"PAINS-{brief.get('subject') or 'none'}", "pain", "差评痛点", reason, None, "未获取")],
                          reason + "。可以在任务卡里选一个评论类目再跑。")
    terms = _terms(ctx, brief, rules)
    families = selection.family_set(brief["subject"], rules)
    lexicons = {"rule": selection.PainLexicon(rules), "lexicon": selection.PainLexicon.from_lexicon(ctx.scenario.raw.get("lexicon") or {})}
    text, low = reviews["text"].fillna(""), (reviews["rating"] <= 2).to_numpy()
    strict = relaxed = None
    strict_n = relaxed_n = 0
    if terms["local"] is not None and not brief.get("whole_category"):
        strict = text.str.contains(selection.terms_pattern(terms["local"]), regex=True).to_numpy()
        relaxed = text.str.contains(selection.terms_pattern(terms["local"], relax=True), regex=True).to_numpy()
        strict_n, relaxed_n = int((strict & low).sum()), int((relaxed & low).sum())
    if strict_n >= limits["min_pain_reviews"]:
        scope, mask, cap = "product", strict, None
    elif relaxed_n >= limits["min_pain_reviews"]:
        scope, mask, cap = "similar", relaxed, None
    else:
        scope, mask, cap = "category", None, int(rules["sample"]["category_cap"])
    pains = selection.tag_pains(reviews if mask is None else reviews[mask], lexicons, rules, families, cap)
    enough = pains["negative"] >= limits["min_pain_reviews"]
    pains["model"] = _with_model_tags(ctx, brief, pains, lexicons, families, limits)
    opportunities = selection.opportunities(pains["families"], [] if brief.get("whole_category") else found["rows"], rules, families.get("directions"))
    if not enough:
        for item in opportunities:
            item.update(kind="thin", label_kind="样本少", coverage=None,
                        note=f"相关差评只有 {pains['negative']} 条（要有 {limits['min_pain_reviews']} 条才下判断）：下面的归类只能当线索。")
    _register(ledger, *(row["share"] for row in pains["families"]), *((item["coverage"] or {}).get("share") for item in opportunities if item.get("coverage")))
    label = SCOPE_LABELS[scope] + (f"（随机抽样 {pains['negative']:,} 条）" if pains["sampled"] else "")
    pains.update(scope=scope, scope_label=label, categories=categories, enough=enough,
                 opportunity_rules={"top": int(rules["sample"]["top_competitors"]), "gap_below": rules["opportunity"]["gap_below"],
                                    "crowded_above": rules["opportunity"]["crowded_above"]},  # the page explains the kinds with these
                 scope_note="" if scope == "product" else f"提到这件商品本身的差评不足 {limits['min_pain_reviews']} 条，已放宽到{SCOPE_LABELS[scope]}；结论对应的是这个范围，不是单件商品。")
    status = "ok" if enough and scope == "product" else ("degraded" if enough or pains["families"] else "skipped")
    data = {**base, **pains, "status": status, "opportunities": opportunities}
    ctx.results["selection_pains"], ctx.results["selection_opportunities"] = data, opportunities
    ids = []
    for row in pains["families"]:
        ids.append(ledger.add(row["evidence_id"], "pain", f"差评问题·{row['label']}",
                              f"{row['count']} 条，占相关差评 {row['share']:.1%}；常见词：{'、'.join(row['terms'][:6])}", None, REVIEW_SOURCE))
        for quote in row["quotes"]:
            ids.append(ledger.add(quote["evidence_id"], "quote", f"差评·{row['label']}", quote["text"][:400], quote.get("url"), REVIEW_SOURCE))
    top = "、".join(f"{row['label']} {row['count']} 条" for row in pains["families"][:4])
    # a sampled scope already says how many reviews were drawn; the count is not repeated after it
    summary = (f"{SCOPE_LABELS[scope]}（随机抽样 {pains['negative']:,} 条）" if pains["sampled"] else f"{label} {pains['negative']:,} 条") + (f"：{top}。" if top else "，没有归出问题簇。")
    note = None
    if status == "skipped":
        note = f"差评痛点样本不足：{label}只有 {pains['negative']} 条，归类不出问题。"
    elif not enough:
        note = f"差评痛点样本不足：相关差评只有 {pains['negative']} 条（要有 {limits['min_pain_reviews']} 条才下判断），归类只能当线索。"
    elif scope != "product":
        note = pains["scope_note"] + ("（随机抽样）" if pains["sampled"] else "")
    return ToolResult(status, summary, data, ids, note)


TOOLS = {
    "competitor_listings": Tool("competitor_listings", "取数：竞品清单", "从商品表快照里按标题词和价格带筛出竞品：售价、评分、评论数、预估累计销量、店铺、链接。目前只有美国站（家居厨房、工具与家装、全美妆）有商品表。",
                                _schema(ARGS, []), competitor_listings, scenarios=("ecommerce",)),
    "market_structure": Tool("market_structure", "算结构：市场结构", "由竞品清单计算：竞品数量、价格四分位与分布、评分分布、评论数分层、前十集中度（用评论数占比代替市场份额）、头部品牌与评分、近 12 个月新上架占比。",
                             _schema(ARGS, []), market_structure, scenarios=("ecommerce",)),
    "search_demand": Tool("search_demand", "看需求：搜索联想词", "必应联想词（非官方接口，缓存 7 天）加竞品标题里的高频词。没有搜索量：搜索量未接入关键词工具。",
                          _schema(ARGS, []), search_demand, scenarios=("ecommerce",)),
    "review_pain_points": Tool("review_pain_points", "读差评：消费者痛点", "评论库里同类商品的 1–2 星差评归成问题簇（安装、承重、尺寸、粘胶、材质、耐用，美妆另用 13 维词典），每簇带逐字原话；再按差评次数和竞品宣称覆盖度给出差异化机会假设。",
                               _schema(ARGS, []), review_pain_points, scenarios=("ecommerce",)),
}
