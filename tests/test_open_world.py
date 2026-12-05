"""The open world (2026-12-04): open markets and free-text products, prices, compliance, reflection, follow-ups.
No network and no credentials: Zhihu, 全网搜索 and the LLM are fake transports or absent."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from app.agent import Agent
from app.agent import reflect
from app.agent.evidence import EvidenceLedger
from app.agent.followup import FollowUp, explain_answer, interpret, rerun_payload, suggest
from app.agent.planner import deterministic_plan, parse_task
from app.agent.tools import RunContext, run_tool, tools_for
from app.config import Settings, VOICE_PATH
from app.llm import LLMClient
from app.open_world import band, find_prices, guess_subject, page_language, parse_amount, voice_of
from app.scenario import load_scenarios
from app.store import Store
from app.zhihu import FileCache

SCENARIOS = load_scenarios()
KR_TASK = "我想在韩国卖宠物烘干箱，韩国买家在意什么？平台和认证有什么坑？"

PAGES = [  # what 全网搜索 returns for a Korean pet dryer: a Korean review, English guides, Chinese seller pages, noise
    ("https://blog.example.kr/1", "펫 드라이룸 후기", "강아지 드라이룸 펫 드라이룸 사용 후기입니다. 소음이 작고 가격은 ₩189,000 정도예요. 배송도 빨랐어요 宠物烘干箱"),
    ("https://review.example.com/2", "Best pet dryer box in South Korea", "We tested five pet dryer box models sold in South Korea. Price from ₩129,000 to ₩259,000; noise and quality matter most."),
    ("https://guide.example.com/3", "Pet dryer box buying guide for Korea", "Pet dryer box: check the size, the price and the warranty before buying in Korea. Typical price ₩150,000."),
    ("https://www.cnyoo.cn/4", "韩国宠物用品跨境卖家经验", "韩国市场宠物烘干箱需求增长，卖家要注意KC认证和售后客服，价格在 15万韩元 左右。"),
    ("https://www.example.cn/5", "宠物烘干箱 选购", "宠物烘干箱怎么选：静音、温控和容量。韩国买家很看重质量。"),
    ("https://www.example.cn/6", "无关的页面", "这个页面讲的是别的东西，没有提到那个商品。"),
    ("https://www.alibaba.com/7", "Pet Dryer Box wholesale supplier", "Pet dryer box factory price, MOQ 50 pcs, ₩60,000 per unit for South Korea importers."),
]


class OpenZhihu:
    def __init__(self, pages=PAGES):
        self.pages = pages
        self.calls: list[str] = []

    def __call__(self, method, url, headers, params, body, timeout):
        self.calls.append(url)
        if url.endswith("/global_search"):
            items = [{"Title": title, "ContentText": text, "Url": link, "EditTime": int(time.time())} for link, title, text in self.pages]
            return 200, {"Code": 0, "Data": {"Items": items}}
        if url.endswith("/zhihu_search"):
            query = params["Query"]
            items = [{"ContentID": f"7{abs(hash(query)) % 10**6}{i}", "Title": f"韩国 宠物烘干箱 卖家经验 {i}", "ContentText": "做韩国宠物烘干箱要先办KC认证，售后客服要会韩语。",
                      "Url": f"https://www.zhihu.com/question/{300 + i}/answer/{i}", "VoteUpCount": 10 - i, "AuthorityLevel": "1"} for i in range(3)]
            return 200, {"Code": 0, "Data": {"Items": items}}
        if url.endswith("/chat/completions"):
            return 500, {"error": {"message": "直答在测试里不可用"}}
        return 200, {"Code": 0, "Data": {}}


@pytest.fixture
def make(tmp_path):
    counter = iter(range(100))

    def build(transport=None):
        number = next(counter)
        settings = Settings(zhihu_access_secret="test-secret", zhihu_api_base="https://example.invalid") if transport is not None else Settings()
        store = Store(settings, scratch_dir=tmp_path / f"scratch{number}")
        if transport is not None:
            store.zhihu.transport = transport
            store.zhihu.cache = FileCache(tmp_path / f"zc{number}")
            store.zhihu.sleep = lambda seconds: None
        return Agent(store, llm=LLMClient(Settings(), FileCache(tmp_path / f"lc{number}")), runs_dir=tmp_path / f"runs{number}"), store

    return build


# ---------------------------------------------------------------- reading the task
def test_a_product_outside_the_tables_is_kept_instead_of_becoming_beauty():
    assert guess_subject(KR_TASK) == "宠物烘干箱"
    assert guess_subject("想把国货电动牙刷卖到巴西，巴西消费者在意什么？") == "电动牙刷"
    assert guess_subject("在英国上架折叠露营椅的话要注意什么") == "折叠露营椅"
    assert guess_subject("我做跨境电商，想去沙特") is None  # 做跨境 is not a product
    task = parse_task({"task": KR_TASK})
    assert (task["scenario"], task["market"], task["category"]) == ("ecommerce", "KR", "宠物烘干箱")
    assert task["readings"]["market"] == "从文本识别" and task["readings"]["category"] == "从文本识别（词典外商品）"
    assert task["open_market"] and task["open_subject"] and not task["has_reviews"] and task["market_name"] == "韩国"


def test_known_tasks_read_as_before():
    task = parse_task({"task": "德国站卖蓝牙耳机，文案「降噪蓝牙耳机，续航 40 小时，全网最强音质」，德国的退货和认证要注意什么？"})
    assert (task["market"], task["category"], task["open_market"], task["open_subject"], task["has_reviews"]) == ("DE", "wireless", False, False, True)
    plan = [step["tool"] for step in deterministic_plan(task)]
    assert plan[:2] == ["market_insight", "mismatch_card"] and "compliance_checklist" in plan  # the question asks about certification
    assert parse_task({"task": "美国市场的家居收纳用品，用户最常抱怨什么"})["category"] == "home"


def test_open_markets_are_web_markets_for_the_exporter_and_open_for_the_seller():
    trade, shop = SCENARIOS["foreign_trade"], SCENARIOS["ecommerce"]
    assert {"GB", "SA", "BR"} <= set(trade.web_markets) and not trade.open_markets
    assert trade.values("SA", trade.subject("appliance"))["market_en"] == "Saudi Arabia"
    assert "KR" in shop.open_markets and shop.is_open("KR") and shop.uses_web("KR") and not shop.is_open("JP")
    assert any(m["id"] == "KR" and m.get("open") for m in shop.public()["markets"])
    assert parse_task({"task": "沙特采购商询盘：外贸 小家电 报价要注意什么？"})["market"] == "SA"
    assert "open_research" in tools_for(shop) and "open_research" not in tools_for(SCENARIOS["gba_life"])


def test_open_plan_by_goal():
    tools = lambda payload: [step["tool"] for step in deterministic_plan(parse_task(payload))]  # noqa: E731
    assert tools({"task": KR_TASK}) == ["open_research", "compliance_checklist", "ask_veterans"]
    assert tools({"task": "x", "market": "JP", "category": "beauty", "research_goal": "pricing", "question": "首发价多少"}) == ["market_insight", "price_scan", "landed_cost", "ask_veterans"]
    assert tools({"task": "x", "market": "JP", "category": "beauty", "research_goal": "compliance", "question": "要什么认证"}) == ["compliance_checklist", "ask_veterans"]


# ---------------------------------------------------------------- reading pages
def test_prices_in_the_market_currency_only():
    assert [row["value"] for row in find_prices("Preço: R$ 1.299,90 ou R$ 89,90 e US$ 20", "BRL", False)] == [1299.9, 89.9]
    assert [row["value"] for row in find_prices("售价约 3.5万韩元，另一款 29,900원", "KRW", True)] == [35000.0, 29900.0]
    assert find_prices("这款精华 ¥199 很划算", "JPY", True) == []  # ¥ on a Chinese page is renminbi
    assert [row["value"] for row in find_prices("価格 ¥3,980（税込） 1,280円", "JPY", False)] == [3980.0, 1280.0]
    assert [row["value"] for row in find_prices("$19.99 and R$ 30 and A$12", "USD", False)] == [19.99]
    assert parse_amount("1.250.000", "IDR") == 1250000 and parse_amount("12,50", "EUR") == 12.5 and parse_amount("1,299", "USD") == 1299
    stats = band([10, 12, 13, 15, 16, 18, 20, 500])
    assert stats["dropped"] == 1 and stats["median"] == 15


def test_page_voice():
    assert page_language("이 제품은 정말 좋아요 배송도 빠르고 만족합니다") == "ko" and page_language("这款产品在韩国很受欢迎") == "zh"
    assert voice_of("ko", "ko") == "local" and voice_of("en", "ko") == "en" and voice_of("zh", "ko") == "zh" and voice_of("zh", "zh") == "zh"


# ---------------------------------------------------------------- tools
def _ctx(store, payload):
    task = parse_task(payload)
    return RunContext(store, EvidenceLedger(), None, task, scenario=store.scenarios[task["scenario"]])


def test_compliance_list_by_market_and_product(make):
    _, store = make()
    ctx = _ctx(store, {"task": KR_TASK})
    result, _ = run_tool(ctx, "compliance_checklist", {})
    assert result.status == "ok" and [row["id"] for row in result.data["items"]] == ["CMP-KR-KC"] and "electronics" in result.data["groups"]
    assert ctx.ledger.items["CMP-KR-KC"]["url"].startswith("https://")
    ctx = _ctx(store, {"task": "x", "market": "JP", "category": "beauty", "product_text": "美白精华 7天见效 销量第一"})
    result, _ = run_tool(ctx, "compliance_checklist", {})
    ids = [row["id"] for row in result.data["items"]]
    assert "CMP-JP-YAKKI" in ids and "CMP-JP-KEIHYO" in ids and "CMP-JP-PSE" not in ids and result.data["claims"]
    ctx = _ctx(store, {"task": "x", "market": "DE", "category": "wireless"})
    ids = [row["id"] for row in run_tool(ctx, "compliance_checklist", {})[0].data["items"]]
    assert {"CMP-EU-GPSR", "CMP-EU-CE", "CMP-DE-VERPACKG"} <= set(ids)
    ctx = _ctx(store, {"task": "在马来西亚卖瑜伽垫，要注意什么？"})
    result, _ = run_tool(ctx, "compliance_checklist", {})
    assert result.status == "degraded" and result.data["fallback"]  # nothing recorded for this market: the generic starting points, said so


def test_open_research_labels_whose_voice_each_page_is(make):
    _, store = make(OpenZhihu())
    ctx = _ctx(store, {"task": KR_TASK})
    result, _ = run_tool(ctx, "open_research", {})
    assert result.data["by_voice"]["en"] == 0  # without a model there is no English name for a free-text product: English pages cannot be matched
    ctx = _ctx(store, {"task": KR_TASK})
    ctx.research_llm = SimpleNamespace(chat_json=lambda *args, **kwargs: {"en": "pet dryer box", "local": "펫 드라이룸"})  # the translation step
    result, _ = run_tool(ctx, "open_research", {})
    assert result.data["terms"] == {"en": "pet dryer box", "local": "펫 드라이룸", "source": "大模型翻译"}
    assert any("펫 드라이룸" in query for query in result.data["queries"])
    data = result.data
    voices = {page["id"]: page["voice"] for page in data["pages"]}
    assert data["by_voice"]["local"] == 1 and data["by_voice"]["en"] >= 2 and data["by_voice"]["zh"] >= 1
    assert data["dropped"]["off_topic"] >= 1  # the page that does not name the product
    assert data["pages"][0]["voice"] == "local" and all(ctx.ledger.items[i]["source"].startswith("全网搜索·") for i in voices)
    assert any(row["aspect"] == "price" for row in data["aspects"]) and result.status == "degraded"  # fewer than eight pages
    prices, _ = run_tool(ctx, "price_scan", {})
    retail = prices.data["retail"]
    assert prices.data["currency"] == "KRW" and retail["n"] >= 4 and 129000 <= retail["median"] <= 259000
    assert prices.data["b2b"]["n"] == 1  # the wholesale page is kept apart from the retail band


def test_open_tools_say_why_without_a_secret(make):
    _, store = make()
    ctx = _ctx(store, {"task": KR_TASK})
    for name in ("open_research", "price_scan"):
        result, _ = run_tool(ctx, name, {})
        assert result.status == "skipped" and "ZHIHU_ACCESS_SECRET" in result.note
    for name in ("market_insight", "mismatch_card", "market_signals", "localize_copy"):
        result, _ = run_tool(ctx, name, {"product_text": "x"} if name == "localize_copy" else {})
        assert result.status == "skipped" and ("开放市场" in result.summary or "开放调研" in result.summary)


# ---------------------------------------------------------------- end to end
def test_open_market_run_without_keys_is_honest_and_validates(make):
    agent, _ = make()
    final = agent.run_to_end({"task": KR_TASK})
    assert final["validation"]["ok"], final["validation"]["problems"]
    sections = {section["id"]: section for section in final["report"]["sections"]}
    assert "compliance" in sections and any("CMP-KR-KC" in p["text"] for p in sections["compliance"]["paragraphs"])
    assert final["views"]["compliance"]["items"] and final["views"]["followups"]
    assert {chip["kind"] for chip in final["views"]["followups"]} >= {"rerun", "ask"}


def test_open_market_run_with_zhihu_reports_pages_and_prices(make):
    agent, _ = make(OpenZhihu())
    final = agent.run_to_end({"task": "x", "scenario": "ecommerce", "market": "KR", "category": "宠物烘干箱", "research_goal": "positioning",
                              "product_text": "宠物烘干箱 静音", "question": "韩国卖宠物烘干箱，商品页先讲什么？"})
    assert final["validation"]["ok"], final["validation"]["problems"]
    study = final["views"]["research"]
    assert study["goal"] == "open" and study["open_research"]["by_voice"]["local"] == 1 and study["actions"]
    ids = {item["id"] for item in final["evidence"]}
    assert all(action["evidence_id"] in ids for action in study["actions"] if action["evidence_id"])
    sections = {section["id"] for section in final["report"]["sections"]}
    assert {"open", "price", "compliance"} <= sections


# ---------------------------------------------------------------- reflection
def _fake_ctx(results, task=None, configured=True):
    task = task or {"market": "VN", "category": "beauty", "question": "越南消费者在意什么", "market_name": "越南", "category_name": "美妆",
                    "labels": {"receiver": "越南消费者"}, "open_market": False}
    store = SimpleNamespace(zhihu=SimpleNamespace(configured=configured))
    return SimpleNamespace(task=task, results=results, store=store, scenario=SCENARIOS["ecommerce"])


def test_reflection_finds_another_way_when_the_receiver_side_fails():
    ctx = _fake_ctx({"receiver": {"available": False}})
    step = {"tool": "market_signals", "title": "全网搜索", "status": "degraded", "summary": "没有建起", "note": "只收集到 24 条", "args": {}}
    decisions = reflect.review(ctx, step, [step], [])
    assert [d["item"]["tool"] for d in decisions] == ["open_research"] and "开放调研" in decisions[0]["reason"]
    assert reflect.review(_fake_ctx({"receiver": {"available": False}}, configured=False), step, [step], []) == []  # nothing to search with


def test_reflection_points_the_veterans_at_the_largest_gap():
    task = {"market": "JP", "category": "beauty", "question": "q", "market_name": "日本", "category_name": "美妆", "labels": {"receiver": "日本消费者"}}
    card = {"only_overseas": [{"label_zh": "气味香味", "ratio": 2.4, "cell_id": "MM-only_overseas-scent"},
                              {"label_zh": "物流到货", "ratio": 9.0, "cell_id": "MM-only_overseas-shipping_delivery"}]}
    queue = [{"tool": "ask_veterans", "args": {"question": "q"}, "why": "问过来人"}]
    step = {"tool": "mismatch_card", "title": "错位卡", "status": "ok", "summary": "", "args": {}}
    decisions = reflect.review(_fake_ctx({"mismatch": card}, task), step, [step], queue)
    assert decisions[0]["action"] == "focus" and decisions[0]["focus"] == "物流到货" and "MM-only_overseas-shipping_delivery" in decisions[0]["reason"]


@pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
def test_reflection_events_are_in_the_run(make):
    agent, _ = make()
    events = list(agent.run({"task": "x", "market": "JP", "category": "beauty", "product_text": "美白淡斑精华，临床验证 7 天见效，销量第一"}, use_llm=False))
    reflections = [event for event in events if event["type"] == "reflect"]
    tools = [event["tool"] for event in events if event["type"] == "tool_end"]
    if any("high" == flag.get("severity") for flag in (events[-1]["views"].get("compliance") or {}).get("claims") or []):
        assert reflections and "compliance_checklist" in tools
    assert events[-1]["stats"]["reflections"] == len(reflections)
    assert events[-1]["views"]["reflections"] == [{k: e[k] for k in ("after", "action", "tool", "title", "reason")} for e in reflections]


# ---------------------------------------------------------------- follow-ups
def test_follow_up_intents():
    trace = {"run_id": "r1", "task": parse_task({"task": KR_TASK}), "evidence": [], "views": {}}
    shop = SCENARIOS["ecommerce"]
    assert interpret("那日本市场呢？", trace, shop)["intent"] == "rerun"
    assert interpret("展开讲讲「客服与退换」的依据", trace, shop)["intent"] == "explain"
    asked = interpret("韩国卖宠物烘干箱大概什么价位？要办 KC 认证吗", trace, shop)
    assert asked["intent"] == "ask" and asked["tools"] == ["price_scan", "compliance_checklist", "ask_veterans"]
    payload = rerun_payload(trace, {"market": "JP"})
    assert payload["market"] == "JP" and "日本" in payload["task"] and "韩国" not in payload["question"] and payload["parent_run_id"] == "r1"
    chips = suggest(trace, shop)
    assert chips[0]["kind"] == "rerun" and any("认证" in chip["text"] for chip in chips)


@pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
def test_follow_up_explains_from_the_run_and_asks_with_its_context(make):
    agent, _ = make()
    final = agent.run_to_end({"task": "x", "market": "JP", "category": "beauty", "product_text": "烟酰胺精华 30 mL，7 天见效", "question": "日本消费者在意什么"}, use_llm=False)
    trace = agent.load(final["run_id"])
    card = trace["views"]["mismatch"]
    label = (card.get("only_overseas") or card.get("both_care"))[0]["label_zh"]
    answer = explain_answer(f"展开讲讲「{label}」", trace)
    assert answer["cited"] and all(i in {item["id"] for item in trace["evidence"]} for i in answer["cited"])
    events = list(FollowUp(agent).run(final["run_id"], f"展开讲讲「{label}」"))
    assert events[0]["type"] == "followup_start" and events[-1]["type"] == "answer" and events[-1]["lines"]
    events = list(FollowUp(agent).run(final["run_id"], "日本卖美妆要办哪些认证？"))
    tools = [event["tool"] for event in events if event["type"] == "tool_end"]
    assert tools == ["compliance_checklist", "ask_veterans"] and events[-1]["type"] == "answer"
    assert any("CMP-JP-YAKKI" in line for line in events[-1]["lines"])
    saved = agent.load(final["run_id"])
    assert [turn["intent"] for turn in saved["turns"]] == ["explain", "ask"] and any(item["id"] == "CMP-JP-YAKKI" for item in saved["evidence"])
    events = list(FollowUp(agent).run(final["run_id"], "那德国呢？"))
    assert events[-1]["type"] == "rerun" and events[-1]["payload"]["market"] == "DE"
    rerun = agent.run_to_end(events[-1]["payload"], use_llm=False)
    assert rerun["task"]["market"] == "DE" and rerun["task"]["parent_run_id"] == final["run_id"] and rerun["task"]["product_text"] == "烟酰胺精华 30 mL，7 天见效"


def test_follow_up_api(make, monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    agent, _ = make()
    final = agent.run_to_end({"task": KR_TASK})
    monkeypatch.setattr(main, "agent", agent)
    client = TestClient(main.app)
    response = client.post("/api/agent/followup", json={"run_id": final["run_id"], "text": "那美国市场呢？"})
    lines = [line for line in response.text.splitlines() if line]
    assert response.status_code == 200 and '"type": "rerun"' in lines[-1]
    assert client.post("/api/agent/followup", json={"run_id": "nope", "text": "x"}).text.count('"error"') == 1
