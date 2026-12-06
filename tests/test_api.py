"""The HTTP surface, through FastAPI's TestClient. Endpoints that need the voice table are skipped when the
project has not been built, so the rest still runs on a clean checkout."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app.config import BUILD_DIR, VOICE_PATH
from app import main as app_main
from app.main import app

client = TestClient(app)
needs_build = pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")


@pytest.fixture(autouse=True)
def runs_in_tmp(tmp_path, monkeypatch):
    """No test writes into the workbench's real history: until 2026-12-02 the stream test added a「越南 美妆 市场怎么进？」
    record to build/agent_runs on every run."""
    monkeypatch.setattr(app_main.agent, "runs_dir", tmp_path / "runs")


def test_index_and_static_are_served():
    """The page is a shell plus the kernel and one file per capability: every script it names must exist."""
    page = client.get("/")
    assert page.status_code == 200 and "Ocean go" in page.text and "/static/ocean.js" in page.text
    scripts = re.findall(r'src="(/static/[^"]+)"', page.text)
    assert "/static/cap/launch.js" in scripts and "/static/capabilities.json" not in scripts
    for path in scripts:
        assert client.get(path).status_code == 200, path
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/capabilities.json").status_code == 200


def test_health_reports_what_is_and_is_not_configured():
    body = client.get("/api/health").json()
    assert body["status"] in {"ok", "not_built"}
    assert set(body) >= {"built", "sentiment_models", "llm", "zhihu"}
    assert body["llm"]["configured"] is False and body["zhihu"]["configured"] is False  # no credentials on the test machine


def test_loop_lists_every_stage_with_input_process_output():
    loop = client.get("/api/loop").json()
    ids = [stage["id"] for stage in loop["stages"]]
    assert ids == ["load", "model", "insight", "content", "distribute", "serve", "agent"]
    for stage in loop["stages"]:
        assert stage["input"] and stage["process"] and stage["output"]["api"] and stage["output"]["detail"]


def test_zhihu_endpoints_say_so_when_not_configured():
    for path in ("/api/zhihu/search?q=美妆", "/api/zhihu/hot", "/api/zhihu/quota", "/api/zhihu/global?q=news", "/api/zhihu/answers?question_url=https://www.zhihu.com/question/1"):
        body = client.get(path).json()
        assert body["configured"] is False and "ZHIHU_ACCESS_SECRET" in body["next_step"], path
    answer = client.post("/api/zhihu/answer", json={"question": "越南美妆市场怎么进"}).json()
    assert answer["configured"] is False


def test_answer_endpoint_rejects_unknown_models():
    assert client.post("/api/zhihu/answer", json={"question": "q", "model": "gpt-4"}).status_code == 422


def test_validation_errors_are_422():
    assert client.post("/api/content/generate", json={"market": "JP", "product_text": ""}).status_code == 422
    assert client.get("/api/compare", params={"markets": ","}).status_code == 400


@needs_build
def test_catalog_lists_markets_and_categories():
    body = client.get("/api/catalog").json()
    markets = {m["market"] for m in body["markets"]}
    assert {"JP", "DE", "US", "CN", "VN", "GLOBAL"} <= markets
    assert any(c["category"] == "beauty" for c in body["categories"])
    assert body["provenance"]


@needs_build
def test_insights_end_to_end_for_japan_beauty():
    body = client.get("/api/insights", params={"market": "JP", "category": "beauty"}).json()
    overview = body["overview"]
    assert overview["sample"]["input_rows"] == 8853
    assert overview["sample"]["excluded_duplicate"] == 1
    assert overview["rows_consumer"] == 8852
    assert body["profile"] == "consumer_voice"
    aspects = {a["aspect"]: a for a in body["aspects"]}
    assert aspects["customer_service"]["neg_share"] > 0.7  # complaints about service are almost all negative
    assert sum(c["rows"] for c in body["pain_points"]) == body["overview"]["sentiment"]["neg"]
    assert all(c["quotes"] for c in body["pain_points"])
    assert {"both_care", "only_overseas", "only_domestic"} <= set(body["mismatch"])
    assert body["mismatch"]["domestic_market"] == "CN"
    domestic = body["mismatch"]["domestic_source"]
    if (BUILD_DIR / "zhihu" / "snapshots" / "beauty.jsonl").exists():  # a live run once saved the Zhihu side on this machine
        assert domestic["source"] == "zhihu" and domestic["status"] == "snapshot" and domestic["downgraded"] is True  # used, and labelled as a snapshot
    else:
        assert domestic["source"] == "amazon_cn"  # no Zhihu secret on the test machine, and nothing saved: Chinese Amazon reviews
    cell = body["mismatch"]["only_overseas"][0]
    assert cell["cell_id"].startswith("MM-only_overseas-") and cell["domestic_evidence"] and cell["overseas_evidence"]


@needs_build
def test_insights_without_comparison_market():
    body = client.get("/api/insights", params={"market": "JP", "category": "beauty", "domestic": ""}).json()
    assert "mismatch" not in body


@needs_build
def test_vietnam_is_reported_as_seller_language():
    body = client.get("/api/insights", params={"market": "VN", "category": "beauty"}).json()
    assert body["profile"] == "seller_language" and body["seller_terms"]


def _walk_keys(value):
    """Every dict key in a nested JSON document, to prove the compare page ships no score."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_keys(item)


