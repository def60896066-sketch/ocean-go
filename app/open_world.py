"""The open world: markets and subjects that have no review corpus and no lexicon entry of their own.

Until 2026-12-04 the agent knew seven review markets and about twenty categories. A task about Korea or about a
pet dryer fell back to the default (日本 / 美妆) and the report was about something else. This module lets the
agent recognise such a task and say what it can still find out, from which kind of source:

    guess_subject(text)   a product named in the sentence ("在韩国卖宠物烘干箱" -> 宠物烘干箱), when no subject word hits
    page_language(text)   which language a fetched page is in: script first, then lingua for Latin scripts
    voice_of(...)         whose voice a page is: 当地语言页 / 英文页 / 中文行业与卖家页. Only the first can be a local
                          buyer; a Chinese page about Korea is a seller's or an industry view and is labelled so.
    find_prices(...)      prices in a page, in the market's currency only, with the window they were read from

Everything here is rules: the agent must work without a model, and every reading is reported with its source.
"""
from __future__ import annotations

import re
import statistics
from functools import lru_cache

from app.config import CATEGORY_NAMES, MARKET_CURRENCY, MARKET_EN, MARKETS, OPEN_MARKETS

# ---------------------------------------------------------------- subjects
_PRODUCT = r"([一-鿿A-Za-z0-9][一-鿿A-Za-z0-9\- ]{1,14}?)"
SUBJECT_PATTERNS = (
    re.compile(r"(?:把|将)(?:一款|一种|一批|这款|我们的|自家的|国产)?" + _PRODUCT + r"(?:卖到|卖去|卖往|卖给|出口到|带到|推到|推向|做到|铺到|上架到)"),
    re.compile(r"(?:卖|做|上新|上架|推广|出口|代理|推)(?:一款|一种|一批|这款|我们的|自家的|国产)?" + _PRODUCT + r"(?=[到去在进，,。？?；;！!]|的(?:话|时候)|时|$)"),
    # "宠物烘干箱出海，韩国和日本先做哪个？": the product at the head of a clause, before 出海 / 出口
    re.compile(r"(?:^|[，,。；;！!？?\s])(?:我们的|自家的|国产)?" + _PRODUCT + r"(?:想|要|准备)?(?:出海|出口)"),
)
# Words that follow 做/卖 without being a product: "做跨境", "卖到", "做市场调研".
NOT_SUBJECT = ("我们", "我", "公司", "工厂", "企业", "跨境", "外贸", "电商", "生意", "市场", "运营", "推广", "品牌", "独立站", "亚马逊", "平台", "直播", "广告", "调研", "东西", "产品",
               "商品", "货", "什么", "哪些", "哪个", "好", "得", "起来", "出海", "本地化", "内容", "店", "店铺", "账号", "测试", "选品")
LEADING = re.compile(r"^(?:国货|国产|中国|一款|一种|一批|这款|自家|我们的|款)")
TRAILING = re.compile(r"(?:产品|商品|类|系列|品类|用品类)$")


def _market_words() -> tuple[str, ...]:
    words = [entry["name"] for entry in MARKETS.values()] + [word for entry in OPEN_MARKETS.values() for word in entry["words"]]
    return tuple(sorted({word for word in words if word}, key=len, reverse=True))


def guess_subject(text: str) -> str | None:
    """The product the sentence names, or None. Only used when none of the scenario's subject words hit."""
    for pattern in SUBJECT_PATTERNS:
        for match in pattern.finditer(text or ""):
            phrase = match.group(1).strip(" -")
            for word in _market_words():  # "韩国宠物烘干箱" -> "宠物烘干箱"
                phrase = phrase.replace(word, "")
            phrase = TRAILING.sub("", LEADING.sub("", phrase)).strip(" -")
            if len(phrase) < 2 or any(phrase == word or phrase.startswith(word) for word in NOT_SUBJECT):
                continue
            return phrase[:16]
    return None


def is_open_subject(subject_id: str, scenario) -> bool:
    """A subject neither in the scenario's table nor a category of the review corpus: free text, nothing precomputed."""
    return subject_id not in scenario.subjects and subject_id not in CATEGORY_NAMES


def subject_terms(subject) -> list[str]:
    """The words that make a page about this subject, lower-case: its name, its English name, its own words, and,
    for a long free-text name, its last two characters (宠物烘干箱 -> 烘干箱 is still on topic)."""
    words = [subject.name, subject.name_en, subject.name_local, *subject.words]
    if re.fullmatch(r"[一-鿿]{4,}", subject.name):
        words.append(subject.name[-3:])
    return list(dict.fromkeys(word.lower() for word in words if word and len(word) >= 2))


