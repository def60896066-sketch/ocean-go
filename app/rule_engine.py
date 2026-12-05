"""Rule engine: the explainable half of the model/rules pair.

Three detectors. Every hit points back to a rule or a source line, never to a bare score.

  AspectDetector   which aspects a text talks about                   the lexicon of a scenario file (app/rules/scenarios/*.yaml)
  ClaimRuleEngine  which advertising-claim risks a copy text carries   app/rules/claims_rules.yaml + what the scenario adds
  CultureRetriever which cultural norms of a market may be relevant   CultureLens + app/rules/culture_bridge.yaml

Input : text (and, for aspects, its language; for culture, the target market)
Process: compiled keyword matching; keyword bridging into the norm library
Output: aspect ids, claim flags with rule ids and matched spans, norm records with norm ids
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pandas as pd
import yaml

CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def compile_keyword_pattern(keywords: list[str]) -> re.Pattern:
    """One regex per keyword list. '=' prefix means whole word; CJK keywords match as substrings;
    everything else matches a word start plus the stem plus any letter ending."""
    parts = []
    for keyword in sorted((str(k) for k in keywords), key=len, reverse=True):
        if keyword.startswith("="):
            parts.append(r"(?<!\w)" + re.escape(keyword[1:]) + r"(?!\w)")
        elif CJK.search(keyword):
            parts.append(re.escape(keyword))
        else:
            parts.append(r"(?<!\w)" + re.escape(keyword) + r"\w*")
    return re.compile("|".join(parts), re.IGNORECASE)


def normalise_language(language: str | None) -> str | None:
    if not language:
        return None
    code = str(language).split("-")[0].split("_")[0].lower()
    return code or None


IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")
# Characters that exist only in the simplified script, so a text containing any of them is not traditional.
# Checked against the traditional side of the Cantonese corpora (scripts/probe_simplified.py): shared characters
# such as 喜、南、台、里、面、后、几 (茶几) are deliberately left out.
SIMPLIFIED_ONLY = set(
    "这个说对时会发价国门问体业电话买卖东车质疗术卫师医药厅订网关让给还仅优欢乐团际货转灯饭饮馆尝鲜热预费线击择楼层岁归万与专丝严两丽义习乡书乱争于亏亚产亲亿从众传伟伤"
    "顾忆态护报担损换据数断显标树检残杀满认训议记讲许论设访证评识诉词试诗诚该详误钱针钉钓钟钢钥铁银锐锅锋错锡锦镜镇长闪闭闯闲间闷闹闸阁阅队阳阴阵阶陆陈险随隐难"
    "无气汉动区华单双变过边开当忧怀总恶战执扫抢挂挥机杂权条样极构桥梦洁测烦烧爱环现画盖盘硕确码礼离种称稳紧纸练细终经结绝统绩续维编缘养写协压厂历号吗为么汤湾点务来"
)


def is_simplified(text: str | None) -> bool:
    """True when the text uses characters that only the simplified script has."""
    return any(ch in SIMPLIFIED_ONLY for ch in text or "")


class AspectDetector:
    """Detects which aspects a text talks about, in the text's own language.

    A lexicon may carry a `negation` block per aspect: praise-by-negation phrases such as 不刺激 or
    "no leak". A text whose every hit for the aspect sits inside such a phrase is not counted as
    mentioning the aspect (v0 counted 温和不刺激 as a mention of 刺激过敏). Only-negated is the rule:
    one genuine hit anywhere in the text still counts."""

    def __init__(self, aspects: dict):
        """`aspects` is the `lexicon` block of a scenario file: {aspect_id: {"zh": label, "keywords": {language: [keywords]}}}."""
        self.labels: dict[str, str] = {aspect_id: body["zh"] for aspect_id, body in aspects.items()}
        self.patterns: dict[str, dict[str, re.Pattern]] = {
            aspect_id: {lang: compile_keyword_pattern(keywords) for lang, keywords in body["keywords"].items()}
            for aspect_id, body in aspects.items()
        }
        self.negation: dict[str, dict[str, re.Pattern]] = {
            aspect_id: {lang: compile_keyword_pattern(phrases) for lang, phrases in (body.get("negation") or {}).items()}
            for aspect_id, body in aspects.items() if body.get("negation")
        }
        self.languages: tuple[str, ...] = tuple(sorted({lang for body in aspects.values() for lang in body["keywords"]}))

    def _pattern(self, aspect_id: str, language: str) -> re.Pattern | None:
        table = self.patterns[aspect_id]
        return table.get(language) or table.get("en")

    @staticmethod
    def _only_negated(text: str, pattern: re.Pattern, negation: re.Pattern | None) -> bool:
        """True when the text hits the aspect but every hit sits inside a praise-by-negation phrase."""
        if negation is None:
            return False
        negated = [match.span() for match in negation.finditer(text)]
        if not negated:
            return False
        spans = [match.span() for match in pattern.finditer(text)]
        return bool(spans) and all(any(lo <= start and end <= hi for lo, hi in negated) for start, end in spans)

    def _negation_pattern(self, aspect_id: str, language: str) -> re.Pattern | None:
        table = self.negation.get(aspect_id)
        return table.get(language) if table else None

    def detect(self, text: str | None, language: str | None) -> list[str]:
        if not isinstance(text, str) or not text:
            return []
        language = normalise_language(language)
        if language not in self.languages:
            return []  # no lexicon for this language: report nothing rather than guess with English
        found = []
        for aspect_id in self.patterns:
            pattern = self._pattern(aspect_id, language)
            if not pattern.search(text):
                continue
            if self._only_negated(text, pattern, self._negation_pattern(aspect_id, language)):
                continue
            found.append(aspect_id)
        return found

    def matches(self, text: str | None, language: str | None) -> dict[str, list[str]]:
        """The matched spans per aspect: what a reader would have to see to agree that the text talks about it."""
        found: dict[str, list[str]] = {}
        if not isinstance(text, str) or not text:
            return found
        language = normalise_language(language)
        for aspect_id in self.detect(text, language):
            pattern = self._pattern(aspect_id, language)
            found[aspect_id] = [match.group(0) for match in pattern.finditer(text)]
        return found

    def matrix_with_negated(self, texts: pd.Series, languages: pd.Series) -> tuple[pd.DataFrame, dict[str, int]]:
        """The aspect matrix plus, per aspect, how many texts were dropped because their only hits were
        praise-by-negation phrases. The counts go into the aspect table, so the exclusion stays auditable."""
        texts = texts.fillna("").astype(str)
        languages = languages.map(normalise_language)
        data = {}
        negated_counts: dict[str, int] = {}
        for aspect_id in self.patterns:
            column = pd.Series(False, index=texts.index)
            for language in self.languages:
                mask = languages == language
                if not mask.any():
                    continue
                column.loc[mask] = texts[mask].str.contains(self._pattern(aspect_id, language), regex=True)
            negation = self.negation.get(aspect_id)
            if negation:
                dropped: list = []
                for language, negation_pattern in negation.items():
                    hits = column & (languages == language)
                    if not hits.any():
                        continue
                    keyword_pattern = self._pattern(aspect_id, language)
                    for index, text in texts[hits].items():
                        if self._only_negated(text, keyword_pattern, negation_pattern):
                            dropped.append(index)
                if dropped:
                    column.loc[dropped] = False
                    negated_counts[aspect_id] = len(dropped)
            data[aspect_id] = column
        return pd.DataFrame(data, index=texts.index), negated_counts

    def matrix(self, texts: pd.Series, languages: pd.Series) -> pd.DataFrame:
        """Boolean DataFrame: one column per aspect, one row per text."""
        return self.matrix_with_negated(texts, languages)[0]


def copy_language(text: str | None, detector: AspectDetector) -> str | None:
    """The language a text is written in, as far as a lexicon can tell: Chinese when it has Chinese characters,
    otherwise the lexicon's first Latin language (English, for 接单)."""
    if not isinstance(text, str) or not text:
        return None
    if IDEOGRAPH.search(text):
        return "zh" if "zh" in detector.languages else None
    latin = [language for language in detector.languages if language != "zh"]
    return latin[0] if latin else None


