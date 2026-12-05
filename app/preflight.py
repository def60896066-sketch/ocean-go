"""发布前检查: one checklist for a piece of copy about to go out.

The checks existed already, each inside its own tool or page: the claim rules, the scenario's wording notes, the
platform limits, the inquiry's requirements, the language of a generated draft. This runs them side by side against
one text, so the person about to publish sees in one place what has to change, and sees the list change as the
draft is edited.

Nothing here judges. Every item says what it read (the words matched, the number looked for, the limit compared),
so a reader can disagree with evidence. Numbers are matched by unit family across languages: "30ml" in the source
is found as "30 mL" in the draft, but not as "30 g". A number is never called wrong, only missing from the draft or
missing from the source. The claim rules are written in Chinese and English, and since 2026-12-01 also in Japanese,
German, French and Spanish for the four shared rules; a scenario's own rules stay Chinese and English. A Traditional
draft with simplified characters gets a replace button per character from app/rules/s2t_hk.yaml, except for the few
characters with two common Traditional forms (发 → 發/髮), which a person picks.
"""
from __future__ import annotations

import re
from functools import lru_cache

from app import content, distribution
from app.config import MARKETS, RULES_DIR
from app.inquiry import asked_questions, inquiry_gap, requirements

CITE = re.compile(r"\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]")
# Full-width digits and Latin letters to their ASCII spelling, one character for one, so positions do not move and the
# Chinese punctuation around them stays as it was.
FULLWIDTH = {code: code - 0xFEE0 for code in (*range(0xFF10, 0xFF1A), *range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B), 0xFF04, 0xFF05, 0xFF0E)}
# A number with its thousands separators, never the tail of a longer one: "1,000" is one number, "5" is not in "5,500".
NUMBER = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\d.,])\d+(?:\.\d+)?(?![\d.])")
SKIP_FIELDS = ("cites", "notes", "to_confirm")


@lru_cache(maxsize=1)
def traditional_table() -> tuple[dict, dict]:
    """Simplified → Traditional (Hong Kong): one-to-one characters, and the few with two common forms."""
    import yaml
    data = yaml.safe_load((RULES_DIR / "s2t_hk.yaml").read_text(encoding="utf-8"))
    return dict(data.get("single") or {}), dict(data.get("ambiguous") or {})

# Unit families: what must agree between a number in the source and the same number in the draft. Longest spellings
# first; a Latin unit has to end a word, so "5 min" is not five metres. A currency may also stand before the number.
UNITS: list[tuple[str, str]] = [
    ("volume", r"millilitre?s?|毫升|ml"),
    ("mass", r"kilogram?s?|公斤|千克|公克|克|kg|mg|g"),
    ("length", r"centimet[e]?rs?|millimet[e]?rs?|Zentimeter|Millimeter|厘米|毫米|公尺|km|cm|mm|m"),
    ("count", r"pieces?|units?|sets?|pairs?|boxes|packs?|bottles?|sheets?|rolls?|bags?|cans?|cups?|Stücke|Stück|piezas?|pièces?|unidades?|unités?|pcs?|个|個|件|套|枚|台|臺|只|双|雙|瓶|袋|盒|条|條|张|張|片|颗|顆|块|塊|本"),
    ("days", r"days?|日間|Tage?|días|jours|天|日"),
    ("weeks", r"weeks?|星期|礼拜|禮拜|Wochen|semanas|semaines|周|週"),
    ("months", r"months?|個月|Monate|meses|mois|个月|月"),
    ("years", r"years?|Jahre|años|ans|年"),
    ("percent", r"percent|百分比|%"),
    ("discount", r"折"),
    ("times", r"times|倍|回|次|mal|veces|fois"),
    ("currency", r"US\$|USD|HK\$|HKD|MOP\$|MOP|RMB|CNY|GBP|EUR|JPY|美元|美金|欧元|日圆|日元|人民币|港币|港元|港幣|澳门元|澳門元|dollars?|euros?|Dollar|Euro|Yen|円|元|[$€£¥]"),
]
FAMILY_LABEL = {"volume": "容量", "mass": "重量", "length": "长度", "count": "数量", "days": "天数", "weeks": "周数", "months": "月数",
                "years": "年份", "percent": "比例", "discount": "折扣", "times": "次数", "currency": "金额", "#": "数字"}
# Which platforms a kind of copy is written for; the other platforms of the market are not compared.
KINDS = {"listing": {"listing", "marketplace"}, "reply": {"email"}, "post": {"note", "post", "page", "image_or_reels", "guide"}}
SEVERITY_LABEL = {"high": "高", "medium": "中", "note": "提示"}


