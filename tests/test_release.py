"""Regression coverage for getting from one audience insight to two channel drafts."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app import main, release
from app.config import Settings
from app.store import Store


INSIGHT = "JP-serum-texture"
BASE_FACTS = "商品名称：烟酰胺面部精华\n容量：30 mL"
TEXTURE = "\n质地：清爽水状"
QUOTE = "他の商品のテクスチャーがなめらかです。"


def trace() -> dict:
    return {"task": {"scenario": "ecommerce", "market": "JP", "category": "beauty", "product_text": "临床验证 7 天见效，销量第一"},
            "views": {"audience_focus": {"source_label": "同类样本", "insights": [
                {"id": INSIGHT, "aspect": "texture_feel", "label": "质地肤感", "quote": QUOTE, "evidence_id": INSIGHT},
            ]}}, "evidence": [{"id": INSIGHT, "kind": "audience", "title": "质地肤感", "text": QUOTE},
                               {"id": "ZH-1", "kind": "zhihu", "title": "经验", "text": "一条运营建议"}]}


def test_confirming_one_fact_updates_both_channels_without_borrowing_review_claims(tmp_path):
    store = Store(Settings(), scratch_dir=tmp_path)
    missing = release.build_package(store, trace(), INSIGHT, BASE_FACTS)
    assert missing["status"] == "needs_facts"
    assert missing["insight"]["quote"] == QUOTE
    assert "30 mL" in missing["channels"][0]["sections"][0]["text"]
    assert all(not section["text"] for section in missing["channels"][1]["sections"] if section["label"] == "发布配文")

    ready = release.build_package(store, trace(), INSIGHT, BASE_FACTS + TEXTURE)
    assert ready["status"] == "ready_for_review"
    assert [channel["id"] for channel in ready["channels"]] == ["amazon_listing", "instagram_reels"]
    assert ready["channels"][0]["sections"][0] == missing["channels"][0]["sections"][0]
    for channel in ready["channels"]:
        assert any("FACT-3" in section["fact_ids"] for section in channel["sections"])
        assert "さっぱりとした水のようなテクスチャー" in channel["text"]
        assert QUOTE not in channel["text"] and "7 天见效" not in channel["text"] and "销量第一" not in channel["text"]

    changed = release.build_package(store, trace(), INSIGHT, BASE_FACTS + "\n质地：凝露状")
    assert all("ジェル状" in channel["text"] and "さっぱり" not in channel["text"] for channel in changed["channels"])


def test_offline_translation_state_and_blocked_facts_are_truthful(tmp_path):
    store = Store(Settings(), scratch_dir=tmp_path)
    result = release.build_package(store, trace(), INSIGHT, BASE_FACTS + "\n质地：轻盈乳液状")
    assert result["status"] == "needs_localization" and result["facts"][-1]["localized"] == ""
    result = release.build_package(store, trace(), INSIGHT, BASE_FACTS + "\n质地：轻盈乳液状｜軽やかな乳液のようなテクスチャー")
    assert result["status"] == "ready_for_review"

    result = release.build_package(store, trace(), INSIGHT, BASE_FACTS + TEXTURE + "\n销量第一｜売上ナンバーワン\n容量：30 mL｜50 mL\n7 天见效｜7日で効果を実感")
    assert {row["status"] for row in result["facts"][-3:]} == {"needs_review"}
    assert all(not any(text in channel["text"] for text in ("50 mL", "ナンバーワン", "7日で効果")) for channel in result["channels"])
    blocked = release.build_package(store, trace(), INSIGHT, BASE_FACTS + "\n质地：销量第一")
    assert blocked["status"] == "needs_review"


def test_model_can_translate_a_fact_but_cannot_read_the_review_or_alter_numeric_units(tmp_path):
    store = Store(Settings(), scratch_dir=tmp_path)

    class LLM:
        configured = True

        def chat_json(self, system, payload, **kwargs):
            assert QUOTE not in payload and "7 天见效" not in payload
            assert json.loads(payload)["facts"] == {"FACT-3": "轻盈乳液状", "FACT-4": "直径 2 cm"}
            return {"facts": {"FACT-3": "軽やかな乳液のようなテクスチャー", "FACT-4": "直径は2 mm", "FACT-99": QUOTE}}

    result = release.build_package(store, trace(), INSIGHT, BASE_FACTS + "\n质地：轻盈乳液状\n直径 2 cm", LLM())
    assert [row["status"] for row in result["facts"][-2:]] == ["ready", "needs_review"]
    assert all("2 mm" not in channel["text"] and QUOTE not in channel["text"] for channel in result["channels"])


def test_api_resolves_current_and_old_trace_insights_and_rejects_unrelated_evidence(monkeypatch):
    recent = trace()
    old = trace()
    old["views"] = {"content": {"strategy": {"lead_with": [{"aspect": "texture_feel", "label_zh": "质地肤感", "evidence": ["PRAISE-TEXTURE"]}]}}}
    old["evidence"] = [{"id": "PRAISE-TEXTURE", "kind": "praise", "title": "好评·质地", "text": QUOTE}]
    monkeypatch.setattr(main.agent, "load", {"recent": recent, "old": old}.get)
    client = TestClient(main.app)
    body = {"run_id": "recent", "insight_id": INSIGHT, "facts": BASE_FACTS + TEXTURE, "use_llm": False}
    assert client.post("/api/distribution/package", json=body).json()["status"] == "ready_for_review"
    assert client.post("/api/distribution/package", json={**body, "run_id": "absent"}).status_code == 404
    assert client.post("/api/distribution/package", json={**body, "insight_id": "ZH-1"}).status_code == 422
    response = client.post("/api/distribution/package", json={**body, "run_id": "old", "insight_id": "PRAISE-TEXTURE"})
    assert response.json()["insight"]["quote"] == QUOTE
