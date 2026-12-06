"""Stage 6, the API. FastAPI service exposing every earlier stage plus the single-page workbench.

Run: python -m app.pipeline serve            (then open http://127.0.0.1:8000/)

Zhihu endpoints wrap app/zhihu.py: they return {"configured": false, ...} without a secret and
{"error": ...} on API errors, so the workbench can show a real state instead of a stack trace.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from app import answers, assistant, capabilities as capability_registry, compare as compare_view
from app import content, distribution, gloss, launch, preflight, release, research, revise, selection
from app.agent import Agent
from app.agent.followup import FollowUp
from app.agent.runner import json_safe
from app.agent.tools import TOOLS
from app.config import STATIC_DIR
from app.store import NotBuilt, Store
from app.zhihu import ZhihuError
from app.zhihu_oauth import OAuthAccessLogFilter, create_router as create_zhihu_oauth_router

app = FastAPI(title="Ocean go · 出海洞察智能体", description="听两边、照镜子、改文案、问过来人：一个带引用校验与审计轨迹的出海智能体", version="0.2.0")
store = Store()
zhihu = store.zhihu  # one client, so the quota circuit breaker is shared by the agent and the proxy endpoints
agent = Agent(store)
app.include_router(assistant.create_router(agent.llm))
app.include_router(create_zhihu_oauth_router(store.settings))
logging.getLogger("uvicorn.access").addFilter(OAuthAccessLogFilter())


@app.on_event("startup")
def warm_review_sides() -> None:
    """Precompute the review sides of the compare and mismatch pages while the service idles, so the first
    click is instant (a side of US/beauty alone takes half a minute; memoised afterwards in the process).

    With a Zhihu secret, the two search-built ends of each scenario's default example are warmed as well:
    about eighty seconds of paced calls on a cold cache, and none on a restart within the cache's six hours."""

    def warm():
        for market in ("JP", "DE", "FR", "ES", "CN", "US"):
            try:
                store.side(market, "beauty")
            except Exception:  # noqa: BLE001 - a warm-up failure must not kill start-up; the request path recomputes
                pass
        if store.zhihu.configured:
            for scenario in store.scenarios.values():
                try:
                    subject = scenario.subject(scenario.default_subject)
                    store.receiver_side(scenario.id, scenario.default_market, subject.id)
                    store.sender_side(scenario.id, scenario.default_market, subject.id)
                except Exception:  # noqa: BLE001 - same: a quota or network problem here is reported when a run asks
                    pass

    threading.Thread(target=warm, daemon=True).start()


@app.exception_handler(NotBuilt)
async def not_built_handler(_, exc: NotBuilt):
    return JSONResponse(status_code=503, content={"detail": f"{exc}。先运行 python -m app.pipeline build"})


def guarded(call):
    """Run a Zhihu call and turn API errors into a JSON payload the page can display."""
    try:
        return call()
    except ZhihuError as error:
        return {"configured": True, "error": error.as_dict(), "hint": "30001 表示触发频率或额度限制；不要连续重试"}


@app.get("/api/health")
def health() -> dict:
    metrics = store.sentiment.metrics.get("models", {})
    llm_settings = getattr(app.state, "workbench_llm_settings", store.settings)
    return {
        "status": "ok" if store.built else "not_built",
        "built": store.built,
        "voice_rows": store.catalog.get("rows") if store.built else None,
        "catalog_built_at": store.catalog.get("generated_at") if store.built else None,
        "sentiment_models": {lang: {"accuracy_on_decisive": m.get("accuracy_on_decisive"), "decisive_share": m.get("decisive_share"), "three_star": m.get("three_star_landing_in_mixed_band")} for lang, m in metrics.items()},
        "sentiment_errors": store.sentiment.errors or None,
        "llm": llm_settings.llm_public(),  # configured, provider, model, bounds: never the key
        "zhihu": store.settings.zhihu_public(),  # configured, pacing: never the secret
        "agent": {"tools": len(TOOLS), "brain": "llm" if llm_settings.llm_configured else "rules"},
    }


