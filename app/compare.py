"""The market-compare page, rebuilt as a decision layer (2026-12-01, the 需求洞察报告's MVP).

The old /api/compare put each market's mention rate and negative share side by side. Both numbers were
misleading in that shape: MARC samples every star level equally, so each market's real star distribution
is flattened to ~20% per star, and an absolute negative share read across markets presents that sampling
artefact as a market trait. The same flattening, though, leaves within-market ranks stable and even
amplifies low-star complaints — which helps surface pain points.

So this module answers only what the corpus can answer and says plainly what it cannot:

  answers   within one market, where the negative voice concentrates, turned into an opportunity
            hypothesis with a verification path and a stop condition; every number drillable to the
            reviewer's own words;
  shows     each market's star distribution as the on-page evidence of the balanced sampling;
  refuses   cross-market absolute negative shares — only ranks are compared side by side — and any
            0-100 opportunity score, because none of its three factors is computable from this corpus;
  discloses the time-window situation per market (no dates in MARC: no trend, no early warning) and
            the lexicon version with what v1 changed.
"""
from __future__ import annotations

from app.config import CATEGORY_NAMES, MARKETS

MIN_NEG_FOR_STABLE_RANK = 30  # below this a handful of reviews can flip the order
HYPOTHESES_PER_MARKET = 3
SIGNAL_LABEL = "语料信号，非用户优先级调研"

SAMPLING_NOTE = (
    "评论语料（MARC，6 语 × 21 万 = 126 万条）按 1–5 星各约 20% 平衡采样。同一变换有两种效应："
    "①各市场真实的星级分布被拉平，负面占比的绝对值不能当作该市场的真实负面率，跨市场更不可比；"
    "②所有维度受同一变换，市场内的相对位次稳健，低星抱怨被放大，反而利于发现痛点。"
    "所以本页跨市场只并排位次，市场内的数值只在市场内部使用；下面的星级分布就是采样被拉平的证据。"
)

DROP_REASONS = {
    "GLOBAL": "TikTok 样本的受众遍布多国，是混国籍样本，不进任何市场对比",
    "HK": "香港是迎客场景的收信方市场，本地没有评论语料，不进对比",
    "MO": "澳门是迎客场景的收信方市场，本地没有评论语料，不进对比",
}

