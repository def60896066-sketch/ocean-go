"""Finds a saved run of a given research goal anywhere under build/ (for replaying it on the page during a check).

    python scripts/find_run.py selection
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
wanted = sys.argv[1] if len(sys.argv) > 1 else "selection"
found = []
for folder in ("build/agent_runs", "build/workbench-verify-runs", "build/research", "build/selection_page", "build/eval", "showcase/workbench"):
    base = ROOT / folder
    if not base.exists():
        continue
    for path in base.rglob("*.json"):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if len(text) > 30_000_000 or f'"goal": "{wanted}"' not in text and f'"goal":"{wanted}"' not in text:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        traces = []
        if isinstance(data, dict) and data.get("events"):
            traces.append((path.name, data))
        for key in (list(data.values()) if isinstance(data, dict) else []):
            if isinstance(key, dict) and key.get("events"):
                traces.append((f"{path.name}#{key.get('run_id', '')}", key))
        for name, trace in traces:
            if (trace.get("views") or {}).get("research", {}).get("goal") == wanted:
                found.append((name, trace.get("run_id"), (trace.get("task") or {}).get("market"), len(trace.get("events") or [])))
for row in found[:20]:
    print(row)
print("total", len(found))
