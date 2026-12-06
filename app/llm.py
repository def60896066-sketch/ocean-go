"""OpenAI-compatible chat client for the optional LLM layer (智谱 / 阿里云百炼 / any compatible endpoint).

Used by the agent's planner (function calling), its report writer, stage 4 (content production) and the
fallback for 问过来人 when 知乎直答 is unavailable. The service works without it: every other stage is rules
and local models. Configure with LLM_BASE_URL, LLM_API_KEY and LLM_MODEL, or with a provider's own names
(BAILIAN_BASE_URL, DASHSCOPE_API_KEY, BAILIAN_MODEL: see app/config.py Settings.from_env).
Replies are cached by (model, extra parameters, messages) so a repeated demo request costs nothing.

Two things a provider may need beyond the standard fields are carried in every request:
  extra parameters (Settings.llm_extra_body), e.g. {"enable_thinking": false} for a Bailian thinking model;
  a ceiling on max_tokens (Settings.llm_max_tokens), which only ever lowers a call's own bound.
Output the model did not finish (finish_reason "length") or produced only as reasoning is never used.
"""
from __future__ import annotations

import json
import re

import requests

from app.config import CACHE_DIR, Settings
from app.zhihu import FileCache, default_transport

TTL = 86400
FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE | re.IGNORECASE)
THINKING_ONLY = ("LLM 只返回了思考过程，没有正文。这个模型默认开着思考模式：在 .env 里设 BAILIAN_ENABLE_THINKING=false，"
                 "或在 LLM_EXTRA_BODY 里写 {\"enable_thinking\": false}")


class LLMError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class LLMClient:
    def __init__(self, settings: Settings | None = None, cache: FileCache | None = None, transport=default_transport):
        self.settings = settings or Settings.from_env()
        self.cache = cache or FileCache(CACHE_DIR / "llm")
        self.transport = transport

    @property
    def configured(self) -> bool:
        return self.settings.llm_configured

    # ---------- request building ----------
    def _body(self, messages: list[dict], temperature: float, max_tokens: int) -> dict:
        limit = self.settings.llm_max_tokens
        if limit:
            max_tokens = min(max_tokens, limit)
        return {"model": self.settings.llm_model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens, **self.settings.llm_extra_body}

    def _key(self, *parts) -> str:
        return self.cache.key(self.settings.llm_model, self.settings.llm_extra_body, *parts)

    def _post(self, body: dict) -> tuple[dict, dict, dict]:
        """One request. Returns the first choice, its message and the response payload."""
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}", "Content-Type": "application/json"}
        status, payload = self.transport("POST", self.settings.llm_base_url + "/chat/completions", headers, None, body, self.settings.llm_timeout_s)
        if status != 200:
            raise LLMError(f"LLM http {status}: {json.dumps(payload, ensure_ascii=False)[:200]}", status=status)
        try:
            choice = payload["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as error:
            raise LLMError(f"LLM 返回格式异常: {error}") from error
        if not isinstance(message, dict):
            raise LLMError("LLM 返回格式异常：缺少消息对象")
        return choice, message, payload

    @staticmethod
    def _text(choice: dict, message: dict) -> str:
        content = message.get("content")
        if choice.get("finish_reason") == "length":
            raise LLMError("LLM 的输出被 max_tokens 截断了，这段输出不完整，不采用")
        if not isinstance(content, str) or not content.strip():
            if message.get("reasoning_content"):
                raise LLMError(THINKING_ONLY)
            raise LLMError("LLM 返回了空内容")
        return content

    # ---------- three ways to talk ----------
    def chat(self, messages: list[dict], temperature: float = 0.2, max_tokens: int = 2000) -> str:
        if not self.configured:
            raise LLMError("LLM 未配置：在 .env 里设置 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL，或 BAILIAN_BASE_URL、DASHSCOPE_API_KEY、BAILIAN_MODEL")
        key = self._key("chat", messages, temperature, max_tokens)
        hit = self.cache.get(key, TTL)
        if hit is not None:
            return hit
        choice, message, _ = self._post(self._body(messages, temperature, max_tokens))
        text = self._text(choice, message)
        self.cache.put(key, text, TTL)
        return text

    def chat_with_usage(self, messages: list[dict], *, max_tokens: int = 1600) -> tuple[str, dict[str, int]]:
        """Call the model without reading or writing the shared disk cache."""
        if not self.configured:
            raise LLMError("LLM 未配置")
        choice, message, payload = self._post(self._body(messages, 0.3, max_tokens))
        usage = payload.get("usage")
        counts = {}
        if isinstance(usage, dict):
            for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = usage.get(field)
                if type(value) is int and value >= 0:
                    counts[field] = value
        return self._text(choice, message), counts

    def chat_tools(self, messages: list[dict], tools: list[dict], temperature: float = 0.1, max_tokens: int = 800) -> dict:
        """One round of OpenAI-style function calling. Returns the assistant message: {"content", "tool_calls"}.
        Used by the agent planner; 智谱 GLM, 阿里云百炼 and most OpenAI-compatible endpoints support it."""
        if not self.configured:
            raise LLMError("LLM 未配置")
        key = self._key("tools", messages, tools, temperature, max_tokens)
        hit = self.cache.get(key, TTL)
        if hit is not None:
            return hit
        _, message, _ = self._post({**self._body(messages, temperature, max_tokens), "tools": tools, "tool_choice": "auto"})
        tool_calls = message.get("tool_calls") or []
        if not tool_calls and not (message.get("content") or "").strip() and message.get("reasoning_content"):
            raise LLMError(THINKING_ONLY)  # thinking instead of choosing tools: fall back to the rule plan
        result = {"content": message.get("content") or "", "tool_calls": tool_calls}
        self.cache.put(key, result, TTL)
        return result

    def chat_json(self, system: str, user: str, temperature: float = 0.2, max_tokens: int = 2000) -> dict:
        """Asks for JSON and parses it. Raises LLMError when the reply is not a JSON object, and in that case
        also drops the cached reply so the next attempt calls the model again."""
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user + "\n\n只输出一个 JSON 对象，不要加任何解释。"}]
        reply = self.chat(messages, temperature=temperature, max_tokens=max_tokens)
        text = FENCE.sub("", reply.strip()).strip()
        try:
            parsed = json.loads(text)
        except ValueError as error:
            self.cache.delete(self._key("chat", messages, temperature, max_tokens))
            raise LLMError(f"LLM 输出不是合法 JSON: {error}") from error
        if not isinstance(parsed, dict):
            self.cache.delete(self._key("chat", messages, temperature, max_tokens))
            raise LLMError("LLM 输出的 JSON 不是对象")
        return parsed
