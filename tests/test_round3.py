"""Round 3 (2026-12-04 evening): which market first, landed cost, a draft for an open market, follow-ups read by a
model. No network and no credentials: Zhihu and the LLM are fake transports or absent."""
from __future__ import annotations

import json

from app.agent.evidence import EvidenceLedger
from app.agent.followup import FollowUp, interpret, rerun_payload, suggest
from app.agent.planner import deterministic_plan, parse_task
from app.agent.tools import RunContext, run_tool
from app.agent.tools_open import _tag_aspects
from app.config import Settings
from app.landed_cost import estimate, read_numbers
from app.llm import LLMClient
from app.open_world import find_prices
from app.scenario import load_scenarios
from app.zhihu import FileCache

from tests.test_open_world import OpenZhihu, make  # noqa: F401 - the fixture is used by name

SCENARIOS = load_scenarios()
SHOP = SCENARIOS["ecommerce"]
COMPARE_TASK = "蓝牙耳机出海，日本、韩国、美国先做哪个？成本 60 元，重 0.2kg"


class FakeLLM:
    """An OpenAI-compatible endpoint that answers from a list of canned JSON replies, in order."""

    def __init__(self, replies: list[dict]):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def __call__(self, method, url, headers, params, body, timeout):
        self.prompts.append(body["messages"][-1]["content"])
        reply = self.replies.pop(0) if self.replies else {}
        return 200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(reply, ensure_ascii=False)}}]}


def fake_llm(tmp_path, replies) -> LLMClient:
    settings = Settings(llm_base_url="https://llm.invalid/v1", llm_api_key="k", llm_model="fake")
    return LLMClient(settings, FileCache(tmp_path / "llm-cache"), transport=FakeLLM(replies))


# ---------------------------------------------------------------- landed cost
def test_numbers_are_read_from_the_sentence():
    assert read_numbers("成本 60 元，重 0.2kg") == {"unit_cost": 60.0, "weight_kg": 0.2}
    assert read_numbers("进价 35 块，毛重 300g，售价 2,980 日元") == {"unit_cost": 35.0, "weight_kg": 0.3, "sell_price": {"value": 2980.0, "currency": "JPY"}}
    assert read_numbers("如果卖 25 万韩元能赚多少")["sell_price"] == {"value": 250000.0, "currency": "KRW"}
    assert read_numbers("成本改成 30 元")["unit_cost"] == 30.0


def test_margin_range_and_break_even():
    result = estimate("JP", 60, 0.2, 2980, ["electronics"])
    low, high = result["margin_rate_range"]
    assert low < high and 0 < high < 1
    # the break-even price really breaks even: the optimistic case at its own break-even price has no margin left
    best = estimate("JP", 60, 0.2, min(result["break_even_local"]), ["electronics"])
    assert abs(best["optimistic"]["margin"]) < 0.01
    assert estimate("US", 60, 0.2, 30, [])["price_includes_tax"] is False
    assert estimate("XX", 60, 0.2, 30, []) is None
    assert estimate("KR", 60, None, None, [])["weight_assumed"] is True


def test_fees_and_fines_are_not_prices():
    assert find_prices("在日本站开店,月费4900日元,约合45美元", "JPY", True) == []
    assert find_prices("无证运用为一年以下惩役或 100 万日元以下罚款", "JPY", True) == []
    assert [row["value"] for row in find_prices("日本含税价41800日元,折合1763元", "JPY", True)] == [41800.0]


def test_landed_cost_tool_without_and_with_a_cost(make):
    agent, store = make()
    task = parse_task({"task": "在日本卖蓝牙耳机"})
    ctx = RunContext(store, EvidenceLedger(), None, task, scenario=SHOP)
    result, _ = run_tool(ctx, "landed_cost", {})
    assert result.status == "degraded" and "COST-JP" in result.evidence and "没有单件成本" in result.summary
    result, _ = run_tool(ctx, "landed_cost", {"unit_cost": 60, "weight_kg": 0.2, "price": 2980})
    assert result.status == "ok" and "毛利率" in result.summary
    assert not ctx.ledger.unknown_percentages(result.summary)