# 机会假设三段式的第二、三段：每条假设都标「待验证」，验证路径和停止线按维度预置，AI 只用语料填第一段。
# 停止线的 trigger 是可当场核对的条件，threshold 是明确数字；语料没有时间字段，所以阈值都不依赖时间。
HYPOTHESES: dict[str, dict[str, str]] = {
    "efficacy": {
        "hypothesis": "把见效周期、适用肤质写清楚，用有出处的表述替代绝对承诺，可能降低下单犹豫",
        "verify": "查目标市场同类目头部商品页怎么表述功效；抽 30 条自带时间线的评论核对起效周期",
        "trigger": "头部竞品普遍已给出同等或更强的功效背书",
        "threshold": "≥5 个头部竞品（人工逐个核对）",
        "action": "不进入，改打其他维度",
    },
    "skin_reaction": {
        "hypothesis": "前置温和性证据（全成分表、敏感肌测试报告），可能降低试用门槛",
        "verify": "查同类目「敏感肌」评论与退货原因里刺激类占比；对照竞品详情页的背书方式",
        "trigger": "头部竞品已普遍带敏感肌测试背书",
        "threshold": "≥5 个头部竞品",
        "action": "不进入，或改打无香、无酒精等细分",
    },
    "price": {
        "hypothesis": "用规格组合（套装、补充装）回应价格声音，而不是直接降价",
        "verify": "对比同价位段竞品的容量单价与套装结构，算一笔到岸成本",
        "trigger": "竞品套装折算单价已低于成本线",
        "threshold": "成本测算人工核对后签字",
        "action": "不进入",
    },
    "texture_feel": {
        "hypothesis": "把用量、手法写进文案，或调整质地配方，回应黏腻、搓泥类抱怨",
        "verify": "抽 30 条质地差评，区分配方问题与预期错位",
        "trigger": "差评集中在「与描述不符」而非配方本身",
        "threshold": "预期错位占比 > 50%（人工归类）",
        "action": "先改文案预期，不动配方",
    },
    "scent": {
        "hypothesis": "把香型写明确，或补一个无香版本，回应香味不合类抱怨",
        "verify": "查香型相关差评是否集中在单一香型；问供应链无香版的排期",
        "trigger": "无香线改造周期超过一个季度",
        "threshold": "与供应链确认书面排期",
        "action": "先只改文案标注，不动生产线",
    },
    "packaging": {
        "hypothesis": "换更耐运输的包材或泵头，降低破损差评",
        "verify": "查物流差评里破损类占比；向货代索要线路破损率数据",
        "trigger": "破损类差评占比已经很低",
        "threshold": "破损提及占该品类差评 < 3%（本语料可核）",
        "action": "不进入",
    },
    "shipping_delivery": {
        "hypothesis": "前置海外仓或明示到货时间区间，回应到货慢、丢失类抱怨",
        "verify": "对比平台仓与自发货的物流差评率；问两家海外仓报价",
        "trigger": "自建仓资金回收期超过 6 个月",
        "threshold": "按头程与仓储报价测算",
        "action": "不进入，先改到货承诺文案",
    },
    "size_quantity": {
        "hypothesis": "把实际用量与可用次数写进主图和五点，回应量少、比想象小类抱怨",
        "verify": "看头部竞品主图是否已标注用量",
        "trigger": "头部竞品已全部标注",
        "threshold": "≥5 个头部竞品",
        "action": "不构成差异，不进入",
    },
    "quality": {
        "hypothesis": "提高被点名的关键部件规格，或提供以换代修",
        "verify": "把差评按部件归类，确认是否集中在同一处",
        "trigger": "更换部件成本超过售价 10%",
        "threshold": "按 BOM 成本测算",
        "action": "不进入",
    },
    "authenticity": {
        "hypothesis": "明示生产日期与防伪查询入口，回应疑似假货、临期类抱怨",
        "verify": "查差评里真假与批次类占比；排查店铺是否混入跟卖",
        "trigger": "渠道已可控、占比极低",
        "threshold": "真假类提及 < 2%（本语料可核）",
        "action": "不进入",
    },
    "customer_service": {
        "hypothesis": "补目标语言的客服时段与退换流程说明",
        "verify": "查差评里联系不上、拒退类占比；核店铺后台工单量",
        "trigger": "工单量长期低于每周 5 单",
        "threshold": "以店铺后台工单数为准",
        "action": "不进入",
    },
    "longevity": {
        "hypothesis": "把持妆、持效时长写具体，回应掉得快类抱怨",
        "verify": "抽 30 条持久类差评，确认是配方还是用法预期",
        "trigger": "与用法相关的占比 > 50%（人工归类）",
        "threshold": "30 条人工归类",
        "action": "先改用法说明",
    },
    "appearance_design": {
        "hypothesis": "按目标市场审美调整主图与配色表述",
        "verify": "对比同类目头部商品的主图风格",
        "trigger": "外观类差评占比本身很低",
        "threshold": "外观类负面 < 5%（本语料可核）",
        "action": "不进入",
    },
    "default": {
        "hypothesis": "针对该维度做一次小步改法：先文案，后供应链",
        "verify": "抽 30 条该维度差评人工归类",
        "trigger": "人工复核后该维度证据不足",
        "threshold": "30 条",
        "action": "不进入",
    },
}

# 跨市场格子只允许位次与布尔标记。guard() 在响应出口检查，防止以后的改动把可比数值漏进跨市场视图。
FORBIDDEN_CELL_KEYS = {"share", "neg_share", "mentions", "neg", "n", "p"}


def _meta(market: str, side: dict) -> dict:
    """What the page needs to state its own caveat for one market: n, sources, stars, time window."""
    sources = side.get("sources") or {}
    review_sources = {s for s in sources if s in ("amazon", "amazon_beauty_2023")}
    mixed = len(review_sources) > 1
    star = side.get("star_dist")
    dates = side.get("date_range")
    meta = {
        "name": MARKETS[market]["name"],
        "n": side["rows"],
        "with_rating": side.get("with_rating", 0),
        "neg_rows": side.get("neg_rows", 0),
        "sources": sources,
        "mixed_sample": mixed,
        "balanced_sample": bool(star and not mixed and set(sources) <= {"amazon"}),
        "star_dist": star,
        "date_range": dates,
        "time_note": f"时间窗 {dates[0]} 到 {dates[1]}。" if dates else "该语料没有时间字段，无法判断某个维度是否在飙升，本页不伪造趋势，也不做预警。",
        "data_status": "no_consumer_voice" if side["rows"] == 0 else ("consumer_voice_mixed_sources" if mixed else "consumer_voice"),
    }
    if star:  # the balanced-sampling check: deviation from a uniform 20% per star
        meta["star_deviation"] = round(max(abs(value["p"] - 0.2) for value in star["stars"].values()), 4)
    return meta


