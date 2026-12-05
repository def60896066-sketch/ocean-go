import pandas as pd

from app.agent.evidence import EvidenceLedger
from app.agent.planner import parse_task
from app.audience import focus_for, scoped_audience
from app.scenario import load_scenarios


def test_serum_example_has_its_own_facts_only_for_the_original_input():
    scenario = load_scenarios()["ecommerce"]
    example = scenario.examples[0]
    task = parse_task({"task": example["task"]})
    assert task["product_facts"] == example["product_facts"]
    assert task["readings"]["product_facts"] == "示例资料"
    assert focus_for(scenario, task, "JP", "beauty")["id"] == "JP-serum"

    different_item = parse_task({"task": example["task"], "product_text": "睫毛修护精华 10 mL"})
    assert different_item["product_facts"] is None
    assert focus_for(scenario, different_item, "JP", "beauty") is None
    assert focus_for(scenario, task, "DE", "beauty") is None


def test_scoped_feedback_counts_nearby_mentions_and_registers_the_quote():
    scenario = load_scenarios()["ecommerce"]
    focus = scenario.raw["audience_focus"][0]
    rows = [
        ("marc-a", "美容液はさらさらしています。美容液はさらっとしている。"),
        ("marc-copy", "美容液はさらさらしています。美容液はさらっとしている。"),
        ("marc-b", "美容液を買いました。シャンプーの香りが好きです。"),
        ("marc-c", "まつ毛美容液の使用感がよかったです。"),
        ("marc-d", "美容液の香りには驚きました。"),
        ("marc-e", "シャンプーはさらさらした使用感です。"),
    ]
    frame = pd.DataFrame([{"kind": "review", "language": "ja", "source": "amazon", "voice_id": voice_id,
                           "text": review, "url": None} for voice_id, review in rows])
    ledger = EvidenceLedger()
    result = scoped_audience(frame, scenario.detector, focus, ledger)
    assert (result["scanned"], result["matched"]) == (5, 3)
    insights = {item["aspect"]: item for item in result["insights"]}
    assert {key: item["mentions"] for key, item in insights.items()} == {"texture_feel": 1, "scent": 1}
    texture = insights["texture_feel"]
    assert texture["voice_id"] == "marc-a"
    assert ledger.items[texture["evidence_id"]]["text"] == texture["quote"]