# ---------------------------------------------------------------- markets
def market_profile(market: str) -> dict:
    meta = MARKETS.get(market, {})
    open_entry = OPEN_MARKETS.get(market, {})
    return {"code": market, "name": meta.get("name", market), "language": meta.get("language"), "iso3": meta.get("iso3"),
            "en": MARKET_EN.get(market, market), "currency": MARKET_CURRENCY.get(market), "review": open_entry.get("review"),
            "open": bool(meta.get("open")), "words": [meta.get("name", market), *open_entry.get("words", [])]}


# ---------------------------------------------------------------- languages and voices
SCRIPTS = (
    ("ko", re.compile(r"[가-힯]")),
    ("ja", re.compile(r"[぀-ヿ]")),
    ("th", re.compile(r"[฀-๿]")),
    ("ar", re.compile(r"[؀-ۿ]")),
    ("ru", re.compile(r"[Ѐ-ӿ]")),
    ("zh", re.compile(r"[一-鿿]")),
)
LINGUA_CODES = {"ENGLISH": "en", "GERMAN": "de", "FRENCH": "fr", "SPANISH": "es", "VIETNAMESE": "vi", "ITALIAN": "it", "PORTUGUESE": "pt",
                "DUTCH": "nl", "INDONESIAN": "id", "MALAY": "ms", "POLISH": "pl", "TURKISH": "tr"}
LANGUAGE_NAMES = {"en": "英文", "de": "德语", "fr": "法语", "es": "西班牙语", "vi": "越南语", "it": "意大利语", "pt": "葡萄牙语", "nl": "荷兰语",
                  "id": "印尼语", "ms": "马来语", "pl": "波兰语", "tr": "土耳其语", "ko": "韩语", "ja": "日语", "th": "泰语", "ar": "阿拉伯语",
                  "ru": "俄语", "zh": "中文", "yue": "繁体中文", "latin": "拉丁字母"}


@lru_cache(maxsize=1)
def _latin_detector():
    try:
        from lingua import Language, LanguageDetectorBuilder
    except ImportError:
        return None
    names = [name for name in LINGUA_CODES if hasattr(Language, name)]
    return LanguageDetectorBuilder.from_languages(*[getattr(Language, name) for name in names]).build()


def page_language(text: str) -> str:
    """The language of a page: the first non-Latin script with enough characters, else lingua over Latin text."""
    text = text or ""
    for code, pattern in SCRIPTS:
        hits = len(pattern.findall(text))
        if hits >= 8 or (hits and hits >= len(text) * 0.15):
            return code
    detector = _latin_detector()
    if detector is None:
        return "latin"
    found = detector.detect_language_of(text[:600])
    return LINGUA_CODES.get(getattr(found, "name", ""), "latin")


def voice_of(language: str, market_language: str | None) -> str:
    """local: in the market's own language (the only kind that can be a local buyer); en: English, a review site or
    a guide; zh: a Chinese page about the market, the view of sellers and of the industry; other: anything else."""
    if market_language and language == market_language and language != "zh":
        return "local"
    if language == "en":
        return "en"
    if language == "zh":
        return "zh"
    return "other"


VOICE_LABELS = {"local": "当地语言页", "en": "英文页", "zh": "中文行业与卖家页", "b2b": "批发与供应商页", "other": "其他语言页"}
VOICE_ORDER = ("local", "en", "zh", "other", "b2b")