def within_market_rank(market: str, side: dict) -> dict:
    """The question the corpus can answer: where does this market's negative voice concentrate?

    Ranked by how many negative texts mention the aspect; a text may mention several aspects, so the
    counts add up to more than the number of negative texts. All numbers here stay inside the market."""
    name = MARKETS[market]["name"]
    aspects = sorted((row for row in side["aspects"] if row["neg"] > 0), key=lambda row: (-row["neg"], -row["mentions"], row["aspect"]))
    total_neg = sum(row["neg"] for row in aspects) or 1
    examples = side.get("examples_neg") or {}
    rank = []
    for number, row in enumerate(aspects, 1):
        rank.append(
            {
                "rank": number,
                "aspect": row["aspect"],
                "label_zh": row["label_zh"],
                "neg": row["neg"],
                "mentions": row["mentions"],
                "share": row["share"],
                "neg_share": row["neg_share"],
                "neg_of_all_neg": round(row["neg"] / total_neg, 4),
                "low_sample": row["neg"] < MIN_NEG_FOR_STABLE_RANK,
                "negated": row.get("negated", 0),
                "examples": (examples.get(row["aspect"]) or [])[:3],
            }
        )
    return {
        "title": f"{name}市场负面声音集中在哪几个维度？",
        "n": side["rows"],
        "neg_rows": side.get("neg_rows", 0),
        "signal_label": SIGNAL_LABEL,
        "method": "位次按「该维度被负面评论提及的条数」排，一条评论可提及多个维度；负面占比只在该市场内部有意义。",
        "reason": None if side["rows"] else "这个市场没有消费者评论语料（只有商品文案），位次显示为“—”。",
        "rank": rank,
    }


def rank_matrix(markets: list[str], sides: dict, metas: dict) -> dict:
    """The cross-market view: each aspect's within-market ranks side by side, and nothing else.

    A rank is a structure, not a quantity — it survives the balanced sampling, which is exactly why the
    page may compare ranks across markets and may not compare absolute rates."""
    columns = [{"market": market, "name": metas[market]["name"], "n": metas[market]["n"]} for market in markets]
    neg_rank, mention_rank = {}, {}
    for market in markets:
        aspects = sides[market]["aspects"]
        by_neg = sorted((r for r in aspects if r["neg"] > 0), key=lambda r: (-r["neg"], r["aspect"]))
        neg_rank[market] = {r["aspect"]: i for i, r in enumerate(by_neg, 1)}
        by_share = sorted(aspects, key=lambda r: (-r["share"], r["aspect"]))
        mention_rank[market] = {r["aspect"]: i for i, r in enumerate(by_share, 1)}
    ids = sorted({a for market in markets for a in neg_rank[market]}, key=lambda a: min(neg_rank[m][a] for m in markets if a in neg_rank[m]))
    cells = {}
    for aspect in ids:
        cells[aspect] = {}
        for market in markets:
            if aspect not in neg_rank[market]:
                cells[aspect][market] = None
                continue
            row = next(r for r in sides[market]["aspects"] if r["aspect"] == aspect)
            cells[aspect][market] = {"neg_rank": neg_rank[market][aspect], "mention_rank": mention_rank[market].get(aspect), "low_sample": row["neg"] < MIN_NEG_FOR_STABLE_RANK}
    return {
        "note": "跨市场只并排市场内位次（1 = 该市场最靠前），不并排可相加的绝对百分比：语料按星级平衡采样拉平，绝对负面率不可比。",
        "columns": columns,
        "aspects": ids,
        "cells": cells,
    }


def _hypotheses(market: str, rank: list[dict]) -> list[dict]:
    """The three-part card: corpus signal → opportunity hypothesis (unverified) → verification with a stop line."""
    name = MARKETS[market]["name"]
    cards = []
    for entry in rank[:HYPOTHESES_PER_MARKET]:
        tpl = HYPOTHESES.get(entry["aspect"], HYPOTHESES["default"])
        cards.append(
            {
                "market": market,
                "market_name": name,
                "aspect": entry["aspect"],
                "label_zh": entry["label_zh"],
                "signal": f"{name}市场负面提及集中在「{entry['label_zh']}」：{entry['neg']} 条负面提及，市场内位次第 {entry['rank']}。{SIGNAL_LABEL}；高频不等于最值得做。",
                "hypothesis": f"{tpl['hypothesis']}（机会假设，待验证）",
                "verify": tpl["verify"],
                "stop": {"trigger": tpl["trigger"], "threshold": tpl["threshold"], "action": tpl["action"]},
                "low_sample": entry["low_sample"],
                "evidence_id": entry["examples"][0]["evidence_id"] if entry["examples"] else None,
            }
        )
    return cards