# ---------------------------------------------------------------- which market first
def test_a_choice_between_markets_is_recognised():
    task = parse_task({"task": COMPARE_TASK})
    assert task["research_goal"] == "market_select" and task["candidate_markets"] == ["JP", "KR", "US"]
    assert task["product_name"] == "蓝牙耳机" and task["cost_inputs"] == {"unit_cost": 60.0, "weight_kg": 0.2}
    assert [step["tool"] for step in deterministic_plan(task)] == ["market_compare", "ask_veterans"]
    assert parse_task({"task": "在日本卖蓝牙耳机，物流要注意什么"})["research_goal"] is None  # one market is not a choice
    assert parse_task({"task": "x", "markets": ["JP", "DE"], "category": "beauty"})["candidate_markets"] == ["JP", "DE"]
    assert parse_task({"task": "x", "markets": ["JP"], "research_goal": "market_select"})["research_goal"] is None


def test_compare_without_keys_says_what_it_could_not_check(make):
    agent, _ = make()
    final = agent.run_to_end({"task": COMPARE_TASK}, use_llm=False)
    compare = final["views"]["compare"]
    assert final["validation"]["ok"] and {row["market"] for row in compare["rows"]} == {"JP", "KR", "US"}
    assert all(row["scores"]["buzz"] is None for row in compare["rows"])  # not searched: not scored, not zero
    assert compare["decided"] is False and "排不出先后" in final["report"]["sections"][0]["paragraphs"][0]["text"]
    assert final["views"]["research"]["goal"] == "market_select"


def test_compare_with_zhihu_scores_and_cites(make):
    agent, _ = make(OpenZhihu())
    final = agent.run_to_end({"task": "宠物烘干箱出海，韩国和日本先做哪个？"}, use_llm=False)
    compare = final["views"]["compare"]
    ids = {item["id"] for item in final["evidence"]}
    assert final["validation"]["ok"]
    for row in compare["rows"]:
        assert f"MKT-{row['market']}" in ids
        assert all(value is None or 0 <= value <= 100 for value in row["scores"].values())
        assert all(cite in ids for cite in row["evidence"].values() if cite)
    kr = next(row for row in compare["rows"] if row["market"] == "KR")
    assert kr["pages"] >= 3 and kr["local_pages"] >= 1
    # the veterans are asked about the leading market once the comparison is in
    assert any(event["tool"] == "ask_veterans" for event in final["views"]["reflections"]) or compare["leader"]


# ---------------------------------------------------------------- open-market draft
def test_open_draft_outline_without_a_model(make):
    agent, _ = make()
    final = agent.run_to_end({"task": "在韩国卖宠物烘干箱，文案「宠物烘干箱 静音 自动控温 50L」，产品事实：噪音 40dB"}, use_llm=False)
    draft = final["views"]["open_draft"]
    assert draft["mode"] == "outline" and any(row["text"] == "噪音 40dB" for row in draft["facts"])
    assert final["validation"]["ok"]


def test_open_draft_marks_lines_it_cannot_support(make, tmp_path):
    _, store = make()
    task = parse_task({"task": "在韩国卖宠物烘干箱，文案「宠物烘干箱 静音 自动控温 50L」，产品事实：噪音 40dB"})
    reply = {"title": {"text": "반려동물 드라이룸 50L 저소음", "zh": "宠物烘干箱 50L 低噪音", "cites": ["FACT-1"]},
             "bullets": [{"text": "40dB 저소음 설계", "zh": "40dB 低噪音", "cites": ["FACT-2"]},
                         {"text": "10분 만에 건조 완료", "zh": "10 分钟烘干", "cites": ["FACT-1"]},       # 10 is not in the facts
                         {"text": "가장 조용한 드라이룸", "zh": "最安静的烘干箱", "cites": ["WEB-nope"]},  # unknown id
                         {"text": "Quiet and safe", "zh": "安静安全", "cites": ["FACT-1"]}]}               # not Korean
    llm = fake_llm(tmp_path, [reply, reply])
    ctx = RunContext(store, EvidenceLedger(), llm, task, scenario=SHOP)
    result, _ = run_tool(ctx, "open_draft", {})
    lines = result.data["lines"]
    assert [line["status"] for line in lines] == ["ok", "ok", "check", "check", "check"]
    assert "数字在产品事实里找不到" in lines[2]["problems"][0] and lines[2]["masked"]
    assert any("引用对不上" in p for p in lines[3]["problems"]) and "不是目标语言" in lines[4]["problems"]
    assert result.status == "degraded"


