"""上新任务（2026-12-05）：一次亚马逊上新，由「AI 总监」调度四个专员接力完成。

借鉴的是一支运营团队的分工：每个专员有明确的输入、工作流程和交付物，交接时只传交付物；
每一段交付之后由人拍板，系统不替运营决定。

    买家研究专员   商品、站点、问题        → 带来源的需求观察、一个优先测试假设、证据缺口      运营选卖点
    知乎经验专员   同一次任务的问题与市场  → 带原文链接的过来人提醒、知乎没覆盖的待查问题      运营确认是否适用
    商品页准备专员 选定卖点、已确认事实    → 目标语言测试要点、原稿风险、发布前检查            审核人批准具体版本
    效果复盘专员   批准版本、两版数据      → 指标差异、证据判断（支持/反向/证据不足）、下一步  运营做最终决定

前两段复用智能体（app/agent，research_goal=positioning：market_insight → mismatch_card → ask_veterans），
第三段复用 release.build_package 与 preflight.check，第四段在这里计算。任务、版本、审批和复盘存在本地 SQLite
（build/launch.db），每次写入带版本号，过期版本返回冲突，复盘与决定只追加不覆盖。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from app import preflight, release
from app.config import BUILD_DIR, MARKETS

LISTING_MARKETS = ("JP", "US", "DE", "FR", "ES")  # 有评论库、也有 Amazon 商品页模板的站点
DB_PATH = Path(os.environ.get("LAUNCH_DB") or BUILD_DIR / "launch.db")  # LAUNCH_DB: tests and sandboxes point it elsewhere

# ------------------------------------------------------------------ 岗位：谁、拿什么、交什么、谁拍板
ROLES = [
    {"id": "director", "name": "AI 总监", "duty": "接任务、派单、盯进度，把每段交付串成下一步",
     "input": "商品、站点、这次要拍板的问题", "output": "当前进度、下一步该谁做什么、卡在哪里",
     "owner": "运营看进度", "tools": []},
    {"id": "buyer", "name": "买家研究专员", "duty": "查当地同类评论，按卖点分组，提出一个优先测试的假设",
     "input": "商品、站点、问题、已确认的商品事实", "output": "需求观察（附买家原话）、建议先测的卖点、证据缺口",
     "owner": "运营选卖点", "tools": ["market_insight", "mismatch_card"]},
    {"id": "zhihu", "name": "知乎经验专员", "duty": "在知乎找做过同站点、同品类的卖家，提炼上新前要核对的事",
     "input": "同一次任务的问题、市场和品类", "output": "过来人提醒（每条带知乎原文）、知乎没覆盖的待查问题",
     "owner": "运营确认是否适用", "tools": ["ask_veterans"]},
    {"id": "listing", "name": "商品页准备专员", "duty": "诊断商品页第一条要点，给出一处有依据的改稿",
     "input": "当前第一条要点、选定卖点、已确认的商品事实", "output": "一条测试要点、改动理由、买家原话与发布前检查",
     "owner": "审核人批准版本", "tools": ["build_package", "preflight"]},
    {"id": "review", "name": "效果复盘专员", "duty": "按事先定好的指标和门槛读两版数据，给出证据判断",
     "input": "批准的版本、测试计划、亚马逊实验或业务报告", "output": "指标差异、证据判断、下一步",
     "owner": "运营做最终决定", "tools": []},
]
ROLE_OF_TOOL = {"market_insight": "buyer", "mismatch_card": "buyer", "market_signals": "buyer", "open_research": "buyer",
                "price_scan": "buyer", "compliance_checklist": "buyer", "ask_veterans": "zhihu"}

STAGES = [("research", "待调研"), ("choose", "待选卖点"), ("review", "待审核"), ("execute", "待执行"),
          ("observe", "待复盘"), ("done", "已复盘")]
STAGE_LABEL = dict(STAGES)
BASELINE_BLOCKS = {"needs_baseline": "待补原版", "same_baseline": "待换测试要点", "risky_baseline": "待修订原版"}
BLOCK_LABEL = {"needs_evidence": "待补证据", "needs_facts": "待补事实", **BASELINE_BLOCKS}

METHODS = {"amazon_mye": "Amazon 管理实验（随机分流）", "sequential": "前后观察"}
DEFAULT_PLAN = {"metric": "加购率 = 发生加购的访问次数 / 访问次数", "min_visits": 100, "threshold_pp": 1.0,
                "window": "Amazon 管理实验按平台建议跑 4 到 10 周；前后对比各取 7 天，避开促销与断货"}
METRICS = {
    "conversion_rate": {"label": "转化率", "value_unit": "%", "unit": "个百分点", "sample_label": "访客",
                        "threshold_delta": 1.0, "max_value": 100, "source": "Seller Central 管理实验"},
    "units_per_visitor": {"label": "每位独立访客售出件数", "value_unit": "件/访客", "unit": "件/访客", "sample_label": "访客",
                          "threshold_delta": 0.01, "source": "Seller Central 管理实验"},
    "unit_session_percentage": {"label": "商品件数会话百分比（Unit Session Percentage）", "value_unit": "%", "unit": "个百分点",
                               "sample_label": "会话", "threshold_delta": 1.0, "source": "Seller Central 业务报告（按子 ASIN）"},
}
METHOD_METRICS = {"amazon_mye": ("conversion_rate", "units_per_visitor"), "sequential": ("unit_session_percentage",)}
PLATFORM_RESULTS = {"pending": "平台尚未给出结论", "none": "实验结束，平台未判定胜出版本",
                    "variant": "平台判定测试版胜出", "control": "平台判定原版胜出"}
DECISIONS = {"adopt": "采用测试版", "continue": "继续测试", "revert": "保留原版"}
VERDICTS = {"supported": "支持", "reversed": "反向", "insufficient": "证据不足"}


def metadata() -> dict:
    return {"roles": ROLES, "stages": [{"id": key, "label": label} for key, label in STAGES],
            "methods": METHODS, "decisions": DECISIONS, "plan": DEFAULT_PLAN, "metrics": METRICS,
            "method_metrics": METHOD_METRICS, "platform_results": PLATFORM_RESULTS}


class Conflict(Exception):
    """The project changed since the caller read it (version), or the action does not fit the current stage."""


class Invalid(ValueError):
    pass


# ------------------------------------------------------------------ 存储
class LaunchStore:
    """One row per project (the whole document as JSON, with a version) plus an append-only history."""

    def __init__(self, path: Path = DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        with self._db() as db:
            db.execute("create table if not exists projects (id text primary key, workspace text, version integer, "
                       "created_at text, updated_at text, doc text)")
            db.execute("create table if not exists history (seq integer primary key autoincrement, project_id text, "
                       "at text, kind text, payload text)")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            yield db

    def create(self, doc: dict) -> dict:
        with self.lock, self._db() as db:
            db.execute("insert into projects values (?,?,?,?,?,?)", (doc["id"], doc["workspace"], doc["version"],
                       doc["created_at"], doc["updated_at"], json.dumps(doc, ensure_ascii=False)))
            db.execute("insert into history (project_id, at, kind, payload) values (?,?,?,?)",
                       (doc["id"], doc["created_at"], "create", json.dumps({"status": doc["status"]}, ensure_ascii=False)))
        return doc

    def get(self, project_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("select doc from projects where id=?", (project_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, workspace: str = "local", limit: int = 50) -> list[dict]:
        with self._db() as db:
            rows = db.execute("select doc from projects where workspace=? order by updated_at desc limit ?", (workspace, limit)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def save(self, doc: dict, expected: int, kind: str, payload: dict | None = None) -> dict:
        """Write the next version; refuse if someone else wrote since `expected` (optimistic lock)."""
        with self.lock, self._db() as db:
            db.execute("begin immediate")
            row = db.execute("select version from projects where id=?", (doc["id"],)).fetchone()
            if row is None:
                raise KeyError(doc["id"])
            if row[0] != expected:
                raise Conflict("任务已被更新，请刷新后查看最新状态再操作。")
            doc["version"] = expected + 1
            doc["updated_at"] = _now()
            db.execute("update projects set version=?, updated_at=?, doc=? where id=?",
                       (doc["version"], doc["updated_at"], json.dumps(doc, ensure_ascii=False), doc["id"]))
            db.execute("insert into history (project_id, at, kind, payload) values (?,?,?,?)",
                       (doc["id"], doc["updated_at"], kind, json.dumps(payload or {}, ensure_ascii=False)))
        return doc

    def history(self, project_id: str) -> list[dict]:
        with self._db() as db:
            rows = db.execute("select at, kind, payload from history where project_id=? order by seq", (project_id,)).fetchall()
        return [{"at": at, "kind": kind, "payload": json.loads(payload)} for at, kind, payload in rows]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _hash(*parts: str) -> str:
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:10]


# ------------------------------------------------------------------ 新建
def new_project(fields: dict, workspace: str = "local") -> dict:
    market = (fields.get("market") or "JP").upper()
    if market not in LISTING_MARKETS:
        raise Invalid("上新任务目前支持有评论库的站点：日本、德国、法国、西班牙、美国。其他市场请用「出海调研」现查。")
    product = (fields.get("product_text") or "").strip()
    question = (fields.get("question") or "").strip()
    if not product or not question:
        raise Invalid("请填写商品（或原文案）和这次要决定的问题。")
    now = _now()
    return {"id": "LP-" + time.strftime("%m%d") + "-" + uuid.uuid4().hex[:6], "workspace": workspace, "version": 1,
            "created_at": now, "updated_at": now, "demo": bool(fields.get("demo")),
            "source": fields.get("source") if isinstance(fields.get("source"), dict) else None,  # e.g. from 选品调研: the directions and the price band
            "market": market, "market_name": MARKETS[market]["name"], "category": fields.get("category") or "beauty",
            "product_text": product[:2000], "question": question[:300], "product_facts": (fields.get("product_facts") or "").strip()[:2000],
            "current_lead": (fields.get("current_lead") or "").strip()[:500],
            "status": "research", "block": None, "run_id": None,
            "buyer": None, "zhihu": None, "baseline_check": None,
            "hypothesis": None, "revisions": [], "approvals": [], "experiment": None, "observations": [], "decisions": []}


# ------------------------------------------------------------------ 买家研究 + 知乎经验：跑一次智能体，拆成两份交付
def research_payload(project: dict) -> dict:
    return {"scenario": "ecommerce", "research_goal": "positioning", "market": project["market"], "category": project["category"],
            "product_text": project["product_text"], "product_facts": project["product_facts"], "question": project["question"],
            "task": f"研究问题：{project['question']}"}


def run_research(project: dict, agent, store, launches: LaunchStore, use_llm: bool = True) -> Iterator[dict]:
    """Stream the run with each event tagged by the role doing it; finish with the updated project."""
    if project["status"] not in ("research", "choose", "review"):
        raise Conflict("这个任务已进入测试或复盘，不能重新调研；需要的话新建一轮任务。")
    expected = project["version"]
    yield {"type": "dispatch", "role": "director",
           "text": f"总监派单：买家研究专员先查{project['market_name']}同类评论；知乎经验专员随后查国内卖家经验。"}
    final = None
    for event in agent.run(research_payload(project), use_llm=use_llm):
        if event.get("type") == "final":
            final = event
            continue
        role = ROLE_OF_TOOL.get(event.get("tool") or "", "director")
        yield {**event, "role": role}
    if final is None:
        raise RuntimeError("调研没有返回结果。")
    trace = agent.load(final["run_id"]) or {**final, "steps": []}
    apply_research(project, trace, store)
    project = launches.save(project, expected, "research", {"run_id": final["run_id"], "status": project["status"]})
    yield {"type": "project", "project": view(project)}


def apply_research(project: dict, trace: dict, store) -> dict:
    views = trace.get("views") or {}
    study = views.get("research") or {}
    evidence = {row["id"]: row for row in trace.get("evidence") or []}
    project["run_id"] = trace.get("run_id")
    project["buyer"] = buyer_deliverable(study, trace)
    project["zhihu"] = zhihu_deliverable(views.get("veterans") or {}, trace, evidence)
    project["baseline_check"] = baseline_check(store, project)
    project["hypothesis"] = None
    for revision in project["revisions"]:
        revision["stale"] = True
    project["listing_notes"] = []
    decision = study.get("recommendation") or {}
    status = decision.get("status")
    if status in ("ready_for_test", "manual_test", "needs_facts") and project["buyer"]["candidates"]:
        project["status"], project["block"] = "choose", None
    else:
        project["status"], project["block"] = "research", "needs_evidence"
    return project


def buyer_deliverable(study: dict, trace: dict) -> dict:
    decision = study.get("recommendation") or {}
    rows = study.get("findings") or []
    candidates = [{"aspect": row["aspect"], "label": row["label"], "mentions": row.get("mentions"),
                   "quote": row.get("quote"), "source": row.get("source_label") or study.get("source"), "url": row.get("url"),
                   "evidence_id": row.get("evidence_id") or row.get("release_id"), "release_id": row.get("release_id"),
                   "question": row.get("question"), "action": row.get("action"),
                   "comparison": row.get("comparison"), "recommended": row["aspect"] == decision.get("aspect")}
                  for row in rows if row.get("release_id")][:4]
    scope_rows = study.get("scope_rows") or 0
    gaps = []
    if study.get("scoped") and scope_rows < 100:
        gaps.append(f"同类评论只有 {scope_rows} 条，是历史样本，只够提出测试假设，不够下结论。")
    if not study.get("date_range"):
        gaps.append("评论没有日期，看不出现在的买家是否还这样说。")
    alternative = next((row for row in rows if row["aspect"] == decision.get("alternative")), None)
    if alternative:
        gaps.append(f"「{alternative['label']}」还缺证据：{alternative.get('question') or '需要当地实际售价和可比商品'}")
    if decision.get("status") == "needs_facts":
        gaps.append(decision.get("next") or "缺少能支撑这个卖点的已确认商品事实。")
    steps = [{"tool": step["tool"], "title": step.get("title"), "status": step.get("status"), "summary": step.get("summary"),
              "seconds": step.get("seconds")} for step in trace.get("steps") or [] if ROLE_OF_TOOL.get(step.get("tool")) == "buyer"]
    return {"title": decision.get("title") or "先补当地同类买家证据", "status": decision.get("status") or "needs_evidence",
            "next": decision.get("next"), "aspect": decision.get("aspect"), "fact": decision.get("fact"),
            "scope": study.get("scope"), "scope_rows": scope_rows, "source": study.get("source"),
            "domestic": study.get("domestic"), "candidates": candidates, "gaps": gaps, "steps": steps,
            "experiment": study.get("experiment"), "metric": study.get("metric")}


ZH_ID = re.compile(r"\[(ZH-[\w-]+)\]")


def zhihu_deliverable(veterans: dict, trace: dict, evidence: dict) -> dict:
    step = next((row for row in trace.get("steps") or [] if row.get("tool") == "ask_veterans"), {})
    lines = [line.lstrip("-• ").strip() for line in (veterans.get("advice") or "").split("\n") if line.strip()]
    tips, gaps = [], []
    for line in lines:
        if line.startswith("知乎内容没有覆盖"):
            gaps.append(line.split("：", 1)[-1].rstrip("。"))
            continue
        ids = [i for i in ZH_ID.findall(line) if i in evidence]
        text = ZH_ID.sub("", line).strip()
        if not ids:  # a tip with no source the run registered is not handed over
            continue
        tips.append({"text": text, "sources": [{"id": i, "title": evidence[i].get("title"), "url": evidence[i].get("url")} for i in ids]})
    by = {"zhida": "知乎直答按召回的回答归纳", "llm": "大模型按召回的知乎回答归纳"}.get(veterans.get("mode"), "")
    return {"status": step.get("status") or ("ok" if tips else "skipped"), "summary": step.get("summary"),
            "mode": by, "recalled": len(veterans.get("evidence") or []), "tips": tips, "gaps": gaps,
            "questions": (veterans.get("questions") or [])[:3]}


def baseline_check(store, project: dict) -> dict:
    """The operator's own copy, checked before it becomes the shared baseline: risky claims must go from both arms."""
    lead = project.get("current_lead") or ""
    source = "\n".join(dict.fromkeys(part for part in (project["product_text"], lead) if part))
    result = preflight.check(store, "ecommerce", project["market"], project["category"], source, None,
                             facts=project["product_facts"])
    claims = next((item for item in result["items"] if item["id"] == "claims"), None) or {}
    unique = dict.fromkeys((fix["find"], fix["note"]) for fix in claims.get("fixes") or [])
    remove = [{"text": text, "why": why} for text, why in unique]
    flags = store.claims_for("ecommerce").check(lead, project["market"])
    current_lead_risks = [{"text": flag["match"], "why": flag.get("note") or flag["title"]} for flag in flags]
    return {"headline": result["summary"]["headline"], "remove": remove, "current_lead_risks": current_lead_risks,
            "note": "测试前先把这些说法从两版共用的商品页里去掉，否则测出来的差别分不清是哪句话带来的。" if remove else "原稿没有命中宣称规则。"}