def draft_text(draft: dict | None) -> str:
    """Everything a reader would see, in one string: no citation brackets, no model notes."""
    parts: list[str] = []
    for key, value in (draft or {}).items():
        if key in SKIP_FIELDS:
            continue
        parts += [str(part) for part in value] if isinstance(value, list) else [str(value)]
    return " ".join(parts)


def pieces(draft: dict | None, artifact: str) -> list[str]:
    """The sentences that have to carry evidence: the bullets of a listing or a post, the paragraphs of a reply."""
    draft = draft or {}
    if artifact == "reply":
        body = draft.get("body")
        return [str(part) for part in body] if isinstance(body, list) else ([str(body)] if body else [])
    bullets = draft.get("bullets")
    return [str(part) for part in bullets] if isinstance(bullets, list) else []


def _normal(text: str | None) -> str:
    """Citation brackets off, full-width digits and letters in ASCII: nothing else is touched."""
    return CITE.sub("", str(text or "")).translate(FULLWIDTH)


def _value(raw: str) -> str:
    return raw.replace(",", "")


def _number_pattern(value: str) -> re.Pattern:
    """The number as it may be written in the draft: thousands separators optional, never part of a longer number."""
    digits = [re.escape(char) for char in value]
    pattern = digits[0]
    for previous, char in zip(value, digits[1:]):
        pattern += (",?" if previous.isdigit() and char.isdigit() else "") + char
    return re.compile(rf"(?<![\d.,]){pattern}(?![\d.]|,\d)")


def _unit_after(tail: str) -> tuple[str, str] | None:
    """The unit family right after a number, with the words as written (leading spaces included)."""
    for family, words in UNITS:
        found = re.match(rf"\s{{0,3}}(?:{words})(?![A-Za-z])", tail, re.IGNORECASE)
        if found:
            return family, found.group(0)
    return None


def _currency_before(head: str) -> str:
    _, words = UNITS[-1]
    found = re.search(rf"(?:{words})\s{{0,3}}$", head, re.IGNORECASE)
    return found.group(0) if found else ""


def numbers_in(text: str | None, origin: str) -> list[dict]:
    """Every number in a text with its unit family, each distinct (number, family) once."""
    found, seen = [], set()
    text = _normal(text)
    for match in NUMBER.finditer(text):
        value = _value(match.group(0))
        unit = _unit_after(text[match.end():match.end() + 14])
        before = _currency_before(text[max(0, match.start() - 12):match.start()])
        family = unit[0] if unit else ("currency" if before else "#")
        if (value, family) in seen:
            continue
        seen.add((value, family))
        found.append({"value": value, "family": family, "label": FAMILY_LABEL[family], "unit": (unit[1] if unit else before).strip(), "from": origin,
                      "shown": text[max(0, match.start() - len(before)):match.end() + (len(unit[1]) if unit else 0)],
                      "context": text[max(0, match.start() - 10):match.end() + 10].strip()})
    return found


def _percent(value: str) -> str:
    """What a discount in 折 is as a percentage: 5 折 is 50%, 8.5 折 is 85%."""
    return str(int(round(float(value) * 10)))


def locate(token: dict, draft: str) -> dict:
    """The words in the draft that carry the same number in the same unit family, or which other family it came in."""
    other = None
    for match in _number_pattern(token["value"]).finditer(draft):
        if token["family"] == "#":
            return {"found": True, "how": match.group(0), "converted": False}
        unit = _unit_after(draft[match.end():match.end() + 14])
        before = _currency_before(draft[max(0, match.start() - 12):match.start()])
        family = unit[0] if unit else ("currency" if before else "#")
        if family == token["family"]:
            return {"found": True, "how": draft[max(0, match.start() - len(before)):match.end() + (len(unit[1]) if unit else 0)], "converted": False}
        other = other or family
    if token["family"] == "discount":  # "5 折" is half price, "8 折" is 20% off: look for the percentage too
        for match in _number_pattern(_percent(token["value"])).finditer(draft):
            if (_unit_after(draft[match.end():match.end() + 14]) or ("", ""))[0] == "percent":
                return {"found": True, "how": match.group(0) + "%", "converted": True}
        if token["value"] == "5" and re.search(r"半[價价額]|ハーフ|half[- ]?price|halber Preis", draft, re.IGNORECASE):
            return {"found": True, "how": "半价", "converted": True}
    return {"found": False, "how": "", "converted": False, "other": other or ""}


