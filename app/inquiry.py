"""询盘解析 (接单): what a buyer's inquiry asks for, read two ways.

1. By the scenario's lexicon: which aspects the inquiry talks about, and which of them the reply draft answers.
2. By patterns: the concrete requirements a quotation has to address — quantity, trade term and place, named
   certifications, payment terms, target price, lead time — each with the words it was read from, and whether
   the reply draft mentions the same thing.

Nothing is inferred. "1,000 pcs" is a quantity because a number sits next to a unit; it is never called the
MOQ. "lead time and payment terms" is a question about two aspects, not a lead-time requirement, because no
number is given. Every row carries the text it was read from, so a reader can disagree with evidence.
"""
from __future__ import annotations

import re

from app.rule_engine import AspectDetector, copy_language

UNITS_EN = r"pcs?|pieces?|units?|sets?|pairs?|boxes|cartons?|ctns|containers?|TEU|kgs?|kilograms?|tons?|tonnes?|litres?|liters?|m2|m²|sqm|sq\.?\s?ft|meters?|metres?"
UNITS_ZH = r"个|臺|台|件|套|只|枚|張|张|雙|双|箱|柜|櫃|噸|吨|公斤|千克|米|平方米"
DAYS_EN = r"(?:\d+\s*[-–~]\s*)?\d+\s?(?:days?|weeks?|months?)"
DAYS_ZH = r"(?:\d+\s*[-–~至到]\s*)?\d+\s*(?:天|日|周|星期|個月|个月|月)"
AMOUNT = r"\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?"
# AMOUNT has a top-level alternative, so wherever other alternatives follow it, it goes in as a group.
NUMBER = rf"(?:{AMOUNT})"

# (kind, label, compiled pattern), named group "value" is what is claimed. Codes such as CE, GS or FOB are
# written in capitals by convention, so those patterns are case-sensitive: "ce" in a French sentence is not a
# certificate. The patterns run in this order and a stretch of words is claimed by the first that matches.
# AMOUNT contains a top-level alternative, so it is always wrapped in a group where other alternatives follow.
PATTERNS: list[tuple[str, str, re.Pattern]] = [
    ("quantity", "数量", re.compile(r"(?<![\w.,])(?P<value>\d+)\s*[x×]\s*(?P<size>\d{1,2}(?:\s*(?:ft|'))?\s*(?:GP|HQ|HC|RF)?)\s*(?P<container>containers?|柜|櫃)", re.IGNORECASE)),
    ("quantity", "数量", re.compile(r"(?<![\w.,])(?P<value>\d{1,2})\s*(?P<unit>ft|')\s*(?P<size>GP|HQ|HC|RF)?\s*(?P<container>containers?|柜|櫃)", re.IGNORECASE)),
    ("quantity", "数量", re.compile(rf"(?<![\w.,])(?P<value>{NUMBER})\s*(?P<unit>{UNITS_EN})\b", re.IGNORECASE)),
    ("quantity", "数量", re.compile(rf"(?<![\w.,])(?P<value>{NUMBER})\s*(?P<unit>{UNITS_ZH})")),
    ("incoterm", "贸易术语", re.compile(r"\b(?P<value>FOB|CIF|CFR|CNF|CPT|CIP|FCA|EXW|DAP|DDP|DDU|FAS)(?:\s+(?P<place>[A-Z][a-z]+(?:\s[A-Z][a-z]+)*))?")),
    ("certification", "认证", re.compile(
        r"\b(?P<value>CE|UL|cULus|cUL|ETL|FCC|FDA|RoHS|REACH|GS|T[UÜ]V(?:\s?(?:S[UÜ]D|Rheinland|NORD|PSB))?|LVD|EMC|R&TTE|RED|PSE|TELEC|VCCI|KC|BSCI|SMETA|Sedex|"
        r"ISO\s?\d{4,6}|IEC\s?\d{3,6}|CB|UKCA|CSA|SASO|COC|CCC|EN\s?\d+(?:\s?[-–]\s?\d+)*|ASTM|CPSIA|EEC|RCM|SAA|MIC|JIS|HACCP|GMP|FSC|LFGB|C-Tick)\b")),
    ("payment", "付款方式", re.compile(
        r"(?P<value>T\s?/\s?T|L\s?/\s?C|D\s?/\s?P|D\s?/\s?A|PayPal|escrow|letter of credit|telegraphic transfer|net\s?\d+|"
        r"\d{1,3}\s?%\s+(?:deposit|in advance|prepaid|prepayment|before production|upfront|by T/T|T/T|L/C|balance|balance payment|"
        r"against (?:the )?(?:copy of )?(?:B/L|BL|bill of lading|shipped documents)|after shipment|on shipment|before shipment))", re.IGNORECASE)),
    ("payment", "付款方式", re.compile(r"(?P<value>\d{1,3}\s?%\s*(?:定金|订金|预付|尾款|见提单|見提單)|信用证|信用證|电汇|電匯)")),
    ("price", "目标价", re.compile(
        r"(?:target price|unit price|price target|budget|at (?:around |about |a price of )?)\D{0,25}?"
        rf"(?P<value>(?:(?:USD|US\$|AUD|CAD|EUR|GBP|RMB|CNY|HKD|JPY|\$)\s?{NUMBER})|(?:{NUMBER}\s?(?:USD|US dollars?|dollars?))|(?:\d+\.\d{{1,2}})\b)", re.IGNORECASE)),
    ("price", "目标价", re.compile(r"(?:目标价|目标价格|心理价|预算)[^。；;\n]{0,10}?(?P<value>\d[\d.,]*\s*(?:美元|美金|USD|usd|欧元|元))")),
    ("lead_time", "交期", re.compile(rf"(?:lead time|delivery time|delivery date|turnaround|how long)\D{{0,30}}?(?P<value>{DAYS_EN})", re.IGNORECASE)),
    ("lead_time", "交期", re.compile(rf"(?:交期|交货期|交货时间|交付时间|生产周期)[^。；;\n]{{0,15}}?(?P<value>{DAYS_ZH})")),
]


