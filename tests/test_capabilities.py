"""The capability registry: the page's navigation and step pages are generated from it, so it has to be right
before anything is drawn, and switching a capability on or off has to work without touching page code."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import capabilities
from app.capabilities import Registry, RegistryError
from app.main import app

client = TestClient(app)


def test_every_step_has_something_to_do_and_old_links_point_one_way():
    caps = capabilities.registry.capabilities
    for stage in capabilities.registry.stages:
        assert any(cap["kind"] == "step" and cap["stage"] == stage["id"] for cap in caps), stage["id"]
    legacy = [name for cap in caps for name in cap.get("legacy") or []]
    assert len(legacy) == len(set(legacy)), "two capabilities must not claim the same old link"
    for cap in caps:  # what a seller reads on the page is there for every capability
        assert cap["name"] and cap["summary"], cap["id"]
        if cap["kind"] == "step":
            assert cap["verb"] and cap["gain"], cap["id"]


def test_by_default_everything_is_on_and_needs_are_reported_in_words():
    payload = capabilities.registry.payload({"reviews": True, "llm": False, "zhihu": False}, cohort=99)
    by_id = {cap["id"]: cap for cap in payload["capabilities"]}
    assert all(cap["enabled"] for cap in payload["capabilities"])
    assert by_id["selection"]["ready"] is True and by_id["selection"]["missing"] == []
    assert by_id["zhihu"]["ready"] is False and by_id["zhihu"]["missing"] == ["zhihu"]
    assert payload["features"]["zhihu"] == {"ready": False, **capabilities.FEATURES["zhihu"]}
    assert "hint" in payload["features"]["llm"]  # the page says what is missing, it does not show an error


def test_rollout_and_switches(tmp_path):
    source = """version: 1
stages:
  - {{id: s, name: 一步, decision: 定什么, output: 拿到什么}}
handoffs: {{}}
capabilities:
  - {{id: a, kind: step, stage: s, name: 甲, verb: 做, enabled: {enabled}, rollout: {rollout}}}
  - {{id: b, kind: step, stage: s, name: 乙, verb: 做}}
"""
    path = tmp_path / "caps.yaml"

    def registry(enabled, rollout):
        path.write_text(source.format(enabled=enabled, rollout=rollout), encoding="utf-8")
        return Registry(path)

    assert [cap["enabled"] for cap in registry(True, 100).resolve(cohort=99)] == [True, True]
    gradual = registry(True, 30)
    assert gradual.resolve(cohort=29)[0]["enabled"] is True and gradual.resolve(cohort=30)[0]["enabled"] is False
    assert registry(False, 100).resolve(cohort=0)[0]["enabled"] is False  # retired: no cohort sees it
    assert gradual.resolve(cohort=99, forced_on={"a"})[0]["enabled"] is True  # an override beats the percentage
    assert gradual.resolve(cohort=0, forced_off={"a", "b"})[0]["enabled"] is False  # and beats "on"


def test_a_mistake_is_found_when_the_module_loads(tmp_path):
    def broken(capability: str):
        path = tmp_path / "caps.yaml"
        path.write_text("version: 1\nstages:\n  - {id: s, name: 一步, decision: 定什么, output: 拿到什么}\nhandoffs: {thing: {name: 东西}}\n"
                        "capabilities:\n  - " + capability + "\n", encoding="utf-8")
        with pytest.raises(RegistryError):
            Registry(path)
    broken("{id: a, kind: step, stage: nowhere, name: 甲, verb: 做}")
    broken("{id: a, kind: step, stage: s, name: 甲, verb: 做, needs: [nope]}")
    broken("{id: a, kind: step, stage: s, name: 甲, verb: 做, produces: [unknown]}")
    broken("{id: a, kind: step, stage: s, name: 甲, verb: 做, rollout: 101}")
    broken("{id: a, kind: step, stage: s, name: 甲}")
    broken("{id: a, kind: magic, name: 甲}")


def test_cohort_cookie_is_stable_and_bounded():
    assert Registry.cohort_of("42") == 42 and Registry.cohort_of("0") == 0 and Registry.cohort_of("99") == 99
    for damaged in (None, "", "abc", "100", "-1"):
        assert 0 <= Registry.cohort_of(damaged) <= 99


def test_api_decides_per_browser_and_honours_the_environment():
    first = client.get("/api/capabilities")
    assert first.status_code == 200
    cohort = first.cookies.get(capabilities.COHORT_COOKIE)
    assert cohort is not None and 0 <= int(cohort) <= 99  # a first visit draws a number and keeps it
    pinned = TestClient(app)  # a browser that has already drawn its number
    pinned.cookies.set(capabilities.COHORT_COOKIE, "7")
    again = pinned.get("/api/capabilities")
    assert again.cookies[capabilities.COHORT_COOKIE] == "7"  # keeps it rather than drawing again
    body = again.json()
    assert {stage["id"] for stage in body["stages"]} == {"select", "buyer", "write", "ship"}
    assert all(cap["enabled"] for cap in body["capabilities"])
    assert set(body["features"]) == {"reviews", "llm", "zhihu"} and all(set(row) == {"ready", "name", "hint"} for row in body["features"].values())
    assert "api_key" not in json.dumps(body) and "secret" not in json.dumps(body)


def test_environment_can_retire_or_force_a_capability_without_a_deploy(monkeypatch):
    monkeypatch.setenv("OCEAN_CAPS_OFF", "selection, distribute")
    monkeypatch.setenv("OCEAN_CAPS_ON", "no-such-capability")
    by_id = {cap["id"]: cap for cap in client.get("/api/capabilities").json()["capabilities"]}
    assert by_id["selection"]["enabled"] is False and by_id["distribute"]["enabled"] is False
    assert by_id["research"]["enabled"] is True


def test_the_pages_offline_copy_matches_the_yaml():
    if not capabilities.EXPORT_PATH.exists():
        pytest.skip("run python -m app.capabilities --export")
    assert json.loads(capabilities.EXPORT_PATH.read_text(encoding="utf-8")) == capabilities.registry.export()
