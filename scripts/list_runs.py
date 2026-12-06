"""Lists the agent's tool names and the recently saved runs (for picking replays while reworking the page)."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
names = set()
for name in ("tools.py", "tools_open.py", "tools_plus.py", "tools_selection.py"):
    text = (ROOT / "app" / "agent" / name).read_text(encoding="utf-8")
    names |= set(re.findall(r'name\s*=\s*"([a-z_]+)"', text)) | set(re.findall(r'^\s*"name":\s*"([a-z_]+)"', text, re.M))
print("tools:", sorted(names))

runs = sorted((ROOT / "build" / "agent_runs").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
print("runs:", len(runs))
out = []
for path in runs[:400]:
    try:
        trace = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a half-written file
        continue
    task = trace.get("task") or {}
    views = trace.get("views") or {}
    research = views.get("research") or {}
    content = views.get("content") or {}
    out.append({"file": path.name, "scenario": task.get("scenario"), "market": task.get("market"), "goal": research.get("goal"),
                "draft": bool(content.get("draft")), "release": bool(views.get("audience_focus")), "task": re.sub(r"\s+", " ", task.get("task") or "")[:40],
                "events": len(trace.get("events") or []), "tools": sorted({e.get("tool") for e in trace.get("events") or [] if e.get("type") == "tool_end"})})
(ROOT / "build" / "runs_index.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
seen = set()
for row in out:
    key = (row["scenario"], row["goal"], row["draft"], row["release"])
    if key in seen:
        continue
    seen.add(key)
    print(json.dumps(row, ensure_ascii=True))
