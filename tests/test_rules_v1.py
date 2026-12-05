"""Rules for the thin scenarios and for drafts not in Chinese or English, added 2026-12-01.

1. The four shared claim rules read Japanese, German, French and Spanish too, with word boundaries for the Latin
   scripts; the same words caught by two spellings count once.
2. A Traditional draft with simplified characters gets a replace button per character, except for the characters
   with two common Traditional forms, which a person picks.
3. The 接单 and 迎客 lexicons are v1: praise-by-negation phrases on their problem aspects are not counted as mentions,
   and complaints phrased with a negation still are.
"""
from __future__ import annotations

import pytest

from app import preflight
from app.config import RULES_DIR
from app.rule_engine import SIMPLIFIED_ONLY, ClaimRuleEngine
from app.scenario import load_scenarios
from test_preflight import Store, item

ENGINE = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")


def rules(text: str, market: str = "JP") -> set[tuple[str, str]]:
    return {(flag["rule_id"], flag["matched_language"]) for flag in ENGINE.check(text, market)}


@pytest.mark.parametrize("text, expected", [
    ("世界一のセラム、シミが消える、臨床試験済み", {("absolute_claim", "ja"), ("whitening_spot", "ja"), ("quantified_claim", "ja")}),
    ("治療効果がある美容液", {("medical_claim", "ja")}),
    ("Die beste Creme, heilt Akne, klinisch getestet", {("absolute_claim", "de"), ("medical_claim", "de"), ("quantified_claim", "de")}),
    ("La meilleure crème anti-rides, cliniquement prouvée", {("absolute_claim", "fr"), ("whitening_spot", "fr"), ("quantified_claim", "fr")}),
    ("El mejor sérum antiarrugas, cura el acné", {("absolute_claim", "es"), ("whitening_spot", "es"), ("medical_claim", "es")}),
])
def test_the_shared_rules_read_four_more_languages(text, expected):
    assert expected <= rules(text)


@pytest.mark.parametrize("text", ["manicura segura, procura", "Beste Grüße aus Shenzhen", "なめらかなテクスチャー 30ml", "Bestellung schnell geliefert"])
def test_new_spellings_respect_word_boundaries(text):
    assert rules(text) == set()


def test_the_same_words_caught_twice_are_one_hit():
    flags = ENGINE.check("Anti-Aging Serum, 100 % natürlich", "DE")
    keys = [(flag["rule_id"], flag["match"].lower()) for flag in flags]
    assert len(keys) == len(set(keys)) and ("quantified_claim", "100 %") in keys and ("whitening_spot", "anti-aging") in keys


def test_a_traditional_draft_gets_replace_buttons_except_where_the_meaning_decides():
    single, ambiguous = preflight.traditional_table()
    assert set(single) | set(ambiguous) == SIMPLIFIED_ONLY and not set(single.values()) & SIMPLIFIED_ONLY
    draft = {"title": "這家店欢迎你", "bullets": ["头发护理"], "body": "發型屋，即日发货", "hashtags": []}
    language = item(preflight.check(Store(), "gba_life", "HK", "hair_spa", "这家店欢迎你，头发护理，即日发货", draft), "language")
    fixes = {fix["find"]: fix for fix in language["fixes"]}
    assert fixes["欢"]["action"] == "replace" and fixes["欢"]["replace"] == "歡"
    assert fixes["发"]["action"] == "manual" and "發（" in fixes["发"]["note"] and "髮（" in fixes["发"]["note"]
    assert language["status"] == "fail"  # still has to be fixed; the buttons only make it quicker


def test_the_thin_lexicons_are_v1_and_do_not_count_praise_by_negation():
    packs = load_scenarios()
    assert packs["foreign_trade"].raw["lexicon_version"] == "v1" and packs["gba_life"].raw["lexicon_version"] == "v1"
    trade, gba = packs["foreign_trade"].detector, packs["gba_life"].detector
    assert trade.detect("zero defects, not a scam", "en") == []
    assert trade.detect("too many defects, looks like a scam", "en") == ["quality_control", "ip_trust"]  # a complaint is still a mention
    assert gba.detect("唔使排隊，冇硬銷", "yue") == [] and gba.detect("排隊排咗一個鐘", "yue") == ["queue_wait"]
    assert gba.detect("无隐形收费，不用排队", "zh") == []