DEFAULT_CAVEAT = "命中只是提示，不等于违规；发布前按目标市场现行法规人工复核"


class ClaimRuleEngine:
    """Checks a copy text against a set of pattern rules. One piece of machinery for three uses: the shared
    advertising-claim rules, what a scenario adds to them, and a scenario's wording notes (with a caveat of their own)."""

    def __init__(self, source, extra: tuple[dict, ...] | list[dict] = (), caveat: str = DEFAULT_CAVEAT):
        """`source` is the path of a rules file or a list of rules; `extra` extends it with rules of the same shape."""
        if isinstance(source, (str, Path)):
            self.rules = load_yaml(Path(source))["rules"] + [rule for rule in extra]
        else:
            self.rules = [rule for rule in source] + [rule for rule in extra]
        self.caveat = caveat
        self._compiled = [
            (rule, language, re.compile("|".join(rule["patterns"][language]), re.IGNORECASE))
            for rule in self.rules
            for language in rule["patterns"]
        ]

    def check(self, text: str | None, market: str | None) -> list[dict]:
        if not isinstance(text, str) or not text:
            return []
        flags = []
        seen = set()
        for rule, language, pattern in self._compiled:
            match = pattern.search(text)
            if not match:
                continue
            key = (rule["id"], match.start(), match.group(0).lower())
            if key in seen:  # the same words caught by two languages' spellings (「100 %」, 「Anti-Aging」) are one hit
                continue
            seen.add(key)
            note = rule.get("note")
            if isinstance(note, dict):
                note = note.get(market or "") or note.get("default")
            flags.append(
                {
                    "rule_id": rule["id"],
                    "title": rule["title"],
                    "severity": rule.get("severity", "note"),
                    "matched_language": language,
                    "match": match.group(0),
                    "span": [match.start(), match.end()],
                    "note": note,
                    "caveat": self.caveat,
                }
            )
        return flags


