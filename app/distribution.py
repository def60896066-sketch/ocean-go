"""Stage 5, distribution assist.

Input : the scenario (its channel table), the target market and subject; for 卖货 the insights (with the
        mismatch card) and the hashtag counts built from the TikTok sample (build/tiktok_hashtags.json)
Process: pick the platforms and local notes for the market; propose hashtags that actually occurred in the
         sample (卖货 only, the only scenario with a social sample); assemble a pre-publish checklist from the
         evidence; write a Zhihu "想法" draft that carries the card back to the community; list the Zhihu
         questions this person could answer (zhihu_questions)
Output: one JSON document. The official API has no publishing capability, so nothing here posts anything.
"""
from __future__ import annotations

import re

from app.config import MARKETS
from app.scenario import Scenario
from app.zhihu import ZhihuError

COMMON_CHECKS = [
    {"id": "claims", "title": "宣称风险已人工复核", "detail": "命中只是提示，不等于违规"},
    {"id": "limits", "title": "字数和标签数量在上限内", "detail": "见上面各平台的限制；平台规则会调整，以后台为准"},
    {"id": "publish", "title": "发布由人完成", "detail": "官方接口没有发布能力，系统只给建议和草稿"},
]


def zhihu_questions(store, scenario: Scenario, market: str, subject, recalled: list[dict] | None = None) -> dict:
    """Questions on Zhihu this person could answer, so that the findings go back to the community.

    Two sources, both real and linked:
      recalled   the questions under which 问过来人 found answers (their titles, and the votes of the answer)
      topic      the open API's 问题推荐 for the scenario's `zhihu_topic`, of which only the questions whose
                 title carries the topic's first word and one of its other words are kept. The recommender
                 matches single words, so a market name in the topic brings back that country's politics; the
                 topic is written with trade words only, and this filter is the second line.
    Nothing is invented: without a secret, or when nothing relevant comes back, the note says so."""
    client = getattr(store, "zhihu", None)  # the pipeline tests' stand-in stores have no client: as good as unconfigured
    configured = bool(client and client.configured)
    result = {"configured": configured, "topic": None, "questions": [], "recommended": 0, "note": ""}
    questions: dict[str, dict] = {}
    for row in recalled or []:
        question = dict(row)
        question["via"] = "问过来人召回的回答"
        questions.setdefault(question["url"], question)
    topic = scenario.topic_query(market, subject)
    result["topic"] = topic
    if not configured:
        result["note"] = "知乎 Access Secret 未配置：没有取问题推荐。" + ("问过来人召回的问题照常列出。" if questions else "")
    elif topic:
        terms = [term for term in re.split(r"[\s，,、/]+", topic) if term]
        try:
            found = (client.question_recommendations(topic, 10).get("data") or {}).get("Items") or []
        except ZhihuError as error:
            found = []
            result["note"] = f"问题推荐没有取到（{error.code}：{error.message[:60]}）。"
        result["recommended"] = len(found)
        for item in found:
            title = re.sub(r"\s*-\s*知乎\s*$", "", str(item.get("Title") or "")).strip()
            url = str(item.get("Url") or "").split("?")[0]
            relevant = bool(title and url and terms[0] in title and (len(terms) == 1 or any(term in title for term in terms[1:])))
            if relevant:
                questions.setdefault(url, {"title": title, "url": url, "votes": None, "via": f"按主题「{topic}」推荐"})
    result["questions"] = list(questions.values())[:8]
    if configured and not result["note"]:
        if topic and result["recommended"] and not any(q["via"].startswith("按主题") for q in result["questions"]):
            result["note"] = f"接口按主题「{topic}」推荐了 {result['recommended']} 个问题，标题里没有带相关词的，没有列出。"
        elif result["recommended"]:
            result["note"] = f"接口按主题「{topic}」推荐了 {result['recommended']} 个问题，列出标题里带相关词的；推荐按单个词匹配，由你判断哪个值得答。"
        else:
            result["note"] = "接口按主题没有推荐出问题。" if topic else ""
    return result


