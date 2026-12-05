"""Record the open-market and market comparison demos and their follow-ups.

    python showcase/workbench/prepare-plus.py            (after prepare-research.py: it reads research.json)

Writes
    research-open.json      韩国 · 宠物烘干箱: research, landed cost and a Korean draft
    research-compare.json   蓝牙耳机: compare Japan, South Korea and the US
    research-rerun-*.json   what a "换到 X 市场" follow-up runs, one file per recorded rerun
    followups.json          {run_id: {follow-up text: [events]}} for every suggested follow-up of the two research runs

Refuses to write when a Zhihu-backed step ran without live data (the judges would see "未配置"); --allow-snapshot
overrides that for a local look.
"""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from app.agent.followup import FollowUp
from app.agent.runner import Agent, json_safe
from app.config import Settings
from app.store import Store

OUT = Path("showcase/workbench")
OPEN_PRESET = {
    "task": "研究问题：在韩国卖宠物烘干箱，商品页先讲什么？上架前要查什么？", "scenario": "ecommerce", "market": "KR", "category": "other",
    "research_goal": "positioning", "product_text": "宠物烘干箱 静音 自动控温 50L", "product_facts": "容量 50L\n噪音 40dB\n自动控温",
    "unit_cost": 380, "weight_kg": 6,
    "question": "在韩国卖宠物烘干箱，商品页先讲什么？上架前要查什么？",
}
COMPARE_PRESET = {
    "task": "研究问题：蓝牙耳机出海，日本、韩国、美国先做哪个市场？", "scenario": "ecommerce", "market": "JP",
    "category": "wireless", "markets": ["JP", "KR", "US"], "research_goal": "market_select",
    "product_text": "蓝牙耳机 主动降噪 续航 30 小时", "product_facts": "", "unit_cost": 60, "weight_kg": 0.2,
    "question": "蓝牙耳机出海，日本、韩国、美国先做哪个市场？",
}
PRICE_CHIP = {"kind": "ask", "label": "试算 25 万韩元的毛利", "text": "如果卖 25 万韩元，能赚多少？"}


def stale(trace: dict) -> list[str]:
    return [f"{e['tool']}: {e.get('note')}" for e in trace["events"]
            if e["type"] == "tool_end" and e.get("zhihu") and e["status"] == "skipped"]


def put(name: str, data) -> None:
    (OUT / name).write_text(json.dumps(json_safe(data), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


store = Store(Settings.from_env())
allow = "--allow-snapshot" in sys.argv
with TemporaryDirectory() as directory:
    agent = Agent(store, runs_dir=Path(directory))
    runs = {}
    for name, preset in (("research-open", OPEN_PRESET), ("research-compare", COMPARE_PRESET)):
        final = agent.run_to_end(preset, use_llm=True)
        trace = agent.load(final["run_id"])
        problems = stale(trace)
        if problems and not allow:
            sys.exit(f"{name} 没有实时知乎数据，未写入：\n  " + "\n  ".join(problems))
        runs[name] = {"preset": preset, "trace": trace}
        print(name, trace["run_id"], [s["tool"] + ":" + s["status"] for s in trace["steps"]], flush=True)

    serum = json.loads((OUT / "research.json").read_text(encoding="utf-8"))["trace"]
    (Path(directory) / f"{serum['run_id']}.json").write_text(json.dumps(serum, ensure_ascii=False), encoding="utf-8")
    recorded, reruns, defaults = {}, {}, {}
    opened = runs["research-open"]["trace"]
    opened["views"]["followups"] = [PRICE_CHIP, *(opened["views"].get("followups") or [])]
    for trace in (serum, opened, runs["research-compare"]["trace"]):
        chips = (trace.get("views") or {}).get("followups") or []
        recorded[trace["run_id"]] = {}
        defaults[trace["run_id"]] = []
        for chip in chips:
            use_llm = chip != PRICE_CHIP and chip["kind"] not in ("rerun", "compare")
            events = list(FollowUp(agent).run(trace["run_id"], chip["text"], use_llm=use_llm))
            last = events[-1]
            print("  followup", trace["run_id"][-6:], chip["kind"], chip["text"], "->", last["type"], flush=True)
            if last["type"] not in ("answer", "rerun"):
                continue
            if chip == PRICE_CHIP and (last["type"] != "answer" or not any("[COST-KR]" in line for line in last["lines"])):
                sys.exit("韩元毛利追问没有录到落地成本结果")
            recorded[trace["run_id"]][chip["text"]] = events
            if last["type"] == "answer":
                defaults[trace["run_id"]].append(chip["text"])
            if last["type"] == "rerun":
                payload = last["payload"]
                rerun = agent.run_to_end({**payload}, use_llm=True)
                rerun_trace = agent.load(rerun["run_id"])
                if stale(rerun_trace) and not allow:
                    sys.exit(f"重跑 {payload.get('market')} 没有实时知乎数据，未写入")
                name = f"research-rerun-{len(reruns) + 1}"
                reruns[name] = {"preset": payload, "trace": rerun_trace}
        defaults[trace["run_id"]].extend(text for text in recorded[trace["run_id"]] if text not in defaults[trace["run_id"]])
    for name, sample in {**runs, **reruns}.items():
        put(f"{name}.json", sample)
    put("followups.json", recorded)
    put("plus-manifest.json", {"research": [*runs, *reruns], "defaults": defaults})
    print("done", list(reruns))