def _item(key: str, title: str, status: str, detail: str, fixes: list[dict] | None = None, rows: list[dict] | None = None, caveat: str = "", evidence: list[str] | None = None) -> dict:
    return {"id": key, "title": title, "status": status, "detail": detail, "fixes": fixes or [], "rows": rows or [], "caveat": caveat, "evidence": evidence or []}


def _severity(statuses: list[str]) -> str:
    if "high" in statuses:
        return "fail"
    return "warn" if "medium" in statuses else "pass"


# ------------------------------------------------------------------ the items
def _whole(target: str, match: str) -> str:
    """A Latin word the rule caught by its stem, as it stands in the text: "whiten" -> "whitening"."""
    if match.isascii() and re.search(r"[A-Za-z]", match):
        found = re.search(r"[A-Za-z]*" + re.escape(match) + r"[A-Za-z]*", target)
        if found:
            return found.group(0)
    return match


def _claims(store, scenario_id: str, market: str, source_text: str, target: str, target_name: str) -> dict:
    claims = store.claims_for(scenario_id)
    in_source = claims.check(source_text, market) if source_text else []
    in_target = claims.check(target, market) if target else []
    rows, fixes = [], []
    for flag in in_source:
        kept = [f for f in in_target if f["rule_id"] == flag["rule_id"]]
        rows.append({"text": f"「{flag['match']}」{flag['title']}", "severity": flag["severity"], "state": "kept" if kept else "removed", "note": flag.get("note") or "", "evidence": f"RULE-{flag['rule_id']}"})
    for flag in in_target:
        if any(f["rule_id"] == flag["rule_id"] for f in in_source):
            continue
        rows.append({"text": f"「{flag['match']}」{flag['title']}", "severity": flag["severity"], "state": "new", "note": flag.get("note") or "", "evidence": f"RULE-{flag['rule_id']}"})
    for flag in in_target:
        fixes.append({"find": _whole(target, flag["match"]), "replace": "", "note": f"{flag['title']}：{flag.get('note') or ''}".rstrip("："), "action": "remove"})
    live = [r for r in rows if r["state"] != "removed"]
    status = _severity([r["severity"] for r in live])
    if live:
        detail = ("稿子里还有 " if target_name == "稿子" else "原文里有 ") + "、".join(f"「{f['match']}」{f['title']}" for f in in_target) + "。" + ("原文里没有，是写稿时带进来的。" if all(r["state"] == "new" for r in live) else "")
    elif rows:
        detail = f"原文命中的 {len(rows)} 处，稿子里都已去掉。"
    else:
        detail = "没有命中任何规则。命中只是提示，不等于违规；没命中也不等于安全。"
    return _item("claims", "宣称风险", status, detail, fixes, rows, claims.caveat + "。通用规则有中、英、日、德、法、西六种写法；场景自己加的规则只有中文和英文，其他语言的稿子只能查到写法相同的词。",
                 sorted({r["evidence"] for r in rows}))


def _inquiry(scenario, inquiry: str, target: str) -> dict:
    facts = requirements(inquiry, target)
    open_rows = [row for row in facts if not row["answered"]]
    gap = inquiry_gap(scenario.detector, inquiry, target, scenario.raw.get("quote_elements")) or {}
    rows = [{"text": f"{row['label']} {row['value']}".strip(), "state": "answered" if row["answered"] else "open", "answer": row.get("answer") or "",
             "context": row["context"], "evidence": row["id"]} for row in facts]
    aspects = [{"text": f"方面：{scenario.detector.labels[a]}", "state": "aspect", "evidence": f"INQ-{a}"} for a in gap.get("missing") or []]
    questions = asked_questions(target, gap.get("check"))  # what the inquiry left out, and whether the reply asks it
    rows += [{"text": f"问一句：{q['label']}", "state": "asked" if q["asked_in_reply"] else "unasked", "answer": q.get("answer") or "", "context": q["ask_en"], "evidence": q["id"]}
             for q in questions]
    unasked = [q for q in questions if not q["asked_in_reply"]]
    fixes = [{"find": "", "replace": "", "note": f"写明 {row['label']} {row['value']}：有的话照写，没有就写没有或待确认", "action": "manual"} for row in open_rows[:6]]
    fixes += [{"find": "", "replace": "", "note": f"在正文里问一句：{q['ask_en']}", "action": "manual"} for q in unasked[:5]]
    asked_note = ""
    if questions:
        asked_note = f" 询盘里没有说明的 {len(questions)} 件事，稿子里问到了 {len(questions) - len(unasked)} 件" + ("：" + "、".join(q["label"] for q in unasked[:5]) + "。" if unasked else "。")
    if open_rows:
        detail = f"询盘写明的 {len(facts)} 项要素里，有 {len(open_rows)} 项在稿子里找不到同样的内容：" + "、".join(f"{row['value']}" for row in open_rows[:6]) + "。" + asked_note
        status = "fail"
    elif aspects:
        detail = "询盘写明的要素都提到了；按词典看，稿子里还没谈到这些方面：" + "、".join(a["text"].replace("方面：", "") for a in aspects) + "。" + asked_note
        status = "warn"
    elif unasked:
        detail = f"询盘写明的要素都提到了。{asked_note.strip()}"
        status = "warn"
    else:
        detail = (f"询盘写明的 {len(facts)} 项要素，稿子里都提到了。" if facts else "询盘里没有读出带数字或代码的要素。") + asked_note
        status = "pass"
    return _item("inquiry", "询盘要素和该问清的事", status, detail, fixes, rows + aspects, gap.get("caveat", ""), sorted({r["evidence"] for r in rows}))


