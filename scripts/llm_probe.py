"""Check that the configured model can actually be called, with real requests. Costs a few small calls.

Usage:
  python scripts/llm_probe.py                 (reads .env through app.config.Settings, like the service)
  python scripts/llm_probe.py --model NAME    (try another model on the same endpoint)
  python scripts/llm_probe.py --skip tools    (skip function calling)

Prints, for each check, the HTTP outcome, latency and a short excerpt of the answer. Never prints the key:
the configuration is shown the way /api/health shows it. Exit code is the number of failed checks.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.llm import LLMClient, LLMError  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=None, help="try this model instead of the configured one")
    parser.add_argument("--skip", nargs="*", default=[], choices=["models", "plain", "json", "tools"], help="checks to skip")
    args = parser.parse_args()

    settings = Settings.from_env()
    if args.model:
        settings = Settings(**{**settings.__dict__, "llm_model": args.model})
    if not settings.llm_configured:
        print("model not configured: set LLM_BASE_URL / LLM_API_KEY / LLM_MODEL, or BAILIAN_BASE_URL / DASHSCOPE_API_KEY / BAILIAN_MODEL, in .env")
        return 1
    shown = settings.llm_public()
    print("configured:", json.dumps(shown, ensure_ascii=False))
    client = LLMClient(settings, cache=_NoCache(), transport=_timed_transport())
    failures = 0

    def check(name: str, call, ok):
        nonlocal failures
        started = time.time()
        try:
            result = call()
        except LLMError as error:
            failures += 1
            print(f"[BAD] {name}  {time.time() - started:.1f}s  {error}")
            return None
        except requests.RequestException as error:
            failures += 1
            print(f"[BAD] {name}  {time.time() - started:.1f}s  {type(error).__name__}: {str(error)[:160]}")
            return None
        passed = ok(result)
        failures += 0 if passed else 1
        excerpt = json.dumps(result, ensure_ascii=False)[:220] if not isinstance(result, str) else result[:220].replace("\n", " ")
        print(f"[{'ok ' if passed else 'BAD'}] {name}  {time.time() - started:.1f}s  {excerpt}")
        return result

    if "models" not in args.skip:
        def list_models():
            response = requests.get(settings.llm_base_url + "/models", headers={"Authorization": f"Bearer {settings.llm_api_key}"}, timeout=settings.llm_timeout_s)
            if response.status_code != 200:
                raise LLMError(f"GET /models http {response.status_code}: {response.text[:160]}")
            return [item.get("id") for item in response.json().get("data", [])]
        ids = check(f"models (looking for {settings.llm_model})", list_models, lambda ids: settings.llm_model in ids) or []
        print("      models on this endpoint:", ", ".join(ids[:40]) + (" …" if len(ids) > 40 else ""))

    if "plain" not in args.skip:
        check("plain chat", lambda: client.chat([{"role": "user", "content": "用一句话说明什么是 FOB 价格。"}], max_tokens=200), lambda text: bool(text.strip()))

    if "json" not in args.skip:
        check("json reply", lambda: client.chat_json("你只输出 JSON。", '输出 {"ok": true, "city": "深圳"} 这个对象。', max_tokens=200),
              lambda data: data.get("ok") is True and "深圳" in json.dumps(data, ensure_ascii=False))

    if "tools" not in args.skip:
        tool = {"type": "function", "function": {"name": "get_weather", "description": "查询一个城市的天气",
                                                  "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}
        def calls_tools():
            message = client.chat_tools([{"role": "user", "content": "深圳今天天气怎么样？"}], [tool], max_tokens=300)
            name = ((message.get("tool_calls") or [{}])[0].get("function") or {}).get("name")
            arguments = ((message.get("tool_calls") or [{}])[0].get("function") or {}).get("arguments")
            return {"name": name, "arguments": arguments, "content": message.get("content")}
        check("function calling", calls_tools, lambda r: r["name"] == "get_weather" and "深圳" in (r["arguments"] or ""))

    print(f"\n{failures} failed" if failures else "\nall checks ok")
    return failures


class _NoCache:
    """The probe always calls the model for real."""

    @staticmethod
    def key(*parts):
        return "probe"

    def get(self, key, ttl):
        return None

    def put(self, key, value, ttl):
        return None

    def delete(self, key):
        return None


def _timed_transport():
    def transport(method, url, headers, params, body, timeout):
        started = time.time()
        response = requests.request(method, url, headers=headers, params=params, json=body, timeout=timeout)
        try:
            payload = response.json()
        except ValueError:
            payload = {"error": {"message": response.text[:200]}}
        usage = payload.get("usage") or {}
        message = ((payload.get("choices") or [{}])[0] or {}).get("message") or {}
        finish = ((payload.get("choices") or [{}])[0] or {}).get("finish_reason")
        print(f"      -> http {response.status_code}  {time.time() - started:.1f}s  tokens in/out {usage.get('prompt_tokens')}/{usage.get('completion_tokens')}  "
              f"finish={finish}  reasoning={'yes' if message.get('reasoning_content') else 'no'}")
        return response.status_code, payload

    return transport


if __name__ == "__main__":
    raise SystemExit(main())
