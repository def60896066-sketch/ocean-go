"""上新任务（app/launch.py）：AI 总监调度四个专员的完整一轮，加上复盘判定、版本冲突、审批失效。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import launch
from app import main as app_main
from app.config import VOICE_PATH
from app.main import app

client = TestClient(app)
needs_build = pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
FACTS = "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状"
CURRENT_LEAD = "30 mLのナイアシンアミド配合美容液。"
SERUM = {"product_text": "烟酰胺面部精华 30 mL，7 天见效，销量第一", "market": "JP", "category": "beauty",
         "question": "日本站面部精华上新，商品页应该先讲质地，还是性价比？", "product_facts": FACTS, "current_lead": CURRENT_LEAD}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(app_main.agent, "runs_dir", tmp_path / "runs")
    monkeypatch.setattr(app_main, "launches", launch.LaunchStore(tmp_path / "launch.db"))


# ---------------------------------------------------------------- 复盘判定
PLAN = {"min_visits": 100, "threshold_pp": 1.0, "method": "amazon_mye"}


def obs(cv, ca, tv, ta, **extra):
    return {"control_visits": cv, "control_adds": ca, "variant_visits": tv, "variant_adds": ta, **extra}


def test_small_difference_on_small_samples_is_insufficient():
    result = launch.assess(obs(100, 8, 100, 5), PLAN)
    assert result["verdict"] == "insufficient" and result["diff_pp"] == -3.0
    assert result["headline"] == "观察到测试版低 3.0 个百分点，证据不足"
    assert any("跨过 0" in reason for reason in result["reasons"])


def test_clear_lift_is_supported_and_clear_drop_is_reversed():
    assert launch.assess(obs(2000, 160, 2000, 220), PLAN)["verdict"] == "supported"
    assert launch.assess(obs(2000, 220, 2000, 160), PLAN)["verdict"] == "reversed"


def test_below_minimum_sample_or_threshold_stays_insufficient():
    small = launch.assess(obs(60, 2, 60, 20), PLAN)
    assert small["verdict"] == "insufficient" and any("样本偏小" in r for r in small["reasons"])
    tiny = launch.assess(obs(200000, 16000, 200000, 16600), {**PLAN, "threshold_pp": 1.0})
    assert tiny["verdict"] == "insufficient" and any("业务门槛" in r for r in tiny["reasons"])


def test_sequential_with_a_change_and_a_contradicting_platform_are_insufficient():
    sequential = {**PLAN, "method": "sequential"}
    assert launch.assess(obs(2000, 160, 2000, 220, confounders=["促销"]), sequential)["verdict"] == "insufficient"
    assert launch.assess(obs(2000, 160, 2000, 220), sequential)["level"].startswith("前后对比")
    assert launch.assess(obs(2000, 160, 2000, 220, platform_result="control"), PLAN)["verdict"] == "insufficient"


def test_zero_conversions_are_numbers_and_missing_values_are_refused():
    zero = launch.assess(obs(300, 0, 300, 0), PLAN)
    assert zero["diff_pp"] == 0 and zero["verdict"] == "insufficient"
    with pytest.raises(launch.Invalid):
        launch.assess(obs(100, None, 100, 5), PLAN)
    with pytest.raises(launch.Invalid):
        launch.assess(obs(100, 101, 100, 5), PLAN)


def test_reported_metrics_require_a_matching_platform_conclusion():
    plan = {**PLAN, "metric_id": "units_per_visitor", "threshold_delta": 0.02}
    report = {"control_sample": 2000, "variant_sample": 2000, "control_value": 0.16, "variant_value": 0.20,
              "source": "Seller Central 管理实验报告", "period": "2026-11-01 至 2026-11-28"}
    supported = launch.assess({**report, "platform_result": "variant"}, plan)
    assert supported["verdict"] == "supported" and supported["difference"] == pytest.approx(0.04)
    for status in ("pending", "none", "control"):
        assert launch.assess({**report, "platform_result": status}, plan)["verdict"] == "insufficient"


def test_before_after_does_not_treat_an_observed_lift_as_a_winner():
    plan = {**PLAN, "method": "sequential", "metric_id": "unit_session_percentage", "threshold_delta": 1.0}
    report = {"control_sample": 1500, "variant_sample": 1500, "control_value": 2.5, "variant_value": 8.0,
              "source": "业务报告", "control_period": "2026-11-01 至 2026-11-07", "variant_period": "2026-11-08 至 2026-11-14"}
    result = launch.assess(report, plan)
    assert result["verdict"] == "insufficient" and result["difference"] == pytest.approx(5.5)
    assert "前后对比" in result["level"]
    changed = launch.assess({**report, "confounders": ["促销"]}, plan)
    assert any("促销" in reason for reason in changed["reasons"])


# ---------------------------------------------------------------- 存储与接口
def test_roles_name_five_jobs_with_inputs_outputs_and_owners():
    roles = client.get("/api/launch/roles").json()["roles"]
    assert [row["name"] for row in roles] == ["AI 总监", "买家研究专员", "知乎经验专员", "商品页准备专员", "效果复盘专员"]
    assert all(row["input"] and row["output"] and row["owner"] for row in roles)


def test_unsupported_market_and_empty_question_are_refused():
    assert client.post("/api/launch/projects", json={**SERUM, "market": "KR"}).status_code == 422
    assert client.post("/api/launch/projects", json={**SERUM, "question": ""}).status_code == 422


def test_a_stale_version_is_a_conflict(tmp_path):
    store = launch.LaunchStore(tmp_path / "x.db")
    doc = store.create(launch.new_project(SERUM))
    store.save(doc, 1, "touch")
    with pytest.raises(launch.Conflict):
        store.save(doc, 1, "touch")


@needs_build
def test_one_full_round_from_task_to_decision():
    project = client.post("/api/launch/projects", json=SERUM).json()
    assert project["status"] == "research" and project["director"]["owner"] == "buyer"
    lines = [json.loads(line) for line in client.post(f"/api/launch/projects/{project['id']}/research", params={"use_llm": False}).text.splitlines()]
    roles = {event.get("tool"): event["role"] for event in lines if event["type"] == "tool_end"}
    assert roles == {"market_insight": "buyer", "mismatch_card": "buyer", "ask_veterans": "zhihu"}
    project = lines[-1]["project"]
    assert project["status"] == "choose" and project["buyer"]["aspect"] == "texture_feel"
    assert {row["aspect"] for row in project["buyer"]["candidates"]} >= {"texture_feel", "price"}
    assert project["zhihu"]["status"] == "skipped"  # no Access Secret in tests: said, not hidden
    assert {row["text"] for row in project["baseline_check"]["remove"]} == {"销量第一", "7 天见效"}
    url = f"/api/launch/projects/{project['id']}"

    assert client.post(url + "/choose", json={"version": project["version"], "aspect": "smell"}).status_code == 422
    chosen = client.post(url + "/choose", json={"version": project["version"], "aspect": "texture_feel"}).json()
    assert chosen["status"] == "review"
    revision = chosen["revisions"][-1]
    assert revision["id"] == "V1" and "水のようなテクスチャー" in revision["lead"] and "7" not in revision["lead"]
    assert revision["baseline"] == CURRENT_LEAD
    diagnosis = revision["diagnosis"]
    assert diagnosis["status"] == "ready" and diagnosis["reason"] and diagnosis["buyer"]["quote"]
    trace = client.get(f"/api/agent/runs/{chosen['run_id']}").json()
    assert diagnosis["buyer"]["evidence_id"] in {row["id"] for row in trace["evidence"]}
    assert any(fact["text"] == "水状" for fact in revision["lead_facts"])
    assert client.post(url + "/choose", json={"version": project["version"], "aspect": "texture_feel"}).status_code == 409

    # new facts: V1 goes stale and its approval is refused
    changed = client.post(url + "/facts", json={"version": chosen["version"], "product_facts": FACTS + "\n香味：无香料"}).json()
    assert changed["revisions"][-1]["id"] == "V2" and changed["revisions"][0]["stale"]
    stale = client.post(url + "/approve", json={"version": changed["version"], "revision": "V1", "reviewer": "小林"})
    assert stale.status_code == 409
    approved = client.post(url + "/approve", json={"version": changed["version"], "revision": "V2", "reviewer": "小林"}).json()
    assert approved["status"] == "execute" and approved["experiment"]["revision"] == "V2"
    started = client.post(url + "/experiment", json={"version": approved["version"], "method": "amazon_mye",
                                                     "asin": "B0DEMO0001", "metric_id": "conversion_rate"}).json()
    assert started["status"] == "observe"
    report = {"version": started["version"], "control_sample": 100, "control_value": 8.0, "variant_sample": 100,
              "variant_value": 5.0, "period": "2026-11-01 至 2026-11-28", "platform_result": "none"}
    assert client.post(url + "/observations", json=report).status_code == 422
    observed = client.post(url + "/observations", json={**report, "source": "Seller Central 管理实验报告"}).json()
    observation = observed["observations"][-1]
    result = observation["assessment"]
    assert result["verdict"] == "insufficient" and result["difference"] == -3.0 and result["metric_id"] == "conversion_rate"
    assert observation["revision"] == "V2" and observation["platform_result"] == "none"
    assert observation["simulated"] is False
    assert result.get("ci_pp") is None and result.get("p_value") is None
    decided = client.post(url + "/decision", json={"version": observed["version"], "decision": "adopt", "note": "老板想要"}).json()
    assert decided["status"] == "done" and decided["decisions"][-1]["differs"] is True
    share = client.get(url + "/share").json()
    assert "证据不足" in share["text"] and "100" not in share["text"] and "3.0" not in share["text"]
    history = client.get(url).json()["history"]
    assert [row["kind"] for row in history] == ["create", "research", "choose", "facts", "approve", "experiment", "observe", "decide"]

    example = client.post(url + "/observations", json={**report, "version": decided["version"],
                                                        "source": "演示报告", "simulated": True}).json()
    assert example["observations"][-1]["simulated"] is True
    assert example["observations"][-2]["simulated"] is False
    assert "用模拟数据演示" in client.get(url + "/share").json()["text"]


@needs_build
def test_listing_baseline_can_be_added_after_diagnosis_and_must_differ():
    project = client.post("/api/launch/projects", json={**SERUM, "current_lead": ""}).json()
    url = f"/api/launch/projects/{project['id']}"
    lines = client.post(url + "/research", params={"use_llm": False}).text.splitlines()
    project = json.loads(lines[-1])["project"]
    chosen = client.post(url + "/choose", json={"version": project["version"], "aspect": "texture_feel"}).json()
    revision = chosen["revisions"][-1]
    assert not revision["baseline"] and revision["diagnosis"]["status"] == "needs_baseline"
    missing = client.post(url + "/approve", json={"version": chosen["version"], "revision": revision["id"], "reviewer": "小林"})
    assert missing.status_code in (409, 422)

    same = client.post(url + "/baseline", json={"version": chosen["version"], "current_lead": revision["lead"]}).json()
    assert same["revisions"][-1]["diagnosis"]["status"] == "same_baseline"
    risky = client.post(url + "/baseline", json={"version": same["version"], "current_lead": "销量第一"}).json()
    assert risky["revisions"][-1]["diagnosis"]["status"] == "risky_baseline"
    assert client.post(url + "/approve", json={"version": risky["version"], "revision": risky["revisions"][-1]["id"],
                                               "reviewer": "小林"}).status_code == 409
    updated = client.post(url + "/baseline", json={"version": risky["version"], "current_lead": CURRENT_LEAD}).json()
    assert updated["revisions"][-1]["diagnosis"]["status"] == "ready" and updated["revisions"][-1]["baseline"] == CURRENT_LEAD
    assert all(row["stale"] for row in updated["revisions"][:-1])


@needs_build
def test_missing_fact_blocks_the_listing_with_a_reason():
    project = client.post("/api/launch/projects", json={**SERUM, "product_facts": "商品名称：烟酰胺面部精华"}).json()
    lines = client.post(f"/api/launch/projects/{project['id']}/research", params={"use_llm": False}).text.splitlines()
    project = json.loads(lines[-1])["project"]
    assert project["status"] == "choose"
    blocked = client.post(f"/api/launch/projects/{project['id']}/choose", json={"version": project["version"], "aspect": "texture_feel"}).json()
    assert blocked["block"] == "needs_facts" and blocked["director"]["owner"] == "listing" and not blocked["revisions"]
