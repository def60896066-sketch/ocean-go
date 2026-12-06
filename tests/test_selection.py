"""选品调研 (2026-12-05): the task sentence, the listing snapshot, the problem families, the differentiation hypotheses,
the hand-off and the four tools. No network, no credentials and no real table: the snapshot and the review frame are
written into a temporary directory, so every count below can be checked by hand."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import launch, selection, selection_data
from app.agent import Agent
from app.agent.composer import deterministic_report, validate_report
from app.agent.evidence import EvidenceLedger
from app.agent.planner import deterministic_plan, parse_task
from app.agent.tools import TOOLS, RunContext, run_tool, tools_for
from app.config import Settings
from app.main import app
from app.research import build_selection
from app.rule_engine import compile_keyword_pattern
from app.scenario import load_scenarios
from app.zhihu import FileCache

SCENARIOS = load_scenarios()
SHOP = SCENARIOS["ecommerce"]
TASK = "研究美国站壁挂置物架类目，筛选售价 15–35 美元的产品，重点分析市场需求、竞品数量、评论情况和消费者痛点"
DETAIL = {"Date First Available": "November 8, 2022"}
FOUR_TOOLS = ("competitor_listings", "market_structure", "search_demand", "review_pain_points")


def brief_of(text: str, edits: dict | None = None) -> dict:
    return selection.parse_brief(text, SHOP, edits)


# ---------------------------------------------------------------- step 1: the task sentence
def test_the_task_sentence_is_read_field_by_field_and_says_where_each_reading_came_from():
    brief = brief_of(TASK)
    assert (brief["market"], brief["product"], brief["subject"]) == ("US", "壁挂置物架", "home")
    assert (brief["price_min"], brief["price_max"], brief["currency"], brief["price_text"]) == (15.0, 35.0, "USD", "15–35 美元")
    assert brief["focus"] == ["demand", "competition", "reviews", "pains"] and brief["focus_labels"] == ["市场需求", "竞品数量", "评论情况", "消费者痛点"]
    assert brief["market_reading"] == "从「美国」认出" and "研究美国站壁挂置物架类目" in brief["product_reading"]
    assert brief["subject_reading"].startswith("「置物架」在词表里归到") and "筛选售价 15–35 美元的产品" in brief["price_reading"]
    assert brief["warnings"] == [] and brief["whole_category"] is False and brief["min_reviews"] is None


def test_what_the_sentence_does_not_say_is_marked_as_a_default_and_the_market_is_warned_about():
    brief = brief_of("看看宠物烘干箱这个类目，预算50美元以内")
    assert (brief["market"], brief["market_reading"]) == ("US", "没写市场：按美国")
    assert brief["product"] == "宠物烘干箱" and brief["subject"] is None
    assert (brief["price_min"], brief["price_max"], brief["price_text"]) == (None, 50.0, "50 美元以下")
    assert brief["focus"] == [] and brief["focus_reading"] == "没写分析重点：四项都做"
    assert any("英文检索词" in warning for warning in brief["warnings"]) and any("评论类目" in warning for warning in brief["warnings"])
    japan = brief_of("日本站卖不锈钢保温杯，价格在2000到5000日元之间，评论数500以上")
    assert (japan["market"], japan["product"], japan["subject"]) == ("JP", "不锈钢保温杯", "kitchen")
    assert (japan["currency"], japan["price_text"], japan["min_reviews"]) == ("JPY", "2000–5000 日元", 500)
    assert any("只有美国站" in warning for warning in japan["warnings"])


def test_fields_corrected_on_the_page_win_over_the_sentence():
    brief = brief_of(TASK, {"market": "DE", "product": "化妆包", "band": "20 欧元以下", "subject": "beauty", "focus": ["pains"]})
    assert (brief["market"], brief["product"], brief["subject"], brief["focus"]) == ("DE", "化妆包", "beauty", ["pains"])
    assert (brief["price_min"], brief["price_max"], brief["price_text"], brief["currency"]) == (None, 20.0, "20 欧元以下", "EUR")
    assert brief["market_reading"] == "手动填写" and brief["product_reading"] == "手动填写" and brief["price_reading"] == "手动填写"
    assert brief_of(TASK, {"band": "不限"})["price_text"] == "不限价格"


@pytest.mark.parametrize(("text", "low", "high", "currency"), [
    ("筛选售价 15–35 美元的产品", 15.0, 35.0, "USD"),
    ("价格在2000到5000日元之间", 2000.0, 5000.0, "JPY"),
    ("售价 20 欧元以下", None, 20.0, "EUR"),
    ("不低于 30 美元的产品", 30.0, None, "USD"),
    ("售价 25 美元左右的产品", 20.0, 30.0, "USD"),
    ("筛选售价 30 美元的产品", 21.0, 39.0, "USD"),
    ("筛选售价 1,000–2,500 韩元的产品", 1000.0, 2500.0, "KRW"),
    ("筛选售价 20 美元以下、评论数 500 以上的产品", None, 20.0, "USD"),
])
def test_price_bands_in_the_forms_a_task_arrives_in(text, low, high, currency):
    price = selection.parse_price(text, "US")
    assert (price["min"], price["max"], price["currency"]) == (low, high, currency)
    assert price["clause"]


def test_a_price_that_names_another_currency_is_read_as_that_currency_and_said():
    assert selection.parse_price("售价 15–35 美元的产品", "JP")["currency"] == "USD"
    assert any("价格写的是美元" in warning for warning in brief_of("日本站壁挂置物架，售价 15–35 美元")["warnings"])


def test_a_task_about_a_whole_category_has_no_product():
    brief = brief_of("研究美妆类目，筛选售价 30 美元以下、评论数 100 以上的产品")
    assert brief["whole_category"] is True and brief["product"] is None and brief["subject"] == "beauty"
    assert brief["subject_reading"].startswith("研究的是整个美妆类目") and brief["price_max"] == 30.0 and brief["min_reviews"] == 100
    assert selection.term_groups(brief["product"]) is None and selection.parse_price("研究家居类目", "US") is None
    assert selection.parse_brief("", SHOP, {"product": "家居"})["whole_category"] is False   # typed by hand: a product called 家居


# ---------------------------------------------------------------- step 2: search words and the listing table
def test_search_words_come_from_the_glossary_and_match_titles_not_bullets():
    groups = selection.term_groups("壁挂置物架")
    assert groups["head"] == ["shelf", "shelves", "shelving"] and groups["must"] == [["wall", "floating", "mounted"]]
    assert "bracket" in groups["not"] and selection.search_words(groups) == ["shelf", "shelves", "shelving", "wall", "floating", "mounted"]
    pattern = selection.terms_pattern(groups)
    hits = lambda *titles: pd.Series(list(titles)).str.contains(pattern, regex=True).tolist()  # noqa: E731
    assert hits("Floating Shelves Set of 3, Wall-Mounted, Rustic Wood", "Greenco Wall Shelf", "insulated bottle; wall mount") == [True, True, False]
    assert hits("Wall Shelf Brackets, Heavy Duty", "Shelf Liner for Wall Cabinet", "Insulated Water Bottle") == [False, False, False]
    relaxed = selection.terms_pattern(groups, relax=True)
    assert pd.Series(["Book Shelf, 5 Tier"]).str.contains(relaxed, regex=True).iloc[0]            # no wall word needed once relaxed
    assert not pd.Series(["Book Shelf Brackets"]).str.contains(relaxed, regex=True).iloc[0]      # the excluded words still hold
    serum = selection.term_groups("面部精华")
    assert serum["head"] == ["serum"] and serum["must"] == [["face", "facial", "skin", "skincare"]] and "breast" in serum["not"]
    assert selection.term_groups("宠物烘干箱") is None and selection.terms_pattern(None) is None and selection.search_words(None) == []
    assert selection.term_groups("wall shelf")["head"] == ["wall shelf"] and selection.head_of("不锈钢保温杯") == "保温杯"


def test_the_fast_form_of_a_keyword_list_hits_what_the_engine_hits():
    texts = ["I think it is too thin and roughly made", "False advertising: it fell off the wall", "The tape does not stick, it is tapered",
             "Easy to install, no wobble at all", "wall-mounted shelf", "Hardware doesn't fit. Not as described.", "A quality product that works", "20% off today"]
    lists = [keywords for family in selection.load_rules()["families"].values() for keywords in family["keywords"].values()]
    lists += [phrases for family in selection.load_rules()["families"].values() for phrases in (family.get("negation") or {}).values()]
    lists += [SHOP.raw["lexicon"]["quality"]["keywords"]["en"], ["% off", "=thin", "sag", "too small"]]
    for keywords in lists:
        engine, fast = compile_keyword_pattern(keywords), selection.fast_pattern(keywords)
        assert [bool(engine.search(text)) for text in texts] == [bool(fast.search(text)) for text in texts], keywords[:3]


def _listing(asin, title, price, rating, reviews, features="", details=None, store="Shop"):
    return {"asin": asin, "title": title, "store": store, "price": price, "rating": rating, "rating_number": reviews, "features": features,
            "main_category": "Home_and_Kitchen", "details": json.dumps(details) if details else None, "snapshot": "home_and_kitchen"}


def listings() -> list[dict]:
    """32 listings. 29 are about a wall shelf by title, 28 of those carry a price, 26 of those sit in 15–35 dollars."""
    rows = [
        _listing("B001", "Floating Shelves Set of 3, Wall Mounted Rustic Wood Shelf", 22.99, 4.6, 16807,
                 "Easy to install. Solid wood. Holds up to 40 lbs. Heavy duty.", DETAIL),
        _listing("B002", "Wall Shelf Bracket, Heavy Duty", 19.99, 4.3, 300),                 # an accessory: left out by the not-words
        _listing("B003", "Shelf Liner for Kitchen Wall Cabinet", 12.0, 4.1, 8000),           # left out too
        _listing("B004", "Insulated Water Bottle with Wall Mount Holder", 25.0, 4.5, 500),   # not a shelf
        _listing("B005", "Premium Wall Mounted Shelving with Towel Bar", 45.0, 4.7, 1500),   # above the band
        _listing("B006", "Bamboo Wall Shelf, Small", 9.9, 4.0, 60),                          # below the band
        _listing("B007", "Wall Shelf 24 Inch, No Drill, Strong Adhesive", 29.99, 4.2, 900, "No drilling required. Waterproof adhesive.",
                 {"Date First Available": "May 26, 2014"}),
        _listing("B008", "Wall Shelf, price not shown", None, 4.1, 50),                      # no price: cannot be placed in a band
    ]
    for index in range(24):
        rows.append(_listing(f"B1{index:02d}", f"Wall Mounted Shelf for Bedroom {index}", 15.0 + index * 0.8, 4.0 + (index % 8) / 10, 1000 - index * 40,
                             "Sturdy steel construction. Easy to assemble with included hardware." if index % 2 else "Holds up to 20 lbs. Adjustable.",
                             store="Acme" if index % 3 else "Beta"))
    return rows


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """A tiny listing table on disk where the tools look for one, and an empty suggestion cache."""
    folder = tmp_path / "meta-prefix"
    folder.mkdir()
    rows = listings()
    pd.DataFrame(rows, columns=selection_data.COLUMNS).to_parquet(folder / "home_and_kitchen.parquet", index=False)
    notes = {"home_and_kitchen": {"prefix_bytes": 10, "file_bytes": 40, "rows": len(rows), "rows_with_price": sum(1 for row in rows if row["price"] is not None)}}
    (folder / "PROVENANCE.json").write_text(json.dumps(notes), encoding="utf-8")
    monkeypatch.setattr(selection_data, "SNAPSHOT_DIR", folder)
    monkeypatch.setattr(selection_data, "_frames", {})
    monkeypatch.setattr(selection_data, "_notes", None)
    monkeypatch.setattr(selection_data, "_cache", FileCache(tmp_path / "cache"))
    return rows


def test_competitors_are_those_whose_title_is_about_the_product_and_whose_price_is_in_the_band(snapshot):
    table, present = selection_data.listing_table("US", selection_data.tables_for("home"))
    assert present == ["home_and_kitchen"] and len(table) == 32
    brief = brief_of(TASK)
    found = selection.filter_listings(table, selection.terms_pattern(selection.term_groups(brief["product"])), brief)
    assert (found["matched"], found["with_price"], found["in_band"], found["outside_band"]) == (29, 28, 26, 2)
    assert list(found["frame"]["asin"])[:2] == ["B001", "B100"]                 # the best-reviewed first
    assert not {"B002", "B003", "B004", "B005", "B006", "B008"} & set(found["frame"]["asin"])
    whole = brief_of("研究家居类目，筛选售价 15–35 美元的产品")
    assert selection.filter_listings(table, None, whole)["in_band"] == 28       # the bracket and the bottle are in the band too
    assert selection.filter_listings(table, None, brief)["in_band"] == 0        # but no pattern is not allowed for one product
    assert selection_data.listing_table("JP", selection_data.tables_for("home"))[1] == []   # no table for another marketplace
    note = selection_data.provenance("home_and_kitchen")
    assert note["coverage_share"] == 0.25 and note["rows"] == 32
    assert selection_data.provenance("nowhere") == {"snapshot": "nowhere", "coverage_share": 1.0}


def test_market_structure_counts_what_is_there_and_labels_what_it_estimates(snapshot):
    brief = brief_of(TASK)
    table, _ = selection_data.listing_table("US", ("home_and_kitchen",))
    found = selection.filter_listings(table, selection.terms_pattern(selection.term_groups(brief["product"])), brief)
    rows = selection.listing_rows(found["frame"].head(50), "US")
    first = rows[0]
    assert (first["asin"], first["price"], first["rating"], first["reviews"], first["date"], first["store"]) == ("B001", 22.99, 4.6, 16807, "2022-11-08", "Shop")
    assert first["est_units"] == [336140, 1680700] and first["url"].endswith("/dp/B001") and first["evidence_id"] == "LIST-B001"
    assert "load_stability" in first["claims"] and "installation" not in first["claims"]    # "easy to install" is not a specific claim
    assert "load_stability" in rows[1]["claims"] and "load_stability" not in rows[2]["claims"]
    adhesive = next(row for row in rows if row["asin"] == "B007")
    assert "adhesive_mount" in adhesive["claims"] and "installation" in adhesive["claims"] and adhesive["date"] == "2014-05-26"
    home = selection.family_set("home")
    narrowed = {row["asin"]: row["claims"] for row in selection.listing_rows(found["frame"].head(50), "US", families=home)}
    assert "size_quantity" in first["claims"] and "size_quantity" not in narrowed["B001"] and "load_stability" in narrowed["B001"]   # only this kind of product's families
    assert home["directions"] == {"efficacy": "功能效果（写明适用场景、实测结果）"} and selection.family_set("beauty")["directions"] == {}
    result = selection.structure(found["frame"], brief, coverage=0.25, price_coverage=1.0)
    assert result["status"] == "ok" and result["n"] == 26 and result["min_in_band"] == 20
    assert (result["price"]["min"], result["price"]["max"], result["price"]["n"]) == (15.0, pytest.approx(33.4), 26)
    assert result["top10"]["concentration"] == "集中" and result["top10"]["review_share"] > 0.7 and result["top10"]["leaders"][0]["asin"] == "B001"
    assert result["implied_total"] == 104 and result["implied_estimated"] is True and "前 25.0%" in result["implied_note"]   # 26 ÷ 25% of the category file
    assert result["crowd"] == "竞品数量中等" and result["new_listings"]["share"] is None and result["new_listings"]["dated"] == 2
    assert result["reviews"]["tiers"] == {"0–9": 0, "10–99": 1, "100–999": 23, "1000+": 2} and result["reviews"]["median"] == 600
    assert result["histogram"]["counts"] == [5, 4, 5, 4, 5, 3] and result["histogram"]["edges"][0] == 15.0 and result["histogram"]["edges"][-1] == 35.0
    assert result["rating"]["rated"] == 26 and result["rating"]["low"] == 0 and result["brands"][0] == {"store": "Acme", "n": 16}
    assert "26 个竞品" in result["summary"] and result["evidence_id"] == "STRUCTURE-US"
    thin = selection.structure(found["frame"].head(3), brief)
    assert thin["status"] == "small" and "只有 3 个竞品" in thin["note"] and "要有 20 个" in thin["note"]
    empty = selection.structure(found["frame"].head(0), brief)
    assert empty["status"] == "empty" and empty["n"] == 0 and empty["summary"] == "" and empty["price"] is None
    dated = pd.DataFrame({"asin": ["D1"], "title": ["Wall Shelf"], "store": ["S"], "price": [20.0], "rating": [4.5], "rating_number": [10], "features": [""],
                          "main_category": ["x"], "details": [json.dumps(DETAIL)], "snapshot": ["s"]})
    assert selection.structure(dated, brief, coverage=1.0)["new_listings"]["share"] == 1.0 and selection.first_date("not json") is None and selection.first_date(float("nan")) is None


def test_title_terms_skip_the_product_words_and_fold_a_pair_into_one():
    frame = pd.DataFrame([{"title": "Bathroom Wall Shelf for Living Room, Bedroom Storage", "rating_number": 50},
                          {"title": "Floating Shelf Bathroom Storage, Heavy Duty, Living Room", "rating_number": 40},
                          {"title": "Wall Mounted Bathroom Shelf Heavy Duty", "rating_number": 30},
                          {"title": "Bathroom Shelf", "rating_number": 20}])
    terms = selection.title_terms(frame, ["shelf", "wall", "mounted", "floating"], limit=6)
    assert [row["term"] for row in terms] == ["bathroom", "living room", "heavy duty", "storage"]   # a pair once; its halves not again
    assert terms[0] == {"term": "bathroom", "titles": 4, "share": 1.0} and selection.title_terms(frame.head(0)) == []


# ---------------------------------------------------------------- step 2: the reviews
REVIEWS = [  # (voice id, text, stars): 10 negatives that say something, 3 positives, 23 negatives that say nothing a lexicon knows
    ("r01", "The wall shelf fell off the wall after two days. The adhesive did not hold it.", 1),
    ("r02", "Missing screws and the instructions were useless. Impossible to put together.", 2),
    ("r03", "Much smaller than I expected. The size is wrong for my space.", 1),
    ("r04", "Easy to install and very sturdy, no wobble at all. Love this wall shelf.", 5),
    ("r05", "Easy to install, but the wall shelf fell off the wall the next day.", 1),
    ("r06", "Cheap thin plastic. It broke within a week.", 2),
    ("r07", "Arrived with a cracked shelf and a broken box.", 1),
    ("r08", "Perfect fit, exactly what I wanted. Great wall shelf.", 4),
    ("r09", "It wobbles and sags under the weight of two books.", 2),
    ("r10", "Flimsy, and it came apart after a month.", 1),
    ("r11", "Not worth the money. Returned it.", 2),
    ("r12", "Great wall shelves, easy to put together, sturdy.", 5),
    ("r13", "It sagged in the middle and the bracket bent.", 1),
] + [(f"p{index:02d}", "One star. Would not buy again.", 1) for index in range(23)]


def reviews_frame(rows=REVIEWS) -> pd.DataFrame:
    return pd.DataFrame([{"voice_id": vid, "market": "US", "source": "reviews", "kind": "review", "language": "en", "category": "home", "text": text,
                          "rating": float(stars), "sentiment": None, "likes": 0, "url": f"https://example.invalid/{vid}", "date": None, "split": "test"}
                         for vid, text, stars in rows])


LEXICONS = {"rule": selection.PainLexicon(), "lexicon": selection.PainLexicon.from_lexicon(SHOP.raw["lexicon"])}
FAMILIES = selection.family_set("home")


def test_a_praise_phrase_in_a_negative_review_is_not_a_complaint():
    tags = LEXICONS["rule"].tags
    assert set(tags(REVIEWS[4][1], "en")) == {"load_stability"}                 # "easy to install" is praise; "fell" is the complaint
    assert set(tags(REVIEWS[1][1], "en")) == {"installation"} and tags(REVIEWS[3][1], "en") == {} and tags(REVIEWS[11][1], "en") == {}
    assert tags("", "en") == {} and tags("安っぽい", None) == {} and tags(REVIEWS[1][1], "en", only="fit_size") == {}
    assert set(tags(REVIEWS[8][1], "en")) == {"load_stability"} and [span[:3] for span in tags(REVIEWS[8][1], "en")["load_stability"]] == ["wob", "sag"]


def test_pain_families_are_counted_with_verbatim_quotes_and_the_most_telling_review_first():
    frame = reviews_frame()
    pains = selection.tag_pains(frame, LEXICONS, families=FAMILIES)
    by_id = {row["id"]: row for row in pains["families"]}
    assert (pains["negative"], pains["positive"], pains["untagged"]) == (33, 3, 23)
    assert (by_id["load_stability"]["count"], by_id["durability"]["count"], by_id["installation"]["count"]) == (5, 2, 2)   # "bracket" is installation
    assert (by_id["fit_size"]["count"], by_id["adhesive_mount"]["count"], by_id["material_quality"]["count"]) == (1, 1, 2)   # "cracked" is material too
    stability = by_id["load_stability"]
    assert stability["share"] == round(5 / 33, 3) and stability["of"] == 33 and stability["label"] == "承重不足、不稳固、容易掉"
    assert stability["quotes"][0]["evidence_id"] in {"r05", "r09", "r13"}    # a review that complains about nothing else
    assert {quote["evidence_id"] for quote in stability["quotes"]} <= {"r01", "r05", "r09", "r10", "r13"}
    texts = set(frame["text"])
    assert all(quote["text"] in texts and quote["url"].endswith(quote["evidence_id"]) for row in pains["families"] for quote in row["quotes"])  # verbatim
    assert all(row["evidence_id"] == f"PAIN-{row['id']}" and row["source"] in ("rule", "lexicon") for row in pains["families"])
    assert pains["families"] == sorted(pains["families"], key=lambda row: -row["count"]) and len(pains["untagged_rows"]) == 23
    assert "quality" not in by_id and "size_quantity" not in by_id           # the hard-goods set leaves those to the rule families
    beauty = selection.tag_pains(reviews_frame(), LEXICONS, families=selection.family_set("beauty"))
    assert beauty["families"] and all(row["source"] == "lexicon" for row in beauty["families"])
    assert selection.family_set("sports") == FAMILIES and selection.family_set(None) == FAMILIES and selection.family_set("drugstore") == selection.family_set("beauty")
    sampled = selection.tag_pains(reviews_frame(), LEXICONS, families=FAMILIES, cap=10)
    assert (sampled["negative"], sampled["sampled"], sampled["negative_total"]) == (10, True, 33)
    nothing = selection.tag_pains(reviews_frame().head(0), LEXICONS, families=FAMILIES)
    assert nothing["negative"] == 0 and nothing["families"] == [] and nothing.get("untagged_rows", []) == []


def test_what_a_model_says_is_kept_only_with_a_verbatim_quote():
    rows = [{"evidence_id": "r02", "text": REVIEWS[1][1]}, {"evidence_id": "r03", "text": REVIEWS[2][1]}]
    answer = [{"family": "installation", "quote": "Missing screws and the instructions"}, {"family": "fit_size", "quote": "The size is wrong"},
              {"family": "fit_size", "quote": "the size is wrong"}, {"family": "installation", "quote": "a sentence the review never said"},
              {"family": "nowhere", "quote": "Missing screws"}, "x"]
    kept = selection.verified_model_tags(answer, rows, ["installation", "fit_size"])
    assert [(item["family"], item["row"]["evidence_id"]) for item in kept] == [("installation", "r02"), ("fit_size", "r03")]   # the lower-case copy is dropped: not verbatim
    assert selection.verified_model_tags("not a list", rows, ["installation"]) == []
    assert selection.verified_terms(["wall shelf", "Floating Shelves", "with a comma,", "a", "x" * 41], "en") == ["wall shelf", "floating shelves"]
    assert selection.verified_terms(["壁掛け棚", "shelf"], "ja") == ["壁掛け棚", "shelf"] and selection.verified_terms(["壁掛け棚"], "en") == []
    assert selection.wilson_low(4, 32) > 0.03 > selection.wilson_low(3, 112) and selection.wilson_low(0, 0) == 0.0


# ---------------------------------------------------------------- step 3: opportunities and the hand-off
def _family(fid, count, of=112, source="rule"):
    return {"id": fid, "label": fid, "source": source, "count": count, "of": of, "share": round(count / of, 3), "evidence_id": f"PAIN-{fid}"}


def _competitor_rows():
    rows = []
    for index in range(50):
        claims = ["installation"] if index < 5 else []
        claims += ["load_stability"] if 5 <= index < 30 else []
        claims += ["fit_size"] if index < 40 else []
        rows.append({"reviews": 100 - index, "claims": claims})
    return rows


def test_opportunities_are_sorted_into_gap_entry_crowded_and_too_thin():
    families = [_family("installation", 47), _family("load_stability", 30), _family("fit_size", 9), _family("adhesive_mount", 3),
                _family("customer_service", 40, source="lexicon"), _family("packaging", 33, source="lexicon")]
    result = {row["family"]: row for row in selection.opportunities(families, _competitor_rows())}
    assert result["installation"]["kind"] == "gap" and result["installation"]["coverage"] == {"claiming": 5, "of": 50, "share": 0.1}
    assert result["load_stability"]["kind"] == "entry" and result["load_stability"]["coverage"]["claiming"] == 25
    assert result["fit_size"]["kind"] == "crowded" and result["fit_size"]["coverage"]["share"] == 0.8
    assert result["adhesive_mount"]["kind"] == "thin" and result["adhesive_mount"]["coverage"] is None and result["adhesive_mount"]["label_kind"] == "样本少"
    assert "customer_service" not in result and "price" not in result                      # not a product direction
    assert result["packaging"]["direction"].startswith("包装") and result["packaging"]["verify"] and result["packaging"]["stop"] and result["packaging"]["hypothesis"] is True
    assert [row["family"] for row in selection.opportunities(families, _competitor_rows())] == ["installation", "packaging", "load_stability", "fit_size", "adhesive_mount"]
    without = {row["family"]: row for row in selection.opportunities(families, [])}
    assert without["installation"]["kind"] == "unknown" and without["installation"]["label_kind"] == "待落到商品"
    assert selection.opportunities([_family("installation", 5, of=12)], _competitor_rows())[0]["kind"] == "gap"   # 5 of 12 is a signal
    noise = selection.opportunities([_family("installation", 2, of=12), _family("load_stability", 3, of=200)], _competitor_rows())
    assert [(row["family"], row["kind"]) for row in noise] == [("load_stability", "thin")]     # 3 of 200 is noise; 2 of anything is not even listed
    efficacy = [_family("efficacy", 10, source="lexicon")]
    beauty = selection.opportunities(efficacy, _competitor_rows())[0]["direction"]
    hard = selection.opportunities(efficacy, _competitor_rows(), directions=selection.family_set("home")["directions"])[0]["direction"]
    assert beauty.startswith("功效证据") and hard == "功能效果（写明适用场景、实测结果）"   # the set's wording wins over the beauty default


def test_the_hand_off_carries_the_price_band_and_the_leading_directions():
    brief = brief_of(TASK)
    opportunities = [{"kind": "gap", "direction": "免打孔安装、配件齐全、图文安装说明"}, {"kind": "entry", "direction": "加固承重（写明承重值和测试方式）"},
                     {"kind": "crowded", "direction": "材质做工（材料、厚度）"}]
    hands = selection.handoff(brief, opportunities, launch.LISTING_MARKETS)
    assert hands["launch"]["available"] is True and hands["launch"]["unavailable_reason"] == ""
    assert (hands["launch"]["market"], hands["launch"]["category"], hands["launch"]["category_name"]) == ("US", "home", "家居")
    assert hands["launch"]["product_text"] == "壁挂置物架，目标价格带 15–35 美元，差异化方向：免打孔安装、加固承重"
    assert hands["launch"]["source"]["kind"] == "selection" and len(hands["launch"]["source"]["directions"]) == 2
    assert "围绕免打孔安装、加固承重做差异化" in hands["launch"]["question"]
    assert hands["research"] == {"market": "US", "subject": "home", "product_text": "壁挂置物架", "question": "壁挂置物架在美国，免打孔安装、加固承重这几个方向哪些能当卖点？"}
    whole = selection.handoff(brief_of("研究美妆类目，筛选售价 30 美元以下的产品"), [], launch.LISTING_MARKETS)
    assert whole["launch"]["available"] is False and "还没有落到具体商品" in whole["launch"]["unavailable_reason"] and whole["research"]["product_text"] == ""
    korea = selection.handoff(brief_of("研究韩国站瑜伽垫，售价 30000 韩元以下"), [], launch.LISTING_MARKETS)
    assert korea["launch"]["available"] is False and "只支持" in korea["launch"]["unavailable_reason"]
    bare = selection.handoff(brief_of("日本站卖不锈钢保温杯，价格在2000到5000日元之间"), [], launch.LISTING_MARKETS)   # no competitor list, so no direction
    assert (bare["launch"]["category"], bare["launch"]["category_name"], bare["launch"]["source"]["directions"]) == ("kitchen", "厨具", [])
    assert bare["launch"]["product_text"] == "不锈钢保温杯，目标价格带 2000–5000 日元" and "先讲哪个卖点" in bare["launch"]["question"]
    assert "差评里反复出现的问题里哪些能当卖点" in bare["research"]["question"]
    free = selection.handoff(brief_of("看看宠物烘干箱这个类目"), [], launch.LISTING_MARKETS)
    assert free["launch"]["product_text"] == "宠物烘干箱" and "不限价格" not in free["launch"]["question"]


def test_gaps_name_what_was_assumed_sampled_or_missing():
    gaps = selection.gaps({"warnings": ["w1"]}, {"status": "unavailable", "reason": "没有表"}, {}, {}, {})
    assert gaps == ["w1", "竞品清单、市场结构未获取：没有表"] and selection.gaps({}, {}, {}, {}, {}) == []
    standing = "竞品商品表目前只有美国站：日本的竞品清单和市场结构会显示「未获取」，差评痛点和搜索词照常出。"
    assert selection.gaps({"warnings": [standing]}, {"status": "unavailable", "reason": "没有表"}, {}, {}, {}) == ["竞品清单、市场结构未获取：没有表"]  # the precise line replaces the card's
    assumed = "所有机会都是假设：差评次数说明买家在意，竞品宣称覆盖度说明有没有人在讲，两者都不等于能卖出去。"
    pains = {"scope_note": "放宽了", "sampled": True, "negative": 10, "negative_total": 100, "model": {"offered": 4, "kept": 1, "dropped": 2}}
    gaps = selection.gaps({}, {"status": "small", "rows": 3, "coverage": 0.04, "price_coverage": 0.5, "estimate": "估算口径"},
                          {"top10": {"review_share": 0.6}}, {"suggestions": [], "reason": "离线"}, pains)
    assert any("只有 3 个竞品" in gap for gap in gaps) and any(gap.startswith("商品表只是类目文件的前 4%") for gap in gaps)
    assert any("只有 50% 带价格" in gap for gap in gaps) and "估算口径" in gaps and any("代替市场份额" in gap for gap in gaps)
    assert any(gap.startswith("搜索量未接入") for gap in gaps) and not any("离线" in gap for gap in gaps)
    assert any(gap.startswith("放宽了（类目级差评太多") for gap in gaps) and any("抽样的 10 条差评（共 100 条）" in gap for gap in gaps)
    assert any("提出 3 个标签" in gap and "1 个收了进来" in gap for gap in gaps) and gaps[-1] == assumed
    assert selection.gaps({}, {}, {}, {}, {"families": []}) == [assumed]


# ---------------------------------------------------------------- the tools
class FakeStore:
    """What the tools need from the store: the scenarios, an unconfigured Zhihu, and one review category."""

    def __init__(self, reviews: pd.DataFrame):
        self.reviews, self.settings, self.scenarios = reviews, Settings(), SCENARIOS
        self.zhihu = SimpleNamespace(configured=False)

    def categories(self, market=None):
        return [{"category": "home", "rows": len(self.reviews)}]

    def frame(self, market, category="all"):
        return self.reviews.copy()


def context(reviews=None, text=TASK, llm=None) -> RunContext:
    task = parse_task({"task": text, "scenario": "ecommerce", "research_goal": "selection"})
    return RunContext(FakeStore(reviews if reviews is not None else reviews_frame()), EvidenceLedger(), None, task, scenario=SHOP, research_llm=llm)


def test_the_plan_runs_the_data_tools_in_order_and_only_for_the_seller():
    task = parse_task({"task": TASK, "scenario": "ecommerce", "research_goal": "selection"})
    assert task["research_goal"] == "selection" and task["selection"]["product"] == "壁挂置物架" and task["selection"]["warnings"] == []
    assert (task["market"], task["category"], task["category_name"]) == ("US", "home", "家居")
    assert (task["readings"]["market"], task["readings"]["category"], task["readings"]["question"]) == ("选品任务卡", "选品任务卡", "选品任务")
    assert task["question"].startswith("壁挂置物架在美国站15–35 美元这个价格带") and not task["open_market"] and not task["open_subject"]
    plan = deterministic_plan(task)
    assert [step["tool"] for step in plan] == [*FOUR_TOOLS, "ask_veterans"]
    assert [step["required"] for step in plan] == [True, True, True, True, False] and "好做吗" in plan[-1]["args"]["question"]
    assert all(step["args"]["band"] == "15–35 美元" for step in plan[:4])
    assert set(FOUR_TOOLS) <= set(tools_for(SHOP)) and not set(FOUR_TOOLS) & set(tools_for(SCENARIOS["foreign_trade"]))
    assert deterministic_plan(parse_task({"task": "日本站卖保温杯", "research_goal": "selection"}))[0]["tool"] == "competitor_listings"  # not the open plan
    assert parse_task({"task": "日本站卖保温杯", "research_goal": "selection"})["category"] == "kitchen"


def test_the_tools_on_a_small_table(snapshot):
    ctx = context()
    args = {"market": "US", "product": "壁挂置物架", "category": "home", "band": "15–35 美元"}
    listings, structure, demand, pains = (run_tool(ctx, name, args)[0] for name in FOUR_TOOLS)
    assert listings.status == "ok" and listings.note is None and listings.data["rows"] == 26 and len(listings.data["listed"]) == 26
    assert listings.data["coverage"] == 0.25 and listings.data["words"] == ["shelf", "shelves", "shelving", "wall", "floating", "mounted"]
    assert listings.data["claim_labels"]["installation"] == "免打孔与配件说明" and "packaging" in listings.data["claim_labels"]   # what the page calls a claim
    assert "美国站价格带 15–35 美元内有 26 个竞品" in listings.summary and "样本是类目的 25%" in listings.summary
    assert structure.status == "ok" and structure.data["n"] == 26 and structure.data["implied_total"] == 108 and "26 个竞品" in structure.summary
    assert demand.status == "degraded" and demand.data["seeds"] == ["wall shelf", "floating shelf"] and demand.data["suggestions"] == []   # offline: no Bing
    assert demand.data["volume"] is None and "只给了竞品标题里的高频词" in demand.note and demand.data["calls"] == 2
    assert "bedroom" in {row["term"] for row in demand.data["title_terms"]}
    assert pains.status == "degraded" and pains.data["scope"] == "category" and pains.data["negative"] == 33 and pains.data["enough"] is True
    assert "提到这件商品本身的差评不足 30 条" in pains.note and "提到同类商品" not in pains.note
    by_id = {row["id"]: row for row in pains.data["families"]}
    assert (by_id["load_stability"]["count"], by_id["installation"]["count"]) == (5, 2)
    opportunity = next(row for row in pains.data["opportunities"] if row["family"] == "load_stability")
    assert opportunity["kind"] == "entry" and opportunity["coverage"] == {"claiming": 13, "of": 26, "share": 0.5} and opportunity["label_kind"] == "可切入"
    assert opportunity["share"] == round(5 / 33, 3) and opportunity["verify"].startswith("在目标平台按同款同价位再搜 20 个竞品")
    assert pains.data["opportunity_rules"] == {"top": 50, "gap_below": 0.2, "crowded_above": 0.5}   # the page explains the kinds with these
    assert ctx.results["selection_opportunities"] is pains.data["opportunities"] and ctx.results["selection_listings"] is listings.data
    assert ctx.results["selection_terms"] == {"english": selection.term_groups("壁挂置物架"), "local": selection.term_groups("壁挂置物架"), "language": "en", "source": "词表", "model_used": False}
    ledger = ctx.ledger
    assert {"listings", "listing", "structure", "keywords", "pain", "quote"} <= {item["kind"] for item in ledger.as_list()}
    assert ledger.items["LIST-B001"]["url"].endswith("/dp/B001") and ledger.items["PAIN-load_stability"]["kind"] == "pain" and ledger.items["r09"]["kind"] == "quote"
    assert {"15.2", "25", "1", "5"} <= ledger.numbers            # the shares the report prints, and the two rates the units estimate assumes


def test_the_tools_say_what_they_could_not_get_instead_of_filling_it_in(snapshot):
    japan = context(text="日本站卖不锈钢保温杯，价格在2000到5000日元之间")
    args = {"market": "JP", "product": "不锈钢保温杯", "category": "kitchen", "band": "2000–5000 日元"}
    listings, structure, demand, pains = (run_tool(japan, name, args)[0] for name in FOUR_TOOLS)
    assert listings.status == "skipped" and listings.data["status"] == "unavailable" and "只有美国站" in listings.note and listings.data["listed"] == []
    assert structure.status == "skipped" and "只有美国站" in structure.note and structure.data["n"] == 0
    assert demand.status == "skipped" and "当地语言" in demand.note and demand.data["seeds"] == []
    assert pains.status == "degraded" and pains.data["scope"] == "category" and pains.data["negative"] == 33   # the review library still answers
    assert japan.results["selection_terms"]["language"] == "ja" and japan.results["selection_terms"]["local"] is None
    assert japan.results["selection_opportunities"] and all(row["kind"] in ("thin", "unknown") for row in japan.results["selection_opportunities"])
    unknown = context(reviews_frame().head(0), text="研究美国站宠物烘干箱类目，预算 150 美元以内")
    args = {"market": "US", "product": "宠物烘干箱", "category": "宠物烘干箱", "band": "150 美元以下"}
    listings, pains = (run_tool(unknown, name, args)[0] for name in ("competitor_listings", "review_pain_points"))
    assert listings.status == "skipped" and "英文检索词" in listings.note and pains.status == "skipped" and "评论类目" in pains.note
    assert unknown.results["selection_opportunities"] == [] and "PAINS-none" in unknown.ledger
    thin = context(reviews_frame().iloc[13:], text=TASK)                  # 23 negatives that say nothing a lexicon knows
    pains = run_tool(thin, "review_pain_points", {"market": "US", "band": "15–35 美元"})[0]
    assert pains.status == "skipped" and "样本不足" in pains.note and pains.data["enough"] is False and pains.data["families"] == []
    few = context(reviews_frame().iloc[[0, 3, 4, 7, 11]], text=TASK)         # two negatives that say something: leads only
    pains = run_tool(few, "review_pain_points", {"market": "US", "band": "15–35 美元"})[0]
    assert pains.status == "degraded" and pains.data["enough"] is False and "样本不足" in pains.note
    assert pains.data["families"] and all(row["kind"] == "thin" for row in pains.data["opportunities"])
    assert run_tool(context(), "competitor_listings", {"market": "US", "band": "9–10 美元"})[0].data["rows"] == 26   # in a run the band comes from the task
    small = run_tool(context(text="研究美国站壁挂置物架类目，筛选售价 19–20 美元的产品"), "competitor_listings", {})[0]
    assert small.status == "degraded" and (small.data["status"], small.data["rows"]) == ("small", 2) and "要有 20 个" in small.note
    nothing = run_tool(context(text="研究美国站壁挂置物架类目，筛选售价 1–5 美元的产品"), "competitor_listings", {})[0]
    assert nothing.status == "degraded" and nothing.data["status"] == "empty" and nothing.data["rows"] == 0 and "放宽价格带" in nothing.note


def test_a_model_may_translate_a_product_name_and_tag_reviews_but_only_with_quotes(snapshot, tmp_path):
    class Fake:
        configured = True

        def __init__(self, replies):
            self.replies, self.prompts = list(replies), []

        def chat_json(self, system, user, **_):
            self.prompts.append(user)
            return self.replies.pop(0)

    model = Fake([{"terms": ["pet drying box", "dog dryer", "https://spam.example"]},
                  {"tags": [{"id": "durability", "quote": "Would not buy again"}, {"id": "installation", "quote": "these words are not in any review"}]}])
    frame = pd.DataFrame(listings()[:2] + [_listing("C001", "Pet Drying Box for Dogs, 1200W", 129.0, 4.4, 210, "Quiet motor."),
                                           _listing("C002", "Dog Dryer Box, Quiet", 99.0, 4.3, 80), _listing("C003", "Cat Tree", 49.0, 4.5, 30)],
                          columns=selection_data.COLUMNS)
    frame.to_parquet(selection_data.SNAPSHOT_DIR / "home_and_kitchen.parquet", index=False)
    ctx = context(reviews_frame(), text="研究美国站宠物烘干箱类目，预算 150 美元以内", llm=model)
    assert ctx.task["selection"]["subject"] is None and ctx.task["open_subject"]
    ctx.task["selection"].update(subject="home", subject_name="家居")   # the user picks the review category on the task card
    found = run_tool(ctx, "competitor_listings", {"market": "US", "band": "150 美元以下"})[0]
    assert found.status == "degraded" and found.data["rows"] == 2 and found.data["terms_source"] == "大模型翻译"
    assert found.data["words"] == ["pet drying box", "dog dryer"] and ctx.results["selection_terms"]["model_used"] is True
    assert "宠物烘干箱" in model.prompts[0] and {row["asin"] for row in found.data["listed"]} == {"C001", "C002"}
    assert found.data["listed"][0]["asin"] == "C001" and found.data["listed"][0]["est_units"] == [4200, 21000]   # 210 reviews at 5% and 1%
    pains = run_tool(ctx, "review_pain_points", {"market": "US", "band": "150 美元以下"})[0]
    assert pains.data["model"] == {"configured": True, "offered": 23, "kept": 1, "dropped": 1} and len(model.prompts) == 2
    durability = next(row for row in pains.data["families"] if row["id"] == "durability")
    assert (durability["count"], durability["llm_tagged"], durability["share"]) == (3, 1, round(3 / 33, 3))
    assert pains.data["untagged"] == len(pains.data["untagged_rows"]) == 22   # the placed review is no longer "unclassified"
    assert any(quote["text"] == "One star. Would not buy again." for quote in durability["quotes"])
    assert all("these words are not in any review" not in quote["text"] for row in pains.data["families"] for quote in row["quotes"])


# ---------------------------------------------------------------- the whole run, the brief and the launch
def test_a_run_comes_out_as_a_valid_report_and_a_selection_study(snapshot, tmp_path):
    agent = Agent(FakeStore(reviews_frame()), llm=None, runs_dir=tmp_path / "runs")
    final = agent.run_to_end({"task": TASK, "scenario": "ecommerce", "research_goal": "selection"}, use_llm=False)
    assert final["type"] == "final" and final["validation"]["ok"] is True, final["validation"]
    assert final["stats"]["tool_calls"] == 5 and set(final["stats"]["degraded"]) == {"search_demand", "review_pain_points", "ask_veterans"}
    sections = {section["id"]: section for section in final["report"]["sections"]}
    assert {"summary", "selection", "limits"} <= set(sections) and sections["summary"]["paragraphs"][0]["text"].startswith("可切入「加固承重")
    text = " ".join(paragraph["text"] for paragraph in sections["selection"]["paragraphs"])
    assert "「承重不足、不稳固、容易掉」5 条，占 15.2% [PAIN-load_stability]" in text and ("[r05]" in text or "[r09]" in text or "[r13]" in text)
    assert "口径与缺口" in text and "代替市场份额" in text
    study = final["views"]["research"]
    assert study["goal"] == "selection" and study["decision"] == "选品调研" and study["scope"] == "整个类目的差评" and study["scope_rows"] == 33
    assert [step["tool"] for step in study["steps"]] == [*FOUR_TOOLS, "ask_veterans"] and study["steps"][0]["status"] == "ok" and study["steps"][2]["status"] == "degraded"
    assert study["handoff"]["launch"]["available"] is True and "差异化方向：加固承重" in study["handoff"]["launch"]["product_text"]
    assert study["brief"]["product"] == "壁挂置物架" and study["listings"]["rows"] == 26 and study["structure"]["n"] == 26 and study["demand"]["volume"] is None
    assert len(study["opportunities"]) >= 1 and study["findings"] and study["pains"]["scope"] == "category" and study["metric"] == "首批测试款的加购率"
    known = {item["id"] for item in final["evidence"]}
    assert all(row["evidence_id"] in known for row in study["findings"]) and all(quote["evidence_id"] in known for row in study["findings"] for quote in row["quotes"])
    saved = agent.load(final["run_id"])
    assert saved["views"]["research"]["goal"] == "selection" and len(saved["steps"]) == 5 and saved["task"]["selection"]["price_text"] == "15–35 美元"


def test_the_report_template_names_the_selection_section_and_the_percentages_have_a_source(snapshot):
    ctx = context()
    steps = []
    for name in FOUR_TOOLS:
        result, seconds = run_tool(ctx, name, {"market": "US", "band": "15–35 美元"})
        steps.append({"tool": name, "title": TOOLS[name].title, "args": {}, "status": result.status, "summary": result.summary, "note": result.note})
    report = deterministic_report(ctx.task, ctx.results, steps)
    assert validate_report(report, ctx.ledger, {"summary", "selection", "limits"})["ok"] is True
    section = next(section for section in report["sections"] if section["id"] == "selection")
    assert section["title"] == "选品报告：发现与差异化机会" and section["paragraphs"][0]["text"].startswith("发现（整个类目的差评")
    assert any("可切入｜加固承重" in paragraph["text"] for paragraph in section["paragraphs"])
    assert not any("样本少｜" in paragraph["text"] and "没有可对比" in paragraph["text"] for paragraph in section["paragraphs"])
    study = build_selection(ctx.task, ctx.results, ctx.ledger.items)
    assert study["goal"] == "selection" and study["questions"] == ["价格带里的竞品是什么格局？", "同类商品的差评里反复出现哪些问题？", "哪些问题还没被头部竞品讲透？"]
    assert study["gaps"][0].startswith("商品表只是类目文件的前 25%") and study["handoff"]["launch"]["market"] == "US"
    other = deterministic_report(parse_task({"task": "日本站卖蓝牙耳机，文案「降噪蓝牙耳机」"}), {}, [])
    assert "selection" not in {section["id"] for section in other["sections"]}     # nothing about selection in an ordinary run


def test_bing_s_reply_is_read_out_of_its_wrapper_and_cached(monkeypatch, tmp_path):
    wrapped = 'if(typeof cb == \'function\') cb({"AS":{"Query":"wall shelf","FullResults":1,"Results":[{"Type":"AS","Suggests":[{"Txt":"wall shelf","Type":"UT"},'
    wrapped += '{"Txt":"wall shelves","Type":"OS"},{"Txt":"wall shelf brackets","Type":"UT"}]}]}}/* pageview_candidate */);'
    assert selection_data.parse_suggest(wrapped) == ["wall shelf", "wall shelves", "wall shelf brackets"]
    assert selection_data.parse_suggest('cb({"AS":{}})') == [] and selection_data.parse_suggest("<html>nothing</html>") == [] and selection_data.parse_suggest("") == []
    monkeypatch.setattr(selection_data, "_cache", FileCache(tmp_path / "cache"))
    calls = []

    def fetch(url):
        calls.append(url)
        return wrapped

    offline = selection_data.suggestions("wall shelf")
    assert offline["status"] == "unavailable" and "离线" in offline["reason"] and calls == []       # tests never reach Bing (SELECTION_LIVE=0)
    monkeypatch.setattr(selection_data, "live", lambda: True)
    live = selection_data.suggestions("wall shelf", fetch=fetch)
    assert live["status"] == "ok" and live["cached"] is False and "不是亚马逊站内搜索量" in live["note"]
    assert [row["term"] for row in live["suggestions"]] == ["wall shelf", "wall shelves", "wall shelf brackets"] and live["suggestions"][2]["rank"] == 3
    assert "q=wall%20shelf" in calls[0] and calls[0].startswith("https://api.bing.com/qsonhs.aspx?type=cb&cb=cb&q=")
    again = selection_data.suggestions("wall shelf", fetch=fetch)
    assert again["cached"] is True and len(calls) == 1                                               # the second read comes from the cache
    assert selection_data.suggestions("a", fetch=fetch)["status"] == "unavailable" and selection_data.suggestions("x", fetch=fetch)["status"] == "unavailable"
    assert len(calls) == 1 and selection_data.suggestions("zzz", fetch=lambda url: "<html/>")["status"] == "unavailable"
    assert selection_data.suggestions("zzz", fetch=lambda url: (_ for _ in ()).throw(OSError("down")))["reason"] == "必应联想接口没有返回（OSError）"


def test_the_brief_endpoint_reads_a_sentence_before_anything_runs():
    client = TestClient(app)
    body = client.post("/api/selection/brief", json={"task": TASK}).json()
    assert (body["brief"]["product"], body["brief"]["price_text"], body["brief"]["subject"]) == ("壁挂置物架", "15–35 美元", "home")
    assert {"id": "home", "name": "家居"} in body["subjects"] and any(row["id"] == "US" and row["name"] == "美国" for row in body["markets"])
    assert len(body["examples"]) == 2 and any(row["id"] == "kitchen" for row in body["subjects"])
    assert {row["id"] for row in body["focus"]} == {"demand", "competition", "reviews", "pains"} and body["examples"][0]["task"] == TASK
    edited = client.post("/api/selection/brief", json={"task": TASK, "edits": {"band": "10–20 美元", "subject": "kitchen"}}).json()["brief"]
    assert (edited["price_text"], edited["price_reading"], edited["subject"]) == ("10–20 美元", "手动填写", "kitchen")
    assert client.post("/api/selection/brief", json={"task": "x"}).status_code == 422
    assert client.post("/api/selection/brief", json={"task": TASK, "scenario": "nowhere"}).status_code == 422
    card = client.get("/api/selection/brief").json()   # the fixed part of the task card, before anything is typed
    assert "brief" not in card and card["subjects"] == body["subjects"] and card["markets"] == body["markets"] and len(card["examples"]) == 2
    assert '"selection"' in json.dumps(app.openapi()["components"]["schemas"]["AgentRequest"])


def test_a_launch_project_keeps_where_it_came_from():
    fields = {"product_text": "壁挂置物架，目标价格带 15–35 美元", "market": "US", "category": "home", "question": "怎么排？",
              "source": {"kind": "selection", "directions": ["免打孔安装"], "price_text": "15–35 美元"}}
    project = launch.new_project(fields)
    assert project["source"] == fields["source"] and (project["market"], project["category"]) == ("US", "home") and project["status"] == "research"
    assert launch.new_project({**fields, "source": "just a string"})["source"] is None
    assert launch.new_project({key: value for key, value in fields.items() if key != "source"})["source"] is None
    with pytest.raises(launch.Invalid):
        launch.new_project({**fields, "market": "KR"})
