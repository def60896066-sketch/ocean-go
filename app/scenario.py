"""Scenario packs: what changes between 卖货 (cross-border e-commerce), 接单 (GBA factories and overseas buyers)
and 迎客 (GBA merchants and HK/Macau customers).

The engine is the same in all three: listen to both sides, align them into a card, rewrite the copy on the
strength of the card, ask Zhihu veterans. Everything specific to a scenario lives in one YAML file under
app/rules/scenarios/:

    who sends and who receives, and the wording of the report,
    where each side's voice comes from: a review corpus, or 全网搜索 in the receiver's language,
    the aspect lexicon of both languages, the Zhihu and web queries,
    what gets rewritten and in which language, the channels, the extra claim rules.

Adding a scenario means adding one file; nothing in the engine changes. The receiver side follows one rule:
markets in `web_markets` have no review corpus, so their side is collected with 全网搜索, then kept to the
receiver's own voice in app/zhihu_voice.py (script, language, local hosts, recency).

Throughout the code the older names are kept for the two ends of the card: "overseas" is the receiver side,
"domestic" is the sender side. For 迎客 the receiver is Hong Kong, which is not overseas, only across the border.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.config import CATEGORY_NAMES, MARKET_EN, MARKETS, OPEN_MARKETS, RULES_DIR
from app.ids import safe_name
from app.rule_engine import AspectDetector, load_yaml

SCENARIOS_DIR = RULES_DIR / "scenarios"


@dataclass(frozen=True)
class Subject:
    """What the two sides are talking about: a product category, a product line, an industry."""
    id: str
    name: str            # 中文，用在知乎查询和报告里
    name_en: str         # 英文，用在英文全网搜索里
    name_local: str      # 收信方自己的写法（繁体），用在收信方的查询词里
    words: tuple[str, ...] = ()  # 用来从一句话里认出主题

    @property
    def key(self) -> str:
        """The id as a file-name-safe string (snapshot files are named after it)."""
        return safe_name(self.id)


@dataclass(frozen=True)
class Scenario:
    id: str
    verb: str
    name: str
    official: str
    sender: str
    receiver: str
    reader: str
    subject_label: str
    card_name: str
    copy_label: str
    copy_step_title: str
    sender_side_label: str
    receiver_template: str
    artifact: str
    default_market: str
    default_subject: str
    default_question: str
    markets: tuple[str, ...]
    web_markets: tuple[str, ...]
    market_words: dict[str, tuple[str, ...]]
    receiver_language: str | None   # language of the receiver side when it comes from 全网搜索
    output_language: str | None     # language of the generated copy; None means the market's own language
    trigger_words: tuple[str, ...]
    subjects: dict[str, Subject]
    detector: AspectDetector
    queries: dict
    channels: dict
    extra_claims: tuple[dict, ...]
    limitations: tuple[str, ...]
    idea_title: str
    idea_source: str
    examples: tuple[dict, ...]
    raw: dict = field(compare=False, repr=False)
    open_markets: tuple[str, ...] = ()  # recognised, but no corpus and no lexicon of their own: evidence is searched for (开放调研)

    # ---------- the two sides ----------
    def uses_web(self, market: str) -> bool:
        """True when this market has no review corpus and its side is collected with 全网搜索."""
        return market in self.web_markets or market in self.open_markets

    def is_open(self, market: str) -> bool:
        """An open market (app/config.py OPEN_MARKETS): neither a review corpus nor receiver queries in its language.
        The agent researches it with open_research, price_scan and compliance_checklist instead of a card."""
        return market in self.open_markets

    def accepts(self, market: str | None) -> bool:
        return bool(market) and (market in self.markets or market in self.open_markets)

    def local_hosts(self) -> tuple[str, ...]:
        """Host name suffixes of the sites that carry the receiver's own voice (`receiver_hosts`), lower-case:
        tkww.hk also matches www.tkww.hk. They are applied to the fetched pages in app/zhihu_voice.py and never
        sent to the API as a Filter: host== there is an exact match on the full host name, www. included, and
        a Filter-carrying 全网搜索 trips the frequency limit at the fourth call in a row."""
        return tuple(str(host).lower() for host in self.raw.get("receiver_hosts") or ())

    def receiver_label(self, market: str) -> str:
        return self.receiver_template.format(market=MARKETS[market]["name"])

    # ---------- subjects and query templates ----------
    def subject(self, code_or_name: str | None) -> Subject:
        """A subject from the table, a category known to the voice table, or free text. Empty means the default."""
        key = (code_or_name or "").strip()
        if not key:
            return self.subjects[self.default_subject]
        if key in self.subjects:
            return self.subjects[key]
        by_name = {subject.name: subject for subject in self.subjects.values()}
        if key in by_name:
            return by_name[key]
        if key in CATEGORY_NAMES:
            return Subject(key, CATEGORY_NAMES[key], key, CATEGORY_NAMES[key])
        return Subject(key, key, key, key)

    def values(self, market: str, subject: Subject) -> dict:
        """Everything a query template may reference."""
        entry = (self.raw.get("markets") or {}).get(market) or {}
        return {
            "market": MARKETS[market]["name"],
            "market_en": entry.get("en") or MARKET_EN.get(market, ""),
            "market_local": entry.get("local", MARKETS[market]["name"]),
            "region": entry.get("region", ""),
            "place": entry.get("place", ""),
            "subject": subject.name,
            "subject_en": subject.name_en,
            "subject_local": subject.name_local,
            "category": subject.name,  # the 卖货 templates were written with {category}
        }

    def _fill(self, templates, market: str, subject: Subject) -> list[str]:
        values = self.values(market, subject)
        return [str(template).format(**values) for template in templates or []]

    def sender_queries(self, market: str, subject: Subject) -> list[str]:
        table = self.queries.get("sender") or {}
        if isinstance(table, dict):  # per-subject lists with a default (卖货)
            templates = table.get(subject.id) or table.get("default") or []
        else:
            templates = table
        return self._fill(templates, market, subject)

    def receiver_queries(self, market: str, subject: Subject) -> list[str]:
        table = self.queries.get("receiver") or {}
        if isinstance(table, dict):
            templates = table.get(subject.id) or table.get("default") or []
        else:
            templates = table
        return self._fill(templates, market, subject)

    def veteran_queries(self, market: str, subject: Subject) -> list[str]:
        return self._fill(self.queries.get("veterans") or [], market, subject)

    def topic_query(self, market: str, subject: Subject) -> str | None:
        """The topic the open API's 问题推荐 is asked for, to list Zhihu questions this person could answer.
        Written with trade words only: the recommender matches single words, so a market name would bring
        back that country's politics rather than its sellers' questions."""
        filled = self._fill([self.queries["topic"]] if self.queries.get("topic") else [], market, subject)
        return filled[0] if filled else None

    # ---------- wording for the report, the tools and the page ----------
    def labels(self, market: str) -> dict:
        return {
            "scenario": self.id, "scenario_name": self.name, "receiver": self.receiver_label(market), "sender": self.sender_side_label,
            "card_name": self.card_name, "copy_label": self.copy_label, "copy_step_title": self.copy_step_title,
            "subject_label": self.subject_label, "reader": self.reader,
        }

    def public(self) -> dict:
        """What the page needs to offer the scenario: no lexicon, no query lists."""
        return {
            "id": self.id, "verb": self.verb, "name": self.name, "official": self.official, "sender": self.sender, "receiver": self.receiver,
            "subject_label": self.subject_label, "card_name": self.card_name, "copy_label": self.copy_label,
            "default_market": self.default_market, "default_subject": self.default_subject,
            "markets": [{"id": m, "name": MARKETS[m]["name"], "web": self.uses_web(m)} for m in self.markets]
                       + [{"id": m, "name": MARKETS[m]["name"], "web": True, "open": True} for m in self.open_markets],
            "subjects": [{"id": s.id, "name": s.name} for s in self.subjects.values()],
            "examples": list(self.examples), "limitations": list(self.limitations),
            "followups": [{"id": str(item["id"]), "label": str(item["label"]), "when": str(item.get("when") or "")} for item in self.raw.get("followups") or []],
        }


def load_scenarios(directory: Path = SCENARIOS_DIR) -> dict[str, Scenario]:
    """Every *.yaml in the directory, keyed by id. A mistake in a file fails here, at start-up, not mid-report."""
    scenarios = {}
    for path in sorted(Path(directory).glob("*.yaml")):
        raw = load_yaml(path)
        # open markets: `open_markets: all` lists every OPEN_MARKETS code the file does not already have.
        # With `open_as_web: true` (接单, whose receiver side is English search anyway) they become ordinary web markets.
        wanted = raw.get("open_markets")
        opened = tuple(code for code in OPEN_MARKETS if code not in (raw.get("markets") or {})) if wanted == "all" else tuple(wanted or ())
        if raw.get("open_as_web") and opened:
            raw = {**raw, "markets": {**raw["markets"], **{code: {"words": OPEN_MARKETS[code]["words"], "en": OPEN_MARKETS[code]["en"], "region": OPEN_MARKETS[code]["en"]}
                                                           for code in opened}},
                   "web_markets": [*(raw.get("web_markets") or ()), *opened]}
            opened = ()
        markets = tuple(raw["markets"])
        subjects = {
            str(code): Subject(str(code), str(body["name"]), str(body.get("name_en") or body["name"]), str(body.get("name_local") or body["name"]),
                               tuple(str(word).lower() for word in body.get("words", ())))
            for code, body in (raw.get("subjects") or {}).items()
        }
        web_markets = tuple(raw.get("web_markets") or ())
        problems = []
        if raw.get("id") != path.stem:
            problems.append(f"id 应为 {path.stem}")
        if raw.get("default_market") not in markets or not set(web_markets) <= set(markets):
            problems.append("default_market 或 web_markets 里有 markets 之外的市场")
        if raw.get("default_subject") not in subjects:
            problems.append("default_subject 不在 subjects 里")
        if web_markets and not raw.get("receiver_language"):
            problems.append("有 web_markets 就要写 receiver_language")
        if problems:
            raise ValueError(f"{path.name}: " + "；".join(problems))
        scenarios[str(raw["id"])] = Scenario(
            id=str(raw["id"]), verb=str(raw.get("verb", "")), name=str(raw["name"]), official=str(raw.get("official", "")),
            sender=str(raw.get("sender", "")), receiver=str(raw.get("receiver", "")), reader=str(raw.get("reader", "")),
            subject_label=str(raw.get("subject_label", "主题")), card_name=str(raw.get("card_name", "错位卡")), copy_label=str(raw.get("copy_label", "文案")),
            copy_step_title=str(raw.get("copy_step_title", "改文案")), sender_side_label=str(raw.get("sender_side_label", "发信方")),
            receiver_template=str(raw.get("receiver_template", "{market}")), artifact=str(raw.get("artifact", "listing")),
            default_market=str(raw["default_market"]), default_subject=str(raw["default_subject"]), default_question=str(raw.get("default_question", "")),
            markets=markets, web_markets=web_markets,
            market_words={**{m: tuple(str(word).lower() for word in (body or {}).get("words", ())) for m, body in raw["markets"].items()},
                          **{m: tuple(str(word).lower() for word in OPEN_MARKETS[m]["words"]) for m in opened}},
            open_markets=opened,
            receiver_language=raw.get("receiver_language"), output_language=raw.get("output_language"),
            trigger_words=tuple(str(word).lower() for word in raw.get("trigger_words") or ()),
            subjects=subjects, detector=AspectDetector(raw["lexicon"]), queries=raw.get("queries") or {},
            channels=raw.get("channels") or {"platforms": {}, "markets": {}, "extra_channels": {}},
            extra_claims=tuple(raw.get("extra_claims") or ()), limitations=tuple(raw.get("limitations") or ()),
            idea_title=str(raw.get("idea_title", "")), idea_source=str(raw.get("idea_source", "")), examples=tuple(raw.get("examples") or ()), raw=raw,
        )
    return scenarios