# ---------------------------------------------------------------- prices
# Symbol-only amounts are read on pages that are not Chinese; a Chinese page must name the currency in words,
# because ¥ on a Chinese page is renminbi, and $ on a Chinese page about Mexico may be US dollars.
CURRENCY_FORMS = {
    "JPY": {"symbols": ["¥", "￥", "JPY"], "words": ["円", "日元", "日圆"]},
    "EUR": {"symbols": ["€", "EUR"], "words": ["欧元", "€"]},
    "USD": {"symbols": ["US$", "$", "USD"], "words": ["美元", "美金", "US$", "USD"]},
    "GBP": {"symbols": ["£", "GBP"], "words": ["英镑", "£"]},
    "KRW": {"symbols": ["₩", "KRW"], "words": ["원", "韩元", "₩"]},
    "BRL": {"symbols": ["R$", "BRL"], "words": ["雷亚尔", "R$", "reais"]},
    "MXN": {"symbols": ["MX$", "MXN"], "words": ["墨西哥比索", "比索", "MXN", "MX$"]},
    "THB": {"symbols": ["฿", "THB"], "words": ["บาท", "泰铢", "THB", "฿"]},
    "IDR": {"symbols": ["Rp", "IDR"], "words": ["印尼盾", "卢比", "Rp", "IDR"]},
    "MYR": {"symbols": ["RM", "MYR"], "words": ["令吉", "林吉特", "马币", "RM"]},
    "PHP": {"symbols": ["₱", "PHP"], "words": ["菲律宾比索", "₱"]},
    "SAR": {"symbols": ["SAR", "SR", "ر.س"], "words": ["里亚尔", "沙特里亚尔", "SAR", "ريال"]},
    "AED": {"symbols": ["AED", "د.إ"], "words": ["迪拉姆", "AED", "درهم"]},
    "AUD": {"symbols": ["A$", "AU$", "AUD"], "words": ["澳元", "澳币", "A$", "AUD"]},
    "CAD": {"symbols": ["C$", "CA$", "CAD"], "words": ["加元", "加币", "C$", "CAD"]},
    "PLN": {"symbols": ["zł", "PLN"], "words": ["兹罗提", "zł", "PLN"]},
    "TRY": {"symbols": ["₺", "TL", "TRY"], "words": ["里拉", "₺", "TL"]},
    "RUB": {"symbols": ["₽", "руб", "RUB"], "words": ["卢布", "₽", "руб"]},
    "VND": {"symbols": ["₫", "đ", "VND"], "words": ["越南盾", "₫", "VND"]},
    "HKD": {"symbols": ["HK$", "HKD"], "words": ["港币", "港元", "HK$"]},
    "MOP": {"symbols": ["MOP"], "words": ["澳门元", "澳门币", "MOP"]},
}
CURRENCY_NAMES = {"JPY": "日元", "EUR": "欧元", "USD": "美元", "GBP": "英镑", "KRW": "韩元", "BRL": "雷亚尔", "MXN": "墨西哥比索", "THB": "泰铢",
                  "IDR": "印尼盾", "MYR": "令吉", "PHP": "菲律宾比索", "SAR": "沙特里亚尔", "AED": "迪拉姆", "AUD": "澳元", "CAD": "加元",
                  "PLN": "兹罗提", "TRY": "土耳其里拉", "RUB": "卢布", "VND": "越南盾", "HKD": "港元", "MOP": "澳门元", "CNY": "人民币"}
# Currencies written with a dot for thousands (1.299,90 €; R$ 1.299,90; Rp 1.250.000).
DOT_THOUSANDS = {"EUR", "BRL", "IDR", "TRY", "VND", "PLN", "RUB"}
NUMBER = r"(\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
WAN = r"(\d+(?:\.\d+)?)\s*万\s*"
B2B_HOSTS = ("alibaba.", "1688.", "made-in-china.", "globalsources.", "accio.", "hktdc.", "dhgate.", "indiamart.", "tradeindia.", "ec21.", "tradekey.")
B2B_WORDS = re.compile(r"MOQ|起订|批发|wholesale|FOB|EXW|出厂价|供应商|supplier|manufacturer|factory price|bulk", re.I)


# The smallest amount that can be a retail price: below it the figure is a model number, a percentage or a count
# that happened to sit next to a currency word ("13 đ" in a Vietnamese sentence).
MIN_PRICE = {"VND": 1000, "IDR": 1000, "KRW": 500, "JPY": 50, "RUB": 10, "TRY": 5, "THB": 5, "PHP": 5, "MXN": 5, "HKD": 2, "MOP": 2}


def parse_amount(raw: str, currency: str) -> float | None:
    text = raw.strip().replace(" ", "").replace(" ", "")
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        text = text.replace("." if decimal == "," else ",", "").replace(",", ".")
    elif "," in text:
        head, _, tail = text.rpartition(",")
        text = text.replace(",", "") if len(tail) == 3 else head.replace(",", "") + "." + tail
    elif "." in text:
        head, _, tail = text.rpartition(".")
        if len(tail) == 3 and (currency in DOT_THOUSANDS or text.count(".") > 1):
            text = text.replace(".", "")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value >= MIN_PRICE.get(currency, 0.5) else None