def _amount(value: str) -> str:
    """The number in a value, thousands separators removed: "1,000 pcs" -> "1000", "USD 5.50" -> "5.50"."""
    match = re.search(AMOUNT, value.replace(",", ""))
    return match.group(0) if match else ""


def _flexible(token: str) -> re.Pattern:
    """A token matched regardless of the spaces, dashes and slashes inside it: T/T, ISO 9001, EN 71-3."""
    parts = [part for part in re.split(r"[\s\-/]+", token.strip()) if part]
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-/]*".join(re.escape(part) for part in parts) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def _answered(kind: str, value: str, reply: str | None) -> str | None:
    """The words in the reply that answer the requirement, or None. Deliberately literal: the same number, the
    same code, the same percentage. A reply that talks around a requirement without naming it does not count."""
    if not reply:
        return None
    if kind == "quantity" and "×" in value:  # "2 × 40HQ containers": answered when the reply names that container size
        size = value.split("×", 1)[1].split()[0] if value.split("×", 1)[1].split() else ""
        size_number = re.sub(r"\D", "", size)
        hit = re.search(rf"(?<!\d){re.escape(size_number)}(?!\d)", reply) if size_number else None
        return hit.group(0) if hit else None
    if kind in ("quantity", "price"):
        amount = _amount(value)
        match = re.search(rf"(?<![\d.]){re.escape(amount)}(?!\d)", re.sub(r"(?<=\d),(?=\d)", "", reply)) if amount else None
        return match.group(0) if match else None
    if kind == "lead_time":
        numbers = sorted(set(re.findall(r"\d+", value)), key=int, reverse=True)
        match = re.search(rf"(?<!\d)(?:{'|'.join(numbers)})\s*(?:days?|weeks?|months?|天|日|周|星期|个月|個月|月)", reply, re.IGNORECASE) if numbers else None
        return match.group(0) if match else None
    if kind == "payment":
        percent = re.match(r"(\d{1,3})\s?%", value)
        if percent:
            return percent.group(0) if re.search(rf"(?<!\d){percent.group(1)}\s?%", reply) else None
    if kind == "incoterm":
        code = value.split()[0]
        match = re.search(rf"(?<![A-Za-z]){code}(?![A-Za-z])", reply, re.IGNORECASE)
        return match.group(0) if match else None
    found = _flexible(value).search(reply)
    return found.group(0) if found else None


