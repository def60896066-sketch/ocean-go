"""Rule engine: the keyword conventions, claim flags, and the promise that culture retrieval never
returns the deliberately false norms that ship inside CultureLens."""
from __future__ import annotations

import json

import pytest

from app.config import DATASETS, RULES_DIR
from app.rule_engine import AspectDetector, ClaimRuleEngine, CultureRetriever, compile_keyword_pattern
from app.scenario import load_scenarios


@pytest.fixture(scope="module")
def detector() -> AspectDetector:
    return load_scenarios()["ecommerce"].detector


def test_exact_word_marker_blocks_suffix_false_positives():
    pattern = compile_keyword_pattern(["=cap"])
    assert pattern.search("the cap broke")
    assert not pattern.search("the capacity is fine")
    assert not pattern.search("capsule")


def test_stems_match_inflections(detector):
    assert detector.detect("It irritated my skin and caused a rash", "en") == ["skin_reaction"]
    assert detector.detect("Meine Haut hat einen Ausschlag und juckt", "de") == ["skin_reaction"]
    assert detector.detect("Ça pique et me donne des rougeurs", "fr") == ["skin_reaction"]
    assert detector.detect("用了三天就泛红刺痛", "zh") == ["skin_reaction"]
    assert detector.detect("肌に合わず赤みが出た", "ja") == ["skin_reaction"]


def test_generic_words_are_not_aspects(detector):
    aspects = detector.detect("I was looking for something pretty small and it arrived late", "en")
    assert "appearance_design" not in aspects
    assert "size_quantity" in aspects and "shipping_delivery" in aspects


def test_language_without_lexicon_reports_nothing(detector):
    assert detector.detect("ang ganda ng product, sulit na sulit", "tl") == []


def test_unknown_language_code_is_normalised(detector):
    assert detector.detect("angry customer service", "en-US") == ["customer_service"]


def test_matrix_marks_unsupported_language_rows_false(detector):
    import pandas as pd

    matrix = detector.matrix(pd.Series(["ang ganda", "the pump is broken"]), pd.Series(["tl", "en"]))
    assert matrix["packaging"].tolist() == [False, True]


def test_praise_negation_is_not_a_mention(detector):
    # v1: a text whose every hit sits in a praise-by-negation phrase no longer counts; the complaint stays.
    assert detector.detect("很温和，完全不刺激", "zh") == ["texture_feel"]  # 不刺激 excluded, 温和 still mentions texture
    assert detector.detect("肌荒れしないし、刺激がない", "ja") == []  # 肌荒れしない / 刺激がない are the praise formulas
    assert detector.detect("肌に合わず荒れた", "ja") == ["skin_reaction"]  # 肌に合わ is a complaint on purpose, never listed
    assert detector.detect("no irritation, no rash", "en") == []
    assert detector.detect("no leak, no damage", "en") == []
    # one genuine hit anywhere in the text wins over the formulas
    assert set(detector.detect("温和不刺激，但是闷痘", "zh")) == {"skin_reaction", "texture_feel"}
    assert detector.detect("not irritating at all but it broke me out", "en") == ["skin_reaction"]
    # negation of a positive word is a complaint and must stay: 不好闻 / 没效果 are genuine mentions
    assert "scent" in detector.detect("不是很好闻", "zh")
    assert "efficacy" in detector.detect("完全没效果", "zh")


def test_matrix_with_negated_counts_the_exclusions(detector):
    import pandas as pd

    texts = pd.Series(["完全不刺激", "刺激得我满脸泛红", "挺好用的", "没有味道，很好推开"])
    langs = pd.Series(["zh", "zh", "zh", "zh"])
    matrix, negated = detector.matrix_with_negated(texts, langs)
    assert matrix["skin_reaction"].tolist() == [False, True, False, False]
    assert matrix["scent"].tolist() == [False, False, False, False]
    assert negated == {"skin_reaction": 1, "scent": 1}
    matrix_only = detector.matrix(texts, langs)  # the plain wrapper keeps its old shape
    assert matrix_only.equals(matrix)


def test_lexicon_version_is_declared():
    scenarios = load_scenarios()
    assert scenarios["ecommerce"].raw.get("lexicon_version") == "v1"
    assert scenarios["foreign_trade"].raw.get("lexicon_version") == "v1" and scenarios["gba_life"].raw.get("lexicon_version") == "v1"  # the thin scenarios followed on 2026-12-01


def test_claim_flags_point_back_to_rules():
    claims = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
    flags = claims.check("XX美白淡斑精华，临床验证7天见效，销量第一", "JP")
    by_rule = {flag["rule_id"]: flag for flag in flags}
    assert set(by_rule) == {"whitening_spot", "quantified_claim", "absolute_claim"}
    assert "医药品部外品" in by_rule["whitening_spot"]["note"]
    assert by_rule["absolute_claim"]["match"] == "销量第一"
    assert all("不等于违规" in flag["caveat"] for flag in flags)
    us = {f["rule_id"]: f for f in claims.check("This serum cures acne and is FDA approved", "US")}
    assert "药品" in us["medical_claim"]["note"]


def test_claim_note_falls_back_to_default_outside_listed_markets():
    claims = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
    flags = claims.check("美白精华", "VN")
    assert flags and "日本" not in flags[0]["note"]


@pytest.fixture(scope="module")
def culture() -> CultureRetriever:
    if not (DATASETS["culturelens"] / "data").is_dir():
        pytest.skip("CultureLens not downloaded")
    return CultureRetriever(DATASETS["culturelens"], RULES_DIR / "culture_bridge.yaml")


def test_culture_retrieval_returns_only_real_norms(culture):
    result = culture.retrieve("美白精华，送礼佳品，孕妇可用", "JPN")
    assert result["status"] == "ok" and result["norms"]
    real, fake = set(), set()
    for split in culture.SPLITS:
        for item in json.loads((DATASETS["culturelens"] / "data" / f"{split}.json").read_text(encoding="utf-8")):
            real.add(item["norm"].strip())
            fake.add((item.get("scenario") or {}).get("opposite_norm_text", "").strip())
    fake.discard("")
    for norm in result["norms"]:
        assert norm["norm"] in real
        assert norm["norm"] not in fake  # the contradictory norms are false by design


def test_culture_bridge_does_not_match_inside_words(culture):
    result = culture.retrieve("送礼", "JPN")
    assert result["status"] == "ok"
    assert all("presentation" not in norm["norm"] for norm in result["norms"])
    assert all(norm["topic_zh"] == "送礼" for norm in result["norms"])


def test_culture_no_evidence_explains_itself(culture):
    plain = culture.retrieve("这款保温杯容量 500 毫升", "JPN")
    assert plain["status"] == "no_evidence" and plain["reason"]
    unknown = culture.retrieve("送礼", "XXX")
    assert unknown["status"] == "no_evidence"
    assert culture.retrieve("送礼", None)["status"] == "no_evidence"


def test_culture_triggers_match_english_words_from_their_start(culture):
    # "men" inside "payment" used to return norms about hugs and handshakes for a supplier letter
    assert culture.topics_in("Please confirm the lead time and payment terms.") == []
    assert culture.topics_in("Our team serves women and men") == ["gender_contact"]
    assert culture.topics_in("A great gift for the holiday season") == ["gifting", "religion_tradition"]
    assert culture.topics_in("教师节送礼") == ["gifting"]  # Chinese triggers still match as substrings
