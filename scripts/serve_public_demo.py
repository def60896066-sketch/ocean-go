"""Run an isolated, low-cost public Ocean go workbench on loopback."""
from __future__ import annotations

import hmac
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from contextlib import closing
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from time import monotonic, time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "build" / "public-demo"
STATE.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ["LAUNCH_DB"] = str(STATE / "bootstrap.db")
os.environ["SELECTION_LIVE"] = "0"

from app.config import Settings

# Use the workspace credential only through clients with a shared call limit.
provider_settings = Settings.from_env()
for name in ("LLM_API_KEY", "DASHSCOPE_API_KEY", "BAILIAN_API_KEY"):
    os.environ[name] = ""

import requests
import uvicorn
from fastapi import Request
from fastapi.responses import JSONResponse

from app import main
from app.agent import Agent
from app.launch import LaunchStore
from app.llm import LLMClient, LLMError
from app.zhihu import FileCache, ZhihuError, default_transport

COOKIE = "ocean_guest"
COOKIE_AGE = 3 * 86400
BEIJING = timezone(timedelta(hours=8))
GUEST = ContextVar("guest")
IDENTITY = re.compile(r"([0-9a-f]{32})\.([0-9a-f]{64})")
BAILIAN_DAILY_LIMIT = 60
BAILIAN_GUEST_LIMIT = 12
ASSISTANT_HISTORY_CHARS = 12000
secret_file = STATE / "session.key"
try:
    with secret_file.open("xb") as handle:
        handle.write(secrets.token_bytes(32))
except FileExistsError:
    pass
SESSION_KEY = secret_file.read_bytes()


def sign(guest: str) -> str:
    return hmac.digest(SESSION_KEY, guest.encode("ascii"), "sha256").hex()


@lru_cache(maxsize=128)
def guest_services(guest: str):
    folder = STATE / "guests" / guest
    llm = LLMClient(writing_settings, cache=FileCache(folder / "llm-cache"), transport=bailian_transport)
    return Agent(main.store, llm=llm, runs_dir=folder / "runs"), LaunchStore(folder / "launch.db")


class GuestService:
    def __init__(self, index: int):
        self.index = index

    def __getattr__(self, name: str):
        return getattr(guest_services(GUEST.get())[self.index], name)


main.agent = GuestService(0)
main.launches = GuestService(1)
main.app.router.on_startup.clear()
main.zhihu.cache = FileCache(STATE / "zhihu-cache")


