"""Content production: the strategy must come out of the evidence, and the LLM path must fall back to the
template whenever its output cites something that does not exist or is in the wrong language."""
from __future__ import annotations

import pytest

from app import content
from app.config import RULES_DIR, Settings
from app.rule_engine import ClaimRuleEngine, CultureRetriever
from app.scenario import load_scenarios

INSIGHT = {
    "market": "JP", "market_name": "日本", "category": "beauty", "category_name": "美妆", "language": "ja",
    "overview": {"rows_consumer": 100, "sources": {"amazon": 100}, "sentiment": {"pos": 50, "neg": 40, "neu": 10, "mixed": 0}, "neg_share_of_rated": 0.4444},
    "aspects": [
        {"aspect": "scent", "label_zh": "气味香味", "mentions": 60, "share": 0.6, "neg": 10, "neu": 5, "mixed": 0, "pos": 45, "neg_share": 0.18},
        {"aspect": "shipping_delivery", "label_zh": "物流到货", "mentions": 30, "share": 0.3, "neg": 25, "neu": 2, "mixed": 0, "pos": 3, "neg_share": 0.83},
    ],
    "pain_points": [{
        "insight_id": "JP-beauty-pain-1", "rows": 25, "share": 0.6, "terms": ["届く", "注文"],
        "aspects": [{"aspect": "shipping_delivery", "label_zh": "物流到货", "share_in_cluster": 0.9, "share_overall": 0.3}],
        "quotes": [{"voice_id": "marc:ja_1", "text": "届くのに時間がかかった", "url": None, "rating": 1.0, "likes": None}],
    }],
    "selling_points": [{
        "insight_id": "JP-beauty-sell-1", "rows": 40, "share": 0.8, "terms": ["香り", "良い"],
        "aspects": [{"aspect": "scent", "label_zh": "气味香味", "share_in_cluster": 0.8, "share_overall": 0.6}],
        "quotes": [{"voice_id": "marc:ja_2", "text": "香りがとても良い", "url": None, "rating": 5.0, "likes": None}],
    }],
    "mismatch": {
        "method": "两侧各取提及率前 5 的维度对齐",
        "both_care": [],
        "only_overseas": [{"aspect": "scent", "label_zh": "气味香味", "overseas_share": 0.6, "domestic_share": 0.02, "overseas_neg_share": 0.18, "domestic_neg_share": None}],
        "only_domestic": [{"aspect": "packaging", "label_zh": "包装破损", "overseas_share": 0.0, "domestic_share": 0.2, "overseas_neg_share": None, "domestic_neg_share": 0.5}],
        "negative_share_gaps": [],
    },
}
COPY = "烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一"


class NoCulture:
    """Stands in for CultureRetriever when the norm library is not on this machine."""

    def retrieve(self, text, iso3, limit=5):
        return {"status": "no_evidence", "reason": "test", "topics": [], "norms": [], "source": "test"}


class FakeStore:
    def __init__(self):
        self.insight_doc = INSIGHT
        self.scenarios = load_scenarios()
        self.detector = self.scenarios["ecommerce"].detector
        self.claims = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
        self.settings = Settings()
        culture_dir = RULES_DIR.parent.parent / "data" / "raw" / "sameearif__CultureLens" / "data"
        self.culture = CultureRetriever(culture_dir.parent, RULES_DIR / "culture_bridge.yaml") if culture_dir.is_dir() else NoCulture()

    def claims_for(self, scenario_id):
        return self.claims

    def notes_for(self, scenario_id):
        return ClaimRuleEngine([])

    def japanese_vocabulary(self):
        return None

    def insight(self, market, category, **_):
        return self.insight_doc


class FakeLLM:
    """Returns `reply`, or each of a list of replies in turn (so a rewrite can be given a better answer)."""

    def __init__(self, reply=None, fail=None):
        self.replies = list(reply) if isinstance(reply, list) else [reply]
        self.fail, self.configured, self.calls = fail, True, 0
        self.prompts: list[str] = []

    def chat_json(self, system, user, temperature=0.2, max_tokens=2000):
        self.calls += 1
        self.prompts.append(user)
        if self.fail:
            raise content.LLMError(self.fail)
        return self.replies[min(self.calls, len(self.replies)) - 1]

    @property
    def user(self):
        return self.prompts[-1]


