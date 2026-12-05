"""发布前检查: numbers are matched by unit family, each item says what it read, and a draft is never judged, only
described. The checks run on whatever text is given: a model draft, an edited draft, or the user's own copy."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import preflight
from app.config import VOICE_PATH
from app.main import app
from app.rule_engine import ClaimRuleEngine
from app.scenario import load_scenarios
from test_content import COPY, FakeStore

JP_DRAFT = {"title": "やさしい美容液 30ml [JP-beauty-sell-1]", "bullets": ["香りが良い [JP-beauty-sell-1]", "使用感がよい [JP-beauty-sell-1]"], "description": "説明", "hashtags": ["スキンケア"], "cites": ["JP-beauty-sell-1"], "notes": "モデルの説明"}
INQUIRY = "We are interested in your air fryers. Please quote FOB Shenzhen for 1,000 pcs, and confirm CE and GS certification, lead time and payment terms."


class Store(FakeStore):
    def scenario(self, scenario_id):
        return self.scenarios[scenario_id]

    def tiktok_hashtags(self):
        return {"all": [], "beauty": []}

    def web_card(self, *_, **__):
        return {"status": "unavailable", "reason": "test: no web side"}

    def receiver_side(self, *_, **__):
        return {"available": False, "rows": 0}


@pytest.fixture
def store() -> Store:
    return Store()


def item(result: dict, key: str) -> dict:
    return next(i for i in result["items"] if i["id"] == key)


def find(result: dict, key: str) -> dict | None:
    return next((i for i in result["items"] if i["id"] == key), None)


def test_numbers_carry_their_unit_family_and_their_origin():
    tokens = preflight.numbers_in("精华 30ml，临床验证 7 天见效，全场 5 折，1,000 pcs，USD 5.50，2026年，提升50%", "原文")
    assert [(t["value"], t["family"]) for t in tokens] == [("30", "volume"), ("7", "days"), ("5", "discount"), ("1000", "count"), ("5.50", "currency"), ("2026", "years"), ("50", "percent")]
    assert tokens[4]["unit"] == "USD" and tokens[0]["context"].startswith("精华 30ml")  # a currency before the number; the context keeps the original punctuation


@pytest.mark.parametrize("token, draft, found, how", [
    (("30", "volume"), "Inhalt: 30 mL", True, "30 mL"),          # the same number, another spelling of the unit
    (("30", "volume"), "30 g", False, ""),                        # the same number in another unit is another fact
    (("5", "discount"), "50% off", True, "50%"),                  # 5 折 is half price
    (("5", "discount"), "半額セール", True, "半价"),
    (("1000", "count"), "1,000 pieces", True, "1,000 pieces"),     # thousands separators do not matter; the words as written
    (("7", "days"), "7日間", True, "7日間"), (("7", "days"), "7 Tage", True, "7 Tage"), (("7", "days"), "7 days", True, "7 days"),
    (("5.50", "currency"), "USD 5.50 per unit", True, "USD 5.50"), (("5.50", "currency"), "€5.50", True, "€5.50"),
    (("2026", "#"), "since 2026", True, "2026"), (("2026", "#"), "in 2027", False, ""),
    (("30", "volume"), "内容量３０ｍｌ", True, "30ml"),              # full-width digits and letters
    (("1000", "count"), "for 10,000 pcs", False, ""),               # never the tail of a longer number
    (("5", "discount"), "5,500円", False, ""),
])
def test_a_number_is_found_only_with_its_own_unit_family(token, draft, found, how):
    hit = preflight.locate({"value": token[0], "family": token[1]}, preflight._normal(draft))
    assert hit["found"] is found and hit["how"] == how


def test_a_latin_unit_has_to_end_a_word():
    assert [t["family"] for t in preflight.numbers_in("5 min, 5 mg, 5ml, 5 m", "x")] == ["#", "mass", "volume", "length"]


def test_the_japanese_listing_passes_claims_and_limits_and_is_asked_about_the_missing_week(store):
    result = preflight.check(store, "ecommerce", "JP", "beauty", COPY, JP_DRAFT, validation={"ok": True, "problems": []}, known_evidence=["JP-beauty-sell-1"])
    claims = item(result, "claims")
    assert claims["status"] == "pass" and "都已去掉" in claims["detail"] and [r["state"] for r in claims["rows"]] == ["removed"] * 3
    numbers = item(result, "numbers")
    assert numbers["status"] == "warn" and [r["found"] for r in numbers["rows"]] == [True, False] and numbers["rows"][1]["value"] == "7"
    assert item(result, "language")["status"] == "pass"
    limits = item(result, "limits")
    assert limits["status"] == "pass" and limits["rows"][0]["name"] == "亚马逊商品页" and "标题 12/75 字符" in limits["rows"][0]["notes"]  # 75 since Amazon's rule of 2026-07-27; the citation bracket is not counted
    assert item(result, "citations")["status"] == "pass" and item(result, "language_id")["status"] == "pass"  # the program's own reading: Japanese
    assert result["summary"] == {"fail": 0, "warn": 1, "pass": 5, "headline": "没有必须改的，有 1 处请看一眼"}
    assert result["target"] == "draft" and result["artifact_label"] == "商品页"


def test_the_language_check_reads_every_field_and_names_what_it_saw(store):
    german = {"title": "Gesichtsserum mit Niacinamid", "bullets": ["Leichte Textur, zieht schnell ein [DE-wireless-sell-1]"], "description": "Für die tägliche Pflege.", "cites": ["DE-wireless-sell-1"]}
    assert item(preflight.check(store, "ecommerce", "DE", "wireless", "全网最强音质耳机", german, known_evidence=["DE-wireless-sell-1"]), "language_id")["status"] == "pass"
    english = {**german, "title": "Niacinamide facial serum for daily use", "bullets": ["Lightweight texture that absorbs quickly [DE-wireless-sell-1]"], "description": "For your daily skincare routine."}
    seen = item(preflight.check(store, "ecommerce", "DE", "wireless", "全网最强音质耳机", english, known_evidence=["DE-wireless-sell-1"]), "language_id")
    assert seen["status"] == "fail" and "读起来像英语" in seen["detail"] and "不是德语" in seen["detail"]
    assert find(preflight.check(store, "ecommerce", "JP", "beauty", "", {"title": "美容液", "description": "説明", "cites": []}), "language_id")["status"] == "pass"  # kanji only cannot be told from Chinese: left out
    assert find(preflight.check(store, "gba_life", "HK", "food", "", {"title": "港人北上食飯", "body": "人均六十蚊", "cites": []}), "language_id") is None  # Cantonese is not among lingua's languages: the rule checks do that


def test_template_phrases_and_an_empty_subject_are_pointed_out(store):
    reply = {"subject": "Follow up on quote", "greeting": "Dear Sir/Madam,", "body": ["We are a professional air fryer manufacturer with over 10 years' experience. Factory Direct, Best Price.", "Hope to hear from you soon."], "cites": []}
    cliches = item(preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠", reply), "cliches")
    found = {r["text"] for r in cliches["rows"]}
    assert cliches["status"] == "warn" and {"主题「Follow up on quote」", "Dear Sir/Madam", "Factory Direct", "Best Price", "Hope to hear from you soon"} <= found
    assert all(f["action"] == "remove" for f in cliches["fixes"] if f["find"]) and any(f["action"] == "manual" and "主题太空" in f["note"] for f in cliches["fixes"])
    clean = {"subject": "Re: Air fryer AF-200 – GS certificate and lead time", "greeting": "Dear Mr Weber,", "body": ["Attached are the GS certificate and the packing details."], "cites": []}
    assert find(preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠", clean), "cliches") is None
    assert find(preflight.check(store, "ecommerce", "JP", "beauty", "", JP_DRAFT), "cliches") is None  # the table is the exporter's: other scenarios have none


def test_a_post_for_xiaohongshu_is_asked_to_take_out_contact_details(store):
    post = {"title": "港人北上食飯", "bullets": ["人均60蚊"], "body": "想訂位直接打電話或者 WhatsApp 我哋。", "hashtags": ["港人北上"], "cites": []}
    rules = item(preflight.check(store, "gba_life", "HK", "food", "地道粵菜", post), "platform_rules")
    assert rules["status"] == "warn" and {"WhatsApp", "電話"} <= {r["text"] for r in rules["rows"]} and "小红书" in rules["detail"]
    assert all(f["action"] == "manual" and "小红书" in f["note"] for f in rules["fixes"])  # the page does not cut a sentence up: the person picks the version for each platform
    quiet = {"title": "港人北上食飯", "bullets": ["人均60蚊"], "body": "即日來回都輕鬆。", "hashtags": ["港人北上"], "cites": []}
    assert item(preflight.check(store, "gba_life", "HK", "food", "地道粵菜", quiet), "platform_rules")["status"] == "pass"
    assert find(preflight.check(store, "ecommerce", "JP", "beauty", "", JP_DRAFT), "platform_rules") is None  # only where a platform of the market forbids it


def test_a_claim_that_survives_into_the_draft_fails_with_something_to_apply(store):
    draft = {"title": "Serum No.1 [JP-beauty-sell-1]", "bullets": ["whitening effect [JP-beauty-sell-1]"], "description": "d", "hashtags": [], "cites": ["JP-beauty-sell-1"]}
    result = preflight.check(store, "ecommerce", "JP", "beauty", COPY, draft, known_evidence=["JP-beauty-sell-1"])
    claims = item(result, "claims")
    assert claims["status"] == "fail" and {f["find"] for f in claims["fixes"]} == {"No.1", "whitening"} and {f["action"] for f in claims["fixes"]} == {"remove"}
    assert {r["state"] for r in claims["rows"]} == {"kept", "removed"} and "临床验证" in " ".join(r["text"] for r in claims["rows"] if r["state"] == "removed")  # 美白 counts as kept: "whitening" is the same claim in English
    numbers = item(result, "numbers")
    assert numbers["status"] == "warn" and not any(r.get("state") == "extra" for r in numbers["rows"])  # "No.1" is a ranking, not a quantity: it is not counted as a number


def test_chinese_characters_in_a_german_draft_and_the_kanji_carried_from_the_copy(store):
    draft = {"title": "Gesichtsserum 销量第一", "bullets": ["leicht zu tragen [DE-wireless-sell-1]"], "description": "d", "cites": []}
    result = preflight.check(store, "ecommerce", "DE", "wireless", "全网最强音质耳机，戴着稳", draft, known_evidence=[])
    language = item(result, "language")
    assert language["status"] == "fail" and {f["find"] for f in language["fixes"]} == {"销量第一"}
    assert item(result, "citations")["status"] == "fail" and "不存在" in item(result, "citations")["detail"]  # DE-wireless-sell-1 is not in what this run established


def test_without_a_draft_the_users_own_copy_is_checked_and_says_so(store):
    result = preflight.check(store, "ecommerce", "JP", "beauty", COPY, None)
    assert result["target"] == "source" and item(result, "claims")["status"] == "fail" and "稿子里还有" not in item(result, "claims")["detail"]
    assert all(i["id"] != "limits" for i in result["items"]) and item(result, "numbers")["status"] == "pass"


def test_inquiry_requirements_the_reply_does_not_name(store):
    reply = {"subject": "Re: Air fryer inquiry", "greeting": "Dear Sir", "body": ["Thank you for your inquiry. We can quote FOB Shenzhen for 1,000 pcs [INQ-R1] [INQ-R2].", "Lead time to be confirmed."], "cites": []}
    result = preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠，质量第一", reply, inquiry=INQUIRY)
    inquiry = item(result, "inquiry")
    assert inquiry["status"] == "fail" and {r["text"] for r in inquiry["rows"] if r["state"] == "open"} == {"认证 CE", "认证 GS"}
    assert all(f["note"].startswith("写明 认证") for f in inquiry["fixes"] if f["note"].startswith("写明"))
    reply["body"].append("Our air fryers hold CE and GS certification.")
    after = item(preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠，质量第一", reply, inquiry=INQUIRY), "inquiry")
    assert all(r["state"] != "open" for r in after["rows"]) and "付款方式" in after["detail"]  # the named ones are in; by the lexicon, payment is not talked about yet
    reply["body"].append("Payment terms to be confirmed.")
    once = item(preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠，质量第一", reply, inquiry=INQUIRY), "inquiry")
    assert once["status"] == "warn" and once["title"] == "询盘要素和该问清的事"  # since 2026-12-02: the inquiry leaves things out that the reply has to ask
    unasked = [r for r in once["rows"] if r["state"] == "unasked"]
    assert [r["evidence"] for r in unasked] == ["INQ-Q1", "INQ-Q2", "INQ-Q3", "INQ-Q4", "INQ-Q5"] and unasked[0]["text"] == "问一句：用途和市场"
    assert any(f["note"].startswith("在正文里问一句：Could you share the end use") for f in once["fixes"])
    assert not any(r["state"] == "unasked" and "目的" in r["text"] for r in once["rows"])  # FOB Shenzhen was named: no destination to ask
    reply["body"].append("Could you share the end use and your market? Which model do you need? When do you need the goods? Is neutral packaging fine? Do you have a target price?")
    done = item(preflight.check(store, "foreign_trade", "DE", "appliance", "价格优惠，质量第一", reply, inquiry=INQUIRY), "inquiry")
    assert done["status"] == "pass" and "询盘里没有说明的 5 件事，稿子里问到了 5 件" in done["detail"]
    notes = item(result, "limits")["rows"][0]["notes"]
    assert notes[0] == "主题 21/60 字符" and any("词" in note for note in notes)  # the subject against the common limit, the body in words


def test_the_inquiry_check_grades_what_is_on_the_page():
    from app.inquiry import check_inquiry

    elements = load_scenarios()["foreign_trade"].raw["quote_elements"]
    thin = check_inquiry(INQUIRY, elements)
    assert thin["grade"] == "B" and thin["kind"] == "price_check" and thin["name"] is None
    assert thin["grade_reason"] == "有数量；没有规格；没有用途；没有需要的日期；没有公司信息"
    assert [q["id"] for q in thin["missing"]] == ["INQ-Q1", "INQ-Q2", "INQ-Q3", "INQ-Q4", "INQ-Q5"] and thin["missing"][0]["label"] == "用途和市场"
    assert {e["key"]: e["found"] for e in thin["elements"]}["destination"] is False and not any(e["key"] == "destination" for e in thin["elements"] if e["to_ask"])
    rich = check_inquiry("Hi, I am John Smith of Home Living GmbH (www.homeliving.de). We sell kitchen appliances to German retail chains. Please quote 5,000 pcs of model AF-200, 1500W, 5.5L, needed by mid-March. GS and CE required. 30% deposit, balance against B/L.\n\nBest regards,\nJohn Smith\nHome Living GmbH", elements)
    assert rich["grade"] == "A" and rich["kind"] == "specific" and rich["name"] == "John Smith" and rich["company"] == "Home Living GmbH"
    assert [q["label"] for q in rich["missing"]] == ["目的地和目的港", "包装和贴牌", "目标价"]  # everything but where it goes, the packaging and the budget
    vague = check_inquiry("Dear Sir, we are interested in your products. Please send us your best price and catalog.", elements)
    assert vague["grade"] == "C" and vague["kind"] == "vague" and len(vague["missing"]) >= 8
    exploring = check_inquiry("Could you tell me what certifications are needed to export LED panels to Germany, and whether you can do OEM with our design?", elements)
    assert exploring["kind"] == "exploring" and exploring["company"] is None  # "export" is a verb here, not a company
    assert check_inquiry(INQUIRY, None) is None and check_inquiry("  ", elements) is None


def test_wording_notes_on_a_post_written_for_hong_kong_customers(store):
    store.notes_for = lambda scenario_id: ClaimRuleEngine(list(store.scenarios[scenario_id].raw.get("copy_notes") or ()), caveat="经验提示")
    post = {"title": "深圳牙科推廣", "bullets": ["可微信预约，支持医保 [NOTE-mainland_booking]", "結賬時出示，視頻介紹"], "body": "掃碼領券", "hashtags": ["#深圳"], "cites": []}
    result = preflight.check(store, "gba_life", "HK", "dental", "进口种植牙 2980 元一颗，微信预约，医保", post)
    wording = item(result, "wording")
    assert wording["status"] == "warn" and {r["text"] for r in wording["rows"]} >= {"「微信预约」内地预约渠道", "「医保」内地医保", "「結賬」", "「視頻」"}
    assert {f["find"]: f["replace"] for f in wording["fixes"]}.items() >= {"結賬": "埋單", "視頻": "影片", "医保": ""}.items()
    assert {f["find"]: f["action"] for f in wording["fixes"]}.items() >= {"視頻": "replace", "医保": "manual"}.items()  # a local saying can be swapped in; a note is for a person to act on
    assert item(result, "numbers")["rows"][0]["found"] is False  # 2980 is in the source, the post dropped it: worth a look, not an error
    assert {r["name"] for r in item(result, "limits")["rows"]} == {"小红书", "Instagram"} and item(result, "citations")["status"] == "warn"


def test_a_simplified_character_in_a_traditional_post_is_pointed_out_with_its_traditional_form(store):
    post = {"title": "深圳牙科推廣", "bullets": ["开业优惠"], "body": "掃碼領券", "hashtags": []}
    language = item(preflight.check(store, "gba_life", "HK", "dental", "开业优惠，扫码领券", post), "language")
    fixes = {f["find"]: (f["action"], f["replace"]) for f in language["fixes"]}
    assert language["status"] == "fail" and fixes == {"开": ("replace", "開"), "业": ("replace", "業"), "优": ("replace", "優")}  # 惠 is the same in both scripts; since v1 the table supplies the form


def test_a_copy_that_only_changed_language_is_not_asked_for_citations(store):
    post = {"title": "新開業全場5折", "bullets": ["掃碼領券"], "body": "掃碼領券", "hashtags": ["#新開業"]}
    result = preflight.check(store, "gba_life", "MO", "retail", "新开业全场 5 折，扫码领券", post, unsupported=True)
    assert all(i["id"] != "citations" for i in result["items"]) and result["summary"]["fail"] == 0 and result["summary"]["warn"] == 1  # the one note is Instagram wanting more hashtags
    assert item(preflight.check(store, "gba_life", "MO", "retail", "新开业全场 5 折，扫码领券", post), "citations")["status"] == "warn"  # a draft with evidence behind it is


needs_build = pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")


@needs_build
def test_preflight_endpoint():
    client = TestClient(app)
    body = {"scenario": "ecommerce", "market": "JP", "category": "beauty", "source_text": COPY, "draft": JP_DRAFT, "known_evidence": ["JP-beauty-sell-1"]}
    response = client.post("/api/preflight", json=body)
    assert response.status_code == 200 and response.json()["summary"]["fail"] == 0
    assert client.post("/api/preflight", json={**body, "scenario": "nope"}).status_code == 422