@needs_build
def test_compare_answers_within_market_and_refuses_cross_market_absolutes():
    body = client.get("/api/compare", params={"category": "beauty", "markets": "JP,DE,CN,VN,GLOBAL"}).json()
    assert body["markets"] == ["JP", "DE", "CN", "VN"]
    assert "混国籍" in body["dropped_markets"]["GLOBAL"]
    # the within-market rank answers what the corpus can: where the negative voice concentrates
    jp = body["within_market"]["JP"]
    assert jp["title"].startswith("日本市场负面声音") and jp["rank"]
    top = jp["rank"][0]
    assert top["rank"] == 1 and top["neg"] >= jp["rank"][1]["neg"] and top["examples"]
    assert all(entry["neg"] < 30 for entry in jp["rank"] if entry["low_sample"])
    assert body["signal_label"] == "语料信号，非用户优先级调研"
    # balanced-sampling evidence: the MARC markets' stars all sit near 20%; the page shows this on purpose
    for market in ("JP", "DE", "CN"):
        assert body["meta"][market]["balanced_sample"] and body["meta"][market]["star_deviation"] < 0.05
    # VN has no consumer voice: an honest dash, not a fabricated column
    assert body["meta"]["VN"]["data_status"] == "no_consumer_voice" and body["within_market"]["VN"]["rank"] == []
    # the three-part hypothesis with a stop line, and no score anywhere on the page
    card = body["hypotheses"]["JP"][0]
    assert card["signal"] and "待验证" in card["hypothesis"] and card["verify"]
    assert set(card["stop"]) == {"trigger", "threshold", "action"}
    assert not any("score" in key.lower() for key in _walk_keys(body))
    # cross markets carry ranks only; the guard rejects any leaked rate
    cell = body["rank_matrix"]["cells"][top["aspect"]]["JP"]
    assert set(cell) == {"neg_rank", "mention_rank", "low_sample"}
    assert body["rank_matrix"]["cells"][top["aspect"]]["VN"] is None
    assert body["comparability"]["cross_market_absolute_neg_share"] == "not_comparable"


def test_compare_guard_rejects_a_leaked_rate():
    from app.compare import guard

    leaked = {"rank_matrix": {"cells": {"price": {"JP": {"neg_rank": 1, "share": 0.2}}}}}
    with pytest.raises(ValueError):
        guard(leaked)
    assert guard({"rank_matrix": {"cells": {"price": {"JP": {"neg_rank": 1, "low_sample": True}}}}})


@needs_build
def test_content_generation_in_template_mode():
    body = client.post("/api/content/generate", json={"market": "JP", "category": "beauty", "product_text": "烟酰胺美白淡斑精华，销量第一，香味清新"}).json()
    assert body["mode"] == "template"
    assert {f["rule_id"] for f in body["claim_flags"]} >= {"whitening_spot", "absolute_claim"}
    assert body["strategy"]["lead_with"] and body["strategy"]["address_pain_points"]
    assert body["culture"]["status"] in {"ok", "no_evidence"}
    assert all(item["evidence"] for item in body["strategy"]["lead_with"] if item["evidence"])


@needs_build
def test_distribution_plan_points_at_platforms_and_an_idea():
    body = client.get("/api/distribution", params={"market": "JP", "category": "beauty"}).json()
    assert {p["id"] for p in body["platforms"]} >= {"amazon_listing", "tiktok"}
    assert "日本" in body["zhihu_idea"]["text"]
    assert any("发布" in check["title"] for check in body["checks"])


def test_agent_rejects_an_empty_task():
    assert client.post("/api/agent/run", json={"task": "  "}).status_code == 422


