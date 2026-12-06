"""Record the public 上新任务 example: one real run of the four roles for the Japanese serum, then every step after it.

    python showcase/workbench/prepare-launch.py            (needs .env with ZHIHU_ACCESS_SECRET)
    python showcase/workbench/prepare-launch.py --reuse-research  (rebuild from the existing recorded research)

Writes showcase/workbench/launch.json: the roles, the stream of the research step, and the project as it stands after
each action. demo.js replays them in order. The Amazon experiment figures are simulated and marked as such on the page.
"""
import json
import sys
import tempfile
from pathlib import Path

from app import launch
from app.agent.runner import Agent
from app.config import Settings
from app.store import Store

OUTPUT = Path("showcase/workbench/launch.json")
FACTS = "商品名称：烟酰胺面部精华\n容量：30 mL\n质地：水状"
PRESET = {"product_text": "烟酰胺面部精华 30 mL，7 天见效，销量第一", "market": "JP", "category": "beauty",
          "question": "日本站面部精华上新，商品页应该先讲质地，还是性价比？", "product_facts": FACTS,
          "current_lead": "30 mLのナイアシンアミド配合美容液。"}
OBSERVATION = {"control_sample": 100, "control_value": 8.0, "variant_sample": 100, "variant_value": 5.0,
               "source": "模拟 Amazon 管理实验报告（非真实店铺数据）", "period": "演示时段", "platform_result": "none"}

store = Store(Settings.from_env())
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    agent = Agent(store, runs_dir=root / "runs")
    launches = launch.LaunchStore(root / "launch.db")
    project = launches.create(launch.new_project({**PRESET, "demo": True}))
    created = launch.view(project)
    if "--reuse-research" in sys.argv:
        recording = json.loads(OUTPUT.read_text(encoding="utf-8"))
        recorded_project = launch.new_project(recording["preset"])
        if launch.research_payload(project) != launch.research_payload(recorded_project):
            sys.exit("商品、市场或调研问题已变更，请重新录制调研。")
        trace, stream = recording["trace"], recording["stream"]
        agent.runs_dir.mkdir()
        (agent.runs_dir / f"{trace['run_id']}.json").write_text(json.dumps(trace, ensure_ascii=False), encoding="utf-8")
        launch.apply_research(project, trace, store)
        researched = launch.view(launches.save(project, created["version"], "research"))
    else:
        events = list(launch.run_research(project, agent, store, launches, use_llm=True))
        researched = events[-1]["project"]
        trace, stream = agent.load(researched["run_id"]), events[:-1]
    veterans = next(step for step in trace["steps"] if step["tool"] == "ask_veterans")
    if veterans["status"] != "ok" and "--allow-snapshot" not in sys.argv:
        sys.exit(f"知乎过来人没有实时数据（{veterans['summary']}），演示数据未写入。")
    assert researched["status"] == "choose" and researched["buyer"]["aspect"] == "texture_feel"

    def step(call):
        return launch.view(call(launches.get(project["id"])))

    chosen = step(lambda p: launch.choose(p, "texture_feel", agent, store, launches, p["version"]))
    assert chosen["status"] == "review"
    approved = step(lambda p: launch.approve(p, chosen["revisions"][-1]["id"], "小林", True, "", launches, p["version"]))
    started = step(lambda p: launch.start_experiment(p, {"method": "amazon_mye", "metric_id": "conversion_rate"}, launches, p["version"]))
    observed = step(lambda p: launch.observe(p, OBSERVATION, launches, p["version"]))
    decisions, shares = {}, {}
    for decision in launch.DECISIONS:
        doc = json.loads(json.dumps(launches.get(project["id"])))
        scratch = launch.LaunchStore(root / f"{decision}.db")
        scratch.create(doc)
        result = launch.view(launch.decide(doc, decision, "", scratch, doc["version"]))
        decisions[decision] = result
        shares[decision] = launch.share_draft(result)

out = {"preset": PRESET, "observation": OBSERVATION, "meta": launch.metadata(), "trace": trace, "stream": stream,
       "snapshots": {"created": created, "researched": researched, "chosen": chosen, "approved": approved,
                     "started": started, "observed": observed}, "decisions": decisions, "shares": shares}
OUTPUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
print("launch.json", researched["run_id"], researched["buyer"]["title"], len(researched["zhihu"]["tips"]), "条知乎提醒",
      observed["observations"][-1]["assessment"]["headline"])