# ------------------------------------------------------------------ 运营选卖点 → 商品页准备
def _normalized_bullet(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(text.split()).rstrip(" .。!?｡")


def _baseline_status(project: dict, revision: dict) -> str:
    baseline = project.get("current_lead") or ""
    if not _normalized_bullet(baseline) or revision.get("baseline") != baseline:
        return "needs_baseline"
    if (project.get("baseline_check") or {}).get("current_lead_risks"):
        return "risky_baseline"
    if _normalized_bullet(baseline) == _normalized_bullet(revision["lead"]):
        return "same_baseline"
    return "ready"


def _baseline_problem(project: dict, revision: dict) -> str:
    return {"needs_baseline": "请保存当前商品页的第一条要点，再审核测试版本。",
            "same_baseline": "原版和测试版的要点相同，请换一个卖点再审核。",
            "risky_baseline": "原版第一条要点命中宣称风险，请修订并保存后再审核。"}.get(_baseline_status(project, revision), "")


def _listing_diagnosis(project: dict, revision: dict, citation: dict | None = None) -> dict:
    buyer = project.get("buyer") or {}
    pick = next((row for row in buyer.get("candidates") or [] if row["aspect"] == revision["aspect"]), {})
    citation = citation or {}
    label = revision["label"]
    mentions = pick.get("mentions")
    reason = (f"样本里有 {mentions} 条评论提到「{label}」。" if mentions else "")
    reason += f"建议让第一条要点直接说明「{label}」，用已确认的商品事实写出买家可核对的信息。"
    return {"status": _baseline_status(project, revision), "reason": reason,
            "buyer": {"quote": citation.get("quote") or pick.get("quote"),
                      "evidence_id": citation.get("evidence_id") or pick.get("evidence_id"),
                      "source": citation.get("source_label") or pick.get("source") or buyer.get("source"),
                      "url": citation.get("url") or pick.get("url"), "mentions": mentions, "scope": buyer.get("scope")}}


def _append_listing_revision(project: dict, draft: dict, citation: dict | None = None) -> None:
    revisions = project["revisions"]
    for old in revisions:
        old["stale"] = True
    revision = {**draft, "id": f"V{len(revisions) + 1}", "created_at": _now(), "stale": False,
                "baseline": project.get("current_lead") or ""}
    diagnosis = _listing_diagnosis(project, revision, citation)
    revision["diagnosis"] = diagnosis
    revisions.append(revision)
    project["status"] = "review"
    project["block"] = diagnosis["status"] if diagnosis["status"] in BASELINE_BLOCKS else None
    project["experiment"] = None


def choose(project: dict, aspect: str, agent, store, launches: LaunchStore, expected: int, use_llm: bool = False) -> dict:
    if project["status"] not in ("choose", "review"):
        raise Conflict(f"当前是「{STAGE_LABEL[project['status']]}」，不能改选卖点。")
    buyer = project.get("buyer") or {}
    pick = next((row for row in buyer.get("candidates") or [] if row["aspect"] == aspect), None)
    if pick is None:
        raise Invalid("请从买家研究专员给出的候选卖点里选。")
    project["hypothesis"] = {"aspect": aspect, "label": pick["label"], "release_id": pick["release_id"],
                             "recommended": pick["recommended"], "chosen_at": _now()}
    prepare_listing(project, agent, store, use_llm)
    return launches.save(project, expected, "choose", {"aspect": aspect, "status": project["status"]})


def prepare_listing(project: dict, agent, store, use_llm: bool = False) -> None:
    trace = agent.load(project["run_id"]) if project.get("run_id") else None
    if trace is None:
        raise Conflict("找不到这次调研的记录，请重新调研。")
    if "current_lead_risks" not in (project.get("baseline_check") or {}):
        project["baseline_check"] = baseline_check(store, project)
    hyp = project["hypothesis"]
    package = release.build_package(store, trace, hyp["release_id"], project["product_facts"],
                                    llm=agent.llm if use_llm else None, channel="amazon_listing")
    if package["status"] != "ready_for_review":
        for revision in project["revisions"]:
            revision["stale"] = True
        project["status"], project["block"] = "choose", "needs_facts"
        project["listing_notes"] = package["notes"]
        return
    channel = package["channels"][0]
    lead = next((section for section in channel["sections"] if section["label"] == "商品要点"), {"text": "", "fact_ids": []})
    facts = {row["id"]: row for row in package["facts"]}
    check = preflight.check(store, "ecommerce", project["market"], project["category"], "", {"bullets": [lead["text"]]},
                            unsupported=True, facts=project["product_facts"])
    draft = {"aspect": hyp["aspect"], "label": hyp["label"], "language": package["language"], "lead": lead["text"],
             "lead_facts": [{"id": i, "text": facts[i]["text"], "localized": facts[i]["localized"]} for i in lead["fact_ids"] if i in facts],
             "change": f"商品要点第 1 条改为「{hyp['label']}」。",
             "assets": channel["assets"], "checks": ["核对在售 SKU 与首条商品要点。", "在 Seller Central 核对适用的品类要求。"],
             "preflight": {"headline": check["summary"]["headline"],
                           "items": [{"title": item["title"], "status": item["status"], "detail": item["detail"]} for item in check["items"]]},
             "facts_hash": _hash(project["product_facts"])}
    _append_listing_revision(project, draft, package["insight"])
    project["listing_notes"] = package["notes"]


def update_baseline(project: dict, current_lead: str, store, launches: LaunchStore, expected: int) -> dict:
    if project["status"] in ("observe", "done"):
        raise Conflict("测试已经开始，原版要点变了请新建一轮任务。")
    project["current_lead"] = current_lead.strip()[:500]
    project["baseline_check"] = baseline_check(store, project)
    if project["status"] in ("review", "execute"):
        latest = project["revisions"][-1]
        buyer = (latest.get("diagnosis") or {}).get("buyer") or {}
        _append_listing_revision(project, latest, {**buyer, "source_label": buyer.get("source")})
    return launches.save(project, expected, "baseline", {"status": project["status"]})


def update_facts(project: dict, facts: str, agent, store, launches: LaunchStore, expected: int) -> dict:
    """New facts make every earlier version and approval stale; the listing is prepared again."""
    if project["status"] in ("observe", "done"):
        raise Conflict("测试已经开始，商品事实变了请新建一轮任务。")
    project["product_facts"] = facts.strip()[:2000]
    project["baseline_check"] = baseline_check(store, project)
    project["experiment"] = None
    for old in project["revisions"]:
        old["stale"] = True
    if project.get("hypothesis"):
        prepare_listing(project, agent, store)
    return launches.save(project, expected, "facts", {"facts_hash": _hash(project["product_facts"])})


# ------------------------------------------------------------------ 审批 → 测试计划
def approve(project: dict, revision_id: str, reviewer: str, approved: bool, note: str, launches: LaunchStore, expected: int) -> dict:
    if project["status"] != "review":
        raise Conflict(f"当前是「{STAGE_LABEL[project['status']]}」，没有待审核的版本。")
    current = project["revisions"][-1] if project["revisions"] else None
    if current is None or current["id"] != revision_id or current["stale"]:
        raise Conflict("这个版本已经过期，请审核最新的商品要点改稿。")
    if current["facts_hash"] != _hash(project["product_facts"]):
        raise Conflict("商品事实在生成后改过，请重新生成再审核。")
    if approved and (problem := _baseline_problem(project, current)):
        raise Conflict(problem)
    if not reviewer.strip():
        raise Invalid("请填写审核人。")
    project["approvals"].append({"revision": revision_id, "reviewer": reviewer.strip()[:40], "approved": approved,
                                 "note": note.strip()[:500], "at": _now()})
    if approved:
        project["experiment"] = {"revision": revision_id, "asin": "", "method": "amazon_mye", **DEFAULT_PLAN,
                                 "control": "原版：" + current["baseline"], "variant": "测试版：" + current["lead"],
                                 "started_at": None}
        project["status"] = "execute"
    else:
        project["status"] = "choose"
        project["block"] = None
    return launches.save(project, expected, "approve", {"revision": revision_id, "approved": approved})


def start_experiment(project: dict, fields: dict, launches: LaunchStore, expected: int) -> dict:
    if project["status"] != "execute":
        raise Conflict("先审核通过一个版本，再开始测试。")
    if problem := _baseline_problem(project, project["revisions"][-1]):
        raise Conflict(problem)
    plan = project["experiment"]
    method = fields.get("method") or plan["method"]
    if method not in METHODS:
        raise Invalid("测试方式只能是 Amazon 管理实验或前后对比。")
    minimum = fields.get("min_visits", plan["min_visits"])
    if not 1 <= minimum <= 1_000_000:
        raise Invalid("每版最小样本填 1 到 1,000,000 之间的整数。")
    metric_id = fields.get("metric_id")
    if metric_id:
        if metric_id not in METHOD_METRICS[method]:
            raise Invalid("请选择与报告来源匹配的指标。")
        metric = METRICS[metric_id]
        threshold = fields.get("threshold_delta")
        if threshold is None:
            threshold = metric["threshold_delta"]
        if not math.isfinite(threshold) or threshold <= 0 or threshold > metric.get("max_value", math.inf):
            raise Invalid("业务门槛必须为正数，并在指标可达范围内。")
        plan.update({"metric_id": metric_id, "metric": metric["label"], "threshold_delta": threshold,
                     "unit": metric["unit"], "sample_label": metric["sample_label"], "source": metric["source"],
                     "window": "按平台实验周期登记" if method == "amazon_mye" else "选长度相同的改版前后周期"})
        plan.pop("threshold_pp", None)
    else:
        threshold = fields.get("threshold_pp", plan["threshold_pp"])
        if not 0 < threshold < 100:
            raise Invalid("业务门槛在 0 到 100 个百分点之间。")
        plan["threshold_pp"] = threshold
    plan.update({"asin": (fields.get("asin") or "").strip()[:20], "method": method,
                 "min_visits": minimum, "started_at": _now()})
    project["status"] = "observe"
    return launches.save(project, expected, "experiment", {"method": method, "metric_id": metric_id or "add_to_cart_rate"})


# ------------------------------------------------------------------ 复盘：差异、证据判断、下一步
def assess(obs: dict, plan: dict) -> dict:
    if plan.get("metric_id") in METRICS:
        return assess_report(obs, plan)
    return assess_add_to_cart(obs, plan)


def assess_add_to_cart(obs: dict, plan: dict) -> dict:
    """Analyze the original visit and add-to-cart records.

    支持 / 反向 need all of: both arms reach the minimum visits, the difference clears the business threshold,
    and the interval excludes zero. Otherwise 证据不足, with the reason. Sequential comparisons are descriptive.
    A platform verdict that disagrees with the computed direction also stops at 证据不足."""
    cv, ca, tv, ta = (obs.get(k) for k in ("control_visits", "control_adds", "variant_visits", "variant_adds"))
    if any(v is None for v in (cv, ca, tv, ta)):
        raise Invalid("请同时填写两版的访问数和加购访问数；没有的数据留空不要填 0。")
    if min(cv, tv) < 1 or min(ca, ta) < 0 or ca > cv or ta > tv:
        raise Invalid("访问数至少 1；加购访问数不能为负，也不能超过该版访问数。")
    rc, rt = ca / cv, ta / tv
    diff = (rt - rc) * 100
    threshold, minimum = float(plan.get("threshold_pp", 1.0)), int(plan.get("min_visits", 100))
    method = plan.get("method", "amazon_mye")
    confounders = [c for c in obs.get("confounders") or [] if c]
    reasons = []
    statistics = {}
    if min(cv, tv) < minimum:
        reasons.append(f"样本偏小：两版各需至少 {minimum} 次访问，现在是 {cv} 和 {tv}。")
    if abs(diff) < threshold:
        reasons.append(f"差异 {diff:+.1f} 个百分点，没有达到事先定的 {threshold:g} 个百分点业务门槛。")
    if method == "amazon_mye":
        se = math.sqrt(rc * (1 - rc) / cv + rt * (1 - rt) / tv) * 100
        low, high = diff - 1.96 * se, diff + 1.96 * se
        pooled = (ca + ta) / (cv + tv)
        se0 = math.sqrt(pooled * (1 - pooled) * (1 / cv + 1 / tv))
        p = 1.0 if se0 == 0 else math.erfc(abs(rt - rc) / se0 / math.sqrt(2))
        statistics = {"ci_pp": [round(low, 2), round(high, 2)], "p_value": round(p, 4)}
        if low <= 0 <= high:
            reasons.append(f"95% 区间 {low:+.1f} 到 {high:+.1f} 个百分点跨过 0，方向还不确定。")
    if method == "sequential":
        reasons.append("前后观察只能描述指标的变化，流量构成或同期运营活动都可能影响结果。")
        if confounders:
            reasons.append("期间发生的变化包括" + "、".join(confounders) + "。")
    platform = obs.get("platform_result") or ""
    if method == "amazon_mye":
        if platform in ("pending", "none"):
            reasons.append(PLATFORM_RESULTS[platform] + "。")
        elif platform in ("variant", "control") and not (diff > 0 if platform == "variant" else diff < 0):
            reasons.append("平台实验结论与按访问数算出的方向不一致，先核对两边口径和时间范围。")
    verdict = "insufficient" if reasons else ("supported" if diff > 0 else "reversed")
    direction = "高" if diff > 0 else "低" if diff < 0 else "持平"
    headline = (f"观察到测试版{direction} {abs(diff):.1f} 个百分点" if diff else "两版加购率相同") + f"，{VERDICTS[verdict]}"
    level = "随机分流" if method == "amazon_mye" else "前后对比（非随机，只看方向）"
    nexts = {"supported": "可以采用测试版；把这条卖点和适用条件（站点、SKU、时段）记下来，下一轮测第二条要点。",
             "reversed": "保留原版；回看买家原话是否被误读，换下一个候选卖点再测。",
             "insufficient": "继续收集到两版都过最小样本；期间不改价格、促销和广告。" if min(cv, tv) < minimum
             else "差异不够大或方向不稳：可以延长观察，或者换一个差别更明显的卖点。"}
    if method == "sequential":
        nexts["insufficient"] = sequential_next(confounders)
    return {"control_rate": rc, "variant_rate": rt, "diff_pp": round(diff, 2), **statistics,
            "verdict": verdict, "verdict_label": VERDICTS[verdict], "headline": headline,
            "reasons": reasons or [f"两版都过了 {minimum} 次访问；差异超过 {threshold:g} 个百分点，95% 区间不含 0。"],
            "level": level, "next": nexts[verdict]}


def sequential_next(confounders: list[str]) -> str:
    if confounders:
        return "先核对同期变化，选同一 ASIN 的相近流量周期再观察。"
    return "优先使用随机分流验证。暂时无法做实验时，可继续记录同一 ASIN 的相近周期。"


def assess_report(obs: dict, plan: dict) -> dict:
    """Compare reported metrics in their native units without reconstructing events from rounded rates."""
    metric_id = plan["metric_id"]
    metric = METRICS[metric_id]
    randomized = plan["method"] == "amazon_mye"
    control, variant = obs.get("control_value"), obs.get("variant_value")
    if any(value is None or not math.isfinite(value) or not 0 <= value <= metric.get("max_value", math.inf)
           for value in (control, variant)):
        raise Invalid(f"请填写报告中两版的{metric['label']}，值须在指标范围内。")
    control_sample, variant_sample = obs.get("control_sample"), obs.get("variant_sample")
    if any(type(sample) is not int or sample < 1 for sample in (control_sample, variant_sample)):
        raise Invalid(f"请填写两版的{metric['sample_label']}数，至少各 1 个。")

    difference = Decimal(str(variant)) - Decimal(str(control))
    absolute = abs(difference)
    minimum = plan["min_visits"]
    threshold = Decimal(str(plan["threshold_delta"]))
    unit = metric["unit"]
    reasons = []
    if min(control_sample, variant_sample) < minimum:
        reasons.append(f"样本偏小，每版至少需要 {minimum} 个{metric['sample_label']}。")
    if absolute < threshold:
        reasons.append(f"差异未达到登记的业务门槛 {threshold:f} {unit}。")

    verdict = "insufficient"
    if randomized:
        platform = obs.get("platform_result")
        if platform not in PLATFORM_RESULTS:
            raise Invalid("请选择管理实验报告中的结论或当前状态。")
        if platform in ("pending", "none"):
            reasons.append(PLATFORM_RESULTS[platform] + "。")
            next_step = ("等平台结束实验后回填最终结果。" if platform == "pending" else
                         "可以保留原版，或用差别更明显的卖点开启新一轮实验。")
        elif not (difference > 0 if platform == "variant" else difference < 0):
            reasons.append("录入指标的变化与平台胜出版本不一致。")
            next_step = "核对 A/B 版本、主指标和实验周期，再回填一次。"
        elif reasons:
            next_step = "按登记的样本与业务门槛复核后，再决定是否采用。"
        else:
            verdict = "supported" if platform == "variant" else "reversed"
            reasons.append(PLATFORM_RESULTS[platform] + "，且两版都达到登记的样本和业务门槛。")
            next_step = "可以采用测试版，记录本次采用的卖点。" if verdict == "supported" else "可以保留原版，换一个候选卖点再测。"
    else:
        confounders = [item for item in obs.get("confounders") or [] if item]
        reasons.append("前后观察只能描述指标的变化，流量构成或同期运营活动都可能影响结果。")
        if confounders:
            reasons.append("期间发生的变化包括" + "、".join(confounders) + "。")
        next_step = sequential_next(confounders)

    direction = "高" if difference > 0 else "低"
    change = f"测试版{direction} {absolute:f} {unit}" if difference else "两版持平"
    return {"metric_id": metric_id, "metric_label": metric["label"], "value_unit": metric["value_unit"],
            "control_value": control, "variant_value": variant, "difference": float(difference), "unit": unit,
            "verdict": verdict, "verdict_label": VERDICTS[verdict], "headline": f"{change}，{VERDICTS[verdict]}",
            "reasons": reasons, "level": "平台随机实验" if randomized else "前后对比（只看方向）", "next": next_step}


def observe(project: dict, obs: dict, launches: LaunchStore, expected: int) -> dict:
    if project["status"] not in ("observe", "done"):
        raise Conflict("测试还没有登记。先在「登记测试」这一步登记好，测试跑起来再回填数据。")
    plan = project["experiment"]
    result = assess(obs, plan)
    source = (obs.get("source") or "").strip()[:120]
    period = (obs.get("period") or "").strip()[:120]
    platform_result = obs.get("platform_result") or ""
    if result.get("metric_id"):
        control_period = (obs.get("control_period") or "").strip()[:120]
        variant_period = (obs.get("variant_period") or "").strip()[:120]
        if not source:
            raise Invalid("请填写数据来源。")
        if plan["method"] == "amazon_mye" and not period:
            raise Invalid("请填写平台实验周期。")
        if plan["method"] == "sequential" and not (control_period and variant_period):
            raise Invalid("请分别填写改版前与改版后的观察周期。")
        if plan["method"] == "sequential":
            platform_result = ""
        values = {"metric_id": plan["metric_id"], "control_period": control_period, "variant_period": variant_period,
                  **{key: obs[key] for key in ("control_value", "variant_value", "control_sample", "variant_sample")}}
    else:
        values = {key: obs[key] for key in ("control_visits", "control_adds", "variant_visits", "variant_adds")}
    record = {"id": f"OBS-{len(project['observations']) + 1}", "at": _now(), "revision": plan["revision"],
              "period": period, "source": source, "platform_result": platform_result, "simulated": bool(obs.get("simulated")),
              "confounders": [c for c in obs.get("confounders") or [] if c][:6], "note": (obs.get("note") or "").strip()[:1200],
              **values, "assessment": result}
    project["observations"].append(record)  # corrections append; earlier readings stay visible
    project["status"] = "observe"
    return launches.save(project, expected, "observe", {"id": record["id"], "verdict": result["verdict"]})


def decide(project: dict, decision: str, note: str, launches: LaunchStore, expected: int) -> dict:
    if not project["observations"]:
        raise Conflict("先回填一次两版数据，再做决定。")
    if decision not in DECISIONS:
        raise Invalid("决定只能是采用测试版、继续测试或保留原版。")
    last = project["observations"][-1]
    verdict = last["assessment"]["verdict"]
    differs = (decision == "adopt" and verdict != "supported") or (decision == "revert" and verdict == "supported")
    project["decisions"].append({"observation": last["id"], "decision": decision, "label": DECISIONS[decision],
                                 "note": note.strip()[:1200], "at": _now(), "system": VERDICTS[verdict], "differs": differs})
    project["status"] = "observe" if decision == "continue" else "done"
    return launches.save(project, expected, "decide", {"decision": decision, "system": verdict})


# ------------------------------------------------------------------ 脱敏后的知乎分享草稿
def share_draft(project: dict) -> dict:
    """A Zhihu answer draft about the method and the direction of the result. No ASIN, no shop numbers, no costs."""
    hyp = project.get("hypothesis") or {}
    buyer = project.get("buyer") or {}
    zhihu = project.get("zhihu") or {}
    last = project["observations"][-1] if project.get("observations") else None
    pick = next((row for row in buyer.get("candidates") or [] if row["aspect"] == hyp.get("aspect")), {})
    removed = [row["text"] for row in (project.get("baseline_check") or {}).get("remove") or []]
    steps = [f"先看当地同类评论：{buyer.get('scope_rows') or '一批'} 条历史同类评论里，有 {pick.get('mentions') or '几'} 条提到「{hyp.get('label', '某个卖点')}」。"
             "样本不大，所以把它定成测试假设，没有直接当结论。"]
    if zhihu.get("tips"):
        steps.append("再翻知乎上做过同站点的前辈经验，上新前先核对了这几件事：" + "；".join(tip["text"].rstrip("。") for tip in zhihu["tips"][:2]) + "。")
    steps.append("测试只改商品要点第一条" + (f"，原稿里「{'」「'.join(removed)}」这类说法两版都先去掉" if removed else "") + "，免得测不清是哪句话起作用。")
    order = "一二三四"
    simulated = project.get("demo") or (last or {}).get("simulated")
    intro = "用模拟数据演示一次商品页优化。" if simulated else "分享一下这次商品页优化的做法。"
    paragraphs = [f"在{project['market_name']}站上新一款{_short(project['product_text'])}时，第一条要点该讲什么？{intro}"]
    paragraphs += [f"第{order[i]}步，{text}" for i, text in enumerate(steps)]
    if last:
        result = last["assessment"]
        difference = result.get("difference", result.get("diff_pp", 0))
        trend = "测试版指标偏高" if difference > 0 else "测试版指标偏低" if difference < 0 else "两版指标持平"
        paragraphs.append(f"复盘时观察到{trend}，判断为「{result['verdict_label']}」。")
    paragraphs.append("示例用于说明复盘方法，欢迎补充你的验证方式。" if simulated else "个人经验，品类和站点不同结论可能不一样，欢迎补充。")
    text = "\n\n".join(paragraphs)
    text = re.sub(r"\bB0[A-Z0-9]{8}\b", "[ASIN 已隐去]", text)
    question = (zhihu.get("questions") or [{}])[0]
    return {"text": text, "question": question or None,
            "removed": ["ASIN", "店铺指标与样本量", "成本与售价", "广告预算"],
            "note": "草稿只写做法和方向，不含店铺数据。发布前请自己读一遍，由你在知乎发布。"}


def _short(text: str) -> str:
    return re.split(r"[，,。；;]", text)[0][:30]


# ------------------------------------------------------------------ AI 总监：进度、下一步、卡在哪
def director(project: dict) -> dict:
    status, block = project["status"], project.get("block")
    hyp = project.get("hypothesis") or {}
    buyer = project.get("buyer") or {}
    if block == "needs_evidence":
        return {"headline": "买家证据不够，先补证据", "owner": "buyer",
                "next": buyer.get("next") or "换一个更接近的商品描述，或补当地同类商品的评论后重新调研。", "action": "research"}
    if block == "needs_facts":
        return {"headline": "缺商品事实，商品页准备专员写不了稿", "owner": "listing",
                "next": "在「已确认的商品事实」里补上与这个卖点有关的一行（例如「质地：水状」），保存后自动重新生成。", "action": "facts"}
    if block == "needs_baseline":
        return {"headline": "测试稿已生成，等你补上原版要点", "owner": "listing",
                "next": "粘贴当前商品页的第一条要点，核对两版具体改了什么。", "action": "baseline"}
    if block == "same_baseline":
        return {"headline": "两版要点相同，先换一个卖点", "owner": "buyer",
                "next": "从买家研究结果选另一个卖点，或核对原版要点是否填对。", "action": "choose"}
    if block == "risky_baseline":
        return {"headline": "原版要点命中宣称风险，先修订", "owner": "listing",
                "next": "修订当前商品页里命中的说法，再把清理后的第一条要点保存为原版。", "action": "baseline"}
    last = project["observations"][-1] if project.get("observations") else None
    plans = {
        "research": ("新任务，等待调研", "buyer", "点「开始调研」：买家研究专员和知乎经验专员会依次交付。", "research"),
        "choose": (f"买家研究建议先测「{buyer.get('title', '').replace('建议先测', '').strip('「」') or '一个卖点'}」，等你选卖点", "buyer",
                   "看买家原话和知乎提醒，选一个卖点交给商品页准备专员。", "choose"),
        "review": (f"「{hyp.get('label', '')}」测试稿已生成，等审核", "listing", "核对测试要点和发布前检查，批准或退回。", "approve"),
        "execute": ("版本已批准，等你登记测试", "review",
                    "在 Seller Central 核对实验资格，或选定改版前后的观察周期。登记方式、指标和业务门槛。", "experiment"),
        "observe": ((f"最近一次复盘：{last['assessment']['headline']}" if last else "测试进行中，等回填两版数据"), "review",
                    last["assessment"]["next"] if last else "按登记的指标回填两版数据与来源。", "observe"),
        "done": ("本轮已复盘", "director", "可以起草知乎分享，或用另一个候选卖点开下一轮。", "share"),
    }
    headline, owner, nxt, action = plans[status]
    return {"headline": headline, "owner": owner, "next": nxt, "action": action}


def view(project: dict) -> dict:
    """The project as the page reads it: the document plus stage labels and the director's brief."""
    if project["status"] in ("review", "execute") and project["revisions"]:
        latest = project["revisions"][-1]
        if "diagnosis" not in latest:
            diagnosis = _listing_diagnosis(project, latest)
            baseline = latest["baseline"] if diagnosis["status"] != "needs_baseline" else ""
            latest = {**latest, "baseline": baseline, "diagnosis": diagnosis}
            project = {**project, "revisions": [*project["revisions"][:-1], latest],
                       "block": diagnosis["status"] if diagnosis["status"] in BASELINE_BLOCKS else None}
    return {**project, "stage_label": STAGE_LABEL[project["status"]], "block_label": BLOCK_LABEL.get(project.get("block") or ""),
            "director": director(project), "stages": [{"id": key, "label": label} for key, label in STAGES]}