def _red_flags(markets: list[str], metas: dict, within: dict, dict_version: str) -> list[dict]:
    """The data-reliability flags, computed from what this response actually contains."""
    flags = [
        {"kind": "sampling", "level": "red", "text": "各评论市场按 1–5 星约 20% 平衡采样：跨市场绝对负面率不可比，本页跨市场只比位次。"},
        {"kind": "score", "level": "red", "text": "严重度、可解决性、竞争空白都算不出：机会分三因子无一可从本语料得到，本页不给任何分数，只给待验证假设。"},
        {"kind": "dict", "level": "yellow", "text": f"维度词典 {dict_version}：只排除常见夸奖式否定，各语言命中宽度不同，提及数是近似。"},
    ]
    for market in markets:
        meta = metas[market]
        if meta["n"] and not meta["date_range"]:
            flags.append({"kind": "time", "level": "yellow", "text": f"{meta['name']}语料没有时间字段：无法判断维度声量是否在飙升，也不做预警。"})
        if meta["mixed_sample"]:
            flags.append({"kind": "sample", "level": "yellow", "text": f"{meta['name']}混了 {'、'.join(sorted(meta['sources']))} 几个来源，星级与负面占比口径不一致，只看该市场内部位次。"})
        if meta["n"] == 0:
            flags.append({"kind": "coverage", "level": "yellow", "text": f"{meta['name']}没有消费者评论（只有商品文案）：位次一列显示为“—”。"})
        for entry in within[market]["rank"][:HYPOTHESES_PER_MARKET]:
            if entry["low_sample"]:
                flags.append({"kind": "sample", "level": "yellow", "text": f"{meta['name']}的「{entry['label_zh']}」负面提及仅 {entry['neg']} 条（< {MIN_NEG_FOR_STABLE_RANK}），位次不稳。"})
    return flags


def guard(response: dict) -> dict:
    """The cross-market blocker: the rank matrix may carry ranks and flags only, never a comparable rate."""
    for aspect, by_market in response["rank_matrix"]["cells"].items():
        for market, cell in by_market.items():
            if not cell:
                continue
            if set(cell) & FORBIDDEN_CELL_KEYS or any(isinstance(value, float) for value in cell.values()):
                raise ValueError(f"跨市场视图泄漏了可比数值：{aspect}/{market} -> {cell}")
    return response


def build(store, category: str, markets: list[str]) -> dict:
    known = [m for m in markets if m in MARKETS and m not in DROP_REASONS]
    dropped = {m: DROP_REASONS.get(m, "没有这个市场代码") for m in markets if m not in known}
    sides = {market: store.side(market, category) for market in known}
    metas = {market: _meta(market, side) for market, side in sides.items()}
    within = {market: within_market_rank(market, side) for market, side in sides.items()}
    scenario = store.scenarios.get("ecommerce")
    dict_version = (scenario.raw.get("lexicon_version") if scenario else None) or "v0"
    response = {
        "category": category,
        "category_name": CATEGORY_NAMES.get(category, category),
        "markets": known,
        "dropped_markets": dropped,
        "market_names": {market: MARKETS[market]["name"] for market in known},
        "rows": {market: sides[market]["rows"] for market in known},
        "meta": metas,
        "sampling_note": SAMPLING_NOTE,
        "signal_label": SIGNAL_LABEL,
        "dict_version": dict_version,
        "dict_note": "词典 v1 的改动：问题类维度新增夸奖式否定排除（「温和不刺激」不再计入刺激过敏的提及数）；负面占比按情感标签计算，不受词典影响。",
        "within_market": within,
        "rank_matrix": rank_matrix(known, sides, metas),
        "hypotheses": {market: _hypotheses(market, within[market]["rank"]) for market in known},
        "red_flags": _red_flags(known, metas, within, dict_version),
        "comparability": {
            "cross_market_absolute_neg_share": "not_comparable",
            "reason": SAMPLING_NOTE,
            "allowed": ["市场内数值与位次", "跨市场位次与结构并排"],
        },
    }
    return guard(response)