@app.get("/api/catalog")
def catalog() -> dict:
    return {"markets": store.markets(), "categories": store.categories(), "sources": store.catalog.get("sources"), "notes": store.catalog.get("notes"), "provenance": store.catalog.get("provenance")}


@app.get("/api/loop")
def loop() -> dict:
    """The business closed loop: input, process and output of every stage, from one YAML file."""
    return store.loop


@app.get("/api/capabilities")
def capability_list(request: Request, response: Response) -> dict:
    """What the page may offer this session: the steps of the workflow and, on each, the capabilities that are on.
    app/rules/capabilities.yaml decides; the reply carries no secret, only whether each need is met."""
    cohort = capability_registry.Registry.cohort_of(request.cookies.get(capability_registry.COHORT_COOKIE))
    response.set_cookie(capability_registry.COHORT_COOKIE, str(cohort), max_age=365 * 24 * 3600, httponly=True, samesite="lax")
    llm_settings = getattr(request.app.state, "workbench_llm_settings", store.settings)
    features = {"reviews": store.built, "llm": llm_settings.llm_configured, "zhihu": store.settings.zhihu_configured}
    forced_off, forced_on = capability_registry.Registry.overrides()
    return capability_registry.registry.payload(features, cohort, forced_off, forced_on)


@app.get("/api/scenarios")
def scenarios() -> dict:
    """The scenario packs the agent can run: 卖货、接单、迎客. One entry per file under app/rules/scenarios/."""
    return {"scenarios": [scenario.public() for scenario in store.scenarios.values()]}


@app.get("/api/insights")
def insights(market: str, category: str = "beauty", refresh: int = 0, domestic: str | None = Query("auto", description="auto / zhihu / amazon_cn（CN 同义）/ 其他市场代码 / 空")) -> dict:
    return store.insight(market, category, refresh=bool(refresh), domestic=domestic or None)


@app.get("/api/compare")
def compare(category: str = "beauty", markets: str = Query("JP,DE,CN")) -> dict:
    """The decision layer: within-market negative ranks, the balanced-sampling evidence, three-part
    hypotheses with stop conditions; cross markets only ranks are compared, never absolute rates."""
    wanted = [m.strip().upper() for m in markets.split(",") if m.strip()]
    if not wanted:
        raise HTTPException(status_code=400, detail="markets 不能为空")
    return compare_view.build(store, category, wanted)


class GenerateRequest(BaseModel):
    market: str = Field(..., examples=["JP"])
    category: str = Field("beauty")
    product_text: str = Field(..., min_length=1, examples=["烟酰胺美白淡斑精华 30ml，临床验证7天见效，销量第一"])
    use_llm: bool = True


@app.post("/api/content/generate")
def generate(request: GenerateRequest) -> dict:
    return content.generate(store, request.market.upper(), request.category, request.product_text,
                            use_llm=request.use_llm, llm=agent.llm if request.use_llm else None)


@app.get("/api/distribution")
def distribution_plan(market: str, category: str = "beauty", scenario: str = "ecommerce") -> dict:
    if scenario not in store.scenarios:
        raise HTTPException(status_code=400, detail=f"没有这个场景：{scenario}")
    return distribution.plan(store, market.upper(), category, scenario)


class ReleasePackageRequest(BaseModel):
    run_id: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    insight_id: str = Field(..., min_length=1, max_length=160)
    facts: str = Field("", max_length=2000, description="每行输入一条已确认的商品事实，可附「｜目标语言译文」")
    use_llm: bool = True
    channel: Literal["amazon_listing"] | None = None


@app.post("/api/distribution/package")
def distribution_package(request: ReleasePackageRequest) -> dict:
    trace = agent.load(request.run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="没有这次运行的记录")
    try:
        return release.build_package(store, trace, request.insight_id, request.facts, llm=agent.llm if request.use_llm else None,
                                     channel=request.channel)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/zhihu/search")
