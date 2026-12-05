"""The two external-service clients with a fake transport, so auth headers, caching and error handling are
verified without any network access or real credential."""
from __future__ import annotations

import json

import pytest

from app.config import Settings
from app.llm import LLMClient, LLMError
from app.zhihu import FileCache, ZhihuClient, ZhihuError, ingest

SECRET = {"zhihu_access_secret": "secret-for-tests", "zhihu_api_base": "https://example.invalid"}


class Recorder:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, method, url, headers, params, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params, "body": body})
        status, payload = self.replies.pop(0)
        return status, payload


@pytest.fixture
def cache(tmp_path):
    return FileCache(tmp_path / "cache")


def test_unconfigured_client_reports_state_without_calling_out(cache):
    client = ZhihuClient(Settings(), cache, transport=Recorder([]))
    result = client.search_zhihu("美妆")
    assert result["configured"] is False and "ZHIHU_ACCESS_SECRET" in result["next_step"]
    assert client.answer([{"role": "user", "content": "hi"}])["configured"] is False
    assert ingest(client, [("q", "beauty")])["ok"] is False


def test_search_sends_bearer_and_timestamp_and_parses_data(cache):
    transport = Recorder([(200, {"Code": 0, "Message": "success", "Data": {"Items": [{"Title": "t", "ContentText": "a <em>b</em>", "Url": "https://z/1", "ContentID": "1"}]}})])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    result = client.search_zhihu("美妆", count=99)
    call = transport.calls[0]
    assert call["url"].endswith("/api/v1/content/zhihu_search")
    assert call["headers"]["Authorization"] == "Bearer secret-for-tests"
    assert call["headers"]["X-Request-Timestamp"].isdigit()
    assert call["params"] == {"Query": "美妆", "Count": 10}  # the API caps Count at 10
    assert result["configured"] and result["data"]["Items"][0]["Title"] == "t"


def test_second_identical_call_is_served_from_cache(cache):
    reply = (200, {"Code": 0, "Data": {"Items": []}})
    transport = Recorder([reply, reply])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    first = client.hot(30)
    second = client.hot(30)
    assert len(transport.calls) == 1
    assert first["cached"] is False and second["cached"] is True


def test_api_error_codes_become_zhihu_error(cache):
    transport = Recorder([(200, {"Code": 30001, "Message": "rate limit exceeded"})])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    with pytest.raises(ZhihuError) as info:
        client.quota()
    assert info.value.code == 30001
    assert info.value.as_dict() == {"code": 30001, "message": "rate limit exceeded"}


def test_http_error_is_reported_not_swallowed(cache):
    transport = Recorder([(502, {"unexpected": True})])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    with pytest.raises(ZhihuError):
        client.global_search("news")


def test_answer_extracts_openai_style_content(cache):
    transport = Recorder([(200, {"id": "x", "choices": [{"message": {"role": "assistant", "content": "带引用的回答", "reasoning_content": "…"}}]})])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    result = client.answer([{"role": "user", "content": "问题"}], "zhida-thinking-1p5")
    assert transport.calls[0]["body"] == {"model": "zhida-thinking-1p5", "messages": [{"role": "user", "content": "问题"}], "stream": False}
    assert result["content"] == "带引用的回答"


def test_ingest_deduplicates_and_strips_highlights(cache, tmp_path):
    item = lambda cid: {"ContentID": cid, "Title": f"t{cid}", "ContentText": f"<em>{cid}</em> body", "Url": f"https://z/{cid}", "VoteUpCount": 3}  # noqa: E731
    transport = Recorder([(200, {"Code": 0, "Data": {"Items": [item("a"), item("b")]}}), (200, {"Code": 0, "Data": {"Items": [item("a")]}})])
    client = ZhihuClient(Settings(**SECRET), FileCache(tmp_path / "cache"), transport)
    target = tmp_path / "snippets.jsonl"
    first = ingest(client, [("美妆", "beauty"), ("护肤", "beauty")], target)
    assert first["items_seen"] == 3 and first["added"] == 2 and first["total"] == 2
    second = ingest(client, [("护肤", "beauty")], target)
    assert second["added"] == 0
    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and "<em>" not in lines[0]


LLM = {"llm_base_url": "https://llm.invalid/v1", "llm_api_key": "k", "llm_model": "m"}