class CultureRetriever:
    """Finds norms of the target market that may relate to what the text talks about.

    Only the real `norm` field of CultureLens is loaded. The contradictory norms in that dataset are
    deliberately false statements its authors wrote to test models; its README forbids using them as
    cultural guidance, so they are never read here.
    """

    SPLITS = ("train", "validation", "test_seen", "test_unseen")
    SOURCE = "CultureLens（CC BY-NC 4.0）。规范是常见期望，不是规则"

    def __init__(self, culturelens_dir: Path, bridge_path: Path):
        self.bridge = load_yaml(bridge_path)["topics"]
        self.norms: list[dict] = []
        seen: set[str] = set()
        for split in self.SPLITS:
            path = Path(culturelens_dir) / "data" / f"{split}.json"
            if not path.exists():
                continue
            for item in json.loads(path.read_text(encoding="utf-8")):
                norm = str(item.get("norm") or "").strip()
                if not norm or item.get("norm_id") in seen:
                    continue
                seen.add(item["norm_id"])
                iso3, topic = item["norm_id"].split("__")[:2]
                self.norms.append({"norm_id": item["norm_id"], "iso3": iso3, "topic": topic, "norm": norm})
        self.by_country: dict[str, list[int]] = {}
        for index, record in enumerate(self.norms):
            self.by_country.setdefault(record["iso3"], []).append(index)
        # Triggers match the way lexicon keywords do: Chinese as substrings, other languages from a word start.
        # Plain substring search read "men" inside "payment" and returned norms about body contact for a quotation.
        self._triggers = {
            topic: compile_keyword_pattern(body["triggers_zh"] + body["triggers_en"])
            for topic, body in self.bridge.items()
        }
        self._norm_keywords = {
            topic: compile_keyword_pattern(body["norm_keywords"]) for topic, body in self.bridge.items()
        }

    def topics_in(self, text: str | None) -> list[str]:
        if not isinstance(text, str) or not text:
            return []
        return [topic for topic, pattern in self._triggers.items() if pattern.search(text)]

    def retrieve(self, text: str | None, iso3: str | None, limit: int = 5) -> dict:
        """Returns status 'ok' with norm records, or 'no_evidence' explaining why nothing was found."""
        topics = self.topics_in(text)
        total = len(self.by_country.get(iso3 or "", []))
        base = {"source": self.SOURCE, "topics": topics, "norms": [], "market_norms_total": total}
        if not topics:
            return {**base, "status": "no_evidence", "reason": "文案里没有触发任何文化主题"}
        if not iso3 or total == 0:
            return {**base, "status": "no_evidence", "reason": "规范库里没有这个市场的条目"}
        hits = []
        for index in self.by_country[iso3]:
            record = self.norms[index]
            for topic in topics:
                if self._norm_keywords[topic].search(record["norm"]):
                    hits.append({**record, "topic_zh": self.bridge[topic]["zh"]})
                    break
        if not hits:
            return {**base, "status": "no_evidence", "reason": f"这个市场有 {total} 条规范，但没有一条与这些主题相关"}
        return {**base, "status": "ok", "norms": hits[:limit]}


def main() -> int:
    """Manual check: python -m app.rule_engine --text "..." --lang ja --market JP"""
    from app.config import DATASETS, RULES_DIR
    from app.scenario import load_scenarios

    parser = argparse.ArgumentParser(description="Run the three detectors on one piece of text.")
    parser.add_argument("--text", required=True)
    parser.add_argument("--lang", default="zh")
    parser.add_argument("--market", default="JP")
    args = parser.parse_args()

    detector = load_scenarios()["ecommerce"].detector
    claims = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
    culture = CultureRetriever(DATASETS["culturelens"], RULES_DIR / "culture_bridge.yaml")
    aspects = detector.detect(args.text, args.lang)
    print("aspects:", ", ".join(f"{a}({detector.labels[a]})" for a in aspects) or "none")
    for flag in claims.check(args.text, args.market):
        print(f"claim : [{flag['severity']}] {flag['title']} <- '{flag['match']}' ({flag['rule_id']}) {flag['note']}")
    result = culture.retrieve(args.text, {"JP": "JPN", "VN": "VNM", "DE": "DEU", "FR": "FRA", "ES": "ESP", "US": "USA", "CN": "CHN"}.get(args.market))
    print("culture:", result["status"], result.get("reason", ""))
    for norm in result["norms"]:
        print(f"  {norm['norm_id']}  {norm['norm']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