def zhihu_search(q: str = Query(..., min_length=1), count: int = Query(10, ge=1, le=10)) -> dict:
    return guarded(lambda: zhihu.search_zhihu(q, count))


@app.get("/api/zhihu/global")
def zhihu_global(q: str = Query(..., min_length=1), count: int = Query(10, ge=1, le=20), filter: str | None = None) -> dict:
    return guarded(lambda: zhihu.global_search(q, count, filter))


@app.get("/api/zhihu/hot")
def zhihu_hot(limit: int = Query(30, ge=1, le=30)) -> dict:
    return guarded(lambda: zhihu.hot(limit))


@app.get("/api/zhihu/quota")
def zhihu_quota() -> dict:
    return guarded(zhihu.quota)


@app.get("/api/zhihu/answers")
def zhihu_answers(question_url: str = Query(..., min_length=1), offset: int = 0, limit: int = Query(20, ge=1, le=50)) -> dict:
    return guarded(lambda: zhihu.question_answers(question_url, offset, limit))


class AnswerRequest(BaseModel):
    question: str = Field(..., min_length=1)
    model: str = Field("zhida-fast-1p5", pattern="^(zhida-fast-1p5|zhida-thinking-1p5|zhida-agent)$")


@app.post("/api/zhihu/answer")
def zhihu_answer(request: AnswerRequest) -> dict:
    return guarded(lambda: zhihu.answer([{"role": "user", "content": request.question}], request.model))


@app.get("/api/zhihu/domestic")
def zhihu_domestic(category: str = "beauty", refresh: int = 0) -> dict:
    """The Zhihu side of the mismatch card on its own: queries, status (live / partial / snapshot / unavailable), aspects."""
    side = store.zhihu_side(category, refresh=bool(refresh))
    return {**side, "min_rows": store.zhihu_voice.min_rows}


# ---------------------------------------------------------------- agent
class AgentRequest(BaseModel):
    task: str = Field("", max_length=4000, examples=["我在日本亚马逊卖美妆，文案「烟酰胺美白淡斑精华 30ml，临床验证 7 天见效，销量第一」，日本站物流要注意什么？"])
    scenario: str | None = Field(None, description="场景：ecommerce（卖货）、foreign_trade（接单）、gba_life（迎客）；不填则从任务里识别")
    market: str | None = None
    category: str | None = Field(None, description="主题：卖货是品类代码，其他场景是产品线或行业代码；也可以直接写名称")
    product_text: str | None = Field(None, max_length=2000)
    product_facts: str | None = Field(None, max_length=2000, description="产品事实：这一件商品是什么、有什么、没有什么；第一次生成就用上")
    inquiry: str | None = Field(None, max_length=4000, description="接单场景：采购商的询盘原文")
    question: str | None = Field(None, max_length=300)
    research_goal: Literal["positioning", "friction", "distribution", "qualification", "pricing", "compliance", "market_select", "selection"] | None = None
    selection_edits: dict | None = Field(None, description="选品调研：在任务卡上改过的字段（market、product、band、subject、focus），每项优先于句子里的读法")
    markets: list[str] | None = Field(None, max_length=5, description="多市场对比的候选市场代码，2 到 5 个，如 [\"JP\", \"KR\", \"US\"]")
    unit_cost: float | None = Field(None, gt=0, lt=1e7, description="单件成本，人民币（落地成本）")
    weight_kg: float | None = Field(None, gt=0, lt=1000, description="单件重量，公斤")
    sell_price: float | None = Field(None, gt=0, description="打算的当地售价，目标市场货币")
    parent_run_id: str | None = Field(None, max_length=40, description="追问换市场或换品类重跑时，原来那次运行的编号")
    use_llm: bool = True


class FollowUpRequest(BaseModel):
    run_id: str = Field(..., min_length=1, max_length=40)
    text: str = Field(..., min_length=1, max_length=300, examples=["那德国市场呢？", "展开讲讲「质地肤感」的依据", "日本卖美妆大概什么价位？"])
    use_llm: bool = True