def _numbers(source_text: str, inquiry: str | None, target: str, target_name: str, facts: str | None = None) -> dict:
    wanted = numbers_in(source_text, "原文") + numbers_in(inquiry or "", "询盘")
    draft = _normal(target)
    rows = [{**token, **locate(token, draft)} for token in wanted]
    missing = [row for row in rows if not row["found"]]
    allowed = {row["value"] for row in rows} | {_percent(row["value"]) for row in rows if row["family"] == "discount"}
    allowed |= {token["value"] for token in numbers_in(facts or "", "产品事实")}  # the person's own facts may add numbers; they need not all appear
    extra = sorted({_value(match.group(0)) for match in NUMBER.finditer(draft)} - allowed, key=lambda value: (len(value), value))
    if missing:
        detail = f"{'、'.join(row['shown'] for row in missing[:6])}：原文里有，{target_name}里没找到。换了写法时请确认意思没变；有意去掉的（比如因为宣称风险）可以不管。"
        status = "warn"
    elif extra:
        detail = f"{target_name}里出现了原文以外的数字：{'、'.join(extra[:8])}。请核对是不是写稿时补进去的。"
        status = "warn"
    else:
        detail = f"原文里的 {len(rows)} 个数字都能在{target_name}里找到，也没有原文以外的数字。" if rows else "原文里没有数字。"
        status = "pass"
    if missing and extra:
        detail += f" 另外{target_name}里出现了原文以外的数字：{'、'.join(extra[:8])}，请核对。"
    return _item("numbers", "数字、单位、币种", status, detail, [], rows + [{"value": value, "family": "extra", "label": "原文没有", "from": target_name, "state": "extra"} for value in extra[:8]],
                 "按单位族匹配：30ml 和 30 mL 算同一个数，30ml 和 30 g 不算。")


def _language(store, scenario, market: str, source_text: str, target: str) -> dict | None:
    language = content.output_language(scenario, market)
    if not language or not target.strip():
        return None
    problems = content._language_problems(target, language)
    fixes, carried, rare = [], [], []
    if language in ("en", "de", "fr", "es", "vi"):
        for run in sorted(set(re.findall(r"[\u3400-\u9fff]+", target)), key=len, reverse=True):
            fixes.append({"find": run, "replace": "", "note": "目标语言里不该出现汉字", "action": "remove"})
    elif language == "yue":
        single, ambiguous = traditional_table()
        for char in sorted({ch for ch in target if ch in content.SIMPLIFIED_ONLY}):
            if char in single:
                fixes.append({"find": char, "replace": single[char], "note": "改成繁体", "action": "replace"})
            else:  # two common Traditional forms: the page does not pick one
                options = "；".join(f"{o['char']}（{o['use']}）" for o in ambiguous.get(char) or [])
                fixes.append({"find": char, "replace": "", "note": "改成繁体，按意思选：" + options if options else "改成繁体", "action": "manual"})
    if language == "ja":
        vocabulary = store.japanese_vocabulary()
        if vocabulary is not None:
            carried, rare = content.carried_into_japanese(target, source_text, vocabulary)
            if carried:
                problems = problems + [f"这些汉字词是从中文原文里直接搬过来的，日语里不这么说：{'、'.join(carried[:8])}"]
            for pair in carried:
                fixes.append({"find": pair, "replace": "", "note": "换成日语的说法", "action": "manual"})
    if problems:
        status, detail = "fail", "；".join(problems) + "。"
    elif rare:
        status, detail = "pass", "没有混入其他语言的字。" + f" 有 {len(rare)} 个词在日语评论里没出现过，请核对是不是日语：{'、'.join(rare[:6])}。"
    else:
        status, detail = "pass", "没有混入其他语言的字。"
    rows = [{"text": problem, "state": "problem"} for problem in problems] + [{"text": pair, "state": "check", "note": "日语评论里没有出现过这个词"} for pair in rare[:8]]
    return _item("language", f"语言（{content.LANGUAGE_NAMES.get(language, language)}）", status, detail, fixes, rows)