def test_llm_unconfigured_raises_a_clear_error(tmp_path):
    client = LLMClient(Settings(), FileCache(tmp_path / "c"), transport=Recorder([]))
    assert client.configured is False
    with pytest.raises(LLMError, match="LLM 未配置"):
        client.chat([{"role": "user", "content": "hi"}])


def test_llm_parses_fenced_json_and_caches(tmp_path):
    transport = Recorder([(200, {"choices": [{"message": {"content": '```json\n{"a": 1}\n```'}}]})])
    client = LLMClient(Settings(**LLM), FileCache(tmp_path / "c"), transport)
    assert client.chat_json("s", "u") == {"a": 1}
    assert client.chat_json("s", "u") == {"a": 1}
    assert len(transport.calls) == 1
    assert transport.calls[0]["headers"]["Authorization"] == "Bearer k"
    assert transport.calls[0]["body"]["model"] == "m"


def test_llm_invalid_json_and_http_errors(tmp_path):
    transport = Recorder([(200, {"choices": [{"message": {"content": "not json"}}]}), (500, {"error": "boom"})])
    client = LLMClient(Settings(**LLM), FileCache(tmp_path / "c"), transport)
    with pytest.raises(LLMError, match="JSON"):
        client.chat_json("s", "u")
    with pytest.raises(LLMError, match="500"):
        client.chat_json("s", "u")


def test_zhida_error_shape_and_circuit_breaker(cache):
    """直答 returns OpenAI-style errors; a 30001 asks the free quota API, and when the quota is spent the
    bucket stays quiet for a long time; the other buckets are not affected."""
    transport = Recorder([(400, {"error": {"message": "model not found", "code": "model_not_found"}}), (200, {"Code": 30001, "Message": "limit"}),
                          (200, {"Code": 0, "Data": [{"APIID": "zhihu_search", "RemainingQuota": 0}]})])
    client = ZhihuClient(Settings(**SECRET), cache, transport)
    with pytest.raises(ZhihuError) as error:
        client.answer([{"role": "user", "content": "q"}])
    assert error.value.code == "model_not_found" and "model not found" in error.value.message
    with pytest.raises(ZhihuError) as limited:
        client.search_zhihu("a")
    assert str(limited.value.code) == "30001" and transport.calls[-1]["url"].endswith("/api/v1/quota") and transport.calls[-1]["params"] == {"APIIDs": "zhihu_search"}
    assert client.tripped("zhihu_search") and not client.tripped("global_search")
    with pytest.raises(ZhihuError) as again:
        client.search_zhihu("b")  # not sent: the breaker answers
    assert len(transport.calls) == 3 and str(again.value.code) == "30001" and "额度已用完" in again.value.message


def test_a_frequency_limit_is_waited_out_and_tried_once_more(cache):
    """30001 also means "too fast". When the quota API says the day's quota is still there, the client waits
    and sends the call again: once, never in a loop. If that fails too the bucket rests for half a minute."""
    def paced(replies):
        now, waits = [1_000.0], []

        def sleep(seconds):
            waits.append(seconds)
            now[0] += seconds
        return ZhihuClient(Settings(**SECRET, zhihu_retry_wait_s=20, zhihu_min_interval_s=2.5), cache, Recorder(replies), clock=lambda: now[0], sleep=sleep), now, waits

    limited = (200, {"Code": 30001, "Message": "rate limit exceeded"})
    quota_left = (200, {"Code": 0, "Data": [{"APIID": "zhihu_search", "RemainingQuota": 4999}]})
    ok = (200, {"Code": 0, "Data": {"Items": [{"Title": "t"}]}})
    client, now, waits = paced([limited, quota_left, limited, quota_left, ok, ok])
    with pytest.raises(ZhihuError, match="rate limit exceeded"):
        client.search_zhihu("first")  # tripped, waited twenty seconds, sent again, tripped again: given up
    assert [call["url"].rsplit("/", 1)[-1] for call in client.transport.calls] == ["zhihu_search", "quota", "zhihu_search", "quota"] and waits == [20.0]
    assert client.tripped("zhihu_search") and not client.tripped("question_answers") and not client.tripped("global_search")
    with pytest.raises(ZhihuError, match="频率限制"):
        client.search_zhihu("second")  # answered by the breaker, not sent
    assert len(client.transport.calls) == 4
    now[0] += 31  # half a minute later
    assert client.search_zhihu("third")["data"] == {"Items": [{"Title": "t"}]} and len(client.transport.calls) == 5
    client, _, waits = paced([limited, quota_left, ok, ok])
    assert client.search_zhihu("once more")["cached"] is False and waits == [20.0] and not client.tripped("zhihu_search")  # the second attempt went through
    assert client.hot(5)["data"] == {"Items": [{"Title": "t"}]}  # and the quota API's own call was never held