def requirements(inquiry: str, reply: str | None) -> list[dict]:
    """The concrete requirements in the inquiry, in the order they appear, each checked against the reply."""
    found: list[dict] = []
    claimed: list[tuple[int, int]] = []
    for kind, label, pattern in PATTERNS:
        for match in pattern.finditer(inquiry):
            groups = {name: text for name, text in match.groupdict().items() if text}
            start, end = match.span("value")
            # what this match claims: from its first captured word to its last, so that "3 x 40' HC containers"
            # claims the whole phrase and "40' HC containers" is not read again as forty containers
            extent = (min(match.span(name)[0] for name in groups), max(match.span(name)[1] for name in groups))
            if any(extent[0] < b and a < extent[1] for a, b in claimed):
                continue  # an earlier pattern already claimed these words
            claimed.append(extent)
            parts = [groups["value"]]
            if groups.get("unit") in ("ft", "'"):          # "20ft GP container"
                parts += [groups["unit"], groups.get("size", "")]
            elif groups.get("size"):                      # "2 x 40HQ containers": the count, then the size
                parts = [f"{groups['value']} × {groups['size']}"]
            else:
                parts.append(groups.get("unit", ""))
            parts += [groups.get("container", ""), groups.get("place", "")]
            value = " ".join(part for part in parts if part)
            lo, hi = max(0, start - 30), min(len(inquiry), end + 30)
            answer = _answered(kind, groups["value"], reply)
            found.append({"kind": kind, "label": label, "value": value, "position": start,
                          "context": ("…" if lo else "") + inquiry[lo:hi].replace("\n", " ") + ("…" if hi < len(inquiry) else ""),
                          "answered": answer is not None, "answer": answer})
    found.sort(key=lambda row: row["position"])  # the order they appear in the inquiry, not the order of the patterns
    return [{"id": f"INQ-R{number}", **{key: value for key, value in row.items() if key != "position"}} for number, row in enumerate(found, 1)]


def inquiry_gap(detector: AspectDetector, inquiry: str | None, reply: str | None, elements: list[dict] | None = None) -> dict | None:
    """询盘解析: the aspects the inquiry talks about (by the lexicon) and the concrete requirements (by patterns),
    each with whether the reply draft answers it, and since 2026-12-02 the inquiry check (grade and what to ask
    before quoting). Only what can be seen; a miss is not proof the buyer did not ask."""
    if not isinstance(inquiry, str) or not inquiry.strip():
        return None
    inquiry_language, reply_language = copy_language(inquiry, detector), copy_language(reply, detector)
    asked = detector.matches(inquiry, inquiry_language)
    answered = detector.matches(reply, reply_language) if reply else {}
    rows = []
    for aspect, matched in asked.items():
        context = []
        for match in detector._pattern(aspect, inquiry_language).finditer(inquiry):
            start, end = max(0, match.start() - 30), min(len(inquiry), match.end() + 30)
            context.append(("…" if start else "") + inquiry[start:end].replace("\n", " ") + ("…" if end < len(inquiry) else ""))
        rows.append({"aspect": aspect, "label_zh": detector.labels[aspect], "evidence": f"INQ-{aspect}", "matches": sorted(set(matched)), "context": context[:3]})
    facts = requirements(inquiry, reply)
    check = check_inquiry(inquiry, elements)
    return {
        "inquiry_language": inquiry_language, "reply_language": reply_language, "asked": rows,
        "answered": [row["aspect"] for row in rows if row["aspect"] in answered],
        "missing": [row["aspect"] for row in rows if row["aspect"] not in answered],
        "requirements": facts,
        "open": [row for row in facts if not row["answered"]],
        "check": check,
        "caveat": "词典和规则识别，不等于完整理解询盘；没识别到的方面不代表采购商没问",
    }


# ------------------------------------------------------------------ the inquiry check
SIGNATURE = re.compile(r"(?:best regards|kind regards|warm regards|regards|thanks|thank you|sincerely|cheers)[,:\s]*\n\s*([A-Z][a-z'’-]+(?:\s+[A-Z][A-Za-z'’.-]+){0,2})\s*(?:\n|$)", re.IGNORECASE)
COMPANY = re.compile(r"\b(?:[A-Z][A-Za-z&.'-]*(?:\s+[A-Z][A-Za-z&.'-]*){0,3}?\s+(?:Ltd\.?|Limited|GmbH|Inc\.?|LLC|Corp\.?|Co\.?|Company|Group|AG|BV|Pty\.?|S\.L\.|SpA|SARL))\b|www\.|https?://|\b(?:Street|Str\.|Road|Ave\.|Avenue|Zip|Postal)\b")
EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
GRADE_LABEL = {"A": "信息齐，可以当天报价", "B": "先问清再报价", "C": "标准回复，附资料"}
KIND_LABEL = {"specific": "明确需求型", "price_check": "比价型", "exploring": "探路型", "vague": "泛问型"}