def bailian_transport(method, url, headers, params, body, timeout):
    day = datetime.now(BEIJING).date().isoformat()
    guest = GUEST.get()
    # Reserve a call before contacting Bailian, including attempts that time out.
    with closing(sqlite3.connect(STATE / "assistant-usage.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS usage (day TEXT, guest TEXT, calls INTEGER, PRIMARY KEY (day, guest))")
        db.execute("BEGIN IMMEDIATE")
        total, personal = db.execute(
            "SELECT COALESCE(SUM(calls), 0), COALESCE(MAX(CASE WHEN guest = ? THEN calls END), 0) "
            "FROM usage WHERE day = ?", (guest, day),
        ).fetchone()
        if total >= BAILIAN_DAILY_LIMIT or personal >= BAILIAN_GUEST_LIMIT:
            raise LLMError("评审版今日的百炼调用额度已用完，请明天再试。", status=429)
        db.execute(
            "INSERT INTO usage VALUES (?, ?, 1) ON CONFLICT (day, guest) DO UPDATE SET calls = calls + 1",
            (day, guest),
        )

    try:
        return default_transport(method, url, headers, params, body, timeout)
    except requests.RequestException as error:
        raise LLMError("百炼暂时无法访问，请稍后再试。") from error


def assistant_transport(method, url, headers, params, body, timeout):
    messages = body["messages"]
    chars = sum(len(message["content"]) for message in messages)
    while chars > ASSISTANT_HISTORY_CHARS and len(messages) > 2:
        first_turn = messages[1:3]
        chars -= sum(len(message["content"]) for message in first_turn)
        messages = [messages[0], *messages[3:]]
    return bailian_transport(method, url, headers, params, {**body, "messages": messages}, timeout)


bailian_url = urlsplit(provider_settings.llm_base_url)
bailian_host = bailian_url.hostname or ""
is_bailian = bailian_url.scheme == "https" and (
    bailian_host.endswith(".maas.aliyuncs.com") or bailian_host in {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"}
)
writing_settings = replace(
    provider_settings, llm_api_key=provider_settings.llm_api_key if is_bailian else "",
    llm_model="deepseek-v4.1-flash", llm_provider="bailian",
    llm_extra_body={"enable_thinking": False}, llm_max_tokens=2500,
)
main.app.state.workbench_llm_settings = writing_settings
main.app.state.assistant_llm = LLMClient(replace(writing_settings, llm_max_tokens=768), transport=assistant_transport)

QUOTA_BY_PATH = {
    "/api/v1/content/zhihu_search": "zhihu_search",
    "/api/v1/content/global_search": "global_search",
    "/api/v1/content/hot_list": "hot_list",
    "/api/v1/content/question_answers": "question_discovery",
    "/api/v1/user/question_recommendations": "question_discovery",
    "/v1/chat/completions": "zhida_openai",
}
PUBLIC_LIMITS = {"zhihu_search": 200, "global_search": 200, "hot_list": 10, "question_discovery": 30, "zhida_openai": 20}
usage_lock = threading.Lock()
usage_day = None
usage: Counter = Counter()


def free_quota_transport(method, url, headers, params, body, timeout):
    global usage_day
    group = QUOTA_BY_PATH.get(urlsplit(url).path)
    try:
        if not group:
            return default_transport(method, url, headers, params, body, timeout)
        # Check the provider's free allowance before sending a billable request.
        with usage_lock:
            today = datetime.now(BEIJING).date()
            if today != usage_day:
                usage.clear()
                usage_day = today
            if usage[group] >= PUBLIC_LIMITS[group]:
                raise ZhihuError("demo_limit", "公网评审版今日的知乎调用上限已到。")
            quota_url = main.store.settings.zhihu_api_base + "/api/v1/quota"
            quota_headers = {**headers, "X-Request-Timestamp": str(int(time()))}
            status, payload = default_transport("GET", quota_url, quota_headers, {"APIIDs": group}, None, timeout)
            rows = payload.get("Data") or []
            remaining = next((row.get("RemainingQuota") for row in rows if row.get("APIID") == group), None)
            if status != 200 or not isinstance(remaining, int) or remaining <= 2:
                raise ZhihuError("demo_quota", "知乎免费额度不足或暂时无法确认，已暂停这项实时调用。")
            usage[group] += 1
        headers = {**headers, "X-Request-Timestamp": str(int(time()))}
        return default_transport(method, url, headers, params, body, timeout)
    except requests.RequestException as error:
        raise ZhihuError("demo_network", "知乎暂时无法访问，请稍后再试。") from error


main.zhihu.transport = free_quota_transport

request_window = 0
public_mutations = 0
guest_mutations: Counter = Counter()


@main.app.middleware("http")
async def public_workbench(request: Request, call_next):
    global request_window, public_mutations
    path = request.url.path
    if path != "/" and not path.startswith(("/api/", "/auth/zhihu/", "/static/")):
        return JSONResponse({"detail": "页面不存在。"}, status_code=404)
    if path.startswith("/static/"):
        return await call_next(request)

    match = IDENTITY.fullmatch(request.cookies.get(COOKIE, ""))
    known = match and hmac.compare_digest(sign(match[1]), match[2])
    guest = match[1] if known else secrets.token_hex(16)
    counted = request.method == "POST" or path.startswith("/api/zhihu/") and path != "/api/zhihu/quota"
    if counted:
        window = int(monotonic() // 60)
        if window != request_window:
            request_window = window
            public_mutations = 0
            guest_mutations.clear()
        if public_mutations >= 60 or guest_mutations[guest] >= 18:
            return JSONResponse({"detail": "评审版请求较多，请稍后再试。"}, status_code=429,
                                headers={"Retry-After": "60"})
        public_mutations += 1
        guest_mutations[guest] += 1

    token = GUEST.set(guest)
    try:
        response = await call_next(request)
    finally:
        GUEST.reset(token)
    response.headers["Cache-Control"] = "no-store"
    if not known:
        response.set_cookie(COOKIE, f"{guest}.{sign(guest)}", max_age=COOKIE_AGE,
                            secure=True, httponly=True, samesite="lax")
    return response


def serve() -> None:
    connector = None
    if "--tunnel" in sys.argv:
        connector = subprocess.Popen([
            str(STATE / "tools" / "cloudflared.exe"),
            "tunnel", "--no-autoupdate", "--protocol", "http2",
            "run", "--token-file", str(STATE / "tunnel.token"),
        ])
    try:
        uvicorn.run(main.app, host="127.0.0.1", port=8196, proxy_headers=False, access_log=False)
    finally:
        if connector is not None and connector.poll() is None:
            connector.terminate()
            connector.wait()


if __name__ == "__main__":
    serve()
