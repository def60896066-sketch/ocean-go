"""Session-wide test isolation.

`app.config` loads the project .env at import, and anything built with `Settings.from_env()` (the API module's
store, a default ZhihuClient) would then use the real keys on this machine. Tests must not spend real quota or
depend on what the developer has configured, so every credential variable is pinned to an empty string before
any app module is imported. load_dotenv never overrides a variable that already exists, empty or not.
"""
from __future__ import annotations

import os

CREDENTIALS = (
    "ZHIHU_ACCESS_SECRET", "ZHIHU_OAUTH_APP_ID", "ZHIHU_OAUTH_APP_KEY", "ZHIHU_OAUTH_REDIRECT_URI",
    "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_PROVIDER", "LLM_EXTRA_BODY", "LLM_MAX_TOKENS",
    "DASHSCOPE_API_KEY", "BAILIAN_API_KEY", "BAILIAN_BASE_URL", "BAILIAN_MODEL", "BAILIAN_ENABLE_THINKING", "BAILIAN_MAX_TOKENS", "BAILIAN_TIMEOUT_SECONDS",
)
# Zhihu pacing: left to the measured defaults; a developer's .env must not change how tests behave.
for name in ("ZHIHU_MIN_INTERVAL_S", "ZHIHU_RETRY_WAIT_S", "ZHIHU_API_BASE", "ZHIHU_TIMEOUT_S"):
    os.environ[name] = ""

for name in CREDENTIALS:
    os.environ[name] = ""