def _wording(store, scenario, market: str, target: str) -> dict | None:
    notes = store.notes_for(scenario.id).check(target, market)
    suggestions = [item for item in scenario.raw.get("output_wording") or () if item["term"] in target]
    if not notes and not suggestions:
        return None
    rows = [{"text": f"「{note['match']}」{note['title']}", "state": "note", "note": note.get("note") or "", "evidence": f"NOTE-{note['rule_id']}"} for note in notes]
    rows += [{"text": f"「{item['term']}」", "state": "suggest", "note": f"当地多说 {item.get('suggest', '')}"} for item in suggestions]
    fixes = [{"find": note["match"], "replace": "", "note": f"{note['title']}：{note.get('note') or ''}", "action": "manual"} for note in notes]
    fixes += [{"find": item["term"], "replace": str(item.get("suggest", "")).split("、")[0].split("（")[0].strip(), "note": "换成当地的讲法", "action": "replace"} for item in suggestions if item.get("suggest")]
    return _item("wording", "用语和说法", "warn", "这些说法港澳顾客未必适用，或者当地另有讲法；改不改由人判断。", fixes, rows,
                 "经验提示，不是从数据里得出的结论。", sorted({r.get("evidence") for r in rows if r.get("evidence")}))


def _limits(store, scenario, market: str, category: str, draft: dict | None) -> dict | None:
    platforms = [p for p in distribution.plan(store, market, category, scenario.id)["platforms"] if p.get("kind") in KINDS.get(scenario.artifact, set())]
    if not draft or not platforms:
        return None
    artifact = scenario.artifact
    title = _normal(draft.get("title") or "").strip() if "title" in content.ARTIFACTS[artifact]["fields"] else ""
    subject = _normal(draft.get("subject") or "").strip()
    bullets = [_normal(part).strip() for part in draft["bullets"]] if isinstance(draft.get("bullets"), list) else []
    body = _normal(" ".join(str(part) for part in draft["body"])).strip() if isinstance(draft.get("body"), list) else _normal(draft.get("description") or draft.get("body") or "").strip()
    tags = draft.get("hashtags") or []
    whole = " ".join(part for part in [title, *bullets, body] if part)
    rows = []
    for platform in platforms:
        notes, fits = [], True
        for label, text, limit in (("标题", title, "title_max_chars"), ("主题", subject, "subject_max_chars")):
            if text and limit in platform:
                notes.append(f"{label} {len(text)}/{platform[limit]} 字符")
                fits = fits and len(text) <= platform[limit]
        if bullets and "bullets" in platform:
            notes.append(f"要点 {len(bullets)}/{platform['bullets']} 条")
            fits = fits and len(bullets) <= platform["bullets"]
        if bullets and "bullet_max_chars" in platform:
            longest = max(len(text) for text in bullets)
            notes.append(f"最长一条要点 {longest}/{platform['bullet_max_chars']} 字符")
            fits = fits and longest <= platform["bullet_max_chars"]
        if body and "body_max_chars" in platform:
            notes.append(f"正文 {len(body)}/{platform['body_max_chars']} 字符")
            fits = fits and len(body) <= platform["body_max_chars"]
        if body and "body_max_words" in platform:  # an English email is measured in words
            words = len(re.findall(r"[A-Za-z][A-Za-z'’-]*", body))
            notes.append(f"正文 {words}/{platform['body_max_words']} 词")
            fits = fits and words <= platform["body_max_words"]
        if whole and ("caption_max_chars" in platform or "text_max_chars" in platform):
            limit = platform.get("caption_max_chars") or platform.get("text_max_chars")
            notes.append(f"全文 {len(whole)}/{limit} 字符")
            fits = fits and len(whole) <= limit
        if isinstance(tags, list) and tags and isinstance(platform.get("hashtags"), dict):
            low, high = platform["hashtags"].get("min", 0), platform["hashtags"].get("max", 10**6)
            notes.append(f"标签 {len(tags)} 个（常见 {low}–{high} 个）")
            fits = fits and low <= len(tags) <= high
        if notes:
            rows.append({"name": platform.get("name", platform.get("id", "")), "fits": fits, "notes": notes})
    if not rows:
        return None
    over = [row for row in rows if not row["fits"]]
    detail = "各平台的字数和标签数量都在常见上限内。" if not over else "超出的地方：" + "；".join(f"{row['name']}：" + "，".join(row["notes"]) for row in over) + "。上限是公开的常见值，以平台后台为准。"
    return _item("limits", "平台字数", "warn" if over else "pass", detail, [], rows, "字数和标签数量是公开的常见上限，平台会调整。")