class ResearchObservation(BaseModel):
    aspect: str = Field(..., min_length=1, max_length=80)
    outcome: Literal["pending", "supported", "mixed", "rejected"]
    period: str = Field("", max_length=120)
    control_visits: int | None = Field(None, ge=1)
    control_adds: int | None = Field(None, ge=0)
    variant_visits: int | None = Field(None, ge=1)
    variant_adds: int | None = Field(None, ge=0)
    note: str = Field("", max_length=1200)

    @model_validator(mode="after")
    def validate_groups(self):
        counts = (self.control_visits, self.control_adds, self.variant_visits, self.variant_adds)
        if any(value is not None for value in counts):
            if any(value is None for value in counts):
                raise ValueError("请同时填写两版的访问数和加购数。")
            if self.control_adds > self.control_visits or self.variant_adds > self.variant_visits:
                raise ValueError("加购数应为加购的访问次数，不能超过该版访问数。")
        return self


@app.post("/api/agent/runs/{run_id}/research-feedback")
def research_feedback(run_id: str, observation: ResearchObservation) -> dict:
    trace = agent.load(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="没有这次调研的记录。")
    study = (trace.get("views") or {}).get("research") or {}
    try:
        return research.assess_positioning(study, observation.aspect, observation.outcome)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _check(request: AgentRequest) -> dict:
    payload = request.model_dump()
    if request.research_goal == "qualification" and (request.scenario != "foreign_trade" or not (request.inquiry or "").strip()):
        raise HTTPException(status_code=422, detail="报价调研需要选择外贸接单并填写采购商询盘原文。")
    if not any((payload.get("task") or "").strip() or (payload.get(k) or "").strip() for k in ("market", "product_text", "question", "inquiry")):
        raise HTTPException(status_code=422, detail="至少给一句任务描述，或者市场、文案、询盘、问题之一")
    return payload


@app.get("/api/agent/tools")
def agent_tools() -> dict:
    return {"tools": [{"name": t.name, "title": t.title, "description": t.description, "zhihu": t.zhihu, "scenarios": list(t.scenarios), "parameters": t.parameters} for t in TOOLS.values()]}


# ---------------------------------------------------------------- 选品调研（2026-12-05）
SELECTION_EXAMPLES = [
    {"label": "壁挂置物架 · 美国站 15–35 美元", "task": "研究美国站壁挂置物架类目，筛选售价 15–35 美元的产品，重点分析市场需求、竞品数量、评论情况和消费者痛点"},
    {"label": "面部精华 · 美国站 20–40 美元", "task": "研究美国站面部精华类目，筛选售价 20–40 美元的产品，重点分析市场需求、竞品数量、评论情况和消费者痛点"},
]


class SelectionBriefRequest(BaseModel):
    task: str = Field(..., min_length=2, max_length=1000, examples=[SELECTION_EXAMPLES[0]["task"]])
    scenario: str = Field("ecommerce", max_length=40)
    edits: dict | None = Field(None, description="在任务卡上改过的字段：market、product、band（价格带文字）、subject（评论类目）、focus（分析重点）")


def _selection_card_meta(scenario) -> dict:
    """The fixed part of the task card: what the market, review-category and focus controls offer, and the examples."""
    return {"subjects": selection.subject_options(scenario), "markets": scenario.public()["markets"],
            "focus": [{"id": key, "label": label} for key, label in selection.FOCUS_LABELS.items()], "examples": SELECTION_EXAMPLES}


@app.get("/api/selection/brief")
def selection_card() -> dict:
    """Step 1 of 选品调研, before anything is typed: the options the task card offers. POST on the same path reads a sentence."""
    return _selection_card_meta(store.scenario("ecommerce"))


@app.post("/api/selection/brief")
def selection_brief(request: SelectionBriefRequest) -> dict:
    """Step 1 of 选品调研: read the task sentence before anything runs, so the page can show how each field was understood
    and let the user correct it. Rules only: no model, no network."""
    try:
        scenario = store.scenario(request.scenario)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {**_selection_card_meta(scenario), "brief": selection.parse_brief(request.task, scenario, request.edits)}


