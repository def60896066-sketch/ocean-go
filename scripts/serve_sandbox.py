"""Starts the workbench for a check, without touching the user's own service, history or launch tasks.

    python scripts/serve_sandbox.py --port 8191 [--keys] [--runs 60] [--launch]

Without --keys every credential is pinned empty before any app module loads, so nothing spends real quota and the
page shows what a seller sees before anything is connected. Either way the run history and the launch tasks go to a
scratch directory under build/, and the start-up warm-up (which spends Zhihu quota when a secret is set) is off.

--runs N   copy the N most recent saved runs into the scratch history, so "历史记录" and ?replay=… have something to open
--launch   copy build/launch.db into the scratch directory, so the 上新任务 page has real tasks to show
The service answers on 127.0.0.1 only. Stop it with Ctrl+C; it never kills or reuses port 8180.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CREDENTIALS = (
    "ZHIHU_ACCESS_SECRET", "ZHIHU_OAUTH_APP_ID", "ZHIHU_OAUTH_APP_KEY", "ZHIHU_OAUTH_REDIRECT_URI",
    "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_PROVIDER", "LLM_EXTRA_BODY", "LLM_MAX_TOKENS",
    "DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "BAILIAN_BASE_URL", "BAILIAN_MODEL", "BAILIAN_ENABLE_THINKING", "BAILIAN_MAX_TOKENS", "BAILIAN_TIMEOUT_SECONDS",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8191)
    parser.add_argument("--keys", action="store_true", help="keep the credentials in .env (spends real quota on a run)")
    parser.add_argument("--runs", type=int, default=60, help="how many recent saved runs to copy into the scratch history (0 for none)")
    parser.add_argument("--launch", action="store_true", help="copy build/launch.db so the 上新任务 page has real tasks")
    parser.add_argument("--quiet", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    stamp = time.strftime("%Y%m%d-%H%M%S")
    scratch = ROOT / "build" / f"sandbox-{stamp}"
    (scratch / "runs").mkdir(parents=True, exist_ok=True)
    if not args.keys:
        for name in CREDENTIALS:
            os.environ[name] = ""
    os.environ["LAUNCH_DB"] = str(scratch / "launch.db")
    os.environ.setdefault("SELECTION_LIVE", "0")  # no network for the search-suggestion cache during a check
    if args.runs:
        source = ROOT / "build" / "agent_runs"
        if source.is_dir():
            for path in sorted(source.glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[: args.runs]:
                shutil.copy2(path, scratch / "runs" / path.name)
    if args.launch and (ROOT / "build" / "launch.db").exists():
        shutil.copy2(ROOT / "build" / "launch.db", scratch / "launch.db")

    sys.path.insert(0, str(ROOT))
    import uvicorn  # noqa: E402 - after the environment is pinned

    from app import main as app_main  # noqa: E402

    app_main.agent.runs_dir = scratch / "runs"
    app_main.app.router.on_startup.clear()  # the warm-up would pace dozens of Zhihu calls on a cold cache
    print(f"sandbox {scratch} | keys {'on' if args.keys else 'off'} | runs {len(list((scratch / 'runs').glob('*.json')))} | http://127.0.0.1:{args.port}/", flush=True)
    uvicorn.run(app_main.app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
