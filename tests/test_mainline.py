"""Two gaps in the main run, closed on 2026-12-01.

1. Product facts reach the first draft. What the person says about this one product (what it is, has and has not)
   used to be read only by the rewrite; now the one-sentence task, the planner, the copy step, the report and the
   checklist all carry it, so the first draft cannot borrow another product's details from the category's reviews.
2. A run whose receiver side could not be built still hands over a draft. With a model configured, the copy step
   falls back by itself to language-only localization (every sentence pointed back at the source and checked),
   instead of leaving the result page empty until someone presses a button. It is labelled as not supported by
   evidence about the receiver, in the step, in the report and on the page.
"""
from __future__ import annotations

import json

import pytest

from app import content, preflight, revise
from app.agent import composer
from app.agent.planner import deterministic_plan, parse_task
from app.config import VOICE_PATH
from app.llm import LLMError
from test_content import COPY
from test_preflight import JP_DRAFT, Store, item
from test_scenarios import GBA_TASK, DraftLLM, make  # noqa: F401 - make is a fixture
from test_scenarios import FakeLLM as PlannerLLM


# ---------------------------------------------------------------- 1. product facts
def test_the_task_sentence_carries_product_facts_without_eating_the_question():
    task = parse_task({"task": "我在日本亚马逊卖美妆，文案「烟酰胺精华 30ml，香氛怡人」，产品事实：是精华不是面膜，没有小样，日本站物流要注意什么？"})
    assert task["product_facts"] == "是精华不是面膜，没有小样" and task["readings"]["product_facts"] == "从文本识别"
    assert task["product_text"] == "烟酰胺精华 30ml，香氛怡人" and task["question"].startswith("日本站物流要注意什么")
    explicit = parse_task({"task": "我在德国卖耳机，文案「蓝牙耳机 续航 30 小时」", "product_facts": "头戴式，没有卡片夹层"})
    assert explicit["product_facts"] == "头戴式，没有卡片夹层" and explicit["readings"]["product_facts"] == "字段"
    none = parse_task({"task": "我在日本卖美妆，文案「烟酰胺精华 30ml」"})
    assert none["product_facts"] is None and none["readings"]["product_facts"] == "未提供"


def test_the_plan_hands_the_facts_to_the_copy_step():
    task = parse_task({"task": "我在日本卖美妆，文案「烟酰胺精华 30ml，香氛怡人」", "product_facts": "没有小样"})
    step = next(s for s in deterministic_plan(task) if s["tool"] == "localize_copy")
    assert step["args"]["product_facts"] == "没有小样" and "产品事实" in step["why"]
    plain = next(s for s in deterministic_plan(parse_task({"task": "我在日本卖美妆，文案「烟酰胺精华 30ml」"})) if s["tool"] == "localize_copy")
    assert "product_facts" not in plain["args"]


def test_the_first_draft_is_written_with_the_facts_and_their_rule(monkeypatch):
    fake = DraftLLM(JP_DRAFT)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(Store(), "JP", "beauty", COPY, facts="是精华，不是面膜；没有小样")
    assert "【产品事实（用户提供的，只说这一件商品）】\n是精华，不是面膜；没有小样" in fake.user and "【产品事实的用法】" in fake.user
    assert result["product_facts"] == "是精华，不是面膜；没有小样" and result["template"]["product_facts"] == result["product_facts"]
    content.generate(Store(), "JP", "beauty", COPY)
    assert "【产品事实" not in fake.user  # nothing given, nothing said


def test_numbers_from_the_facts_are_not_reported_as_invented():
    draft = {**JP_DRAFT, "title": "やさしい美容液 [JP-beauty-sell-1]", "description": "続く時間は 40 時間"}
    without = item(preflight.check(Store(), "ecommerce", "JP", "beauty", "烟酰胺精华，香氛怡人", draft), "numbers")
    assert "原文以外的数字：40" in without["detail"] and without["status"] == "warn"
    given = item(preflight.check(Store(), "ecommerce", "JP", "beauty", "烟酰胺精华，香氛怡人", draft, facts="续航 40 小时"), "numbers")
    assert "原文以外" not in given["detail"] and given["status"] == "pass"


@pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
def test_facts_travel_through_the_run_to_the_report(make):
    agent, _ = make()
    final = agent.run_to_end({"task": "我在日本亚马逊卖美妆，文案「烟酰胺精华 30ml，香氛怡人，含 5% 烟酰胺」", "product_facts": "含 5% 烟酰胺，没有小样"})
    assert final["task"]["product_facts"] == "含 5% 烟酰胺，没有小样"
    assert final["views"]["content"]["product_facts"] == "含 5% 烟酰胺，没有小样"
    copy = next(s for s in final["report"]["sections"] if s["id"] == "copy")
    assert any(p["text"].startswith("产品事实（用户提供）") for p in copy["paragraphs"])
    assert final["validation"]["ok"], final["validation"]  # the person's own 5% is not an unknown percentage


# ---------------------------------------------------------------- 2. language-only fallback inside the run
GBA_PAIRS = {"title": [{"from": "进口种植牙 2980 元一颗", "to": "進口種植牙 2980 元一粒"}],
             "bullets": [{"from": "进口种植牙 2980 元一颗", "to": "進口種植牙 2980 元一粒"}, {"from": "院长亲诊", "to": "院長親自睇症"}],
             "body": [{"from": "进口种植牙 2980 元一颗", "to": "進口種植牙 2980 元一粒，"}, {"from": "院长亲诊", "to": "院長親自睇症，"}, {"from": "微信预约", "to": "可用 WhatsApp 預約。"}],
             "hashtags": ["#香港牙科"]}


class SplitLLM:
    """The copy writer fails (bad JSON), the localization editor answers with aligned pairs."""

    configured = True

    def __init__(self, pairs):
        self.pairs, self.systems = pairs, []

    def chat_json(self, system, user, **_):
        self.systems.append(system)
        if "本地化编辑" in system:
            return json.loads(json.dumps(self.pairs))
        raise LLMError("not json")


def test_a_run_without_a_receiver_side_falls_back_to_localization_by_itself(make, monkeypatch):
    fake = SplitLLM(GBA_PAIRS)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    monkeypatch.setattr(revise, "LLMClient", lambda settings: fake)
    agent, _ = make(llm=PlannerLLM({}))  # a configured model; the planner stops at once and the guardrail runs the required steps
    events = list(agent.run({"task": GBA_TASK}))
    final = events[-1]
    step = next(e for e in events if e["type"] == "tool_end" and e["tool"] == "localize_copy")
    assert step["status"] == "degraded" and "只做了语言和用语本地化" in step["note"] and "逐句对回原文" in step["summary"]
    localized = final["views"]["content"]["localized"]
    assert localized["ok"] and localized["unsupported"] and localized["draft"]["title"] == "進口種植牙 2980 元一粒"
    assert any("本地化编辑" in s for s in fake.systems)
    step_evidence = next(e for e in final["evidence"] if e["id"] == "STEP-localize_copy")
    assert "只做语言和用语本地化" in step_evidence["text"]  # what the report writer is shown, and may cite
    assert final["validation"]["ok"], final["validation"]
    report = composer.deterministic_report(final["task"], final["views"], [])  # and the template report says it in words
    copy = next(s for s in report["sections"] if s["id"] == "copy")
    assert any("只做了语言和用语本地化" in p["text"] and "没有收信方的证据支撑" in p["text"] for p in copy["paragraphs"])


def test_no_fallback_without_a_model(make):
    agent, _ = make()  # no model anywhere: the strategy brief, as before, and no localization attempted
    final = agent.run_to_end({"task": GBA_TASK})
    assert "localized" not in final["views"]["content"]


@pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
def test_no_fallback_when_the_card_exists(make, monkeypatch):
    fake = SplitLLM(GBA_PAIRS)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    monkeypatch.setattr(revise, "LLMClient", lambda settings: fake)
    agent, _ = make(llm=PlannerLLM({}))
    review_market = agent.run_to_end({"task": "我在日本亚马逊卖美妆，文案「烟酰胺精华 30ml，香氛怡人」"})
    assert "localized" not in review_market["views"]["content"]  # a card was built: a failed draft stays a failed draft, not a translation
    assert not any("本地化编辑" in s for s in fake.systems)
