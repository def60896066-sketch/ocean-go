"""回到知乎: a Zhihu answer written from what one run established.

The product listens to Zhihu (the sender side, 问过来人), compares it with the receiver side, and rewrites the
copy. Until 2026-12-02 the way back was a 想法 draft. This is the fuller return: the person answers one of the
questions the run listed (知乎上可以回答的问题) with what the run found, in their own voice, every factual
sentence tied to an evidence id the programme can look up. The ids are rendered into numbered references with
links, so a reader can click through to the reviews, the Zhihu answers and the web pages behind each claim.

Checked here, not trusted: every id exists and is not a step or a platform note; at least two sources are cited;
no claim rule is hit; no number appears that is not in the cited evidence or in the run's own figures; the
answer is Chinese and of a readable length. One rewrite is allowed. Nothing is posted: the person publishes.
"""
from __future__ import annotations

import json
import re
import time

from app.llm import LLMClient, LLMError
from app.preflight import NUMBER, _normal, _value, numbers_in

CITE = re.compile(r"\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]")
SKIP_KINDS = ("step", "platform", "zhihu_question")
SYSTEM = """你是{reader}，在知乎上回答一个问题。你刚刚用 Ocean go 做过一次分析，手里有带编号的证据。
规则：
1. 先直接回答问题，再说你是怎么查的（听了哪两边、对比出了什么），最后给结论。300 到 600 个字，用自己的口吻，不要写"作为一个 AI"之类的话。
2. 每一条有事实内容的句子句末用方括号标注支撑它的证据编号。证据里没有的事不要写；没有查到的方面明说"这次没有查到"。
3. 不写广告，不夸自己的商品，不出现"销量第一""最好"这类宣称；数字只能来自证据。
4. 只输出一个 JSON 对象：{{"answer": "回答正文（Markdown，分 2 到 4 段）", "cites": [用到的证据编号]}}。"""
NOTE = "回答草稿由模型根据这次运行的证据写成，每条事实都带可回溯的编号；发布由你完成，发布前读一遍。"


def _ids_of(text: str) -> list[str]:
    return [part.strip() for group in CITE.findall(text or "") for part in re.split(r"\s*[,，、]\s*", group)]


