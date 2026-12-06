"""Checks the public demo before it is deployed: no secrets, no "not configured" runs, numbers that agree.

    python scripts/check_showcase.py

Exit code 1 with a list of problems; prints nothing secret.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOW = ROOT / "showcase"
WB = SHOW / "workbench"
SECRET_NAMES = ("ZHIHU_ACCESS_SECRET", "DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "LLM_API_KEY", "ZHIHU_OAUTH_APP_KEY", "GT_LAYA_SERVER_TOKEN")


def env_secrets() -> list[str]:
    values = [os.environ.get(name, "") for name in SECRET_NAMES]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() in SECRET_NAMES:
                values.append(value.strip())
    return [value for value in values if len(value) >= 12]


def main() -> int:
    problems = []
    files = [path for path in SHOW.rglob("*") if path.is_file() and path.suffix in {".json", ".js", ".html", ".css"}]
    secrets = env_secrets()
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        if any(secret in text for secret in secrets):
            problems.append(f"{path.relative_to(ROOT)}：含有 .env 里的密钥")
        if re.search(r"sk-[A-Za-z0-9]{20,}", text):
            problems.append(f"{path.relative_to(ROOT)}：疑似 API Key（sk-…）")

    health = json.loads((WB / "health.json").read_text(encoding="utf-8"))
    if not health.get("replay"):
        problems.append("health.json 没有 replay 说明：页面顶栏会显示“未配置”")
    for key in ("base_url", "api_base"):
        if key in json.dumps(health):
            problems.append(f"health.json 带了 {key}：线上不需要接口地址")

    traces = list(json.loads((WB / "traces.json").read_text(encoding="utf-8")).values())
    traces += [json.loads((WB / name).read_text(encoding="utf-8"))["trace"]
               for name in ("research.json", "research-trade.json", "research-kindle.json", "launch.json")]
    manifest = WB / "plus-manifest.json"  # the open-world example and the reruns of its follow-ups (prepare-plus.py)
    plus = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    examples = {name: json.loads((WB / f"{name}.json").read_text(encoding="utf-8"))["trace"]
                for name in plus.get("research", [])}
    traces += list(examples.values())
    required = {"research-open": {"open_draft", "landed_cost"}, "research-compare": {"market_compare"}}
    for name, tools in required.items():
        present = {step["tool"] for step in (examples.get(name) or {}).get("steps", []) if step["status"] in ("ok", "degraded")}
        if tools - present:
            problems.append(f"{name} 缺少新版工具回放：{'、'.join(sorted(tools - present))}")
    if plus:
        recorded = json.loads((WB / "followups.json").read_text(encoding="utf-8"))
        known = {trace["run_id"] for trace in traces}
        for run_id, turns in recorded.items():
            if run_id not in known:
                problems.append(f"followups.json 的追问属于不在演示里的运行 {run_id}")
            for text, events in turns.items():
                if not events or events[-1]["type"] not in ("answer", "rerun"):
                    problems.append(f"追问「{text}」没有录到回答")
        for run_id, questions in plus.get("defaults", {}).items():
            if run_id not in known or any(text not in recorded.get(run_id, {}) for text in questions):
                problems.append(f"运行 {run_id} 的预填追问缺少可回放的记录")
    for trace in traces:
        for event in trace["events"]:
            note = event.get("note") or ""
            if event.get("type") == "tool_end" and ("Access Secret 未配置" in note or "离线快照" in note):
                problems.append(f"{trace['run_id']} · {event['tool']}：{note[:60]}")

    rows = health.get("voice_rows")
    landing = (SHOW / "index.html").read_text(encoding="utf-8") + (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    shown = set(re.findall(r"(\d,\d{3}) 条日语", landing)) | set(re.findall(r"<b>(\d,\d{3})</b><span>条日语", landing))
    if rows and shown - {f"{rows:,}"}:
        problems.append(f"页面上的日语评论数 {sorted(shown)} 和数据 {rows:,} 不一致")
    for word in ("静态样例", "不会调用线上模型", "未调用线上模型", "不对应公开的真实用户评论"):
        if word in landing or word in (SHOW / "app.js").read_text(encoding="utf-8"):
            problems.append(f"介绍页还有原型说法：「{word}」")

    if problems:
        print("演示检查没有通过：")
        for problem in problems:
            print("  -", problem)
        return 1
    print(f"演示检查通过：{len(files)} 个文件，{len(traces)} 次运行，评论数 {rows:,}。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
