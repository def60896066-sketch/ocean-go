"""选品调研 (2026-12-05): read a one-sentence selection task, and turn what the data tools fetched into a selection brief.

    Step 1  parse_brief()                   one sentence -> market, product, price band, review category, focus; each reading says where it came from
    Step 2  term_groups(), terms_pattern()  which words make a listing or a review "about this product"
            filter_listings(), structure(), listing_rows(), title_terms()   arithmetic over the listing snapshot
            PainLexicon, tag_pains()          1–2 star reviews -> problem families with verbatim quotes
    Step 3  opportunities(), handoff()       pain × competitor claims -> differentiation hypotheses; what the next link receives

Nothing here talks to the network, the model or the disk: app/selection_data.py fetches, app/agent/tools_selection.py wraps.
The thresholds and the word lists are in app/rules/selection.yaml. A figure is one of measured (counted in a table), estimated
(the formula is returned next to the number) or missing (None, never 0).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from functools import lru_cache

import pandas as pd

from app.config import CATEGORY_NAMES, MARKETS, MARKET_CURRENCY, RULES_DIR
from app.open_world import CURRENCY_FORMS, CURRENCY_NAMES, band, fmt_amount, guess_subject
from app.rule_engine import load_yaml, normalise_language

RULES_PATH = RULES_DIR / "selection.yaml"
FOCUS_LABELS = {"demand": "市场需求", "competition": "竞品数量", "reviews": "评论情况", "pains": "消费者痛点"}
FOCUS_ORDER = ("demand", "competition", "reviews", "pains")
# "新上架" = first available in the twelve months before the snapshot was taken (around September 2023).
NEW_SINCE = "2022-09-01"
MIN_DATE_COVERAGE = 0.5  # below this share of dated listings the new-listing share is not reported
DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d/%m/%Y")
AMAZON_DOMAINS = {"US": "amazon.com", "JP": "amazon.co.jp", "DE": "amazon.de", "FR": "amazon.fr", "ES": "amazon.es", "IT": "amazon.it",
                  "GB": "amazon.co.uk", "CA": "amazon.ca", "AU": "amazon.com.au", "MX": "amazon.com.mx", "BR": "amazon.com.br", "NL": "amazon.nl",
                  "PL": "amazon.pl", "TR": "amazon.com.tr", "SA": "amazon.sa", "AE": "amazon.ae", "SG": "amazon.sg", "SE": "amazon.se"}
REVIEW_CATEGORY_NAMES = {**CATEGORY_NAMES, "pet_products": "宠物用品", "shoes": "鞋靴", "furniture": "家具", "lawn_and_garden": "庭院与园艺",
                         "office_product": "办公用品", "automotive": "汽车用品", "baby_product": "母婴", "digital_ebook_purchase": "电子书"}
# Categories offered as the review category on top of the scenario's subjects.
EXTRA_REVIEW_CATEGORIES = ("home_improvement", "kitchen", "furniture", "lawn_and_garden", "drugstore", "pet_products", "sports", "toy", "book",
                           "office_product", "automotive", "pc", "electronics", "grocery", "baby_product")
# When too few reviews are about the product itself, the search widens to these categories of the review library.
RELATED = {
    "home": ("home", "home_improvement", "kitchen", "furniture", "lawn_and_garden"),
    "home_improvement": ("home_improvement", "home"),
    "kitchen": ("kitchen", "home"),
    "beauty": ("beauty", "drugstore"),
    "drugstore": ("drugstore", "beauty"),
    "wireless": ("wireless", "electronics", "pc"),
    "apparel": ("apparel", "shoes"),
    "pc": ("pc", "electronics"),
    "electronics": ("electronics", "pc"),
}
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")


@lru_cache(maxsize=1)
def load_rules() -> dict:
    return load_yaml(RULES_PATH)


def fast_pattern(keywords) -> re.Pattern:
    """The matching rule of rule_engine.compile_keyword_pattern, written the way the regex engine can skip ahead: one
    word-boundary group for word stems, one for whole words ('=' prefix), one for phrases, plain substrings for CJK.
    Same hits; 0.8 s against 6 s for 18k reviews (2026-12-05)."""
    stems, whole, phrases, other, cjk = [], [], [], [], []
    for keyword in sorted((str(word) for word in keywords), key=len, reverse=True):
        if CJK.search(keyword):
            cjk.append(re.escape(keyword))
        elif keyword.startswith("="):
            whole.append(re.escape(keyword[1:]))
        elif not re.match(r"\w", keyword):
            other.append(r"(?<!\w)" + re.escape(keyword) + r"\w*")  # starts with a symbol, where \b would mean something else
        elif " " in keyword:
            phrases.append(re.escape(keyword))
        else:
            stems.append(re.escape(keyword))
    parts = [r"\b(?:" + "|".join(group) + tail + ")" for group, tail in ((stems, r"\w*"), (whole, r"(?!\w)"), (phrases, r"\w*")) if group]
    return re.compile("|".join([*parts, *other, *cjk]), re.IGNORECASE)


def only_negated(text: str, pattern: re.Pattern, negation: re.Pattern | None) -> bool:
    """True when the text hits the pattern but every hit sits inside a praise phrase (easy to install, no wobble)."""
    if negation is None:
        return False
    praised = [hit.span() for hit in negation.finditer(text)]
    if not praised:
        return False
    spans = [hit.span() for hit in pattern.finditer(text)]
    return bool(spans) and all(any(lo <= start and end <= hi for lo, hi in praised) for start, end in spans)


def subject_name(code: str | None, scenario=None) -> str:
    if not code:
        return "未识别"
    if scenario is not None and code in scenario.subjects:
        return scenario.subjects[code].name
    return REVIEW_CATEGORY_NAMES.get(code, code)


def subject_options(scenario) -> list[dict]:
    """What the page offers as the review category: the scenario's subjects, then the review library's other categories."""
    options = [{"id": subject.id, "name": subject.name} for subject in scenario.subjects.values()]
    known = {option["id"] for option in options}
    options += [{"id": code, "name": REVIEW_CATEGORY_NAMES.get(code, code)} for code in EXTRA_REVIEW_CATEGORIES if code not in known]
    return options


def family_set(subject: str | None, rules: dict | None = None) -> dict:
    """Which problem families apply to a kind of product: hard goods get the six rule families plus the review lexicon's
    aspects that do not overlap with them (packaging, shipping, price…); beauty gets the lexicon alone. `directions`
    rewrites a lexicon aspect's direction where its beauty wording does not fit the kind of product."""
    rules = rules or load_rules()
    sets = rules.get("family_sets") or {}
    chosen = sets.get((rules.get("subject_sets") or {}).get(subject or "", "hard")) or {}
    return {"rule": list(chosen.get("rule") or []), "lexicon": list(chosen.get("lexicon") or []), "directions": dict(chosen.get("directions") or {})}