@app.post("/api/agent/run")
def agent_run(request: AgentRequest) -> dict:
    """Runs the agent to the end and returns the final event (report, validation, evidence, stats)."""
    payload = _check(request)
    return json_safe(agent.run_to_end(payload, use_llm=request.use_llm))  # a NaN here would make the reply unparsable


@app.post("/api/agent/stream")
def agent_stream(request: AgentRequest) -> StreamingResponse:
    """Same as /api/agent/run, streamed as NDJSON: one event per line, so the page can show each step as it happens."""
    payload = _check(request)

    def lines():
        try:
            for event in agent.run(payload, use_llm=request.use_llm):
                yield json.dumps(json_safe(event), ensure_ascii=False, default=str) + "\n"
        except NotBuilt as error:
            yield json.dumps({"type": "error", "message": f"{error}。先运行 python -m app.pipeline build"}, ensure_ascii=False) + "\n"
        except Exception as error:  # noqa: BLE001 - the stream is already open; report instead of cutting it
            yield json.dumps({"type": "error", "message": f"{type(error).__name__}: {str(error)[:300]}"}, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/agent/followup")
def agent_followup(request: FollowUpRequest) -> StreamingResponse:
    """A follow-up on a finished run, streamed as NDJSON. Either an answer (from the run's evidence, or from the few
    tools the question needs), or a `rerun` event with the inputs to run again with one thing changed."""
    def lines():
        try:
            for event in FollowUp(agent).run(request.run_id, request.text, use_llm=request.use_llm):
                yield json.dumps(json_safe(event), ensure_ascii=False, default=str) + "\n"
        except Exception as error:  # noqa: BLE001 - the stream is already open; report instead of cutting it
            yield json.dumps({"type": "error", "message": f"{type(error).__name__}: {str(error)[:300]}"}, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.get("/api/agent/runs")
def agent_runs(limit: int = Query(20, ge=1, le=100)) -> dict:
    return {"runs": agent.recent(limit)}


@app.get("/api/agent/runs/{run_id}")
def agent_run_trace(run_id: str) -> dict:
    trace = agent.load(run_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="没有这次运行的记录")
    return trace


# ---------------------------------------------------------------- the result page: the copy in full, the checks, the rewrite
# The draft is a plain dict: its fields are the scenario's artifact (title/bullets/description, or subject/greeting/body).
class PreflightRequest(BaseModel):
    scenario: str = "ecommerce"
    market: str = Field(..., examples=["JP"])
    category: str = "beauty"
    source_text: str | None = Field(None, max_length=4000, description="原文案、回复草稿或推广文案")
    draft: dict | None = Field(None, description="稿子，可带 [证据编号]；不给就检查原文")
    inquiry: str | None = Field(None, max_length=4000)
    validation: dict | None = Field(None, description="生成这版稿子时的校验结果，有就带上")
    known_evidence: list[str] | None = Field(None, description="本次运行登记过的证据编号；给了就查稿子里的编号在不在里面")
    unsupported: bool = Field(False, description="这版稿子只是原文的语言本地化，没有证据可引：不查出处")
    facts: str | None = Field(None, max_length=2000, description="产品事实：其中的数字不算「原文以外的数字」")


@app.post("/api/preflight")
def preflight_check(request: PreflightRequest) -> dict:
    """One checklist for a piece of copy about to go out; call it again after every edit."""
    try:
        return preflight.check(store, request.scenario, request.market, request.category, request.source_text, request.draft, request.inquiry, request.validation,
                               request.known_evidence, request.unsupported, request.facts)
    except ValueError as error:  # an unknown scenario
        raise HTTPException(status_code=422, detail=str(error)) from error


class ReviseRequest(BaseModel):
    scenario: str = "ecommerce"
    market: str = Field(..., examples=["JP"])
    category: str = "beauty"
    product_text: str = Field(..., min_length=1, max_length=2000)
    draft: dict = Field(..., description="当前的稿子")
    instruction: str = Field("", max_length=1000, description="用户的意见")
    facts: str = Field("", max_length=2000, description="产品事实：这一件商品是什么、有什么、没有什么")
    exclude: list[str] = Field(default_factory=list, description="标成不适用的证据编号，改写时不再引用")
    inquiry: str | None = Field(None, max_length=4000)


@app.post("/api/copy/revise")
def copy_revise(request: ReviseRequest) -> dict:
    """Rewrites the draft on the user's say-so: one model call, a second only if the first fails validation."""
    return revise.revise(store, request.market, request.category, request.product_text, request.draft, request.instruction, request.facts, request.exclude,
                         request.scenario, request.inquiry, llm=agent.llm)


class LocalizeRequest(BaseModel):
    scenario: str = "ecommerce"
    market: str = Field(..., examples=["MO"])
    category: str = "beauty"
    product_text: str = Field(..., min_length=1, max_length=2000)
    inquiry: str | None = Field(None, max_length=4000)


@app.post("/api/copy/localize")
def copy_localize(request: LocalizeRequest) -> dict:
    """Language and sayings only, for a run that could not write a draft: nothing about the receiver is claimed."""
    return revise.localize(store, request.market, request.category, request.product_text, request.scenario, request.inquiry, llm=agent.llm)


# ---------------------------------------------------------------- since 2026-12-02: read it, answer back, ask back, return to Zhihu
class GlossRequest(BaseModel):
    scenario: str = "ecommerce"
    market: str = Field(..., examples=["JP"])
    draft: dict = Field(..., description="当前稿子，可带 [证据编号]")
    source_text: str | None = Field(None, max_length=4000, description="业务人员自己的原文案，用来标出每句改自哪一句")


@app.post("/api/copy/gloss")
def copy_gloss(request: GlossRequest) -> dict:
    """对照稿: what every sentence of a draft in another language says in Chinese, each gloss checked
    (numbers kept, no claim added, coverage complete). One model call, a second only for the sentences that failed."""
    try:
        return json_safe(gloss.gloss(store, request.scenario, request.market.upper(), request.draft, request.source_text, agent.llm))
    except ValueError as error:  # an unknown scenario
        raise HTTPException(status_code=422, detail=str(error)) from error


class QuotesRequest(BaseModel):
    texts: list[str] = Field(..., max_length=40)
    language: str = Field("ja", description="这些外文原话的语言，只用于提示词")


@app.post("/api/gloss/quotes")
def gloss_quotes(request: QuotesRequest) -> dict:
    """Chinese for evidence quoted in another language (a review, a web page): by number, numbers kept."""
    return gloss.gloss_quotes(agent.llm, [text[:600] for text in request.texts], content.LANGUAGE_NAMES.get(request.language, request.language))


class FollowupRequest(BaseModel):
    scenario: str = "foreign_trade"
    market: str = Field(..., examples=["DE"])
    category: str = "appliance"
    product_text: str = Field("", max_length=2000)
    draft: dict = Field(..., description="上一封回复（已经发给对方的）")
    kind: str = Field(..., description="下一封信的场景：no_reply（报价后没回音）、price_pushback（客户说太贵）、after_sample（样品后没下文）")
    inquiry: str | None = Field(None, max_length=4000)
    facts: str = Field("", max_length=2000)
    exclude: list[str] = Field(default_factory=list)


@app.post("/api/copy/followup")
def copy_followup(request: FollowupRequest) -> dict:
    """The next letter after a reply: no answer after the quote, "too expensive", nothing after the sample."""
    return json_safe(revise.followup(store, request.market, request.category, request.product_text, request.draft, request.kind, request.scenario, request.inquiry,
                                     request.facts, request.exclude, llm=agent.llm))


class AnswerDraftRequest(BaseModel):
    scenario: str = "ecommerce"
    market: str = Field("JP")
    question_title: str = Field(..., min_length=1, max_length=300)
    question_url: str | None = Field(None, max_length=500)
    task: dict = Field(default_factory=dict, description="那次运行识别出的任务（scenario_name、market_name、category_name、product_text）")
    evidence: list[dict] = Field(default_factory=list, description="那次运行登记的证据（id、kind、title、text、url）")
    views: dict = Field(default_factory=dict, description="那次运行的视图，用到 mismatch（错位卡）")


@app.post("/api/zhihu/answer-draft")
def zhihu_answer_draft(request: AnswerDraftRequest) -> dict:
    """回到知乎: an answer to a real Zhihu question written from what one run established, every fact tied to
    an evidence id and rendered into linked references. The person publishes it."""
    return json_safe(answers.answer_draft(store, request.scenario, request.market.upper(), request.task, {"title": request.question_title, "url": request.question_url},
                                          request.evidence[:200], request.views, agent.llm))


# ---------------------------------------------------------------- 上新任务：AI 总监调度四个专员（app/launch.py）
launches = launch.LaunchStore()


class LaunchCreate(BaseModel):
    product_text: str = Field(..., min_length=1, max_length=2000, examples=["烟酰胺面部精华 30 mL，7 天见效，销量第一"])
    market: str = Field("JP", max_length=8)
    category: str = Field("beauty", max_length=40)
    question: str = Field(..., min_length=1, max_length=300, examples=["日本站面部精华上新，商品页应该先讲质地，还是性价比？"])
    product_facts: str = Field("", max_length=2000)
    current_lead: str = Field("", max_length=500, description="现在商品页的第一条要点（选填，作测试基线）")
    demo: bool = False
    source: dict | None = Field(None, description="这条任务从哪来：从选品调研交接过来时，带上方向和价格带")


class LaunchVersioned(BaseModel):
    version: int = Field(..., ge=1, description="读到的任务版本；任务已被别人改过时返回 409")


class LaunchChoose(LaunchVersioned):
    aspect: str = Field(..., min_length=1, max_length=80)


class LaunchFacts(LaunchVersioned):
    product_facts: str = Field(..., max_length=2000)


class LaunchBaseline(LaunchVersioned):
    current_lead: str = Field(..., max_length=500)


class LaunchApprove(LaunchVersioned):
    revision: str = Field(..., min_length=1, max_length=10)
    reviewer: str = Field(..., min_length=1, max_length=40)
    approved: bool = True
    note: str = Field("", max_length=500)


class LaunchExperiment(LaunchVersioned):
    asin: str = Field("", max_length=20)
    method: Literal["amazon_mye", "sequential"] = "amazon_mye"
    metric_id: Literal["conversion_rate", "units_per_visitor", "unit_session_percentage"] | None = None
    min_visits: int = Field(100, ge=1, le=1_000_000)
    threshold_pp: float = Field(1.0, gt=0, lt=100)
    threshold_delta: float | None = Field(None, gt=0, allow_inf_nan=False)


class LaunchObservation(LaunchVersioned):
    control_visits: int | None = Field(None, ge=1)
    control_adds: int | None = Field(None, ge=0)
    variant_visits: int | None = Field(None, ge=1)
    variant_adds: int | None = Field(None, ge=0)
    control_value: float | None = Field(None, ge=0, allow_inf_nan=False)
    variant_value: float | None = Field(None, ge=0, allow_inf_nan=False)
    control_sample: int | None = Field(None, ge=1)
    variant_sample: int | None = Field(None, ge=1)
    period: str = Field("", max_length=120)
    control_period: str = Field("", max_length=120)
    variant_period: str = Field("", max_length=120)
    source: str = Field("", max_length=120, description="数据来源，例如 Seller Central 管理实验报告")
    platform_result: Literal["", "variant", "control", "none", "pending"] = ""
    simulated: bool = False
    confounders: list[str] = Field(default_factory=list, max_length=6)
    note: str = Field("", max_length=1200)


class LaunchDecision(LaunchVersioned):
    decision: Literal["adopt", "continue", "revert"]
    note: str = Field("", max_length=1200)


def _check_legacy_baseline(project: dict) -> dict:
    if project["status"] in ("review", "execute") and "current_lead_risks" not in (project.get("baseline_check") or {}):
        return {**project, "baseline_check": launch.baseline_check(store, project)}
    return project


def _project(project_id: str) -> dict:
    project = launches.get(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="没有这个上新任务。")
    return _check_legacy_baseline(project)


def _launch_call(call):
    try:
        return launch.view(call())
    except launch.Conflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (launch.Invalid, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/launch/roles")
def launch_roles() -> dict:
    return launch.metadata()


@app.get("/api/launch/projects")
def launch_list(limit: int = Query(50, ge=1, le=200)) -> dict:
    return {"projects": [launch.view(_check_legacy_baseline(row)) for row in launches.list(limit=limit)]}


@app.post("/api/launch/projects")
def launch_create(request: LaunchCreate) -> dict:
    try:
        return launch.view(launches.create(launch.new_project(request.model_dump())))
    except launch.Invalid as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/launch/projects/{project_id}")
def launch_get(project_id: str) -> dict:
    return {**launch.view(_project(project_id)), "history": launches.history(project_id)}


@app.post("/api/launch/projects/{project_id}/research")
def launch_research(project_id: str, use_llm: bool = True) -> StreamingResponse:
    """买家研究 + 知乎经验，NDJSON 流：每个事件带 role；最后一行是更新后的任务。"""
    project = _project(project_id)

    def lines():
        try:
            for event in launch.run_research(project, agent, store, launches, use_llm=use_llm):
                yield json.dumps(json_safe(event), ensure_ascii=False, default=str) + "\n"
        except launch.Conflict as error:
            yield json.dumps({"type": "error", "status": 409, "message": str(error)}, ensure_ascii=False) + "\n"
        except NotBuilt as error:
            yield json.dumps({"type": "error", "message": f"{error}。先运行 python -m app.pipeline build"}, ensure_ascii=False) + "\n"
        except Exception as error:  # noqa: BLE001 - the stream is open; report instead of cutting it
            yield json.dumps({"type": "error", "message": f"{type(error).__name__}: {str(error)[:300]}"}, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/launch/projects/{project_id}/choose")
def launch_choose(project_id: str, request: LaunchChoose) -> dict:
    return _launch_call(lambda: launch.choose(_project(project_id), request.aspect, agent, store, launches, request.version))


@app.post("/api/launch/projects/{project_id}/facts")
def launch_facts(project_id: str, request: LaunchFacts) -> dict:
    return _launch_call(lambda: launch.update_facts(_project(project_id), request.product_facts, agent, store, launches, request.version))


@app.post("/api/launch/projects/{project_id}/baseline")
def launch_baseline(project_id: str, request: LaunchBaseline) -> dict:
    return _launch_call(lambda: launch.update_baseline(_project(project_id), request.current_lead, store, launches, request.version))


@app.post("/api/launch/projects/{project_id}/approve")
def launch_approve(project_id: str, request: LaunchApprove) -> dict:
    return _launch_call(lambda: launch.approve(_project(project_id), request.revision, request.reviewer, request.approved,
                                               request.note, launches, request.version))


@app.post("/api/launch/projects/{project_id}/experiment")
def launch_experiment(project_id: str, request: LaunchExperiment) -> dict:
    return _launch_call(lambda: launch.start_experiment(_project(project_id), request.model_dump(), launches, request.version))


@app.post("/api/launch/projects/{project_id}/observations")
def launch_observe(project_id: str, request: LaunchObservation) -> dict:
    return _launch_call(lambda: launch.observe(_project(project_id), request.model_dump(), launches, request.version))


@app.post("/api/launch/projects/{project_id}/decision")
def launch_decide(project_id: str, request: LaunchDecision) -> dict:
    return _launch_call(lambda: launch.decide(_project(project_id), request.decision, request.note, launches, request.version))


@app.get("/api/launch/projects/{project_id}/share")
def launch_share(project_id: str) -> dict:
    return launch.share_draft(_project(project_id))


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