def test_calls_to_one_api_are_spaced_and_others_are_not_held(cache):
    """知乎搜索, 问题发现, 直答 and a Filter-carrying 全网搜索 take the strict interval, an unfiltered 全网搜索
    the loose one; each wait is measured from the previous call to the same API."""
    now, waits = [1_000.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    ok = (200, {"Code": 0, "Data": {"Items": []}})
    client = ZhihuClient(Settings(**SECRET, zhihu_min_interval_s=2.5), cache, Recorder([ok] * 7), clock=lambda: now[0], sleep=sleep)
    client.search_zhihu("a")
    client.search_zhihu("b")      # 2.5 s after the first search
    client.global_search("a")     # another API: not held
    now[0] += 0.4
    client.global_search("b")     # loose: 1.0 s since the previous global search
    now[0] += 1.0
    client.global_search("c", 20, 'host=="www.tkww.hk"')  # strict: 2.5 s since the previous global search
    client.question_answers("https://www.zhihu.com/question/1")  # another API: not held
    now[0] += 0.5
    client.question_recommendations("主题")  # the same API group as question_answers: 2.5 s since it
    assert waits == pytest.approx([2.5, 0.6, 1.5, 2.0]) and len(client.transport.calls) == 7
    plain = ZhihuClient(Settings(**SECRET), cache, Recorder([ok, ok]), clock=lambda: 1_000.0, sleep=waits.append)
    plain.search_zhihu("x")
    plain.search_zhihu("y")
    assert len(waits) == 4  # Settings built directly does not pace: tests with a fake transport never wait


def test_pacing_is_on_for_the_service_and_off_when_settings_are_built_directly(monkeypatch):
    monkeypatch.setenv("ZHIHU_MIN_INTERVAL_S", "")
    monkeypatch.setenv("ZHIHU_RETRY_WAIT_S", "")
    settings = Settings.from_env()
    assert settings.zhihu_min_interval_s == 2.5 and settings.zhihu_retry_wait_s == 20  # what the live API was measured to accept
    monkeypatch.setenv("ZHIHU_MIN_INTERVAL_S", "4")
    monkeypatch.setenv("ZHIHU_RETRY_WAIT_S", "nonsense")
    assert Settings.from_env().zhihu_min_interval_s == 4.0 and Settings.from_env().zhihu_retry_wait_s == 20
    assert Settings().zhihu_min_interval_s == 0 and "secret" not in json.dumps(settings.zhihu_public()) and settings.zhihu_public()["configured"] is False


# ---------------------------------------------------------------- provider settings (阿里云百炼) and request bounds
BAILIAN = {"LLM_PROVIDER": "bailian", "DASHSCOPE_API_KEY": "sk-ws-test", "BAILIAN_MODEL": "deepseek-v4.1-flash",
           "BAILIAN_BASE_URL": "https://ws-x.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/", "BAILIAN_ENABLE_THINKING": "false",
           "BAILIAN_MAX_TOKENS": "8192", "BAILIAN_TIMEOUT_SECONDS": "300"}


def test_bailian_variable_names_are_understood_without_rewriting_the_env_file(monkeypatch):
    for name, value in BAILIAN.items():
        monkeypatch.setenv(name, value)
    settings = Settings.from_env()
    assert settings.llm_configured and settings.llm_provider == "bailian" and settings.llm_model == "deepseek-v4.1-flash"
    assert settings.llm_base_url == "https://ws-x.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"  # the trailing slash would double up
    assert settings.llm_timeout_s == 300 and settings.llm_max_tokens == 8192 and settings.llm_extra_body == {"enable_thinking": False}
    assert "sk-ws-test" not in json.dumps(settings.llm_public(), ensure_ascii=False) and settings.llm_public()["provider"] == "bailian"


def test_generic_names_win_and_thinking_is_sent_only_when_asked(monkeypatch):
    monkeypatch.setenv("BAILIAN_BASE_URL", "https://ws-x.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("BAILIAN_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-ws-bailian")
    settings = Settings.from_env()  # the bailian family, but no explicit thinking switch
    assert settings.llm_configured and settings.llm_extra_body == {} and settings.llm_base_url.endswith("/compatible-mode/v1")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-generic")
    monkeypatch.setenv("LLM_MODEL", "some-model")
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"enable_thinking": true, "seed": 7}')
    settings = Settings.from_env()
    assert settings.llm_api_key == "sk-generic" and settings.llm_model == "some-model" and settings.llm_extra_body == {"enable_thinking": True, "seed": 7}
    monkeypatch.setenv("LLM_EXTRA_BODY", "{not json")
    assert Settings.from_env().llm_extra_body == {}  # a malformed value is ignored, not fatal
    monkeypatch.delenv("BAILIAN_BASE_URL")
    monkeypatch.delenv("BAILIAN_MODEL")
    monkeypatch.delenv("DASHSCOPE_API_KEY")
    monkeypatch.setenv("LLM_PROVIDER", "bailian")  # the family alone falls back to the public Beijing endpoint
    monkeypatch.setenv("BAILIAN_API_KEY", "sk-ws-other")
    monkeypatch.delenv("LLM_API_KEY")
    monkeypatch.delenv("LLM_BASE_URL")
    monkeypatch.delenv("LLM_MODEL")
    assert Settings.from_env().llm_base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"


def test_request_carries_extra_parameters_and_respects_the_token_ceiling(tmp_path):
    settings = Settings(llm_base_url="https://llm.invalid/v1", llm_api_key="sk-test-secret-key", llm_model="m", llm_timeout_s=300, llm_extra_body={"enable_thinking": False}, llm_max_tokens=1000)
    transport = Recorder([(200, {"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}),
                          (200, {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}),
                          (200, {"choices": [{"message": {"role": "assistant", "content": "ok-thinker"}, "finish_reason": "stop"}]})])
    client = LLMClient(settings, FileCache(tmp_path / "c"), transport)
    assert client.chat([{"role": "user", "content": "hi"}], max_tokens=2500) == "ok"
    body = transport.calls[0]["body"]
    assert body["max_tokens"] == 1000 and body["enable_thinking"] is False and body["model"] == "m" and transport.calls[0]["headers"]["Authorization"] == "Bearer sk-test-secret-key"
    assert "sk-test-secret-key" not in json.dumps(body)  # the key travels in the header only
    message = client.chat_tools([{"role": "user", "content": "go"}], [{"type": "function", "function": {"name": "f", "parameters": {}}}], max_tokens=800)
    assert message["tool_calls"][0]["function"]["name"] == "f" and transport.calls[1]["body"]["enable_thinking"] is False and transport.calls[1]["body"]["max_tokens"] == 800
    # the same words asked with other extra parameters are a different request, not a cache hit
    other = LLMClient(Settings(llm_base_url="https://llm.invalid/v1", llm_api_key="k", llm_model="m", llm_extra_body={"enable_thinking": True}), FileCache(tmp_path / "c"), transport)
    assert other.chat([{"role": "user", "content": "hi"}], max_tokens=2500) == "ok-thinker" and len(transport.calls) == 3


def test_output_that_is_only_reasoning_or_truncated_is_never_used(tmp_path):
    settings = Settings(llm_base_url="https://llm.invalid/v1", llm_api_key="k", llm_model="m")
    reasoning_only = (200, {"choices": [{"message": {"content": "", "reasoning_content": "让我想想…"}, "finish_reason": "stop"}]})
    thinking = LLMClient(settings, FileCache(tmp_path / "a"), Recorder([reasoning_only, reasoning_only]))
    with pytest.raises(LLMError, match="BAILIAN_ENABLE_THINKING=false"):
        thinking.chat([{"role": "user", "content": "hi"}])
    with pytest.raises(LLMError, match="思考过程"):  # and the planner is told too, so it falls back to the rule plan
        thinking.chat_tools([{"role": "user", "content": "plan"}], [{"type": "function", "function": {"name": "f", "parameters": {}}}])
    cut = LLMClient(settings, FileCache(tmp_path / "b"), Recorder([(200, {"choices": [{"message": {"content": "{\"ok\": tr"}, "finish_reason": "length"}]})]))
    with pytest.raises(LLMError, match="截断"):
        cut.chat_json("s", "u")
    empty = LLMClient(settings, FileCache(tmp_path / "c"), Recorder([(200, {"choices": [{"message": {"content": "  "}, "finish_reason": "stop"}]})]))
    with pytest.raises(LLMError, match="空内容"):
        empty.chat([{"role": "user", "content": "hi"}])