def _alternation(forms: list[str]) -> str:
    """A bare symbol must not be the tail of another currency's (the $ in R$, A$, MX$), nor a letter code part of a word."""
    def one(form: str) -> str:
        escaped = re.escape(form)
        if len(form) <= 2 and not form.isalpha():
            return r"(?<![A-Za-z])" + escaped
        if form.isascii() and form.isalpha():
            return r"(?<![A-Za-z])" + escaped + r"(?![A-Za-z])"
        return escaped
    return "|".join(one(form) for form in sorted(forms, key=len, reverse=True))


# An amount next to one of these is a fee, a fine or a cost, not what a buyer pays for the product (live run
# 2026-12-04: "月费4900日元", "100 万日元以下罚款" were read as the Japanese price of earbuds).
NOT_A_PRICE = re.compile(r"罚款|罚金|处罚|月费|年费|月租|租金|佣金|手续费|服务费|保证金|押金|注册费|认证费|检测费|申请费|费用|运费|邮费|关税|税费|成本|预算|营收|销售额|融资|估值|年薪|月薪|工资|补贴|免税额|规模|市场|出口额|进口额|交易额|GMV|亿"
                         r"|\bfines?\b|\bfees?\b|penalt|deposit|subscription|revenue|salary|budget|shipping cost|tariff|market size|billion|million", re.I)


def find_prices(text: str, currency: str, chinese_page: bool) -> list[dict]:
    """Every amount in `currency`, with a 60-character window around it. 万 counts as ten thousand on Chinese pages."""
    forms = CURRENCY_FORMS.get(currency)
    if not forms or not text:
        return []
    allowed = forms["words"] if chinese_page else list(dict.fromkeys(forms["symbols"] + forms["words"]))
    unit = _alternation(allowed)
    patterns = [re.compile(r"(?:" + unit + r")\s?" + NUMBER), re.compile(NUMBER + r"\s?(?:" + unit + r")")]
    found, seen = [], set()
    if chinese_page:
        for match in re.finditer(WAN + r"(?:" + unit + r")", text):
            value = float(match.group(1)) * 10000
            if value < MIN_PRICE.get(currency, 0.5):
                continue
            found.append((match.start(), match.end(), value))
            seen.add(match.start())
    for pattern in patterns:
        for match in pattern.finditer(text):
            if any(abs(match.start() - start) < 3 for start in seen):
                continue
            value = parse_amount(match.group(1), currency)
            if value is None:
                continue
            found.append((match.start(), match.end(), value))
            seen.add(match.start())
    rows = []
    for start, end, value in sorted(found):
        if NOT_A_PRICE.search(text[max(0, start - 14):end + 8]):
            continue
        rows.append({"value": value, "window": text[max(0, start - 30):end + 30].replace("\n", " ")})
    return rows


def is_b2b(url: str, text: str) -> bool:
    host = (url or "").lower()
    return any(marker in host for marker in B2B_HOSTS) or bool(B2B_WORDS.search(text or ""))


def band(values: list[float]) -> dict | None:
    """Quartiles of the amounts, after dropping what lies far outside them (a model number read as a price)."""
    values = sorted(values)
    if not values:
        return None
    if len(values) >= 4:
        q1, _, q3 = statistics.quantiles(values, n=4)
        spread = q3 - q1
        kept = [v for v in values if q1 - 3 * spread <= v <= q3 + 3 * spread] or values
    else:
        kept = values
    if len(kept) >= 4:
        q1, median, q3 = statistics.quantiles(kept, n=4)
    else:
        q1, median, q3 = min(kept), statistics.median(kept), max(kept)
    return {"n": len(kept), "dropped": len(values) - len(kept), "min": kept[0], "p25": q1, "median": median, "p75": q3, "max": kept[-1]}


def fmt_amount(value: float | None, currency: str) -> str:
    if value is None:
        return "–"
    digits = 0 if currency in {"JPY", "KRW", "IDR", "VND"} or value >= 100 else 2
    return f"{value:,.{digits}f} {CURRENCY_NAMES.get(currency, currency)}"


__all__ = ["CURRENCY_NAMES", "LANGUAGE_NAMES", "VOICE_LABELS", "VOICE_ORDER", "band", "find_prices", "fmt_amount", "guess_subject", "is_b2b",
           "is_open_subject", "market_profile", "page_language", "subject_terms", "voice_of"]
