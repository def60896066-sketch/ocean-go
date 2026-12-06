"""Live chat for the cross-border workbench assistant."""
from time import perf_counter
from typing import Annotated

import requests
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from app.llm import LLMClient, LLMError


Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Answer = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]
SYSTEM = (
    "你是 Ocean go 的跨境出海小助手，帮卖家梳理选品、目标市场、跨境运营、商品文案和上新步骤。"
    "用用户的语言直接回答，先给结论，再给能执行的下一步。用短段落或简单列表，避免 Markdown 表格。"
    "你只能看到本次对话，不能读取工作台数据、实时联网或执行操作。"
    "不要编造法规、平台政策、数据、来源或商品事实。缺少关键信息时指出缺口。"
)


class Turn(BaseModel):
    question: Question
    answer: Answer


class ChatRequest(BaseModel):
    question: Question
    history: list[Turn] = Field(default_factory=list, max_length=8)


def create_router(llm: LLMClient) -> APIRouter:
    router = APIRouter(prefix="/api/assistant")

    @router.get("/status")
    def status(request: Request, response: Response) -> dict:
        client = getattr(request.app.state, "assistant_llm", llm)
        response.headers["Cache-Control"] = "no-store"
        return {"configured": client.configured, "model": client.settings.llm_model or None}

    @router.post("/chat")
    def chat(payload: ChatRequest, request: Request, response: Response) -> dict:
        client = getattr(request.app.state, "assistant_llm", llm)
        if not client.configured:
            raise HTTPException(503, "AI 助手还没接上。请联系负责系统的人完成接入后再来提问。")

        messages = [{"role": "system", "content": SYSTEM}]
        for turn in payload.history:
            messages.extend([
                {"role": "user", "content": turn.question},
                {"role": "assistant", "content": turn.answer},
            ])
        messages.append({"role": "user", "content": payload.question})

        start = perf_counter()
        try:
            answer, usage = client.chat_with_usage(messages)
        except requests.Timeout:
            raise HTTPException(504, "AI 想得太久了，这次没有答上来。请再问一次。") from None
        except requests.RequestException:
            raise HTTPException(502, "AI 暂时没有回应，稍等一会儿再试。") from None
        except LLMError as error:
            if error.status in (401, 403):
                raise HTTPException(502, "AI 的接入出了问题（密钥或权限不对）。请联系负责系统的人检查。") from None
            if error.status == 429:
                raise HTTPException(429, "问的人有点多，AI 忙不过来。过一会儿再试。") from None
            raise HTTPException(502, "这个问题 AI 没有答完整。可以问得短一点，或者稍后再试。") from None

        response.headers["Cache-Control"] = "no-store"
        return {"answer": answer, "model": client.settings.llm_model, "elapsed_ms": round((perf_counter() - start) * 1000), "usage": usage}

    return router
