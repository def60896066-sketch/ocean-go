import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.assistant import create_router
from app.config import Settings
from app.llm import LLMClient
from app.zhihu import FileCache


def make_client(tmp_path, transport, *, configured=True):
    settings = Settings(llm_base_url="https://example.invalid/v1", llm_api_key="test-key" if configured else "",
                        llm_model="deepseek-v4.1-flash")
    app = FastAPI()
    app.include_router(create_router(LLMClient(settings, cache=FileCache(tmp_path), transport=transport)))
    return TestClient(app)


def test_assistant_sends_recent_turns_and_returns_usage_without_caching(tmp_path):
    def transport(method, url, headers, params, body, timeout):
        assert method == "POST" and url.endswith("/v1/chat/completions")
        assert headers["Authorization"] == "Bearer test-key"
        assert body["model"] == "deepseek-v4.1-flash"
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][1:] == [
            {"role": "user", "content": "我卖围巾"},
            {"role": "assistant", "content": "目标市场是哪里？"},
            {"role": "user", "content": "日本"},
        ]
        return 200, {"choices": [{"message": {"content": "先验证日本站需求"}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 25, "completion_tokens": 7, "total_tokens": 32}}

    client = make_client(tmp_path, transport)
    status = client.get("/api/assistant/status")
    assert status.json() == {"configured": True, "model": "deepseek-v4.1-flash"}
    result = client.post("/api/assistant/chat", json={
        "question": " 日本 ", "history": [{"question": "我卖围巾", "answer": "目标市场是哪里？"}],
    })
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert result.json()["answer"] == "先验证日本站需求"
    assert result.json()["usage"] == {"prompt_tokens": 25, "completion_tokens": 7, "total_tokens": 32}
    assert not list(tmp_path.iterdir())


def test_assistant_rejects_empty_question_and_reports_missing_model(tmp_path):
    def transport(*args):
        pytest.fail("The provider should not be called")

    client = make_client(tmp_path, transport, configured=False)
    assert client.post("/api/assistant/chat", json={"question": "  "}).status_code == 422
    assert client.post("/api/assistant/chat", json={"question": "你好"}).status_code == 503


@pytest.mark.parametrize(("upstream", "expected"), [(401, 502), (429, 429), (None, 504)])
def test_assistant_sanitizes_provider_errors(tmp_path, upstream, expected):
    def transport(*args):
        if upstream is None:
            raise requests.Timeout("upstream-private-detail")
        return upstream, {"error": "upstream-private-detail"}

    client = make_client(tmp_path, transport)
    result = client.post("/api/assistant/chat", json={"question": "你好"})
    assert result.status_code == expected
    assert "upstream-private-detail" not in result.text