def wilson_low(count: int, n: int, z: float = 1.96) -> float:
    """The lower end of the 95% confidence interval around count/n. A family enters the opportunity judgement when this
    lower end clears the floor, so four mentions among 32 reviews count and three among 112 do not."""
    if not n:
        return 0.0
    share = count / n
    return (share + z * z / (2 * n) - z * ((share * (1 - share) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n)


# ---------------------------------------------------------------- currencies and prices
def _unit(forms: list[str]) -> str:
    """One alternation for a currency's spellings: a letter code must stand alone, and a bare symbol must not be the tail of another's ($ in US$, A$)."""
    def one(form: str) -> str:
        escaped = re.escape(form)
        if len(form) > 1 and form.isascii() and form.isalpha():
            return r"(?<![A-Za-z])" + escaped + r"(?![A-Za-z])"
        if len(form) <= 2 and not form.isalpha():
            return r"(?<![A-Za-z])" + escaped
        return escaped
    return "|".join(one(form) for form in sorted(set(forms), key=len, reverse=True))


CURRENCY_WORDS: dict[str, list[str]] = {code: list(dict.fromkeys([*forms["symbols"], *forms["words"], code])) for code, forms in CURRENCY_FORMS.items()}
CURRENCY_WORDS["USD"] += ["刀", "dollar", "dollars"]
CURRENCY_WORDS["CNY"] = ["人民币", "RMB", "CNY", "¥", "￥", "元"]
_OF_FORM = {form.lower(): code for code, forms in CURRENCY_WORDS.items() for form in forms}
CURRENCY_MENTION = re.compile(_unit([form for forms in CURRENCY_WORDS.values() for form in forms]), re.IGNORECASE)

NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
UNIT = r"(?:美元|美金|刀|欧元|英镑|日元|韩元|人民币|元|dollars?|usd|euros?|pounds?|yen|won)?"
PRICE_CUE = re.compile(r"售价|价格|价位|定价|单价|预算|美金|美元|欧元|英镑|日元|韩元|人民币|刀|元|price|pricing|budget", re.IGNORECASE)
RANGE = re.compile(rf"(?P<a>{NUM})\s*(?:-|–|—|~|～|－|到|至|or|to)\s*(?P<b>{NUM})")
BELOW = re.compile(rf"(?:(?:不超过|不高于|不多于|最多|(?<!不)(?:低于|少于|小于)|under|below|up to|max(?:imum)?(?: of)?)\s*(?P<a>{NUM})"
                   rf"|(?P<b>{NUM})\s*{UNIT}\s*(?:以下|以内|之内|及以下|封顶|或更少|under|below|up to|max\b|or less))", re.IGNORECASE)
ABOVE = re.compile(rf"(?:(?:不低于|不少于|至少|起步价|above|over|at least|min(?:imum)?(?: of)?)\s*(?P<a>{NUM})"
                   rf"|(?P<b>{NUM})\s*{UNIT}\s*(?:以上|及以上|或更多|起|起步|and up|or more|min\b|minimum))", re.IGNORECASE)
AROUND = re.compile(rf"(?P<a>{NUM})\s*{UNIT}\s*(?:左右|上下|±|around|about|approx\.?)", re.IGNORECASE)
MIN_REVIEWS = re.compile(r"(?:评论|评价)(?:数|量)?\s*(?:≥|>=|＞|>|大于|超过|多于|不少于|不低于|至少|达到)\s*(\d[\d,]*)\s*(万)?", re.IGNORECASE)
MIN_REVIEWS_AFTER = re.compile(r"(?:评论|评价)(?:数|量)?\s*(\d[\d,]*)\s*(万)?\s*(?:条|个)?\s*(?:以上|及以上|或更多|起|\+)", re.IGNORECASE)
MIN_REVIEWS_EN = re.compile(r"(?:(?:at least|over|above|more than|minimum of)\s+)(\d[\d,]*)\s*(?:\+\s*)?reviews?\b|(\d[\d,]*)\s*\+\s*reviews?\b", re.IGNORECASE)


def _num(raw: str) -> float:
    return float(str(raw).replace(",", ""))


def currencies_in(text: str, market: str | None = None) -> list[tuple[str, str]]:
    """Every currency the sentence names, in order: (ISO code, the spelling it used). ¥ is yen for Japan; in a sentence about
    anywhere else it is renminbi."""
    found = []
    for match in CURRENCY_MENTION.finditer(text or ""):
        form = match.group(0)
        code = _OF_FORM[form.lower()]
        if code == "CNY" and form in ("¥", "￥") and market == "JP":
            code = "JPY"
        found.append((code, form))
    return found


def price_text(low: float | None, high: float | None, currency: str) -> str:
    unit = CURRENCY_NAMES.get(currency, currency)
    if low is None and high is None:
        return "不限价格"
    if low is None:
        return f"{high:g} {unit}以下"
    if high is None:
        return f"{low:g} {unit}以上"
    return f"{low:g} {unit}" if low == high else f"{low:g}–{high:g} {unit}"


def parse_price(text: str, market: str | None = None) -> dict | None:
    """The price band in a task sentence, with the clause it was read from. None when the sentence names no price."""
    # an ASCII comma between digits is a thousands separator (1,000–2,500), not the end of a clause
    pieces = [piece.strip() for piece in re.split(r"[，。；;！!？?\n、]|(?<!\d),|,(?!\d)|并且|同时|以及|且", text or "")]
    cues = [piece for piece in pieces if piece and (PRICE_CUE.search(piece) or currencies_in(piece, market))]
    if not cues:
        return None
    clause = cues[0]
    low = high = None
    how = ""
    match = RANGE.search(clause)
    below, above, around = BELOW.search(clause), ABOVE.search(clause), AROUND.search(clause)
    if match:
        low, high = sorted((_num(match.group("a")), _num(match.group("b"))))
    elif around and not below and not above:
        centre = _num(around.group("a"))
        low, high = round(centre * 0.8, 2), round(centre * 1.2, 2)
        how = "，写的是左右价，按上下各两成放宽"
    else:
        if below:
            high = _num(below.group("a") or below.group("b"))
        if above:
            low = _num(above.group("a") or above.group("b"))
        if low is None and high is None:
            lone = re.search(NUM, clause)
            if lone:
                centre = _num(lone.group(1))
                low, high = round(centre * 0.7, 2), round(centre * 1.3, 2)
                how = "，只写了一个价，按上下各三成放宽"
    if low is None and high is None:
        return None
    if low is not None and high is not None and low > high:
        low, high = high, low
    if not how:
        how = "" if (low is not None and high is not None) else ("，只写了上限" if high is not None else "，只写了下限")
    named = currencies_in(clause, market) or currencies_in(text, market)
    market_currency = MARKET_CURRENCY.get(market or "")
    if named:
        currency, currency_reading = named[0][0], f"写了{named[0][1]}，按{CURRENCY_NAMES.get(named[0][0], named[0][0])}理解"
    elif market_currency:
        currency, currency_reading = market_currency, f"没写币种，按{MARKETS[market]['name']}的币种"
    else:
        currency, currency_reading = "USD", "没写币种，按美元"
    return {"min": low, "max": high, "currency": currency, "currency_named": bool(named), "currency_reading": currency_reading,
            "text": price_text(low, high, currency), "clause": clause, "how": how, "reading": f"从「{clause}」读出{how}"}


def min_reviews_in(text: str) -> int | None:
    """A lower bound on the review count written in the task ("评论数 500 以上"), if there is one."""
    match = MIN_REVIEWS.search(text or "") or MIN_REVIEWS_AFTER.search(text or "")
    if match:
        return int(_num(match.group(1)) * (10000 if match.group(2) else 1))
    english = MIN_REVIEWS_EN.search(text or "")
    return int(_num(english.group(1) or english.group(2))) if english else None


# ---------------------------------------------------------------- the task sentence (step 1)
PRODUCT_AFTER = re.compile(
    r'(?:研究|调研|分析|看看|选品|想做|想卖|准备做|准备卖|了解|看一下|看下)\s*(?:一下|一个|一款|一批|这个|这类|这种)?\s*[「“"『]?(?P<product>[^，,。；;！!？?「」“”"『』:：的]{2,24}?)'
    r'[」”"』]?\s*(?:这个|这类|这种)?\s*(?:类目|品类|类|赛道|市场|产品|系列)?\s*(?=[，,。；;！!？?]|$|\s*(?:筛选|重点|价格|售价))'
)
QUOTED = re.compile(r"[「“\"‘']([^」”\"’']{2,20})[」”\"’']")
NOT_PRODUCT = ("亚马逊", "amazon", "平台", "站点", "跨境", "电商", "类目", "品类", "美国", "日本", "德国", "法国", "西班牙", "站")


def _without_market(product: str, market_words: list[str]) -> str:
    """「美国站壁挂置物架」-> 「壁挂置物架」: the market's words, the platform's name and a bare 站 taken out, case-insensitively."""
    for word in sorted({*market_words, *NOT_PRODUCT}, key=len, reverse=True):
        if word:
            product = re.sub(re.escape(word), " ", product, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", product).strip(" 站的-—·:：")


def read_product(text: str, scenario) -> tuple[str | None, str, str | None]:
    """The product the sentence names after 研究/调研/…, else a quoted phrase, else a subject word, else what guess_subject finds.
    A sentence that names a whole category (研究美妆类目) gives (None, reading, category): every product of it is in scope.
    The third value is a review-library category the sentence itself named, when it did."""
    market_words = [word for entry in scenario.market_words.values() for word in entry]
    rules = load_rules()
    heads = rules["heads"]
    match = PRODUCT_AFTER.search(text)
    if match:
        product = _without_market(match.group("product"), market_words)
        if len(product) >= 2:
            category = _category_word(product, scenario, heads)
            if category:
                return None, f"研究的是整个{subject_name(category, scenario)}类目：不限定商品，按价格带看全类目", category
            return product, f"从「{match.group(0).strip()}」里认出", None
    quoted = QUOTED.search(text)
    if quoted:
        product = _without_market(quoted.group(1), market_words)
        if len(product) >= 2:
            return product, f"从引号里的「{product}」认出", None
    for subject in scenario.subjects.values():
        word = next((word for word in sorted((w for w in subject.words if len(w) >= 2), key=len, reverse=True) if word in (text or "").lower()), None)
        if word:
            if word in heads:
                return word, f"从主题词「{word}」认出", None
            return None, f"研究的是整个{subject.name}类目：不限定商品，按价格带看全类目", subject.id
    found = guess_subject(text)
    if found:
        return found, "按「卖/做/上架到……」的句式认出", None
    return None, "没认出商品名：请写成「研究××类目」，或在下面手动填写", None


def _category_word(product: str, scenario, heads: dict) -> str | None:
    """When what stands after 研究 is a category rather than a product (家居, 厨房, 美妆, 玩具): its review-library category."""
    for code, subject in scenario.subjects.items():
        if product in subject.words and product not in heads:
            return code
    for code, name in CATEGORY_NAMES.items():
        if code not in ("all", "other") and product == name:
            return code
    return None


def read_subject(product: str | None, head: str | None, scenario, rules: dict | None = None) -> tuple[str | None, str]:
    """Which review-library category holds this product's reviews: the glossary first, then the scenario's subject words, then category names."""
    rules = rules or load_rules()
    by_head = {name: code for code, names in (rules.get("head_subjects") or {}).items() for name in names}
    if head and head in by_head:
        return by_head[head], f"「{head}」在词表里归到{subject_name(by_head[head], scenario)}"
    lowered = (product or "").lower()
    for code, subject in scenario.subjects.items():
        if any(word in lowered for word in subject.words if len(word) >= 2):
            return code, f"按主题词归到{subject.name}"
    for code, name in CATEGORY_NAMES.items():
        if code not in ("all", "other") and ((len(code) > 2 and code in lowered) or (len(name) >= 2 and name in (product or ""))):
            return code, f"按类目名「{name}」归入"
    return None, "认不出属于哪个评论类目：请在下面选一个"


def parse_brief(text: str, scenario, edits: dict | None = None, rules: dict | None = None) -> dict:
    """Step 1. The task sentence read field by field. `edits` holds the fields the user corrected on the page; each one wins over
    the sentence. Every field carries its reading so the page can show why it was read that way."""
    rules = rules or load_rules()
    text = (text or "").strip()
    edits = {key: value for key, value in (edits or {}).items() if value not in (None, "", [])}
    lowered, warnings = text.lower(), []

    market_edit = str(edits.get("market") or "").strip().upper()
    if market_edit and scenario.accepts(market_edit):
        market, market_reading = market_edit, "手动填写"
    else:
        hits = sorted((lowered.find(word), code, word) for code, words in scenario.market_words.items() for word in words if word and word in lowered)
        if hits:
            market, market_reading = hits[0][1], f"从「{hits[0][2]}」认出"
        else:
            market = "US" if scenario.accepts("US") else scenario.default_market
            market_reading = f"没写市场：按{MARKETS[market]['name']}"
    if "product" in edits:
        product, product_reading, hint = str(edits["product"]).strip() or None, "手动填写", None
    else:
        product, product_reading, hint = read_product(text, scenario)
    whole = product is None and "整个" in product_reading
    head = head_of(product, rules)
    subject_edit = str(edits.get("subject") or "").strip()
    if subject_edit and (subject_edit in scenario.subjects or subject_edit in REVIEW_CATEGORY_NAMES):
        subject, subject_reading = subject_edit, "手动填写"
    elif whole and hint:
        subject, subject_reading = hint, f"研究的是整个{subject_name(hint, scenario)}类目"
    else:
        subject, subject_reading = read_subject(product, head, scenario, rules)

    band_edit = edits.get("band") or edits.get("price")
    if band_edit or edits.get("price_min") is not None or edits.get("price_max") is not None:
        written = str(band_edit) if band_edit else f"{edits.get('price_min') or ''}–{edits.get('price_max') or ''}"
        unlimited = written.strip().lower() in ("不限", "不限价格", "all", "any", "")
        price = None if unlimited else parse_price(f"价格 {written}", market)
        price_reading = "手动填写" if price else "手动填写：不限价格"
    else:
        price = parse_price(text, market)
        price_reading = price["reading"] if price else "没写价格带：不限价格"
    currency = price["currency"] if price else MARKET_CURRENCY.get(market, "USD")
    low, high = (price["min"], price["max"]) if price else (None, None)

    if "focus" in edits:
        focus = [key for key in FOCUS_ORDER if key in edits["focus"]] or list(FOCUS_ORDER)
        focus_reading = "手动填写"
    else:
        focus = [key for key in rules["focus_words"] if any(word in text for word in rules["focus_words"][key])]
        focus_reading = f"从「{'、'.join(rules['focus_words'][key][0] for key in focus)}」认出" if focus else "没写分析重点：四项都做"
    minimum = min_reviews_in(text)

    market_currency = MARKET_CURRENCY.get(market)
    if price and price["currency_named"] and market_currency and price["currency"] != market_currency:
        warnings.append(f"价格写的是{CURRENCY_NAMES.get(price['currency'])}，{MARKETS[market]['name']}的币种是{CURRENCY_NAMES.get(market_currency)}；"
                        f"价格带按{CURRENCY_NAMES.get(price['currency'])}理解。")
    if market != "US":
        warnings.append(f"竞品商品表目前只有美国站：{MARKETS[market]['name']}的竞品清单和市场结构会显示「未获取」，差评痛点和搜索词照常出。")
    if product is None and not whole:
        warnings.append("没认出商品名：请在任务卡里填写。")
    elif product is not None and head is None and not _ascii_words(product):
        warnings.append(f"词表里没有「{product}」的英文检索词：配了大模型时由它翻译，否则竞品清单显示「未获取」。")
    if not subject:
        warnings.append("认不出这件商品属于哪个评论类目：差评痛点这一步会显示「未获取」，请在任务卡里选一个。")
    return {
        "text": text, "market": market, "market_name": MARKETS[market]["name"], "market_reading": market_reading,
        "language": MARKETS[market].get("language"), "product": product, "product_reading": product_reading, "whole_category": whole,
        "subject": subject, "subject_name": subject_name(subject, scenario), "subject_reading": subject_reading,
        "currency": currency, "currency_reading": price["currency_reading"] if price else f"按{MARKETS[market]['name']}的币种",
        "price_min": low, "price_max": high, "price_text": price["text"] if price else "不限价格",
        "price_reading": price_reading, "min_reviews": minimum, "focus": focus, "focus_reading": focus_reading,
        "focus_labels": [FOCUS_LABELS[key] for key in focus], "warnings": warnings,
    }


def _ascii_words(product: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9 ',\-]{1,40}", product or ""))


# ---------------------------------------------------------------- search words (step 2)
def head_of(product: str | None, rules: dict | None = None) -> str | None:
    """The glossary head inside the product name: 「壁挂置物架」-> 「置物架」."""
    rules = rules or load_rules()
    return next((key for key in sorted(rules["heads"], key=len, reverse=True) if product and key in product), None)


def term_groups(product: str | None, rules: dict | None = None) -> dict | None:
    """English search words for a Chinese product name: one of the head words, every modifier group, none of the excluded words.
    「壁挂置物架」-> head shelf/shelves/shelving, must wall|floating|mounted, not bracket/liner/clip… None when the name is not in the glossary."""
    rules = rules or load_rules()
    if not product:
        return None
    if _ascii_words(product):
        return {"head": [product.lower().strip()], "must": [], "not": [], "left": ""}  # typed in English: the phrase itself is the head
    key = head_of(product, rules)
    if key is None:
        return None
    entry = rules["heads"][key]
    entry = {"head": entry} if isinstance(entry, list) else entry
    rest, must = product, []
    for word in sorted(rules["modifiers"], key=len, reverse=True):
        if word in rest:
            must.append([term.lower() for term in rules["modifiers"][word]])
            rest = rest.replace(word, " ")
    return {"head": [term.lower() for term in entry["head"]], "must": must, "not": [term.lower() for term in entry.get("not", [])], "left": re.sub(r"\s+", " ", rest).strip()}


def terms_pattern(groups: dict | None, relax: bool = False) -> str | None:
    """A case-insensitive regex for "this text is about the product": one of the head words, every modifier group (unless relaxed),
    none of the excluded words. Heads match a word start (shelf -> shelves); modifiers and exclusions match whole words."""
    if not groups or not groups.get("head"):
        return None
    cjk = bool(CJK.search(" ".join(groups["head"])))

    def word(term: str, stem: bool) -> str:
        if cjk:
            return re.escape(term)
        escaped = re.escape(term).replace(r"\ ", r"[- ]")
        return r"(?<![A-Za-z])" + escaped + (r"[A-Za-z]*" if stem else r"(?![A-Za-z])")

    def any_of(terms: list[str], stem: bool = True) -> str:
        return "(?=.*(?:" + "|".join(word(term, stem) for term in terms) + "))"

    parts = [any_of(groups["head"])] + ([] if relax else [any_of(group, stem=False) for group in groups["must"]])
    if groups.get("not"):
        parts.append("(?!.*(?:" + "|".join(word(term, False) for term in groups["not"]) + "))")
    return "(?i)^" + "".join(parts)


def search_words(groups: dict | None) -> list[str]:
    """The words as a reader would type them, for the page and the logs."""
    if not groups:
        return []
    return list(dict.fromkeys([*groups["head"], *(term for group in groups["must"] for term in group)]))


def filter_listings(frame: pd.DataFrame, pattern: str | None, brief: dict) -> dict:
    """The rows of one listing table that are about this product (by title) and inside the price band. No pattern means the
    whole category is in scope, which is allowed only when the task asked for a category."""
    empty = frame.iloc[0:0]
    if frame.empty or (not pattern and not brief.get("whole_category")):
        return {"matched": 0, "with_price": 0, "in_band": 0, "outside_band": 0, "frame": empty}
    about = frame if not pattern else frame[frame["title"].fillna("").str.contains(pattern, regex=True).to_numpy()]
    priced = about[about["price"].notna()]
    low, high = brief.get("price_min"), brief.get("price_max")
    if low is None and high is None:
        in_band = priced
    else:
        inside = pd.Series(True, index=priced.index)
        if low is not None:
            inside &= priced["price"] >= low
        if high is not None:
            inside &= priced["price"] <= high
        in_band = priced[inside]
    return {"matched": int(len(about)), "with_price": int(len(priced)), "in_band": int(len(in_band)), "outside_band": int(len(priced) - len(in_band)),
            "frame": in_band.sort_values("rating_number", ascending=False)}


def first_date(details) -> str | None:
    """Date First Available from a listing's details, as YYYY-MM-DD; None when the listing does not carry it
    (most listings have no details at all, which is NaN here)."""
    try:
        data = json.loads(details) if isinstance(details, str) else None
    except ValueError:
        return None
    raw = str((data or {}).get("Date First Available") or "").strip() if isinstance(data, dict) else ""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue  # not this format; a date in a format nobody listed here stays unread
    return None


def compile_claims(rules: dict | None = None) -> dict[str, re.Pattern]:
    """The selling-point patterns per problem family: what a competitor's title or bullets say about it."""
    rules = rules or load_rules()
    table = {fid: re.compile("|".join(body["claims"]), re.IGNORECASE) for fid, body in rules["families"].items()}
    table.update({aid: re.compile("|".join(patterns), re.IGNORECASE) for aid, patterns in (rules.get("lexicon_claims") or {}).items()})
    return table


def listing_rows(frame: pd.DataFrame, market: str, rules: dict | None = None, families: dict | None = None) -> list[dict]:
    """One record per competitor: price, rating, review count, the estimated units sold with its formula, the store, the link,
    and which problem families its title or bullets make a specific claim about. Call it with the best-reviewed rows only
    (the regexes run per row). With `families` (selection.family_set) only that kind of product's families are looked for:
    a shelf is not judged on 质地 or 温和配方."""
    rules = rules or load_rules()
    low, high = rules["estimate"]["review_rate"]
    claims = compile_claims(rules)
    if families:
        wanted = set(families.get("rule") or []) | set(families.get("lexicon") or [])
        claims = {fid: pattern for fid, pattern in claims.items() if fid in wanted}
    domain = AMAZON_DOMAINS.get(market, "amazon.com")
    rows = []
    for row in frame.itertuples(index=False):
        reviews = int(row.rating_number or 0)
        text = f"{row.title or ''} {row.features or ''}"
        rows.append({
            "asin": str(row.asin), "title": (row.title or "")[:200], "store": (row.store or "").strip()[:60],
            "price": None if pd.isna(row.price) else round(float(row.price), 2),
            "rating": None if pd.isna(row.rating) else round(float(row.rating), 2),
            "reviews": reviews, "est_units": [int(reviews / high), int(reviews / low)],
            "date": first_date(row.details), "url": f"https://www.{domain}/dp/{row.asin}", "evidence_id": f"LIST-{row.asin}",
            "claims": [fid for fid, pattern in claims.items() if pattern.search(text)],
        })
    return rows


def _brand_counts(stores: pd.Series) -> list[dict]:
    """The stores by number of listings, with spellings that differ only in case counted as one."""
    counts: Counter = Counter()
    shown: dict[str, str] = {}
    for value in stores.dropna():
        name = str(value).strip()
        if name:
            counts[name.lower()] += 1
            shown.setdefault(name.lower(), name)
    return [{"store": shown[key], "n": count} for key, count in counts.most_common(6)]


def structure(frame: pd.DataFrame, brief: dict, rules: dict | None = None, coverage: float | None = None, price_coverage: float | None = None) -> dict:
    """Market structure from the competitors in the price band. Every figure is counted here, so it is measured; the one
    extrapolation (how many competitors the whole category holds) is labelled estimated and shows its assumptions:
    `coverage` is the share of the category file the table holds, `price_coverage` the share of matched listings that carry a price."""
    rules = rules or load_rules()
    limits, thresholds = rules["sample"], rules["structure"]
    currency = brief.get("currency") or "USD"
    n = int(len(frame))
    base = {"status": "empty", "n": 0, "note": "价格带里没有竞品：放宽价格带，或换一个更宽的商品名", "price": None, "currency": currency,
            "histogram": None, "rating": None, "reviews": None, "top10": None, "brands": [], "leader_rating": None, "new_listings": None,
            "units": {"median_est": None, "note": rules["estimate"]["note"]}, "crowd": None, "implied_total": None, "implied_estimated": False,
            "implied_note": "", "summary": "", "coverage": coverage, "price_coverage": price_coverage,
            "min_in_band": limits["min_in_band"], "evidence_id": f"STRUCTURE-{brief.get('market') or 'US'}"}
    if not n:
        return base
    prices = sorted(float(value) for value in frame["price"].dropna())
    ratings = [float(value) for value in frame["rating"].dropna()]
    reviews = sorted(int(value) for value in frame["rating_number"])
    ranked = frame.sort_values("rating_number", ascending=False)
    leaders = ranked.head(10)
    total = sum(reviews) or 1
    top_share = sum(int(value) for value in leaders["rating_number"]) / total
    leader_ratings = [float(value) for value in leaders["rating"].dropna()]
    leader_mean = round(sum(leader_ratings) / len(leader_ratings), 2) if leader_ratings else None
    low, high = brief.get("price_min"), brief.get("price_max")
    lo = low if low is not None else (prices[0] if prices else 0)
    hi = high if high is not None else (prices[-1] if prices else 1)
    width = (hi - lo) / 6 or 1
    histogram = [0] * 6
    for price in prices:
        histogram[min(5, max(0, int((price - lo) / width)))] += 1
    dates = ranked["details"].map(first_date) if "details" in ranked.columns else pd.Series(None, index=ranked.index, dtype=object)
    dated = [day for day in dates if isinstance(day, str) and day]  # a missing date comes back from .map as NaN
    date_coverage = len(dated) / n if n else 0
    new_share = (sum(1 for day in dated if day >= NEW_SINCE) / len(dated)) if dated and date_coverage >= MIN_DATE_COVERAGE else None
    low_rate, _ = rules["estimate"]["review_rate"]
    units = sorted(int(int(value) / low_rate) for value in frame["rating_number"])
    factors, assumptions = [], []
    if coverage and 0 < coverage < 1:
        factors.append(float(coverage))
        assumptions.append(f"商品表只是类目文件的前 {coverage:.1%}")
    if price_coverage and 0 < price_coverage < 1:
        factors.append(float(price_coverage))
        assumptions.append(f"匹配到的商品里只有 {price_coverage:.1%} 带价格")
    implied = round(n / (factors[0] * factors[1] if len(factors) == 2 else factors[0])) if factors else n
    implied_note = f"{'；'.join(assumptions)}，按此反推全类目在这个价格带约 {implied:,} 个商品（估算）" if factors else ""
    crowd = "竞品很多" if implied >= thresholds["many_competitors"] else ("竞品不多" if implied < thresholds["few_competitors"] else "竞品数量中等")
    concentration = ("集中" if top_share >= thresholds["concentrated_top10"] else "分散" if top_share <= thresholds["fragmented_top10"] else "中等")
    if leader_mean is None:
        leader_note = "前十名没有评分数据"
    elif leader_mean >= thresholds["leader_rating_high"]:
        leader_note = "头部评分很高，靠正面硬拼很难突出"
    elif leader_mean < thresholds["leader_rating_low"]:
        leader_note = "头部评分偏低，有改进空间"
    else:
        leader_note = "头部评分中等"
    status = "ok" if n >= limits["min_in_band"] else "small"
    out = {
        **base,
        "status": status, "n": n, "crowd": crowd, "implied_total": implied, "implied_estimated": implied != n, "implied_note": implied_note,
        "note": "" if status == "ok" else f"价格带里只有 {n} 个竞品（要有 {limits['min_in_band']} 个才下结论）：下面只列数字，不下判断。",
        "price": {**band(prices), "min": prices[0], "max": prices[-1]} if prices else None,
        "histogram": {"edges": [round(lo + index * width, 2) for index in range(7)], "counts": histogram},
        "rating": {"mean": round(sum(ratings) / len(ratings), 2) if ratings else None, "rated": len(ratings),
                   "high": sum(1 for value in ratings if value >= 4.5), "mid": sum(1 for value in ratings if 4.0 <= value < 4.5),
                   "low": sum(1 for value in ratings if value < 4.0)},
        "reviews": {"median": reviews[len(reviews) // 2], "p90": reviews[min(len(reviews) - 1, int(len(reviews) * 0.9))],
                    "tiers": {"0–9": sum(1 for value in reviews if value < 10), "10–99": sum(1 for value in reviews if 10 <= value < 100),
                              "100–999": sum(1 for value in reviews if 100 <= value < 1000), "1000+": sum(1 for value in reviews if value >= 1000)}},
        "top10": {"review_share": round(top_share, 3), "reviews": sum(int(value) for value in leaders["rating_number"]), "concentration": concentration,
                  "leaders": [{"asin": str(row.asin), "title": str(row.title or "")[:80], "store": str(row.store or "").strip(), "reviews": int(row.rating_number),
                               "rating": None if pd.isna(row.rating) else round(float(row.rating), 2), "evidence_id": f"LIST-{row.asin}"} for row in leaders.itertuples(index=False)]},
        "brands": _brand_counts(frame["store"]),
        "leader_rating": {"mean": leader_mean, "note": leader_note},
        "new_listings": {"share": round(new_share, 3) if new_share is not None else None, "dated": len(dated), "coverage": round(date_coverage, 3), "since": NEW_SINCE,
                         "note": "按商品表里的 Date First Available 算：快照前 12 个月内上架的比例" if new_share is not None else "商品表里带上架日期的商品不到一半，不算新上架占比"},
        "units": {"median_est": units[len(units) // 2], "note": rules["estimate"]["note"]},
    }
    out["summary"] = (f"价格带里有 {n} 个竞品，中位价 {fmt_amount(band(prices)['median'] if prices else None, currency)}；"
                      f"前十名占 {top_share:.0%} 的评论，集中度{concentration}；{leader_note}（前十名平均 {leader_mean}）。")
    return out


def title_terms(frame: pd.DataFrame, skip=(), rules: dict | None = None, limit: int = 12) -> list[dict]:
    """Words and pairs of words that keep coming back in the titles of the best-reviewed competitors, minus the product's own words."""
    rules = rules or load_rules()
    stop = {str(word).lower() for word in rules["structure"]["title_stopwords"]} | {str(term).lower() for term in skip}
    top = frame.sort_values("rating_number", ascending=False).head(int(rules["structure"]["title_terms"]))
    if top.empty:
        return []
    docs = Counter()
    for title in top["title"].fillna(""):
        words = [found.lower() for found in re.findall(r"[A-Za-z][A-Za-z0-9']+", str(title)) if found.lower() not in stop and len(found) >= 3]
        docs.update(set(words) | {" ".join(pair) for pair in zip(words, words[1:])})
    chosen: list[tuple[str, int]] = []
    for gram, count in sorted(docs.items(), key=lambda item: (-item[1], -len(item[0]), item[0])):
        if len(chosen) >= limit or count < max(2, int(len(top) * 0.04)):
            break
        if any(set(gram.split()) & set(picked.split()) for picked, _ in chosen):
            continue  # "heavy" and "duty" once "heavy duty" is listed
        chosen.append((gram, count))
    return [{"term": gram, "titles": count, "share": round(count / len(top), 3)} for gram, count in chosen]


# ---------------------------------------------------------------- problem families in the reviews (step 2)
class PainLexicon:
    """Problem families of a lexicon: which ones a review mentions, in the review's own language, with the words that hit.
    Built from selection.yaml (the six rule families) or from the scenario's 13-aspect lexicon (see from_lexicon)."""

    def __init__(self, rules: dict | None = None):
        rules = rules or load_rules()
        self.families: dict = rules["families"]
        self.patterns = {fid: {lang: fast_pattern(words) for lang, words in body["keywords"].items()} for fid, body in self.families.items()}
        self.negation = {fid: {lang: fast_pattern(words) for lang, words in (body.get("negation") or {}).items()}
                         for fid, body in self.families.items() if body.get("negation")}
        self.labels = {fid: str(body.get("label") or body.get("zh") or fid) for fid, body in self.families.items()}

    @classmethod
    def from_lexicon(cls, aspects: dict) -> "PainLexicon":
        """The same machinery over the scenario lexicon (ecommerce.yaml): the same keywords, the same praise phrases, the same
        rule as AspectDetector, in the fast form. 13 aspects over 18k reviews: 19 s with the detector, about 2 s here."""
        return cls({"families": {aspect: body for aspect, body in (aspects or {}).items()}})

    def _pattern(self, fid: str, language: str | None):
        table = self.patterns[fid]
        return table.get(language) or table.get("en")

    def tags(self, text: str | None, language: str | None, only: str | None = None) -> dict[str, list[str]]:
        """{family: the words that hit}. A family whose every hit sits inside a praise phrase (easy to install, no wobble) is not mentioned."""
        language = normalise_language(language)
        found: dict[str, list[str]] = {}
        if not isinstance(text, str) or not text:
            return found
        for fid in ([only] if only else self.families):
            pattern = self._pattern(fid, language)
            if pattern is None or only_negated(text, pattern, self.negation.get(fid, {}).get(language)):
                continue
            spans = [hit.group(0) for hit in pattern.finditer(text)]
            if spans:
                found[fid] = spans[:8]
        return found

    def matrix(self, texts: pd.Series, languages: pd.Series, families=None) -> pd.DataFrame:
        """Boolean frame, one column per family, the same rule as tags(), counted row by row in the fast form."""
        texts = texts.fillna("").astype(str)
        languages = languages.map(normalise_language)
        columns = {}
        for fid in (families if families is not None else self.families):
            column = pd.Series(False, index=texts.index)
            for language in sorted(set(languages.dropna())):
                pattern = self._pattern(fid, language)
                mask = (languages == language).to_numpy()
                if pattern is None or not mask.any():
                    continue
                hit_labels = texts.index[mask][texts[mask].str.contains(pattern, regex=True).to_numpy()]
                negation = self.negation.get(fid, {}).get(language)
                if negation is not None and len(hit_labels):
                    praised = texts.loc[hit_labels].str.contains(negation, regex=True)
                    dropped = [label for label in hit_labels[praised.to_numpy()] if only_negated(texts[label], pattern, negation)]
                    hit_labels = hit_labels.drop(dropped)
                column.loc[hit_labels] = True
            columns[fid] = column
        return pd.DataFrame(columns, index=texts.index)


def _capped(frame: pd.DataFrame, cap: int | None) -> pd.DataFrame:
    return frame.sample(n=cap, random_state=7) if cap and len(frame) > cap else frame


def _quote_rows(frame: pd.DataFrame, positions: list[int], want: int) -> list[dict]:
    """Up to `want` verbatim reviews from the rows at `positions`, in that order (the caller puts the reviews that complain
    about little else first). Readable lengths are preferred; two reviews with the same opening are not both shown."""
    if not positions:
        return []
    seen: set[str] = set()
    lengths = frame["text"].fillna("").astype(str).str.len()

    def take(candidates: list[int], chosen: list[dict]) -> list[dict]:
        for position in candidates:
            row = frame.iloc[position]
            text = str(row["text"])
            if text[:50] in seen:
                continue
            seen.add(text[:50])
            chosen.append({"evidence_id": str(row["voice_id"]), "text": text[:360], "rating": None if pd.isna(row["rating"]) else float(row["rating"]),
                           "url": row["url"] if isinstance(row["url"], str) else None, "language": str(row["language"]) if pd.notna(row["language"]) else None})
            if len(chosen) >= want:
                break
        return chosen

    readable = [position for position in positions if 60 <= lengths.iloc[position] <= 320]
    return take(readable, []) if len(readable) >= want else take(positions, [])


def tag_pains(reviews: pd.DataFrame, lexicons: dict[str, PainLexicon], rules: dict | None = None, families: dict | None = None,
              cap: int | None = None, max_tagged: int = 200, offer: int = 80) -> dict:
    """The problem families counted over the 1–2 star rows of `reviews`, each with how many 4–5 star rows name it (the same
    words in a good review are praise, not a complaint), the words that hit and verbatim quotes.

    lexicons: {"rule": the six families of selection.yaml, "lexicon": the scenario's aspects}; families says which of each to
    count (family_set). `cap` samples the rows when there are many more (a whole category); the counts are then the sample's.
    `untagged_rows` returns up to `offer` negative reviews no lexicon understood, for a model to try."""
    rules = rules or load_rules()
    want = int(rules["sample"]["max_quotes"])
    rated = reviews["rating"]
    negative_total = int((rated <= 2).sum())
    negative, positive = _capped(reviews[(rated <= 2).to_numpy()], cap), _capped(reviews[(rated >= 4).to_numpy()], cap)
    out = {"rows": int(len(reviews)), "rated": int(rated.notna().sum()), "negative_total": negative_total, "negative": int(len(negative)),
           "positive": int(len(positive)), "sampled": len(negative) < negative_total, "families": []}
    if negative.empty:
        return out
    matrices, any_hit = [], pd.Series(False, index=negative.index)
    for source, lexicon in lexicons.items():
        wanted = [fid for fid in (families or {}).get(source, []) if fid in lexicon.families] if families else list(lexicon.families)
        if not wanted:
            continue
        hits = lexicon.matrix(negative["text"], negative["language"], wanted)
        any_hit |= hits.any(axis=1)
        praise = lexicon.matrix(positive["text"], positive["language"], wanted) if not positive.empty else None
        matrices.append((source, lexicon, hits, praise))
    # a review that complains about many things is weak support for any one of them: its quotes come after those of the
    # reviews that complain about little else (summed per lexicon first: the two lexicons have no column in common)
    breadth = sum(hits.astype(int).sum(axis=1) for _, _, hits, _ in matrices)
    for source, lexicon, hits, praise in matrices:
        for fid in hits.columns:
            positions = sorted((position for position, hit in enumerate(hits[fid].to_numpy()) if hit), key=lambda position: (breadth.iloc[position], position))
            if not positions:
                continue
            terms: Counter = Counter()
            for position in positions[:max_tagged]:
                spans = lexicon.tags(negative["text"].iloc[position], negative["language"].iloc[position], only=fid).get(fid, [])
                terms.update(str(span).lower() for span in spans)
            praised = int(praise[fid].sum()) if praise is not None else 0
            out["families"].append({
                "id": str(fid), "label": lexicon.labels[fid], "source": source, "count": len(positions), "of": int(len(negative)),
                "share": round(len(positions) / len(negative), 3),
                "praise": praised, "praise_share": round(praised / len(positive), 3) if praise is not None and len(positive) else None,
                "terms": [term for term, _ in terms.most_common(6)], "quotes": _quote_rows(negative, positions, want), "llm_tagged": 0,
                "evidence_id": f"PAIN-{fid}",
            })
    out["families"].sort(key=lambda item: -item["count"])
    # the reviews no lexicon understood, for a model to try when one is configured (the tool decides; capped at `offer`)
    untagged = negative[~any_hit.to_numpy()]
    offered = untagged.sample(n=min(offer, len(untagged)), random_state=7) if len(untagged) else untagged
    out["untagged"] = int(len(untagged))
    out["untagged_rows"] = [{"evidence_id": str(row.voice_id), "text": str(row.text)[:320], "rating": None if pd.isna(row.rating) else float(row.rating),
                             "url": row.url if isinstance(row.url, str) else None, "language": str(row.language) if pd.notna(row.language) else None}
                            for row in offered.itertuples(index=False)]
    return out


def verified_model_tags(answer, rows: list[dict], allowed: list[str]) -> list[dict]:
    """Keep the model's tags only when the family is one of ours and its quote is verbatim in one of the reviews it was given
    (the same check as tools_open._tag_aspects)."""
    kept = []
    for item in answer if isinstance(answer, list) else []:
        if not isinstance(item, dict):
            continue
        quote, fid = str(item.get("quote") or "").strip(), str(item.get("family") or item.get("id") or "")
        if fid not in allowed or len(quote) < 8:
            continue
        row = next((candidate for candidate in rows if quote in candidate["text"]), None)
        if row is not None:
            kept.append({"family": fid, "row": row, "quote": quote})
    return kept


def verified_terms(answer, language: str | None) -> list[str]:
    """Keep the search words a model proposed that can be matched in `language`; everything else is dropped.
    For a language written without spaces (ja, zh) a word may be in that script or a plain Latin word; for the other
    languages it must be plain Latin letters."""
    cjk = normalise_language(language) in ("ja", "zh", "yue")
    latin = re.compile(r"[a-z][a-z0-9 '\-]*")
    kept = []
    for word in answer if isinstance(answer, list) else []:
        text = str(word).strip().lower()
        if not 2 <= len(text) <= 40 or not ((CJK.search(text) or latin.fullmatch(text)) if cjk else latin.fullmatch(text)):
            continue
        if text not in kept:
            kept.append(text)
    return kept


# ---------------------------------------------------------------- the brief (step 3)
def claim_coverage(family: str, rows: list[dict], top: int = 50) -> dict:
    """Among the best-reviewed `top` competitors: how many, and what share, make the specific claim of this family in title or bullets."""
    leaders = sorted(rows, key=lambda row: -row["reviews"])[:top]
    claiming = sum(1 for row in leaders if family in (row.get("claims") or []))
    return {"claiming": claiming, "of": len(leaders), "share": round(claiming / len(leaders), 3) if leaders else None}


def opportunities(families: list[dict], rows: list[dict], rules: dict | None = None, directions: dict | None = None) -> list[dict]:
    """Pain × competitor claims -> one hypothesis per problem family: gap (few competitors claim it), entry, crowded, or
    too thin to judge. All of them are hypotheses to verify; none is a conclusion."""
    rules = rules or load_rules()
    setting, limits = rules["opportunity"], rules["sample"]
    out = []
    for family in families:
        fid = family["id"]
        if family.get("source") == "lexicon":
            option = rules["lexicon_aspects"].get(fid) or {}
            if not option.get("opportunity"):
                continue
            direction = str((directions or {}).get(fid) or option.get("direction") or "")
        else:
            direction = str(rules["families"][fid]["direction"])
        too_few = family["count"] < limits["min_pain_family"] or wilson_low(family["count"], family.get("of") or 0) < limits["min_family_rate"]
        if too_few:
            kind, coverage = "thin", None
        elif not rows:
            kind, coverage = "unknown", None
        else:
            coverage = claim_coverage(fid, rows, int(limits["top_competitors"]))
            kind = "gap" if coverage["share"] < setting["gap_below"] else "crowded" if coverage["share"] > setting["crowded_above"] else "entry"
        out.append({
            "family": fid, "label": family["label"], "direction": direction, "kind": kind,
            "label_kind": setting["labels"].get(kind) or {"thin": "样本少", "unknown": "待落到商品"}[kind],
            "count": family["count"], "of": family.get("of"), "share": family["share"], "coverage": coverage,
            "note": setting["notes"].get(kind) or ("差评里提得少，不进入机会判断。" if kind == "thin" else "没有可对比的竞品宣称：先落到一件具体商品，有了竞品清单再判断。"),
            "verify": setting["verify"].format(direction=direction), "stop": setting["stop"],
            "hypothesis": True, "evidence_id": family["evidence_id"],
        })
    order = {"gap": 0, "entry": 1, "crowded": 2, "unknown": 3, "thin": 4}
    out.sort(key=lambda item: (order[item["kind"]], -item["count"]))
    return [item for item in out if item["kind"] != "thin" or item["count"] >= 3]


def gaps(brief: dict, listings: dict, structure: dict, demand: dict, pains: dict) -> list[str]:
    """Everything the selection brief had to assume, sample or leave out, in the order the page shows it. Missing figures
    are named here; none is filled in."""
    out = list(brief.get("warnings") or [])
    status = listings.get("status")
    if status == "unavailable":  # more precise than the task card's standing warning about non-US markets, which it replaces
        out = [line for line in out if not line.startswith("竞品商品表目前只有美国站")]
        out.append(f"竞品清单、市场结构未获取：{listings.get('reason')}")
    elif status == "empty":
        out.append(listings.get("reason") or "价格带里没有筛到竞品。")
    elif listings:
        if listings.get("whole_category"):
            out.append("研究的是整个类目：竞品清单是价格带里评论最多的商品，竞品宣称覆盖度要落到一件具体商品再算。")
        elif status == "small":
            out.append(f"价格带里只有 {listings.get('rows')} 个竞品，市场结构只列数字、不下判断。")
        if (listings.get("coverage") or 1) < 1:
            out.append(f"商品表只是类目文件的前 {listings['coverage']:.0%}（文件内无序，近似随机抽样），按样本比例反推的全类目数量是估算。")
        if listings.get("price_coverage") is not None and listings["price_coverage"] < 1:
            out.append(f"匹配到的商品里只有 {listings['price_coverage']:.0%} 带价格：没价格的无法判断是否在价格带内，竞品数被低估。")
        if not listings.get("whole_category"):
            out.append("竞品按标题词匹配，会混入少量相邻品类。")
        if listings.get("estimate"):
            out.append(listings["estimate"])
        if (structure.get("top10") or {}).get("review_share") is not None:
            out.append("集中度用前十名的评论数占比代替市场份额：没有各家的销量。")
    if demand:
        out.append("搜索量未接入关键词工具；" + (demand.get("note") or "联想词来自必应，不是亚马逊站内搜索。"))
        if demand.get("reason") and demand.get("suggestions"):
            out.append(f"必应联想词没有拿全：{demand['reason']}")
    if pains:
        if pains.get("caveat"):
            out.append(pains["caveat"])
        if pains.get("scope_note"):
            out.append(pains["scope_note"] + ("（类目级差评太多，随机抽样后归类。）" if pains.get("sampled") else ""))
        if pains.get("negative_total") is not None and pains.get("negative") is not None and pains["negative"] < pains["negative_total"]:
            out.append(f"归类用的是抽样的 {pains['negative']:,} 条差评（共 {pains['negative_total']:,} 条）。")
        if (pains.get("model") or {}).get("offered"):
            model = pains["model"]
            out.append(f"词典没认出的 {model['offered']} 条差评交给大模型归类：提出 {model['kept'] + model['dropped']} 个标签，"
                       f"逐字核对对上的 {model['kept']} 个收了进来，其余丢弃。")
        out.append("所有机会都是假设：差评次数说明买家在意，竞品宣称覆盖度说明有没有人在讲，两者都不等于能卖出去。")
    return out


def handoff(brief: dict, opportunities_list: list[dict], launch_markets: tuple[str, ...] = ()) -> dict:
    """What the next links of the chain receive: an 上新任务 and a pre-filled 卖点调研 form. A whole-category study has not
    come down to one product, so it does not open an 上新任务; the page says why."""
    market = brief.get("market") or "US"
    market_name = MARKETS[market]["name"]
    subject = brief.get("subject_name")
    product = brief.get("product") or (f"{subject}类目" if subject else "这个类目")
    directions = [item["direction"] for item in opportunities_list if item.get("kind") in ("gap", "entry")]
    lead = "、".join(direction.split("（")[0].split("、")[0] for direction in directions[:3])
    band = brief.get("price_text") or "不限价格"
    scope = f"{product}在{market_name}站{band}这个价格带" if band != "不限价格" else f"{product}在{market_name}站"
    if lead:  # the study came out with directions: the next links work on them
        question = f"{scope}，围绕{lead}做差异化，上新任务怎么排？"
        asked = f"{product}在{market_name}，{lead}这几个方向哪些能当卖点？"
    else:     # no competitor list, so no direction: the next link starts from the reviews themselves
        question = f"{scope}，上新任务的商品页先讲哪个卖点？"
        asked = f"{product}在{market_name}，差评里反复出现的问题里哪些能当卖点？"
    fields = {"product_text": "，".join(part for part in (product, None if band == "不限价格" else f"目标价格带 {band}", f"差异化方向：{lead}" if lead else None) if part),
              "market": market, "category": brief.get("subject") or brief.get("product") or "home", "category_name": subject or "",
              "question": question, "source": {"kind": "selection", "directions": directions, "price_text": band}}
    reason = "" if market in launch_markets else f"上新任务目前只支持 {'、'.join(MARKETS[code]['name'] for code in launch_markets)}"
    if not reason and brief.get("whole_category"):
        reason = "全类目调研还没有落到具体商品：先从「发现」里选一个问题方向，再对一件商品做选品调研，或直接新建上新任务。"
    return {"launch": {**fields, "available": not reason, "unavailable_reason": reason},
            "research": {"market": market, "subject": brief.get("subject"), "product_text": brief.get("product") or "", "question": asked}}
