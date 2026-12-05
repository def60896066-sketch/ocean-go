"""Package the existing German inquiry analysis with its reusable quotation brief."""
import json
from pathlib import Path

from app import preflight, research
from app.config import Settings
from app.store import Store

source = Path("build/agent_runs/20261202-111936-0ee428.json")
trace = json.loads(source.read_text(encoding="utf-8"))
trace["run_id"] += "-research"
trace["task"]["research_goal"] = "qualification"
trace["task"]["question"] = "德国采购商的空气炸锅询盘里，哪些条件已经明确，报价前还需要向买家和工厂确认什么？"
preset = {key: trace["task"][key] for key in ("task", "scenario", "market", "category", "inquiry", "product_text", "question", "research_goal")}
ledger = {row["id"]: row for row in trace["evidence"]}
study = research.build(trace["task"], trace["views"], ledger)
trace["views"]["research"] = study
trace["views"]["content"] = research.qualification_content(trace["views"].get("content"), study)
trace["report"]["sections"] = [section for section in trace["report"]["sections"] if section["id"] != "copy"]
for event in trace["events"]:
    if event["type"] == "task":
        event.update(task=trace["task"], run_id=trace["run_id"])

assert study["grade"] == "B" and study["reply"] and study["followup"]
task = trace["task"]
checklist = preflight.check(Store(Settings.from_env()), task["scenario"], task["market"], task["category"], task["product_text"],
                            study["reply"], task["inquiry"], known_evidence=list(ledger))
payload = {"preset": preset, "trace": trace, "checklist": checklist}
Path("showcase/workbench/research-trade.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