def _citations(draft: dict | None, artifact: str, validation: dict | None, known: list[str] | None) -> dict:
    sentences = pieces(draft, artifact)
    if not sentences:
        return _item("citations", "出处", "pass", "这份稿子没有需要带出处的要点。")
    rows, unknown = [], []
    for sentence in sentences:
        ids = [part.strip() for group in CITE.findall(sentence) for part in re.split(r"\s*[,，、]\s*", group)]
        if known is not None:
            unknown += [i for i in ids if i not in known]
        rows.append({"text": CITE.sub("", sentence).strip(), "cites": ids, "state": "cited" if ids else "uncited"})
    uncited = [row for row in rows if row["state"] == "uncited"]
    problems = (validation or {}).get("problems") or []
    if unknown:
        status, detail = "fail", f"引用了不存在的证据编号：{'、'.join(sorted(set(unknown))[:6])}。"
    elif problems and not (validation or {}).get("ok"):
        status, detail = "warn", "这版稿子没有通过校验：" + "；".join(problems[:4]) + "。"
    elif uncited and artifact in ("listing", "post"):
        status, detail = "warn", f"有 {len(uncited)} 条要点没有出处。沿用了原文案已有的事实可以不标；补充的卖点要有证据。"
    elif uncited:
        status, detail = "pass", f"{len(rows) - len(uncited)} 条正文带了出处，{len(uncited)} 条没有（称呼、结尾这类客套话不需要出处；写进去的事实要有）。"
    else:
        status, detail = "pass", f"{len(rows)} 条要点都带了出处。"
    return _item("citations", "出处", status, detail, [], rows)


def cliches_in(scenario, text: str) -> list[dict]:
    """The template phrases in a text, from the scenario's `cliches` table: the words matched and why each reads
    as a mass email. Since 2026-12-02: Zhihu's exporters say a buyer spots the template, not the AI ("换个公司名
    谁都成立"), and that five suppliers all writing Factory Direct leave the buyer nothing to compare but price."""
    found = []
    for items in (scenario.raw.get("cliches") or {}).values():
        for item in items or []:
            match = re.search(str(item.get("find") or ""), text, re.IGNORECASE)
            if match and match.group(0):
                found.append({"find": match.group(0), "why": str(item.get("why") or ""), "state": "cliche"})
    return found


GENERIC_SUBJECT = re.compile(r"^\s*(?:(?:re|fw|fwd)\s*:\s*)*\s*(?:follow(?:ing)?\s?up\b.*|any updates?\b.*|checking in\b.*|touching base\b.*|urgent\b.*|update\b.*)", re.IGNORECASE)


def _cliches(scenario, draft: dict | None, artifact: str) -> dict | None:
    text = draft_text(draft)
    rows = [{"text": found["find"], "state": "cliche", "note": found["why"]} for found in cliches_in(scenario, text)]
    subject_generic = ""
    if artifact in ("reply", "followup") and draft and GENERIC_SUBJECT.match(str(draft.get("subject") or "")):
        subject_generic = str(draft.get("subject") or "").strip()
        rows.append({"text": f"主题「{subject_generic}」", "state": "subject", "note": "主题太空：不写 Follow up、Any update，写具体型号、要确认的参数或可能的时间风险"})
    if not rows:
        return None
    fixes = [{"find": row["text"], "replace": "", "note": row["note"], "action": "remove"} for row in rows if row["state"] == "cliche"]
    fixes += [{"find": "", "replace": "", "note": row["note"], "action": "manual"} for row in rows if row["state"] == "subject"]
    detail = (f"有 {len([r for r in rows if r['state'] == 'cliche'])} 处换个公司名谁都成立的说法" if any(r["state"] == "cliche" for r in rows) else "没有套话")
    detail += (f"；主题「{subject_generic}」太空" if subject_generic else "") + "。客户一眼看得出的是模板，不是 AI；删掉，换成只有这家、这个客户才成立的话。"
    return _item("cliches", "套话", "warn", detail, fixes, rows, "判断来自场景包里的套话表，是提示，不是规则。")