@needs_build
def test_positioning_connects_evidence_to_an_amazon_test_and_followup():
    facts = "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状"
    payload = {"market": "JP", "category": "beauty", "scenario": "ecommerce", "research_goal": "positioning",
               "product_text": "烟酰胺面部精华 30 mL，7 天见效", "product_facts": facts,
               "question": "日本站面部精华上新，商品页应该先讲质地，还是性价比？"}
    result = client.post("/api/agent/run", json=payload)
    assert result.status_code == 200, result.text
    final = result.json()
    advice = final["views"]["research"]["recommendation"]
    assert advice["status"] == "ready_for_test" and advice["aspect"] == "texture_feel"
    assert advice["fact"] == "水状" and advice["alternative"] == "price"
    trace = client.get(f"/api/agent/runs/{final['run_id']}").json()
    assert [step["tool"] for step in trace["steps"]] == ["market_insight", "mismatch_card", "ask_veterans"]
    # Without an Access Secret the 知乎过来人 step is skipped and says so; the recommendation does not depend on it.
    veterans = next(step for step in trace["steps"] if step["tool"] == "ask_veterans")
    assert veterans["status"] == "skipped" and "Access Secret" in veterans["summary"]
    assert advice["release_id"] in {row["id"] for row in final["evidence"]}
    draft = client.post("/api/distribution/package", json={"run_id": final["run_id"], "insight_id": advice["release_id"],
                        "facts": facts, "channel": "amazon_listing", "use_llm": False}).json()
    assert draft["status"] == "ready_for_review"
    channel, = draft["channels"]
    assert channel["id"] == "amazon_listing"
    assert "水のようなテクスチャー" in channel["sections"][1]["text"]
    assert "7" not in channel["text"]

    path = f"/api/agent/runs/{final['run_id']}/research-feedback"
    observation = {"aspect": advice["aspect"], "outcome": "mixed", "control_visits": 100, "control_adds": 10,
                   "variant_visits": 80, "variant_adds": 7, "period": "7 天"}
    feedback = client.post(path, json=observation)
    assert feedback.status_code == 200 and feedback.json()["title"] == "继续收集"
    assert "质地与肤感" in feedback.json()["action"]
    assert client.post(path, json={**observation, "aspect": "price"}).status_code == 422
    assert client.post(path, json={**observation, "variant_adds": 81}).status_code == 422

    missing = client.post("/api/agent/run", json={**payload, "product_facts": "商品名称：烟酰胺面部精华"}).json()
    assert missing["views"]["research"]["recommendation"]["status"] == "needs_facts"
    unscoped = client.post("/api/agent/run", json={**payload, "product_text": "头皮精华"}).json()
    assert unscoped["views"]["research"]["recommendation"]["status"] == "needs_evidence"


@needs_build
def test_custom_product_research_searches_for_the_model_and_cites_matching_sources(monkeypatch, tmp_path):
    from app.config import Settings
    from app.zhihu import FileCache, ZhihuClient

    queries = []
    quote = "The Hario Skerton Pro is easy to carry but it produced uneven grounds at coarse settings."

    def search(method, url, headers, params, body, timeout):
        if not url.endswith("/global_search"):
            return 200, {"Data": {"Items": []}}
        queries.append(params["Query"])
        items = [{"Title": "A different coffee grinder", "ContentText": "A different coffee grinder review.",
                  "Url": "https://example.com/other"}]
        if params["Query"] == "Hario Skerton Pro":
            items.append({"Title": "Hario Skerton Pro review", "ContentText": quote,
                          "Url": "https://example.com/skerton"})
        return 200, {"Data": {"Items": items}}

    class Model:
        configured = True

        def chat_json(self, system, user, **kwargs):
            payload = json.loads(user)
            if "sources" not in payload:
                return {"term": "Hario Skerton Pro"}
            source, = payload["sources"]
            return {"findings": [
                {"source_id": source["id"], "quote": quote, "observation": "这篇测评提到了粗研磨不均。",
                 "next": "分别实测粗细两档的均匀度。"},
                {"source_id": source["id"], "quote": "Invented evidence", "observation": "无依据",
                 "next": "无依据"},
            ]}

    monkeypatch.setattr(app_main.store, "zhihu", ZhihuClient(
        Settings(zhihu_access_secret="test"), cache=FileCache(tmp_path / "cache"), transport=search))
    monkeypatch.setattr(app_main.agent, "llm", Model())
    response = client.post("/api/agent/run", json={
        "scenario": "ecommerce", "market": "US", "category": "other", "research_goal": "positioning",
        "product_text": "Hario Skerton Pro 手摇咖啡磨豆机", "question": "研磨均匀度还是便携性更值得测试？",
    })
    assert response.status_code == 200
    run = response.json()
    study = run["views"]["research"]
    product = study["product_research"]
    assert queries == ["Hario Skerton Pro customer reviews", "Hario Skerton Pro"]
    assert study["recommendation"]["status"] == "web_hypothesis"
    assert study["scoped"] is False
    source, = product["sources"]
    finding, = product["findings"]
    assert finding["source_id"] == source["id"]
    assert any(row["id"] == source["id"] and row["text"] == quote for row in run["evidence"])
    assert run["validation"]["ok"]


def test_agent_tools_are_listed_with_zhihu_flags():
    tools = {t["name"]: t for t in client.get("/api/agent/tools").json()["tools"]}
    assert {"market_insight", "mismatch_card", "ask_veterans", "localize_copy"} <= set(tools)
    assert tools["ask_veterans"]["zhihu"] and not tools["claim_check"]["zhihu"]


@needs_build
def test_agent_stream_emits_ndjson_events_ending_in_a_validated_report():
    with client.stream("POST", "/api/agent/stream", json={"task": "越南 美妆 市场怎么进？"}) as response:
        events = [__import__("json").loads(line) for line in response.iter_lines() if line]
    types = [e["type"] for e in events]
    assert types[0] == "task" and types[-1] == "final"
    final = events[-1]
    assert final["task"]["market"] == "VN" and final["validation"]["ok"]
    assert client.get(f"/api/agent/runs/{final['run_id']}").json()["run_id"] == final["run_id"]
    row = next(r for r in client.get("/api/agent/runs").json()["runs"] if r["run_id"] == final["run_id"])
    assert row["scenario_id"] == "ecommerce" and "goal" in row  # the history list says which page a run belongs to
