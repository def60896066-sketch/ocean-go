"""Build the public research example from the existing offline product sample."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from app.agent.runner import Agent
from app.config import Settings
from app.release import build_package
from app.research import assess_positioning
from app.store import Store

store = Store(Settings.from_env())
example = store.scenarios["ecommerce"].examples[0]
preset = {
    "task": example["task"], "market": "JP", "category": "beauty", "scenario": "ecommerce",
    "research_goal": "positioning", "product_text": example["product_text"],
    "question": "日本站面部精华上新，商品页应该先讲质地，还是性价比？",
    "product_facts": f"{example['product_facts']}\n质地：水状",
}
facts = preset["product_facts"]
with TemporaryDirectory() as directory:
    agent = Agent(store, runs_dir=Path(directory))
    final = agent.run_to_end(preset, use_llm=False)
    trace = agent.load(final["run_id"])
    study = final["views"]["research"]
    # The public demo replays this run: a snapshot or missing secret would show up as "未配置" to the judges.
    sides = [event for event in trace["events"] if event["type"] == "tool_end" and event.get("zhihu")]
    stale = [f"{event['tool']}: {event.get('note')}" for event in sides if event["status"] != "ok"]
    if stale and "--allow-snapshot" not in sys.argv:
        sys.exit("知乎一侧没有实时数据，演示数据未写入：\n  " + "\n  ".join(stale) +
                 "\n确认 .env 里的 ZHIHU_ACCESS_SECRET 后重跑；只想本地看效果加 --allow-snapshot。")
    decision = study["recommendation"]
    assert decision["status"] == "ready_for_test"
    packages = {row["release_id"]: build_package(store, trace, row["release_id"], facts)
                for row in study["findings"] if row.get("release_id")}
    assert packages[decision["release_id"]]["status"] == "ready_for_review"
    followups = {outcome: assess_positioning(study, decision["aspect"], outcome)
                 for outcome in ("pending", "supported", "mixed", "rejected")}
    result = {"preset": preset, "trace": trace, "packages": packages, "facts": facts, "followups": followups}

Path("showcase/workbench/research.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
