"""The agent loop: understand -> plan -> call tools -> write -> validate -> audit.

    task = parse_task(payload)
    plan:   with an LLM, OpenAI-style function calling picks the tools (at most MAX_TOOL_CALLS);
            without one, deterministic_plan(). Either way the `required` steps of the deterministic plan
            that did not run are run afterwards ("补齐必做步骤"), so the report never lacks its backbone.
    write:  deterministic report, or the LLM's report if it validates (one rewrite allowed).
    audit:  every event, tool call, timing, degradation and the full ledger go to build/agent_runs/<id>.json.

run() is a generator of events, so the API can stream progress to the page while the agent works.
No secret ever enters an event: tool arguments are business inputs, and errors are the API's messages.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Iterator

from app import research
from app.agent.composer import deterministic_report, llm_report, validate_report
from app.agent.evidence import EvidenceLedger
from app.agent import followup, reflect
from app.agent.planner import deterministic_plan, parse_task, planner_system
from app.agent.tools import TOOLS, RunContext, run_tool, tools_for
from app.config import BUILD_DIR
from app.llm import LLMClient, LLMError

RUNS_DIR = BUILD_DIR / "agent_runs"
MAX_TOOL_CALLS = 8
STEP_STATUS = {"degraded": "降级", "skipped": "跳过", "error": "失败"}


def _signature(name: str, args: dict) -> str:
    return name + json.dumps(args, ensure_ascii=False, sort_keys=True)


def json_safe(value):
    """The same structure with float NaN and infinities replaced by None. json.dumps writes NaN as "NaN",
    which is not JSON: the browser cannot parse the event or open the saved run. Numbers that could not be
    computed are null, which the pages already handle."""
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, float) and value != value:
        return None
    return value


class Agent:
    def __init__(self, store, llm: LLMClient | None = None, runs_dir: Path = RUNS_DIR):
        self.store = store
        self.llm = llm if llm is not None else LLMClient(store.settings)
        self.runs_dir = Path(runs_dir)

    # ------------------------------------------------------------------ public
    def run(self, payload: dict, use_llm: bool = True) -> Iterator[dict]:
        started = time.time()
        run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        task = parse_task(payload)
        if payload.get("parent_run_id"):
            task["parent_run_id"] = str(payload["parent_run_id"])[:40]  # a follow-up that re-ran the task with one thing changed
        positioning = task["scenario"] == "ecommerce" and task.get("research_goal") == "positioning"
        # research briefs and the open world are planned by rules: their steps are fixed by the question, and the
        # brief's structure depends on every one of them having run (选品调研 is the newest of them, 2026-12-05)
        ruled = (positioning or task.get("research_goal") in ("pricing", "compliance", "market_select", "selection")
                 or task.get("open_market") or task.get("open_subject"))
        llm = self.llm if use_llm and self.llm.configured and not ruled else None
        scenario = self.store.scenarios[task["scenario"]]
        # the model may still translate search terms and read pages when the plan itself is made by rules
        research_llm = self.llm if use_llm and self.llm.configured and (task.get("research_goal") or ruled) else None
        ctx = RunContext(self.store, EvidenceLedger(), llm, task, scenario=scenario, research_llm=research_llm)
        trace = {"run_id": run_id, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "task": task, "events": [], "steps": [],
                 "llm": {"configured": self.llm.configured, "used": llm is not None, "model": self.store.settings.llm_model or None},
                 "zhihu": {"configured": self.store.zhihu.configured}, "reflections": []}

        def emit(event: dict) -> dict:
            event = {"t": round(time.time() - started, 2), **event}
            trace["events"].append(event)
            return event

        yield emit({"type": "task", "run_id": run_id, "task": task,
                    "brain": "llm" if llm else "rules",
                    "brain_label": f"大模型规划（{self.store.settings.llm_model}）" if llm else "规则规划"})

        seen: dict[str, dict] = {}
        if llm is not None:
            yield from self._llm_loop(ctx, llm, seen, emit, trace)
        else:
            plan = deterministic_plan(task)
            yield emit({"type": "plan", "mode": "rules", "steps": [{"tool": p["tool"], "title": TOOLS[p["tool"]].title, "why": p["why"]} for p in plan]})
            queue = list(plan)
            while queue:
                item = queue.pop(0)
                before = len(trace["steps"])
                yield from self._step(ctx, item["tool"], item["args"], item["why"], seen, emit, trace)
                if len(trace["steps"]) > before:
                    yield from self._reflect(ctx, trace["steps"][-1], queue, emit, trace)

        if llm is not None:  # the model planned its own calls; the same review runs once over what it gathered
            queue = []
            for step in list(trace["steps"]):
                yield from self._reflect(ctx, step, queue, emit, trace)
            while queue:
                item = queue.pop(0)
                yield from self._step(ctx, item["tool"], item["args"], item["why"], seen, emit, trace)

        # guardrail: run the required steps the planner skipped
        missing = [p for p in deterministic_plan(task) if p["required"] and not any(s["tool"] == p["tool"] for s in trace["steps"])]
        if missing:
            yield emit({"type": "guardrail", "message": "补齐必做步骤：" + "、".join(TOOLS[p["tool"]].title for p in missing)})
            for item in missing:
                yield from self._step(ctx, item["tool"], item["args"], item["why"] + "（必做步骤补齐）", seen, emit, trace)

        # write and validate
        ctx.results["reflections"] = trace["reflections"]
        succeeded = any(s["status"] == "ok" for s in trace["steps"])
        yield emit({"type": "compose", "message": "撰写报告" + ("（大模型撰写，校验不过退回模板）" if llm and succeeded else "（模板撰写）" if not llm else "（没有一步拿到证据，由模板如实写明各步情况，不劳烦大模型）")})
        required = {"summary", "limits"}
        if (ctx.results.get("mismatch") or {}).get("method"):
            required.add("mismatch")  # a card that could not be built is explained in the summary and limits instead
        if ctx.results.get("veterans") is not None:
            required.add("veterans")
        if task.get("research_goal") == "selection":
            required.add("selection")
        attempts = []
        report = None
        fallback_reason = None
        if llm is not None and not succeeded:
            fallback_reason = "没有任何一步拿到证据：报告由模板如实写明各步情况，不让大模型在无凭无据时写结论"
        if llm is not None and succeeded:
            report, attempts = llm_report(llm, task, trace["steps"], ctx.ledger, required)
        if report is None:
            if attempts:
                fallback_reason = "大模型报告两次都没有通过校验：" + "；".join(p for a in attempts for p in a.get("problems", []))[:300]
            report = deterministic_report(task, ctx.results, trace["steps"])
        validation = validate_report(report, ctx.ledger, required)
        yield emit({"type": "validate", "writer": report["writer"], "attempts": attempts, "validation": validation, "fallback_reason": fallback_reason})

        study = None
        if task.get("research_goal"):
            matches = scenario.detector.matches(task["question"], "zh")
            # In a research question, “值得先讲” is not a reference to price.
            question_aspects = tuple(aspect for aspect, terms in matches.items()
                                     if aspect != "price" or set(terms) - {"值得"})
            study = research.build(task, ctx.results, ctx.ledger.items, question_aspects=question_aspects)
            if study and study["goal"] == "selection":
                # step 2 as the page shows it: every tool with its source, how many rows it returned and how long it took
                study["steps"] = [{"tool": s["tool"], "title": s["title"], "status": s["status"], "summary": s["summary"], "note": s.get("note"),
                                   "seconds": s.get("seconds"), "zhihu": s.get("zhihu")} for s in trace["steps"]]
                study["evidence_count"] = len(ctx.ledger)
            if study and study["goal"] == "qualification" and study["reply"]:
                ctx.results["content"] = research.qualification_content(ctx.results.get("content"), study)
            if positioning and study and study["goal"] == "positioning":
                study["recommendation"] = research.positioning_decision(study, task, self.store)
        trace.update(
            report=report,
            validation=validation,
            evidence=ctx.ledger.as_list(),
            seconds=round(time.time() - started, 2),
            stats={
                "tool_calls": len(trace["steps"]),
                "zhihu_calls": sum(1 for s in trace["steps"] if TOOLS[s["tool"]].zhihu),
                "degraded": [s["tool"] for s in trace["steps"] if s["status"] in ("degraded", "skipped", "error")],
                "evidence": len(ctx.ledger),
                "citations": validation["citations"],
                "reflections": len(trace["reflections"]),
            },
            views={k: ctx.results.get(k) for k in ("mismatch", "content", "veterans", "signals", "receiver", "inquiry_gap", "distribution", "audience_focus",
                                                   "open_research", "price_scan", "compliance",
                                                   "compare", "landed_cost", "open_draft")} | {"research": study},
        )
        trace["views"]["reflections"] = trace["reflections"]
        trace["views"]["followups"] = followup.suggest(trace, self.store.scenarios[task["scenario"]])
        self._save(trace)
        yield emit({"type": "final", "run_id": run_id, "report": report, "validation": validation, "evidence": trace["evidence"],
                    "stats": trace["stats"], "seconds": trace["seconds"], "views": trace["views"], "task": task})

    def run_to_end(self, payload: dict, use_llm: bool = True) -> dict:
        final = None
        for event in self.run(payload, use_llm):
            final = event
        return final

    def load(self, run_id: str) -> dict | None:
        path = self.runs_dir / f"{''.join(ch for ch in run_id if ch.isalnum() or ch in '-_')}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def recent(self, limit: int = 20) -> list[dict]:
        if not self.runs_dir.exists():
            return []
        rows = []
        for path in sorted(self.runs_dir.glob("*.json"), reverse=True)[:limit]:
            try:
                trace = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            research = (trace.get("views") or {}).get("research") or {}
            rows.append({"run_id": trace["run_id"], "started_at": trace["started_at"], "scenario": trace["task"].get("scenario_name"), "market": trace["task"]["market_name"],
                         "category": trace["task"]["category_name"],
                         "task": trace["task"]["task"][:60], "writer": trace.get("report", {}).get("writer"), "ok": (trace.get("validation") or {}).get("ok"), "seconds": trace.get("seconds"),
                         "goal": research.get("goal"), "scenario_id": trace["task"].get("scenario")})  # the history list says which page a run belongs to
        return rows

    # ------------------------------------------------------------------ internals
    def _step(self, ctx: RunContext, name: str, args: dict, why: str, seen: dict, emit, trace) -> Iterator[dict]:
        signature = _signature(name, args)
        if signature in seen:
            yield emit({"type": "tool_skip", "tool": name, "title": TOOLS[name].title, "message": "同样的调用已经做过，复用结果"})
            return
        yield emit({"type": "tool_start", "tool": name, "title": TOOLS[name].title, "args": args, "why": why, "zhihu": TOOLS[name].zhihu})
        result, seconds = run_tool(ctx, name, args)
        evidence = list(result.evidence)
        # The step's own outcome is a fact the report may cite, under an id of its own: a sentence about what a
        # step returned or why it was skipped then never needs an unrelated id to satisfy the citation rule.
        evidence.append(ctx.ledger.add(f"STEP-{name}", "step", f"步骤·{TOOLS[name].title}",
                                       f"{STEP_STATUS.get(result.status, '完成')}：{result.summary[:200]}" + (f"（{result.note}）" if result.note else ""), None, "执行记录"))
        step = {"tool": name, "title": TOOLS[name].title, "args": args, "why": why, "status": result.status, "summary": result.summary,
                "note": result.note, "evidence": evidence, "seconds": seconds, "zhihu": TOOLS[name].zhihu}
        seen[signature] = step
        trace["steps"].append(step)
        yield emit({"type": "tool_end", **step})

    def _reflect(self, ctx: RunContext, step: dict, queue: list[dict], emit, trace) -> Iterator[dict]:
        """Look at one finished step; add steps or sharpen a pending one. At most reflect.MAX_EXTRA added per run."""
        for decision in reflect.review(ctx, step, trace["steps"], queue):
            added = sum(1 for r in trace["reflections"] if r["action"] == "add")
            if decision["action"] == "add":
                if added >= reflect.MAX_EXTRA:
                    continue
                queue.insert(0, decision["item"])
            elif decision["action"] == "focus":
                decision["item"]["args"] = {**decision["item"]["args"], "focus": decision["focus"]}
                decision["item"]["why"] += f"；重点追问「{decision['focus']}」"
            record = {"after": decision["after"], "action": decision["action"], "tool": decision["item"]["tool"], "title": TOOLS[decision["item"]["tool"]].title,
                      "reason": decision["reason"]}
            trace["reflections"].append(record)
            yield emit({"type": "reflect", **record})

    def _llm_loop(self, ctx: RunContext, llm: LLMClient, seen: dict, emit, trace) -> Iterator[dict]:
        task = ctx.task
        available = tools_for(ctx.scenario)  # the planner only sees the tools that exist in this scenario
        schemas = [tool.schema(ctx.scenario) for tool in available.values()]
        shown = {k: task[k] for k in ("task", "scenario_name", "market", "market_name", "category", "category_name", "product_text", "product_facts", "inquiry", "question", "has_reviews", "open_market", "open_subject", "candidate_markets", "cost_inputs") if task.get(k) not in (None, [], {})}
        shown["zhihu_configured"] = self.store.zhihu.configured  # when false, the planner is told not to spend calls on Zhihu-backed tools
        user = json.dumps(shown, ensure_ascii=False)
        messages = [{"role": "system", "content": planner_system(ctx.scenario)}, {"role": "user", "content": "任务：" + user}]
        yield emit({"type": "plan", "mode": "llm", "steps": [], "message": "大模型自主选择工具"})
        calls = 0
        while calls < MAX_TOOL_CALLS:
            try:
                message = llm.chat_tools(messages, schemas)
            except LLMError as error:
                yield emit({"type": "fallback", "message": f"大模型规划失败，改用规则规划：{str(error)[:160]}"})
                for item in deterministic_plan(task):
                    yield from self._step(ctx, item["tool"], item["args"], item["why"] + "（规则规划）", seen, emit, trace)
                return
            if message.get("content"):
                yield emit({"type": "thought", "text": message["content"][:600]})
            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                return
            messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": tool_calls})
            for call in tool_calls:
                function = call.get("function") or {}
                name = function.get("name")
                try:
                    args = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    args = {}
                if name not in available:
                    reply = f"没有名为 {name} 的工具，或它不适用于当前场景"
                else:
                    calls += 1
                    before = len(trace["steps"])
                    yield from self._step(ctx, name, args, "大模型选择", seen, emit, trace)
                    step = trace["steps"][-1] if len(trace["steps"]) > before else seen.get(_signature(name, args))
                    reply = f"状态：{step['status']}。{step['summary']}" + (f"（{step['note']}）" if step.get("note") else "") if step else "已执行"
                messages.append({"role": "tool", "tool_call_id": call.get("id") or name, "content": reply[:3000]})
        yield emit({"type": "guardrail", "message": f"达到工具调用上限 {MAX_TOOL_CALLS} 次，停止规划"})

    def _save(self, trace: dict) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        path = self.runs_dir / f"{trace['run_id']}.json"
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(json_safe(trace), ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        temp.replace(path)