def plan(store, market: str, category: str, scenario_id: str = "ecommerce", recalled_questions: list[dict] | None = None) -> dict:
    scenario: Scenario = store.scenarios[scenario_id]
    subject = scenario.subject(category)
    rules = scenario.channels
    market_rule = (rules.get("markets") or {}).get(market, {})
    receiver = scenario.receiver_label(market)
    platforms = []
    for platform_id in market_rule.get("platforms", []):
        rule = (rules.get("platforms") or {}).get(platform_id) or (rules.get("extra_channels") or {}).get(platform_id) or {"name": platform_id}
        platforms.append({"id": platform_id, **rule})
    base = {
        "market": market,
        "market_name": MARKETS.get(market, {}).get("name", market),
        "category": subject.id,
        "category_name": subject.name,
        "scenario": scenario.id,
        "receiver": receiver,
        "language": scenario.receiver_language or MARKETS.get(market, {}).get("language"),
        "platforms": platforms,
        "local_notes": market_rule.get("local_notes", []),
        "zhihu_questions": zhihu_questions(store, scenario, market, subject, recalled_questions),
    }
    if scenario_id == "ecommerce":
        insight = store.insight(market, subject.id)
        tags = store.tiktok_hashtags()
        source_list = tags.get("beauty" if subject.id == "beauty" else "all") or []
        aspects = insight.get("aspects") or []
        complained = sorted((a for a in aspects if a["neg_share"] and a["mentions"] >= 30), key=lambda a: -a["neg_share"])[:4]
        return {
            **base,
            "hashtag_candidates": {
                "tags": [item["tag"] for item in source_list[:12]],
                "source": tags.get("note", ""),
                "caveat": "这些是 TikTok 样本里实际出现过的标签，以英文为主，不是目标市场的本地化标签。换成目标语言前要先在当地平台上核实。",
            },
            "checks": [
                {"id": "evidence", "title": "每个卖点都能回溯到证据编号", "detail": "内容策略里的 lead_with 和 address 两栏都带 evidence 字段"},
                {"id": "pain", "title": "详情页回应了这个市场抱怨最多的方面", "detail": "、".join(f"{a['label_zh']}（负面占比 {a['neg_share']:.0%}）" for a in complained) or "证据不足"},
                *COMMON_CHECKS,
            ],
            "zhihu_idea": zhihu_idea(insight.get("mismatch") or {}, scenario, market, subject, scenario.sender_side_label,
                                    pain_points=insight.get("pain_points") or [], rows=(insight.get("overview") or {}).get("rows_consumer")),
            "caveats": ["平台字数和标签数量是公开的常见上限，以各平台后台的现行规则为准", "local_notes 是经验提示，不是从数据里得出的结论"],
        }
    card = store.web_card(scenario.id, market, subject.id)
    ready = card.get("status") == "ok"
    only_receiver = [entry["label_zh"] for entry in card.get("only_overseas") or []] if ready else []
    return {
        **base,
        "hashtag_candidates": {"tags": [], "source": "", "caveat": "这个场景没有社媒样本，不给标签候选；标签按当地平台的实际用法人工挑选。"},
        "checks": [
            {"id": "evidence", "title": "每个要点都能回溯到证据编号", "detail": "内容策略里的 lead_with 和 add_points 都带 evidence 字段"},
            {"id": "gaps", "title": f"只有{receiver}在意的方面都写进了文案", "detail": "、".join(only_receiver) or (f"没有出错位卡：{card.get('reason')}" if not ready else "错位卡上没有这样的方面")},
            *COMMON_CHECKS,
        ],
        "zhihu_idea": zhihu_idea(card if ready else {}, scenario, market, subject, scenario.sender_side_label, rows=card.get("receiver_rows")),
        "caveats": ["字数是常见建议或公开上限，以各平台现行规则为准", "local_notes 是经验提示，不是从数据里得出的结论"],
    }


def zhihu_idea(mismatch: dict, scenario: Scenario, market: str, subject, sender_label: str, pain_points: list | None = None, rows: int | None = None) -> dict:
    """A draft the user can post manually. Every line is read off the card."""
    receiver = scenario.receiver_label(market)
    values = {"market": MARKETS[market]["name"], "subject": subject.name, "place": scenario.values(market, subject)["place"], "sender": sender_label,
              "rows": f"{rows:,}" if rows else "若干"}

    def line(entry: dict) -> str:
        return f"- {entry['label_zh']}：{receiver}提及 {entry['overseas_share']:.0%}，{sender_label}提及 {entry['domestic_share']:.0%}"

    lines = [f"# {scenario.idea_title.format(**values)}", "", scenario.idea_source.format(**values)]
    lines += ["", "## 两边都在意", *([line(e) for e in mismatch.get("both_care", [])] or ["- 证据不足"])]
    lines += ["", f"## 只有{receiver}在意", *([line(e) for e in mismatch.get("only_overseas", [])] or ["- 证据不足"])]
    lines += ["", f"## 只有{sender_label}在意", *([line(e) for e in mismatch.get("only_domestic", [])] or ["- 证据不足"])]
    if pain_points:
        lines += ["", f"## {MARKETS[market]['name']}用户抱怨最多的事"]
        for cluster in pain_points[:3]:
            label = "、".join(a["label_zh"] for a in cluster.get("aspects", [])) or "未归类"
            quote = cluster["quotes"][0]["text"] if cluster.get("quotes") else ""
            lines.append(f"- {label}（{cluster['rows']:,} 条）{('：' + quote) if quote else ''}（证据 {cluster['insight_id']}）")
    lines += ["", "> 内容仅用于研究演示；数字均可在系统里回溯到原文。"]
    return {"format": "markdown", "text": "\n".join(lines), "note": "手动发布到知乎想法或文章；官方接口没有发布能力"}