# ---------------------------------------------------------------- aspects read by a model
def test_aspect_tags_need_a_verbatim_quote(tmp_path):
    pages = [{"id": "WEB-1", "language": "ko", "title": "후기", "text": "소음이 작고 배송도 빨랐어요"},
             {"id": "WEB-2", "language": "th", "title": "รีวิว", "text": "ราคาถูกมาก"}]
    reply = {"pages": [{"id": "WEB-1", "tags": [{"aspect": "shipping_delivery", "quote": "배송도 빨랐어요"}, {"aspect": "price", "quote": "싸요"}]},
                       {"id": "WEB-2", "tags": [{"aspect": "made_up", "quote": "ราคาถูกมาก"}]}, {"id": "WEB-9", "tags": []}]}
    tags = _tag_aspects(fake_llm(tmp_path, [reply]), pages, {"shipping_delivery": "物流到货", "price": "价格性价比"})
    assert tags == {"WEB-1": [{"aspect": "shipping_delivery", "quote": "배송도 빨랐어요"}]}


# ---------------------------------------------------------------- follow-ups
def test_follow_up_rules_compare_and_cost():
    trace = {"run_id": "r1", "task": parse_task({"task": "在日本卖美妆，物流要注意什么"}), "views": {}}
    reading = interpret("日本和韩国比，先做哪个？", trace, SHOP)
    assert reading["intent"] == "compare" and reading["change"]["markets"] == ["JP", "KR"] and reading["by"] == "rules"
    payload = rerun_payload(trace, reading["change"])
    assert parse_task(payload)["candidate_markets"] == ["JP", "KR"]
    assert interpret("卖 2980 日元能赚多少", trace, SHOP)["tools"] == ["price_scan", "landed_cost", "ask_veterans"]
    chosen = {"run_id": "r2", "task": parse_task({"task": COMPARE_TASK}), "views": {}}
    assert interpret("那英国呢", chosen, SHOP)["change"]["markets"] == ["JP", "KR", "US", "GB"]
    deeper = interpret("深入看看韩国市场", chosen, SHOP)
    assert deeper["intent"] == "rerun" and rerun_payload(chosen, deeper["change"])["market"] == "KR"
    assert "markets" not in rerun_payload(chosen, deeper["change"])
    asked = interpret("韩国能赚多少？", chosen, SHOP)
    assert asked["intent"] == "ask" and asked["market"] == "KR"
    chips = suggest({"task": chosen["task"], "views": {"compare": {"rows": [{}], "leader": "US"}}}, SHOP)
    assert chips[0]["label"] == "深入美国" and len(chips) == 4


def test_follow_up_read_by_a_model_is_checked(tmp_path):
    trace = {"run_id": "r1", "task": parse_task({"task": "在韩国卖宠物烘干箱"}), "views": {}}
    good = fake_llm(tmp_path / "a", [{"intent": "rerun", "product": "猫砂盆", "reason": "换商品"}])
    reading = interpret("换成猫砂盆试试", trace, SHOP, llm=good)
    assert reading == {"intent": "rerun", "change": {"category": "猫砂盆"}, "reason": "换商品", "by": "llm"}
    payload = rerun_payload(trace, reading["change"])
    assert "宠物烘干箱" not in payload["task"] and "猫砂盆" in payload["task"]
    bad = fake_llm(tmp_path / "b", [{"intent": "compare", "markets": ["KR", "ZZ"]}])
    reading = interpret("和别的比比", trace, SHOP, llm=bad)
    assert reading["by"] == "rules" and "不到两个" in reading["model_problem"]
    tools = fake_llm(tmp_path / "c", [{"intent": "ask", "tools": ["landed_cost", "rm -rf"], "reason": "问毛利"}])
    assert interpret("它能赚钱吗", trace, SHOP, llm=tools)["tools"] == ["price_scan", "landed_cost"]


def test_follow_up_passes_its_own_price_to_landed_cost(make):
    agent, _ = make()
    final = agent.run_to_end({"task": "在韩国卖宠物烘干箱，成本 380 元，重 6kg"}, use_llm=False)
    events = list(FollowUp(agent).run(final["run_id"], "如果卖 25 万韩元，能赚多少"))
    start = next(e for e in events if e["type"] == "tool_start" and e["tool"] == "landed_cost")
    assert start["args"]["price"] == 250000.0
    end = next(e for e in events if e["type"] == "tool_end" and e["tool"] == "landed_cost")
    assert end["status"] == "ok" and "毛利率" in end["summary"]