@pytest.fixture
def store() -> FakeStore:
    return FakeStore()


def test_template_mode_strategy_is_read_off_the_evidence(store):
    store.settings = Settings()
    result = content.generate(store, "JP", "beauty", COPY)
    assert result["mode"] == "template" and result["draft"] is None
    assert result["llm"]["configured"] is False
    strategy = result["strategy"]
    assert strategy["aspects_in_copy"] == ["efficacy", "scent"]  # 见效 -> efficacy, 香氛 -> scent; 美白 is a claim-rule matter, not an aspect
    assert strategy["lead_with"][0]["aspect"] == "scent" and strategy["lead_with"][0]["evidence"] == ["JP-beauty-sell-1"]
    assert strategy["address_pain_points"][0]["insight_id"] == "JP-beauty-pain-1"
    assert strategy["add_points"][0]["aspect"] == "scent" and strategy["de_emphasize"][0]["aspect"] == "packaging"
    assert {f["rule_id"] for f in result["claim_flags"]} == {"whitening_spot", "quantified_claim", "absolute_claim"}
    assert set(result["evidence"]) == {"JP-beauty-pain-1", "JP-beauty-sell-1", "RULE-whitening_spot", "RULE-quantified_claim", "RULE-absolute_claim"}
    # the strategy itself is still read off the review clusters only; the rule ids are there so the model can cite the rule that made it drop a phrase
    assert {e for i in strategy["lead_with"] + strategy["add_points"] for e in i["evidence"]} <= {"JP-beauty-sell-1"}
    assert result["template"]["working_title"].startswith("烟酰胺美白淡斑精华") and "模板模式" in result["template"]["note"]


@pytest.mark.parametrize(
    "draft, language, problem",
    [
        ({"title": "x", "bullets": ["b [JP-beauty-sell-9]"], "description": "d", "cites": []}, "en", "不存在"),
        ({"title": "x", "bullets": ["b"], "description": "d", "cites": []}, "en", "没有任何证据"),
        ({"title": "x", "bullets": ["b"], "description": "d"}, "en", "缺少字段"),
        ({"title": "美白精华", "bullets": ["b"], "description": "d", "cites": ["JP-beauty-sell-1"]}, "ja", "假名"),
        ({"title": "Serum 美白", "bullets": ["b"], "description": "d", "cites": ["JP-beauty-sell-1"]}, "de", "汉字"),
    ],
)
def test_validate_draft_rejects_bad_output(draft, language, problem):
    evidence = content.evidence_index(INSIGHT)
    validation = content.validate_draft(draft, evidence, language, ClaimRuleEngine(RULES_DIR / "claims_rules.yaml"), "JP")
    assert validation["ok"] is False and any(problem in p for p in validation["problems"])


def test_validate_draft_accepts_cited_target_language_output():
    draft = {"title": "香りの良い美容液 [JP-beauty-sell-1]", "bullets": ["香りが良い [JP-beauty-sell-1]"], "description": "説明", "cites": ["JP-beauty-sell-1"]}
    validation = content.validate_draft(draft, content.evidence_index(INSIGHT), "ja", ClaimRuleEngine(RULES_DIR / "claims_rules.yaml"), "JP")
    assert validation["ok"] is True and validation["cited"] == ["JP-beauty-sell-1"]


def test_llm_path_is_used_when_output_validates(store, monkeypatch):
    reply = {"title": "香りの良い美容液 [JP-beauty-sell-1]", "bullets": ["香りが良い [JP-beauty-sell-1]", "届くのは遅いことも [JP-beauty-pain-1]", "使いやすい"], "description": "説明", "hashtags": ["スキンケア"], "cites": ["JP-beauty-sell-1"]}
    fake = FakeLLM(reply=reply)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(store, "JP", "beauty", COPY)
    assert fake.calls == 1 and result["mode"] == "llm"
    assert result["draft"]["title"].startswith("香り")
    assert "JP-beauty-sell-1" in fake.user and "JP-beauty-pain-1" in fake.user  # the prompt carries the citable ids
    assert "销量第一" in fake.user and "美白" in fake.user  # and the terms the model must avoid