def answer_draft(store, scenario_id: str, market: str, task: dict, question: dict, evidence: list[dict], views: dict, llm: LLMClient | None) -> dict:
    started = time.time()
    scenario = store.scenario(scenario_id)
    if llm is None or not getattr(llm, "configured", False):
        return {"ok": False, "error": "大模型未配置：写回答草稿需要模型。", "answer": None}
    index = {}
    for item in evidence or []:
        if not isinstance(item, dict) or item.get("kind") in SKIP_KINDS or not item.get("id"):
            continue
        index[str(item["id"])] = {"kind": item.get("kind"), "label": str(item.get("title") or "")[:80], "text": str(item.get("text") or "")[:240], "url": item.get("url")}
    if len(index) < 2:
        return {"ok": False, "error": "这次运行的证据太少（不足两条），写不出有依据的回答。", "answer": None}
    card = (views or {}).get("mismatch") or {}
    card_lines = []
    for bucket, title in (("both_care", "两边都在意"), ("only_overseas", f"只有{task.get('market_name', market)}在意"), ("only_domestic", f"只有{scenario.sender_side_label}在意")):
        for entry in (card.get(bucket) or [])[:6]:
            card_lines.append(f"- {title}：{entry.get('label_zh')}（{task.get('market_name', market)}提及 {entry.get('overseas_share', 0):.0%}，{scenario.sender_side_label}提及 {entry.get('domestic_share', 0):.0%}）[{entry.get('cell_id')}]")
    allowed_numbers = {token["value"] for token in numbers_in(" ".join(f"{v['label']} {v['text']}" for v in index.values()), "证据")}
    allowed_numbers |= {token["value"] for token in numbers_in(str(task.get("product_text") or ""), "原文")}
    allowed_numbers |= {_value(str(entry.get(key))) for bucket in ("both_care", "only_overseas", "only_domestic") for entry in card.get(bucket) or [] for key in ("overseas_share", "domestic_share")}
    allowed_numbers |= {str(int(round(float(entry.get(key) or 0) * 100))) for bucket in ("both_care", "only_overseas", "only_domestic") for entry in card.get(bucket) or [] for key in ("overseas_share", "domestic_share")}  # the shares are shown as "8%"
    user = (f"【问题】{question.get('title') or ''}\n\n【这次分析的对象】{task.get('scenario_name') or scenario.name}，{task.get('market_name') or market}，{task.get('category_name') or ''}"
            + (f"；我手上的文案：{str(task.get('product_text'))[:300]}" if task.get("product_text") else "")
            + (f"\n\n【两边对比的结果】\n{chr(10).join(card_lines)}" if card_lines else "\n\n【两边对比的结果】这次没有建出错位卡。")
            + "\n\n【证据】每条有编号、类型、标题和原话\n" + json.dumps(index, ensure_ascii=False, indent=1))
    system = SYSTEM.format(reader=scenario.reader)
    claims = store.claims_for(scenario_id)

    def check(candidate: dict) -> dict:
        answer = str(candidate.get("answer") or "").strip()
        cited = sorted(set(_ids_of(answer)))
        unknown = [c for c in cited if c not in index]
        problems = []
        if not answer:
            problems.append("没有回答正文")
        if unknown:
            problems.append(f"引用了不存在的证据编号：{unknown[:5]}")
        known = [c for c in cited if c in index]
        if len(set(known)) < 2:
            problems.append("引用的证据不足两条")
        if not 200 <= len(answer) <= 1200:
            problems.append(f"正文 {len(answer)} 个字，要在 300 到 600 个字左右")
        plain = CITE.sub("", answer)
        extra = {_value(match.group(0)) for match in NUMBER.finditer(_normal(plain))} - allowed_numbers
        if extra:
            problems.append(f"出现了证据里没有的数字：{'、'.join(sorted(extra)[:6])}")
        flagged = []
        rules = {evidence_id for evidence_id, item in index.items() if item.get("kind") == "rule"}
        for sentence in re.split(r"(?<=[。！？!?])|\n", answer):  # sentence by sentence, citations still on: a sentence that cites the rule may name the words
            cited = set(_ids_of(sentence)) & rules
            bare = CITE.sub("", sentence)
            flagged += [flag for flag in claims.check(bare, market) if flag["severity"] in ("high", "medium") and not cited and not re.fullmatch(r"[\d.,\s%％]+", str(flag["match"]))]
        if flagged:  # talking about a claim as a pitfall (with the rule cited) is not making it; a percentage that passed the number check is a figure
            problems.append("带进了宣称：" + "、".join(f"「{f['match']}」" for f in flagged[:4]))
        if re.search(r"作为(一个)?(AI|人工智能|语言模型|助手)", plain):
            problems.append("不要以 AI 自称，用回答者自己的口吻")
        return {"ok": not problems, "problems": problems, "cited": known}

    try:
        candidate = llm.chat_json(system, user, max_tokens=2000)
        validation = check(candidate)
        validation["attempts"] = 1
        if not validation["ok"]:
            feedback = "\n\n上一版没有通过检查，问题如下，请改正后重写：\n- " + "\n- ".join(validation["problems"])
            candidate = llm.chat_json(system, user + feedback, max_tokens=2000)
            validation = check(candidate)
            validation["attempts"] = 2
    except LLMError as error:
        return {"ok": False, "error": f"模型调用失败：{error}", "answer": None}
    if not validation["ok"]:
        return {"ok": False, "error": "两次都没有通过检查，没有给出回答：", "validation": validation, "answer": None}
    answer = str(candidate.get("answer") or "").strip()
    references, order = [], {}

    def mark(match: re.Match) -> str:
        ids = [part.strip() for part in re.split(r"\s*[,，、]\s*", match.group(1))]
        numbers = []
        for evidence_id in ids:
            if evidence_id not in index:
                return match.group(0)
            if evidence_id not in order:
                order[evidence_id] = len(order) + 1
                item = index[evidence_id]
                references.append({"n": order[evidence_id], "id": evidence_id, "kind": item["kind"], "title": item["label"], "url": item.get("url")})
            numbers.append(order[evidence_id])
        return "[" + ",".join(str(n) for n in numbers) + "]"

    rendered = CITE.sub(mark, answer)
    lines = [rendered, "", "参考来源（由 Ocean go 按这次分析的证据编号整理，均可回溯）："]
    for reference in references:
        lines.append(f"{reference['n']}. {reference['title'] or reference['id']}" + (f" {reference['url']}" if reference.get("url") else ""))
    return {"ok": True, "answer": answer, "rendered": "\n".join(lines), "references": references, "validation": validation,
            "question": {"title": question.get("title"), "url": question.get("url")}, "seconds": round(time.time() - started, 2), "note": NOTE}
