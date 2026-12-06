"""Command line for the whole pipeline: build everything, then serve.

    python -m app.pipeline build              data -> hashtag counts -> models -> cached insights
    python -m app.pipeline build --retrain    same, retraining the sentiment models
    python -m app.pipeline serve [--port 8000] [--open]

Stage 1 writes build/voice.parquet; stage 2 writes build/models/; stage 3 writes build/insights/.
The grid below is precomputed so the first click in the workbench is instant; any other market and
category is computed on first request and cached the same way.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter

from app import data_loader, sentiment
from app.config import BUILD_DIR, DATASETS, MODELS_DIR
from app.store import Store

GRID_MARKETS = ("JP", "DE", "FR", "ES", "US", "CN")
GRID_CATEGORIES = ("beauty", "home", "wireless", "apparel")
BEAUTY_WORDS = ("beaut", "skin", "makeup", "cosmet", "hair", "nail", "glow", "routine", "serum", "antiag")


def build_hashtags(top: int = 60) -> dict:
    """Count hashtags in the TikTok samples. Input: two parquet files; Output: build/tiktok_hashtags.json."""
    import pyarrow.parquet as pq

    counter: Counter = Counter()
    shofo = DATASETS["shofo"] / "metadata.parquet"
    if shofo.exists():
        for value in pq.read_table(shofo, columns=["hashtags"]).column("hashtags").to_pylist():
            try:
                tags = json.loads(value) if isinstance(value, str) else (value or [])
            except ValueError:
                tags = []
            counter.update(str(tag).strip().lower().lstrip("#") for tag in tags if str(tag).strip())
    octoparse = DATASETS["tiktok"] / "videos.parquet"
    if octoparse.exists():
        for value in pq.read_table(octoparse, columns=["hashtags"]).column("hashtags").to_pylist():
            tags = value.to_pylist() if hasattr(value, "to_pylist") else (value or [])
            counter.update(str(tag).strip().lower().lstrip("#") for tag in tags if str(tag).strip())
    everything = [{"tag": tag, "count": count} for tag, count in counter.most_common()]
    beauty = [item for item in everything if any(word in item["tag"] for word in BEAUTY_WORDS) and item["count"] >= 3][:top]
    result = {
        "all": everything[:top],
        "beauty": beauty,
        "note": f"来自 TikTok 样本（Shofo 元数据与 Octoparse 美妆样本）里出现过的标签，共统计 {sum(counter.values()):,} 次标签提及",
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "tiktok_hashtags.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


def build(retrain: bool = False, skip_data: bool = False, rows: int = 40_000, refresh: bool = False) -> None:
    """data -> hashtags -> models -> cached insights. `refresh` recomputes insights (after a lexicon change)."""
    started = time.time()
    if not skip_data:
        data_loader.build()
    tags = build_hashtags()
    print(f"hashtags: {len(tags['all'])} overall, {len(tags['beauty'])} beauty-related")
    if retrain or not all((MODELS_DIR / f"sentiment_{lang}.joblib").exists() for lang in sentiment.LANGUAGES):
        sentiment.train(rows=rows)
    else:
        print("sentiment models: already trained (use --retrain to retrain)")
    store = Store()
    force = retrain or refresh
    for market in GRID_MARKETS + ("GLOBAL", "VN"):
        for category in (GRID_CATEGORIES if market not in ("GLOBAL", "VN") else ("beauty",)):
            began = time.time()
            try:
                store.insight(market, category, refresh=force)
                print(f"insight {market}/{category}: cached in {time.time() - began:.1f}s")
            except Exception as error:  # noqa: BLE001 - one bad combination must not stop the build
                print(f"insight {market}/{category}: FAILED {type(error).__name__}: {error}")
    print(f"build finished in {time.time() - started:.0f}s")


def serve(host: str, port: int, *, open_browser: bool = False) -> None:
    import uvicorn

    if not open_browser:
        uvicorn.run("app.main:app", host=host, port=port)
        return

    import threading
    import webbrowser

    browser_host = {"0.0.0.0": "127.0.0.1", "::": "[::1]"}.get(host, host)
    if ":" in browser_host and not browser_host.startswith("["):
        browser_host = f"[{browser_host}]"

    class WorkbenchServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                bound_port = self.servers[0].sockets[0].getsockname()[1]
                url = f"http://{browser_host}:{bound_port}/"
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    server = WorkbenchServer(uvicorn.Config("app.main:app", host=host, port=port))
    server.run()
    if not server.started:
        raise SystemExit(1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build or serve the MVP.")
    parser.add_argument("command", choices=["build", "serve"])
    parser.add_argument("--retrain", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="recompute cached insights (after changing a rule file)")
    parser.add_argument("--skip-data", action="store_true", help="do not rebuild the voice table")
    parser.add_argument("--rows", type=int, default=40_000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--open", action="store_true", help="open the workbench after the server is ready")
    args = parser.parse_args()
    if args.command == "build":
        build(retrain=args.retrain, skip_data=args.skip_data, rows=args.rows, refresh=args.refresh)
    else:
        serve(args.host, args.port, open_browser=args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