# A program's own reading of the language, beside the rule checks: lingua (Apache-2.0) tells English from German
# and Japanese from Chinese with a confidence, in milliseconds and offline. Cantonese is not among its languages.
LINGUA = {"en": "ENGLISH", "de": "GERMAN", "fr": "FRENCH", "es": "SPANISH", "vi": "VIETNAMESE", "ja": "JAPANESE"}


@lru_cache(maxsize=1)
def _language_detector():
    try:
        from lingua import Language, LanguageDetectorBuilder
    except ImportError:  # the library is optional: without it the item says so instead of failing the checklist
        return None
    names = ("CHINESE", "JAPANESE", "ENGLISH", "GERMAN", "FRENCH", "SPANISH", "VIETNAMESE", "KOREAN", "ITALIAN", "PORTUGUESE", "DUTCH", "RUSSIAN", "THAI", "INDONESIAN")
    return LanguageDetectorBuilder.from_languages(*[getattr(Language, name) for name in names]).build()


KANA = re.compile(r"[\u3040-\u30ff]")
FIELD_LABELS = {"title": "标题", "subject": "主题", "greeting": "称呼", "bullets": "要点", "body": "正文", "description": "描述"}
LINGUA_NAMES = {"ENGLISH": "英语", "GERMAN": "德语", "FRENCH": "法语", "SPANISH": "西班牙语", "VIETNAMESE": "越南语", "JAPANESE": "日语", "CHINESE": "中文",
                "KOREAN": "韩语", "ITALIAN": "意大利语", "PORTUGUESE": "葡萄牙语", "DUTCH": "荷兰语", "RUSSIAN": "俄语", "THAI": "泰语", "INDONESIAN": "印尼语"}


def _language_id(scenario, market: str, draft: dict | None) -> dict | None:
    """Every field of the draft read by a language identifier: is it the market's language? What the rule checks
    cannot see (an English text passed off as German, a Vietnamese listing that is mostly Thai) shows up here.
    Too short to tell (a brand, a salutation) and kanji-only Japanese are left out: the same characters are Chinese."""
    language = content.output_language(scenario, market)
    if language not in LINGUA or not draft or not draft_text(draft).strip():
        return None
    detector = _language_detector()
    if detector is None:
        return _item("language_id", "语言核对", "pass", "没有安装语言识别库（lingua-language-detector），这一项没有查。", [], [], "", [])
    from lingua import Language
    expected = getattr(Language, LINGUA[language])
    name_of = LINGUA_NAMES.get(str(language) or "", language)
    problems, lowest = [], 1.0
    for field in ("title", "subject", "bullets", "body", "description"):  # not the greeting: "Dear Sir or Madam" is a formula, too short to tell
        value = draft.get(field)
        for text in (value if isinstance(value, list) else [value] if value else []):
            plain = _normal(str(text)).strip()
            if len(re.findall(r"[A-Za-z\u00C0-\u024F\u3040-\u30ff\u3400-\u9fff]", plain)) < 6:
                continue
            if language == "ja" and not KANA.search(plain):
                continue
            values = detector.compute_language_confidence_values(plain)
            top = values[0]
            mine = next((v for v in values if v.language == expected), None)
            confidence = mine.value if mine else 0.0
            lowest = min(lowest, confidence)
            if top.value >= 0.5 and top.language != expected and confidence < 0.3:  # a sure reading of another language; an unsure one says nothing
                problems.append(f"{FIELD_LABELS.get(field, field)}读起来像{LINGUA_NAMES.get(str(top.language.name), top.language.name)}（{top.value:.2f}），不是{content.LANGUAGE_NAMES[language]}：「{plain[:40]}…」")
    if problems:
        return _item("language_id", "语言核对", "fail", "；".join(problems) + "。", [], [], "程序用语言识别库读每一段；它认的是文字，不是意思。")
    return _item("language_id", "语言核对", "pass", f"每一段都读得出是{content.LANGUAGE_NAMES[language]}（最低置信度 {lowest:.2f}）。", [], [], "程序用语言识别库读每一段；它认的是文字，不是意思。")