def test_llm_output_with_unknown_citation_falls_back(store, monkeypatch):
    reply = {"title": "香り [JP-beauty-sell-42]", "bullets": ["良い"], "description": "説明", "cites": ["JP-beauty-sell-42"]}
    monkeypatch.setattr(content, "LLMClient", lambda settings: FakeLLM(reply=reply))
    result = content.generate(store, "JP", "beauty", COPY)
    assert result["mode"] == "template" and result["draft"]["title"] == "香り [JP-beauty-sell-42]"
    assert any("不存在" in p for p in result["validation"]["problems"])


def test_llm_transport_failure_falls_back_and_says_why(store, monkeypatch):
    monkeypatch.setattr(content, "LLMClient", lambda settings: FakeLLM(fail="LLM http 500: boom"))
    result = content.generate(store, "JP", "beauty", COPY)
    assert result["mode"] == "template" and result["validation"]["problems"] == ["LLM http 500: boom"]


def test_use_llm_false_skips_the_model(store, monkeypatch):
    def never(settings):
        raise AssertionError("LLMClient must not be constructed")

    monkeypatch.setattr(content, "LLMClient", never)
    assert content.generate(store, "JP", "beauty", COPY, use_llm=False)["mode"] == "template"


def test_a_draft_that_fails_validation_gets_one_rewrite_told_what_was_wrong(store, monkeypatch):
    fake = FakeLLM(reply=[{"title": "香り [JP-beauty-sell-42]", "bullets": ["b"], "description": "d", "cites": ["JP-beauty-sell-42"]},
                          {"title": "香りの良い美容液 [JP-beauty-sell-1]", "bullets": ["香りが良い [JP-beauty-sell-1]"], "description": "説明", "cites": ["JP-beauty-sell-1"]}])
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(store, "JP", "beauty", COPY)
    assert result["mode"] == "llm" and fake.calls == 2 and result["validation"]["attempts"] == 2
    assert "上一版没有通过校验" in fake.prompts[1] and "JP-beauty-sell-42" in fake.prompts[1]
    assert "【日语的写法】" in fake.prompts[0] and '"aspects_in_copy"' not in fake.prompts[0] and "按内容策略" in fake.prompts[0]  # a review market has a card
    twice_bad = FakeLLM(reply=[{"title": "香り [JP-beauty-sell-42]", "bullets": ["b"], "description": "d", "cites": ["JP-beauty-sell-42"]}])
    monkeypatch.setattr(content, "LLMClient", lambda settings: twice_bad)
    assert content.generate(store, "JP", "beauty", COPY)["mode"] == "template" and twice_bad.calls == 2  # and no third attempt


def test_chinese_words_carried_into_a_japanese_draft_are_rejected_but_real_japanese_is_not():
    evidence, claims = {"JP-beauty-sell-1": {}}, ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
    japanese = {"美容", "容液", "使用", "敏感", "感肌", "心地"}  # kanji pairs the Japanese reviews use
    source = "烟酰胺美白淡斑精华 30ml，香氛怡人 质地肤感"  # the copy and a strategy label
    carried = {"title": "香りが怡人で、质地の良い美容液 [JP-beauty-sell-1]", "bullets": ["敏感肌にも使える [JP-beauty-sell-1]"], "description": "心地よい", "cites": ["JP-beauty-sell-1"]}
    validation = content.validate_draft(carried, evidence, "ja", claims, "JP", japanese=japanese, source=source)
    assert not validation["ok"] and "怡人" in validation["problems"][0] and "质地" in validation["problems"][0]
    assert "敏感" not in " ".join(validation["problems"])  # the Chinese copy has 敏感肌 too, but Japanese reviews use it: it is Japanese
    fixed = content.validate_draft({**carried, "title": "心地よい香りの美容液 [JP-beauty-sell-1]"}, evidence, "ja", claims, "JP", japanese=japanese, source=source)
    assert fixed["ok"], fixed["problems"]
    rare = content.validate_draft({**carried, "title": "心地よい香りの美容液 [JP-beauty-sell-1]", "description": "整肌効果 [JP-beauty-sell-1]"}, evidence, "ja", claims, "JP", japanese=japanese, source=source)
    assert rare["ok"] and "整肌" in {w["term"] for w in rare["wording"]}  # unseen in the reviews, but not from the Chinese input: a suggestion, not a failure
    assert content.validate_draft(carried, evidence, "ja", claims, "JP")["ok"]  # without the vocabulary the check simply does not run