def check_inquiry(inquiry: str | None, elements: list[dict] | None = None) -> dict | None:
    """询盘体检: what the inquiry tells a supplier, what it leaves out that a quotation needs, and how firmly it
    can be answered. Every row carries the words it was read from.

    The grade and the type are readings of what is on the page, not judgements of the buyer: an inquiry short of
    details today is a B, and becomes an A the moment the buyer adds specifications and a date. The programme
    only looks for the words of the scenario's quote_elements table (app/rules/scenarios/foreign_trade.yaml);
    what it does not find it lists as a question to ask, never as a fault."""
    text = inquiry if isinstance(inquiry, str) else ""
    if not text.strip() or not elements:
        return None
    facts = requirements(text, None)
    kinds = {row["kind"] for row in facts}
    rows, missing = [], []
    for element in elements or []:
        key = str(element.get("id") or "")
        if element.get("kind"):
            found = element["kind"] in kinds
            evidence = "、".join(row["value"] for row in facts if row["kind"] == element["kind"]) if found else ""
        else:
            match = re.search(str(element.get("found") or r"(?!x)x"), text, 0 if element.get("case_sensitive") else re.IGNORECASE)
            found, evidence = match is not None, (match.group(0) if match else "")
        needed = found or not any(kind in kinds for kind in element.get("skip_if_kinds") or [])
        ask = element.get("ask", True) is not False and bool(element.get("ask_en"))
        row = {"key": key, "label": str(element.get("label") or key), "found": found, "evidence": evidence, "why": str(element.get("why") or ""),
               "ask_en": str(element.get("ask_en") or ""), "asked": str(element.get("asked") or ""), "needed": needed, "to_ask": needed and not found and ask}
        rows.append(row)
        if row["to_ask"]:
            missing.append(row)
    for number, row in enumerate(missing, 1):
        row["id"] = f"INQ-Q{number}"
    present = {row["key"]: row["found"] for row in rows}
    specifics = sum(1 for key in ("quantity", "spec") if present.get(key))
    if specifics == 2 and (present.get("end_use") or present.get("timeline")) and (present.get("company") or present.get("certification")):
        grade = "A"
    elif specifics:
        grade = "B"
    else:
        grade = "C"
    reason = "；".join(f"{'有' if present.get(key) else '没有'}{label}" for key, label in (("quantity", "数量"), ("spec", "规格"), ("end_use", "用途"), ("timeline", "需要的日期"), ("company", "公司信息")))
    if present.get("end_use"):
        kind, kind_reason = "specific", "说了用途或市场"
    elif not present.get("quantity") and (present.get("certification") or present.get("packaging")):
        kind, kind_reason = "exploring", "问的是认证、包装这类行业问题，没有给数量"
    elif not specifics:
        kind, kind_reason = "vague", "只说要报价、要资料，没有给数量和规格"
    else:
        kind, kind_reason = "price_check", "给了数量，没有说用在哪"
    signature = SIGNATURE.search(text)
    company = COMPANY.search(text)
    email = EMAIL.search(text)
    return {
        "grade": grade, "grade_label": GRADE_LABEL[grade], "grade_reason": reason,
        "kind": kind, "kind_label": KIND_LABEL[kind], "kind_reason": kind_reason,
        "name": signature.group(1).strip() if signature else None,
        "company": company.group(0) if company else (email.group(1) if email else None),
        "elements": rows,
        "missing": [{k: row[k] for k in ("id", "key", "label", "ask_en", "asked", "why")} for row in missing],
        "caveat": "只按字面找；没找到不代表对方没说，更不代表不是真买家。分级是跟进顺序的建议，报价前仍要核实。",
    }


def asked_questions(draft_text: str | None, check: dict | None) -> list[dict]:
    """Of the questions the inquiry check said to ask, which ones the reply actually asks (by the words of the
    element's `asked` list), each with the words found."""
    rows = []
    for item in (check or {}).get("missing") or []:
        pattern = re.compile(str(item.get("asked") or r"(?!x)x"), re.IGNORECASE)
        match = pattern.search(str(draft_text or ""))
        rows.append({**item, "asked_in_reply": match is not None, "answer": match.group(0) if match else ""})
    return rows
