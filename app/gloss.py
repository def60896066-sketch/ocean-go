"""对照稿: what each sentence of a draft in another language says, for the person who ordered the copy.

A seller in Shenzhen cannot judge a Japanese or German listing by reading it, and until 2026-12-02 the product
gave them nothing to judge it by (the docs list "业务人员读不懂外文稿" as the open gap; the reply templates
that circulate among exporters come in English and Chinese side by side, which is the same need).

The program splits every field into sentences and numbers them; the model translates by number. So there is
no pointer for the model to get wrong: a gloss belongs to the sentence it was asked about, or it is missing.
What it can still get wrong is checked here, sentence by sentence:
    numbers   every number in a gloss must be in its sentence (30ml stays 30; nothing new appears)
    claims    a gloss must not claim what its sentence does not (the scenario's claim rules, run on both)
    language  a gloss is Chinese
    coverage  every sentence gets a gloss; the ones that come back empty or bad are asked for once more
The same call asks which sentence of the person's own copy each sentence rewrites (orig), or none. An index
out of range is reported as none, never guessed.
Without a model there are no glosses and the reply says so; a Chinese draft needs none and says so too.
"""
from __future__ import annotations

import re
import time

from app import content
from app.llm import LLMClient, LLMError
from app.preflight import CITE, numbers_in

IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")
LETTER = re.compile(r"[A-Za-z\u00C0-\u024F\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
ENDINGS = "。！？!?…"
# A Latin full stop ends a sentence unless it closes a unit ("30ml.") or one of these abbreviations.
NOT_AN_END = re.compile(r"(?:\d[\d.,]*\s?(?:ml|l|g|kg|mg|oz|fl\.?\s?oz|lb|lbs|pcs?|cm|mm|m|km|w|kw|v|mah|wh|hz|in|ft|yd|ct|ctn|hq|gp)|e\.g|i\.e|etc|vs|approx|Mr|Mrs|Ms|Dr|No|St|co|ltd|inc)\.$", re.IGNORECASE)
LIST_MARKER = re.compile(r"(?:\d{1,2}[.、)）]|[-•*])")
# The fields a reader sees, in reading order: the three artifacts share this list (hashtags and notes are not prose).
FIELDS = ("title", "subject", "greeting", "bullets", "body", "description")
SYSTEM = """你是{language}稿的中文读稿助手。下单的业务人员读不懂{language}，要靠你写的中文意思判断这份稿子写得好不好。
规则：
1. 逐句给出中文意思，编号照抄，一句不漏。说人话：让不懂外语的人一眼看懂这句话对顾客说了什么。
2. 数字照抄原句，不换算、不四舍五入、不增不减，用阿拉伯数字。
3. 只翻译，不发挥：原句没有说的功效、承诺、评价、数量，中文里一个字都不要多。
4. orig 写这一句改自用户原文的第几句（编号列表），对不上任何一句就写 []。
只输出一个 JSON 对象：{{"glosses": [{{"n": 1, "zh": "中文意思", "orig": [2]}}]}}，glosses 的条数和给出的句子一样多。"""
NOTE = "中文意思是给读稿用的：程序核对了每句的数字和原句一致、没有多出原句没有的说法；发布用外文。"


def sentences(text: str) -> list[str]:
    """The sentences of one field. The citation brackets after a sentence stay with it; a line break ends a
    sentence; a Latin full stop ends one only when followed by a space or the end ("30ml." is not a sentence end)."""
    text = str(text or "").strip()
    out, start, i, size = [], 0, 0, len(text)
    while i < size:
        char = text[i]
        latin_stop = char == "." and (i + 1 == size or text[i + 1].isspace()) and not NOT_AN_END.search(text[:i + 1])
        if not (char in ENDINGS or char == "\n" or latin_stop):
            i += 1
            continue
        i += 1
        while i < size and text[i] in ENDINGS:
            i += 1
        while i < size and text[i] in " \t":
            i += 1
        while True:
            found = CITE.match(text, i)
            if not found:
                break
            i = found.end()
            while i < size and text[i] in " \t":
                i += 1
        out.append(text[start:i].strip())
        start = i
        if i < size and text[i] == "\n":
            start = i = i + 1
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    # a list marker on its own line ("1.") belongs to the sentence after it
    merged: list[str] = []
    for sentence in out:
        if merged and LIST_MARKER.fullmatch(merged[-1]):
            merged[-1] = merged[-1] + " " + sentence
        else:
            merged.append(sentence)
    return [sentence for sentence in merged if sentence]


def units(draft: dict | None) -> list[dict]:
    """Every sentence of a draft with its address: field, index in a list field, and a running number."""
    out: list[dict] = []
    for field in FIELDS:
        value = (draft or {}).get(field)
        if value in (None, ""):
            continue
        for index, part in enumerate(value if isinstance(value, list) else [value]):
            out += [{"field": field, "index": index, "text": sentence} for sentence in sentences(part)]
    for number, unit in enumerate(out, 1):
        unit["n"] = number
    return out


def _chinese_share(text: str) -> float:
    """Chinese characters among the letters of a text (digits do not count): "30ml 的量" is half Chinese and reads fine."""
    letters = LETTER.findall(re.sub(r"\d", "", text))
    return sum(1 for letter in letters if IDEOGRAPH.match(letter)) / len(letters) if letters else 0.0


def problems(sentence: str, gloss: str, claims, market: str) -> list[str]:
    """Why a gloss cannot be shown as it is, or an empty list."""
    gloss = str(gloss or "").strip()
    if not gloss:
        return ["没有给出中文意思"]
    found = []
    if len(IDEOGRAPH.findall(gloss)) < 2 or _chinese_share(gloss) < 0.3:
        found.append("中文意思不是中文")
    extra = {token["value"] for token in numbers_in(gloss, "gloss")} - {token["value"] for token in numbers_in(sentence, "draft")}
    if extra:
        found.append("中文里多出了原句没有的数字：" + "、".join(sorted(extra)[:5]))
    said = {flag["rule_id"] for flag in claims.check(sentence, market)}
    added = [flag for flag in claims.check(gloss, market) if flag["rule_id"] not in said]
    if added:
        found.append("中文里多出了原句没有的说法：" + "、".join(f"{flag['match']}（{flag['title']}）" for flag in added[:3]))
    return found


def _ask(llm: LLMClient, language_name: str, source: list[str], rows: list[dict], complaints: dict[int, list[str]]) -> dict:
    """One model call: the numbered sentences (and what was wrong with their last glosses); returns n -> answer."""
    mine = "\n".join(f"{row['n']}. {row['text']}" for row in rows)
    theirs = "\n".join(f"{number}. {sentence}" for number, sentence in enumerate(source, 1)) or "（这次没有给原文）"
    fix = ""
    if complaints:
        fix = "\n\n【上一版不合格的句子，请重写】\n" + "\n".join(f"{number}：{'；'.join(notes)}" for number, notes in complaints.items())
    user = f"【用户原文】（按句编号）\n{theirs}\n\n【{language_name}稿】（按句编号；方括号里是证据编号，不用翻译）\n{mine}{fix}"
    data = llm.chat_json(SYSTEM.format(language=language_name), user, temperature=0.1, max_tokens=min(6000, 400 + 90 * len(rows)))
    answers = {}
    for item in data.get("glosses") or []:
        try:
            answers[int(item.get("n"))] = item
        except (TypeError, ValueError):
            continue
    return answers


def gloss(store, scenario_id: str, market: str, draft: dict | None, source_text: str | None, llm: LLMClient | None) -> dict:
    """Chinese glosses for every sentence of a draft. `ok` only when every sentence has a gloss that passed."""
    scenario = store.scenario(scenario_id)
    language = content.output_language(scenario, market)
    source = sentences(source_text)
    rows = units(draft)
    base = {"language": language, "language_name": content.LANGUAGE_NAMES.get(language, language or ""), "source": source, "units": rows}
    if language in (None, "zh", "yue") or not rows:
        return {**base, "ok": False, "skipped": True, "error": "稿子是中文，不需要中文意思。" if language in ("zh", "yue") else "稿子里没有句子。"}
    if llm is None or not llm.configured:
        return {**base, "ok": False, "error": "大模型未配置：给不出中文意思。"}
    started = time.time()
    name = base["language_name"]
    claims = store.claims_for(scenario_id)
    try:
        answers = _ask(llm, name, source, rows, {})
        bad: dict[int, list[str]] = {}
        for row in rows:
            answer = answers.get(row["n"]) or {}
            notes = problems(row["text"], answer.get("zh"), claims, market)
            row.update(zh=str(answer.get("zh") or "").strip(), orig=_orig(answer.get("orig"), len(source)), ok=not notes, problem="；".join(notes) or None)
            if notes:
                bad[row["n"]] = notes
        if bad:  # once more, only for what failed, telling it why
            again = _ask(llm, name, source, [row for row in rows if row["n"] in bad], bad)
            for row in rows:
                if row["n"] not in bad:
                    continue
                answer = again.get(row["n"]) or {}
                notes = problems(row["text"], answer.get("zh"), claims, market)
                row.update(zh=str(answer.get("zh") or "").strip(), orig=_orig(answer.get("orig"), len(source)), ok=not notes, problem="；".join(notes) or None)
    except LLMError as error:
        return {**base, "ok": False, "error": f"模型没有给出可用的中文意思：{str(error)[:160]}"}
    failed = [row for row in rows if not row["ok"]]
    return {**base, "ok": not failed, "coverage": {"total": len(rows), "glossed": len(rows) - len(failed), "failed": len(failed)},
            "new": sum(1 for row in rows if not row["orig"]), "seconds": round(time.time() - started, 2), "note": NOTE}


def _orig(value, size: int) -> list[int]:
    """The sentences of the source a draft sentence rewrites: only indexes that exist, each once, in order."""
    if not isinstance(value, list):
        return []
    seen = sorted({int(number) for number in value if isinstance(number, int) and 1 <= number <= size})
    return seen


def gloss_quotes(llm: LLMClient | None, texts: list[str], language_name: str) -> dict:
    """Chinese for evidence quoted in another language (a review, a web page): by number, numbers kept. For reading only."""
    texts = [str(text or "").strip() for text in texts if str(text or "").strip()]
    if not texts:
        return {"ok": True, "glosses": {}}
    if llm is None or not llm.configured:
        return {"ok": False, "error": "大模型未配置：给不出中文意思。", "glosses": {}}
    rows = [{"n": number, "text": text} for number, text in enumerate(texts, 1)]
    try:
        answers = _ask(llm, language_name, [], rows, {})
    except LLMError as error:
        return {"ok": False, "error": f"模型没有给出可用的中文意思：{str(error)[:160]}", "glosses": {}}
    glosses = {}
    for row in rows:
        answer = answers.get(row["n"]) or {}
        text = str(answer.get("zh") or "").strip()
        extra = {token["value"] for token in numbers_in(text, "gloss")} - {token["value"] for token in numbers_in(row["text"], "quote")}
        glosses[row["n"]] = {"zh": text, "ok": bool(text) and len(IDEOGRAPH.findall(text)) >= 2 and _chinese_share(text) >= 0.3 and not extra}
    return {"ok": True, "glosses": glosses, "note": NOTE}
