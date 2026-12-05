"""Capture the checks for the original draft shown in each recorded content task."""
import json
from pathlib import Path

from app import preflight
from app.config import Settings
from app.store import Store


directory = Path("showcase/workbench")
traces = json.loads((directory / "traces.json").read_text(encoding="utf-8"))
store = Store(Settings())
checks = {}
for scenario, trace in traces.items():
    task = trace["task"]
    content = trace["views"].get("content") or {}
    wording = content.get("wording") or {}
    draft = content.get("draft") or wording.get("draft")
    checks[scenario] = preflight.check(
        store, scenario, task["market"], task["category"], task.get("product_text"),
        draft, task.get("inquiry"), content.get("validation") if content.get("draft") else wording.get("validation"),
        [row["id"] for row in trace["evidence"]], bool(not content.get("draft") and wording.get("draft")),
        task.get("product_facts"),
    )
(directory / "checklists.json").write_text(json.dumps(checks, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