CONTACT = re.compile(r"\+?\d[\d\s\-()]{7,}\d|whatsapp|wechat|微信|微信号|加v|加微|telegram|\btg\b|line\s*[:：]|https?://|www\.|二维码|qr code|电话|電話|phone|tel\s*[:：.]|@[A-Za-z0-9_.]{3,}", re.IGNORECASE)


def _platform_rules(store, scenario, market: str, category: str, draft: dict | None) -> dict | None:
    """What a platform forbids in the post itself. Since 2026-12-02: 小红书 forbids leading readers to contact
    details or other platforms ("最严永久封号"), and the first Cantonese post the product wrote said to call or
    WhatsApp. Checked against the words of the draft; the person decides which version goes where."""
    strict = [p for p in distribution.plan(store, market, category, scenario.id)["platforms"] if p.get("no_contact")]
    text = draft_text(draft)
    if not strict or not text.strip():
        return None
    hits = sorted({match.group(0).strip() for match in CONTACT.finditer(text)}, key=len, reverse=True)
    names = "、".join(p.get("name", p["id"]) for p in strict)
    if not hits:
        return _item("platform_rules", "平台规则", "pass", f"稿子里没有联系方式；{names}不允许在内容里引导加联系方式或去别的平台。", [], [], "平台的规则会调整，以发布页和后台的现行规则为准。")
    rows = [{"text": match, "state": "contact", "note": "联系方式或站外引导"} for match in hits[:8]]
    fixes = [{"find": match, "replace": "", "note": f"{names}禁止导流：发到{names}的版本去掉它", "action": "manual"} for match in hits[:8]]
    return _item("platform_rules", "平台规则", "warn", f"发{names}的版本里有 {len(hits)} 处联系方式或站外引导：{'、'.join(hits[:6])}。{names}严禁在内容里引导加联系方式或去别的平台，最严永久封号；其他平台的版本可以留。", fixes, rows,
                 "平台的规则会调整，以发布页和后台的现行规则为准。")


# ------------------------------------------------------------------ the checklist
def check(store, scenario_id: str, market: str, category: str, source_text: str | None, draft: dict | None, inquiry: str | None = None,
          validation: dict | None = None, known_evidence: list[str] | None = None, unsupported: bool = False, facts: str | None = None) -> dict:
    """The checklist for one draft. With no draft (the run only produced a strategy brief) the user's own copy is
    checked instead and `target` says so, so the page can label it. A draft that is only a localization of the user's
    own copy (`unsupported`) has nothing to cite, so it is not asked for citations."""
    scenario = store.scenario(scenario_id)
    market = (market or scenario.default_market).upper()
    draft = draft or {}
    text = draft_text(draft).strip()
    target, target_name = (text, "稿子") if text else ((source_text or "").strip(), "原文")
    items: list[dict] = []
    if target:
        items.append(_claims(store, scenario.id, market, source_text or "", target, target_name))
    if inquiry and inquiry.strip():
        items.append(_inquiry(scenario, inquiry, target))
    if target:
        items.append(_numbers(source_text or "", inquiry, target, target_name, facts))
        language = _language(store, scenario, market, source_text or "", target) if text else None  # the language of a draft; the person's own copy is in their own language
        wording = _wording(store, scenario, market, target)
        items += [item for item in (language, wording) if item]
    limits = _limits(store, scenario, market, category, draft)
    if limits:
        items.append(limits)
    if text:  # since 2026-12-02: the program's own reading of the language, the template phrases, the platform's own rules
        items += [item for item in (_language_id(scenario, market, draft), _cliches(scenario, draft, scenario.artifact), _platform_rules(store, scenario, market, category, draft)) if item]
    if text and not unsupported:
        items.append(_citations(draft, scenario.artifact, validation, known_evidence))
    counts = {status: sum(1 for item in items if item["status"] == status) for status in ("fail", "warn", "pass")}
    headline = (f"有 {counts['fail']} 处需要处理" if counts["fail"] else f"没有必须改的，有 {counts['warn']} 处请看一眼" if counts["warn"] else "检查都通过")
    return {"scenario": scenario.id, "artifact": scenario.artifact, "artifact_label": content.ARTIFACTS[scenario.artifact]["label"],
            "market": market, "market_name": MARKETS.get(market, {}).get("name", market),
            "language": content.output_language(scenario, market), "target": "draft" if text else "source",
            "items": items, "summary": {**counts, "headline": headline},
            "caveat": "命中只是提示，不等于违规；发布前按目标市场现行法规人工复核，发布由人完成。"}
