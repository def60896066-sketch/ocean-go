"""Rewriting on request: the model gets the run's own evidence and the same validator, so a rewrite cannot cite
something the run never established; excluded evidence stays out. Language-only localization adds nothing and
marks every sentence. Nothing here runs without a configured model, and the page is told so in words."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import revise
from app.main import app
from test_content import COPY, FakeLLM
from test_preflight import Store

GOOD = {"title": "香りの良い美容液 [JP-beauty-sell-1]", "bullets": ["香りが良い [JP-beauty-sell-1]", "使いやすい [JP-beauty-sell-1]"], "description": "説明", "cites": ["JP-beauty-sell-1"]}


class LLM(FakeLLM):
    """FakeLLM, and it also keeps the system prompts."""

    def __init__(self, reply=None, fail=None):
        super().__init__(reply, fail)
        self.systems: list[str] = []

    def chat_json(self, system, user, temperature=0.2, max_tokens=2000):
        self.systems.append(system)
        return super().chat_json(system, user, temperature, max_tokens)


@pytest.fixture
def store() -> Store:
    return Store()


def test_revise_gives_the_model_the_run_s_context_and_the_person_s_words(store):
    fake = LLM(reply=GOOD)
    result = revise.revise(store, "JP", "beauty", COPY, GOOD, instruction="把香味放到第一条", facts="是精华，不是面膜；没有小样", exclude=["JP-beauty-pain-1"], llm=fake)
    assert result["ok"] is True and fake.calls == 1 and result["draft"] == GOOD and result["excluded"] == ["JP-beauty-pain-1"]
    prompt = fake.prompts[0]
    assert "【当前稿子】" in prompt and "把香味放到第一条" in prompt and "是精华，不是面膜" in prompt and "【不适用的证据（不要再引用）】JP-beauty-pain-1" in prompt
    assert "JP-beauty-sell-1" in prompt and "JP-beauty-pain-1" not in prompt.split("【证据】")[1]  # the evidence block no longer carries what was excluded
    assert "这次不是从头写" in fake.systems[0]


def test_a_rewrite_that_uses_excluded_evidence_is_rewritten_once(store):
    bad = {"title": "香り [JP-beauty-pain-1]", "bullets": ["遅い [JP-beauty-pain-1]"], "description": "d", "cites": ["JP-beauty-pain-1"]}
    fake = LLM(reply=[bad, GOOD])
    result = revise.revise(store, "JP", "beauty", COPY, GOOD, instruction="改一下", exclude=["JP-beauty-pain-1"], llm=fake)
    assert fake.calls == 2 and result["ok"] is True and result["validation"]["attempts"] == 2 and "不适用的证据" in fake.prompts[1]
    twice = LLM(reply=[bad, bad])
    result = revise.revise(store, "JP", "beauty", COPY, GOOD, instruction="改一下", exclude=["JP-beauty-pain-1"], llm=twice)
    assert result["ok"] is False and result["draft"] is None and twice.calls == 2


def test_revise_refuses_without_a_reason_without_a_model_or_without_evidence(store):
    good = LLM(reply=GOOD)
    assert "写一句意见" in revise.revise(store, "JP", "beauty", COPY, GOOD, llm=good)["error"] and good.calls == 0
    missing = LLM(reply=GOOD)
    missing.configured = False
    assert "未配置" in revise.revise(store, "JP", "beauty", COPY, GOOD, instruction="改", llm=missing)["error"]
    empty = Store()
    empty.insight_doc = {**empty.insight_doc, "pain_points": [], "selling_points": [], "mismatch": {**empty.insight_doc["mismatch"], "only_overseas": [], "only_domestic": []}}
    plain = "精华 30ml"  # no rule hit, no cluster: nothing citable
    assert "没有建立任何可引用的证据" in revise.revise(empty, "JP", "beauty", plain, GOOD, instruction="改", llm=good)["error"]
    failing = LLM(fail="LLM http 500: boom")
    assert revise.revise(store, "JP", "beauty", COPY, GOOD, instruction="改", llm=failing)["ok"] is False


def test_the_strategy_loses_what_rested_on_excluded_evidence():
    strategy = {"aspects_in_copy": ["scent"], "lead_with": [{"label_zh": "气味", "evidence": ["JP-beauty-sell-1"]}, {"label_zh": "物流", "evidence": ["JP-beauty-sell-3"]}],
                "add_points": [{"label_zh": "香味", "evidence": ["MM-only_overseas-scent"]}], "address_pain_points": [{"insight_id": "JP-beauty-pain-1", "label": "x"}]}
    kept = revise._without(strategy, {"JP-beauty-sell-3", "JP-beauty-pain-1"})
    assert [i["label_zh"] for i in kept["lead_with"]] == ["气味"] and kept["add_points"] == strategy["add_points"] and kept["address_pain_points"] == []
    assert strategy["lead_with"][1]["label_zh"] == "物流"  # the original is left alone


POST = {"title": [{"from": "新开业全场 5 折，扫码领券", "to": "新開業全場5折，掃碼領券"}],
        "bullets": [{"from": "新开业全场 5 折", "to": "新開業全場5折"}, {"from": "扫码领券", "to": "掃碼領券，結賬時出示"}],
        "body": [{"from": "新开业全场 5 折，扫码领券", "to": "新開業全場5折，掃碼領券。"}], "hashtags": ["#澳門購物"]}
COPY_MO = "新开业全场 5 折，扫码领券"


def test_alignment_is_checked_against_the_source_not_taken_from_the_model():
    clean, alignment, added, omitted = revise._align({**POST, "bullets": [*POST["bullets"], {"from": "澳門顧客專享", "to": "澳門顧客專享"}, "憑券再享禮品"]}, COPY_MO, {"bullets"})
    assert clean["title"] == "新開業全場5折，掃碼領券" and clean["bullets"][:2] == ["新開業全場5折", "掃碼領券，結賬時出示"]  # the copy in the artifact's own shape, without the pointers
    assert [pair["mark"] for pair in alignment["bullets"]] == ["kept", "kept", "added", "added"] and len(added) == 2
    assert omitted == []  # both clauses of the source are pointed at
    _, _, added, omitted = revise._align({"title": [{"from": "扫码领券", "to": "掃碼領券"}], "body": []}, COPY_MO + "，送完即止")
    assert omitted == ["新开业全场 5 折", "送完即止"] and added == []  # what nobody pointed at is listed, not lost
    _, alignment, added, omitted = revise._align({"title": [{"from": "新开业全场 5 折 [JP-beauty-sell-1]", "to": "新開業全場5折"}]}, "新开业全场 5 折")
    assert alignment["title"][0]["mark"] == "kept" and added == [] and omitted == []  # a pointer may carry a citation bracket; spaces never matter


def test_localize_changes_language_and_sayings_and_points_every_sentence_back(store):
    fake = LLM(reply=POST)
    result = revise.localize(store, "MO", "retail", COPY_MO, "gba_life", llm=fake)
    assert result["ok"] is True and result["unsupported"] is True and result["added"] == 0 and result["omitted"] == []
    assert result["draft"] == {"title": "新開業全場5折，掃碼領券", "bullets": ["新開業全場5折", "掃碼領券，結賬時出示"], "body": "新開業全場5折，掃碼領券。", "hashtags": ["#澳門購物"]}
    assert result["alignment"]["bullets"][1]["from"] == "扫码领券" and result["validation"]["attempts"] == 1
    assert "不增加原文没有的事实" in fake.systems[0] and '"from"' in fake.systems[0]  # the rules of the tool and the aligned shape go in the system prompt
    assert "扫码领券" in fake.prompts[0] and "埋單" in fake.prompts[0] and "照抄原文" in fake.prompts[0]  # and the copy and the local sayings in the user prompt


def test_an_addition_is_shown_and_marked_rather_than_dropped(store):
    reply = {**POST, "bullets": [*POST["bullets"], {"from": "澳門顧客專享", "to": "澳門顧客專享"}]}
    result = revise.localize(store, "MO", "retail", COPY_MO, "gba_life", llm=LLM(reply=reply))
    assert result["ok"] is True and result["added"] == 1 and result["alignment"]["bullets"][-1] == {"from": "澳門顧客專享", "to": "澳門顧客專享", "mark": "added"}
    assert result["draft"]["bullets"][-1] == "澳門顧客專享"  # the person decides, with the original next to it


@pytest.mark.parametrize("reply, problem", [
    ({**POST, "bullets": [{"from": "扫码领券", "to": "限量 100 份"}]}, "原文没有的数字"),              # a number nobody gave
    ({**POST, "body": [{"from": "扫码领券", "to": "保證全場第一"}]}, "原文没有的宣称"),                 # an absolute claim brought in; the shared rules only have simplified and English spellings, so "第一" is what they catch
    ({**POST, "body": [{"from": "扫码领券", "to": "欢迎莅临选购"}]}, "简体字"),                        # not Traditional
    ({key: ([{"from": "别的商城", "to": "別的商場"}] if key != "hashtags" else value) for key, value in POST.items()}, "没有一句能对回原文"),  # nothing points at the source
    ({"title": [{"from": "新开业全场 5 折", "to": "新開業全場5折"}]}, "缺少字段"),
])
def test_localize_output_that_adds_or_forgets_is_rejected_after_one_retry(store, reply, problem):
    fake = LLM(reply=reply)
    result = revise.localize(store, "MO", "retail", COPY_MO, "gba_life", llm=fake)
    assert result["ok"] is False and result["draft"] is None and fake.calls == 2 and any(problem in p for p in result["validation"]["problems"])
    assert "上一版没有通过检查" in fake.prompts[1] and problem in fake.prompts[1]


def test_localize_refuses_without_a_model_and_survives_a_transport_failure(store):
    missing = LLM(reply=POST)
    missing.configured = False
    assert "未配置" in revise.localize(store, "MO", "retail", COPY_MO, "gba_life", llm=missing)["error"]
    result = revise.localize(store, "MO", "retail", COPY_MO, "gba_life", llm=LLM(fail="LLM http 500: boom"))
    assert result["ok"] is False and "模型调用失败" in result["error"]


def test_the_endpoints_say_so_when_no_model_is_configured():
    client = TestClient(app)
    assert client.post("/api/copy/revise", json={"market": "JP", "category": "beauty", "product_text": COPY, "draft": GOOD, "instruction": "改"}).json()["ok"] is False
    assert client.post("/api/copy/localize", json={"market": "MO", "category": "retail", "product_text": COPY_MO, "scenario": "gba_life"}).json()["ok"] is False
    assert client.post("/api/copy/revise", json={"market": "JP", "category": "beauty", "product_text": "", "draft": GOOD}).status_code == 422
