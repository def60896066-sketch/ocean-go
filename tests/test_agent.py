"""The agent end to end with fake Zhihu and fake LLM transports: no network, no credentials.

What must hold:
  * without any key the agent still runs every required step and writes a fully cited report
  * with Zhihu configured the mismatch card's domestic end is Zhihu, every cell links back to Zhihu content,
    and 问过来人 produces advice whose every line cites recalled Zhihu content
  * on 30001 the circuit breaker stops further calls and the side falls back to the offline snapshot
  * the LLM planner's tool calls are executed; a planner failure falls back to the rule plan
  * an LLM report is accepted only if it validates; one rewrite is allowed; otherwise the template is used
"""
from __future__ import annotations

import json
import re

import pytest

from app.agent import Agent
from app.agent.composer import validate_report
from app.agent.evidence import EvidenceLedger, citations_in
from app.agent.planner import deterministic_plan, parse_task
from app.config import Settings, VOICE_PATH
from app.llm import LLMClient
from app.zhihu import FileCache

needs_build = pytest.mark.skipif(not VOICE_PATH.exists(), reason="run python -m app.pipeline build first")
TASK = "我在日本亚马逊卖美妆，文案「烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一，送礼首选」，日本站物流要注意什么？"
SNIPPETS = [
    "这款精华质地清爽，吸收很快，不黏腻，性价比也不错，值得回购。",
    "包装太简陋了，瓶子还漏了，物流也慢，客服推来推去，体验很差。",
    "正品吗？生产日期很新，效果一般，用了两周没什么变化，有点失望。",
    "味道很好闻，香味淡淡的，敏感肌用了也没有刺激过敏，非常温和。",
    "价格偏贵，但效果确实明显，美白淡斑这块国货里算有效的了。",
    "颜值很高，外观设计精致，送人很有面子，质量做工也没得挑。",
]


# ---------------------------------------------------------------- unit level
def test_parse_task_reads_market_category_copy_and_question():
    task = parse_task({"task": TASK})
    assert task["market"] == "JP" and task["category"] == "beauty"
    assert task["product_text"].startswith("烟酰胺美白淡斑精华")
    assert "物流" in task["question"]
    assert task["readings"]["market"] == "从文本识别"


def test_parse_task_defaults_are_reported_not_hidden():
    task = parse_task({"task": "帮我看看"})
    assert task["market"] == "JP" and task["readings"]["market"] == "默认值"
    assert task["product_text"] is None and task["readings"]["question"] == "默认问题"


def test_vietnam_plan_uses_web_search_for_the_receiver_side():
    # 越南 has no review corpus: the receiver side comes from 全网搜索, then the card is built against Zhihu.
    task = parse_task({"task": "越南 美妆 市场怎么进"})
    tools = [step["tool"] for step in deterministic_plan(task)]
    assert task["market"] == "VN" and not task["has_reviews"]
    assert tools[:3] == ["market_insight", "market_signals", "mismatch_card"]
    task_jp = parse_task({"task": "日本 护肤"})
    assert task_jp["has_reviews"] and [s["tool"] for s in deterministic_plan(task_jp)][:2] == ["market_insight", "mismatch_card"]


def test_ledger_rejects_unknown_ids_and_unsourced_percentages():
    ledger = EvidenceLedger()
    ledger.add("JP-beauty-pain-1", "cluster", "痛点")
    ledger.register_number(0.186)
    good = {"sections": [{"id": "summary", "paragraphs": [{"text": "质地提及 18.6% [JP-beauty-pain-1]"}]}]}
    bad = {"sections": [{"id": "summary", "paragraphs": [{"text": "质地提及 42% [JP-beauty-pain-9]"}, {"text": "没有引用的一段"}]}]}
    assert validate_report(good, ledger, {"summary"})["ok"]
    problems = " ".join(validate_report(bad, ledger, {"summary", "limits"})["problems"])
    assert "JP-beauty-pain-9" in problems and "42%" in problems and "没有引用" in problems and "limits" in problems


def test_json_safe_turns_nan_into_null():
    """"NaN" is what json.dumps writes for a missing number, and no browser can parse it: a saved run would not
    open and a streamed event would break the page (seen on the first live run with the Zhihu side, 2026-12-02)."""
    from app.agent.runner import json_safe

    cleaned = json_safe({"a": float("nan"), "b": [1, {"c": float("nan")}, (float("nan"),)], "d": None, "e": 0.5, "f": "x"})
    assert cleaned == {"a": None, "b": [1, {"c": None}, [None]], "d": None, "e": 0.5, "f": "x"} and "NaN" not in json.dumps(cleaned)
    assert json.dumps({"a": float("nan")}) == '{"a": NaN}'  # what the unguarded dumps would have written


@needs_build
def test_a_saved_run_never_contains_nan(make_agent):
    """回答摘要 carry no AuthorityLevel. Whatever comes back from Zhihu, the saved trace and the final event
    must be JSON a browser can parse (the first live run with the Zhihu side broke on "NaN", 2026-12-02)."""
    agent, _ = make_agent(zhihu_transport=FakeZhihu())
    final = agent.run_to_end({"task": TASK})
    assert final["type"] == "final" and "NaN" not in json.dumps(final, default=str)
    assert "NaN" not in (agent.runs_dir / f"{final['run_id']}.json").read_text(encoding="utf-8")


def test_citations_accept_comma_separated_groups():
    assert citations_in("见 [A-1, B-2] 与 [ZH-3]") == ["A-1", "B-2", "ZH-3"]


def test_veterans_prompt_puts_the_format_last_with_an_example():
    """知乎直答 followed the format only when it came after the content with one example line (live API,
    2026-12-02): told in the system message alone it wrote a titled essay with no citation."""
    from app.agent.tools import veteran_prompt

    snippets = [("ZH-111", "日本站物流经验", 120, "FBA 入仓要预约，外箱贴标不规范会被拒收；旺季入库要排两周。"), ("ZH-222", "日本站退货", 45, "化妆品要做进口备案。")]
    prompt = veteran_prompt("日本站物流要注意什么？", "日本", "品类", "美妆", snippets)
    head, tail = prompt.split("【怎么写】")
    assert "问题：日本站物流要注意什么？" in head and "[ZH-111] 日本站物流经验（赞同 120）" in head and "[ZH-222]" in head
    assert '每行一条建议，以"- "开头' in tail and "行尾用方括号标注上面支撑它的内容编号" in tail and "不要标题、不要加粗" in tail
    assert prompt.splitlines()[-2] == "- FBA 入仓要预约 [ZH-111]"  # the example is built from the first snippet, with its own id
    assert "知乎内容没有覆盖" in prompt.splitlines()[-1]


def test_advice_keeps_only_bullets_readable_off_what_they_cite():
    from app.agent.tools import _grounded, _pairs

    sources = {"ZH-1": "日本站物流经验。FBA 入仓要预约，外箱贴标不规范会被拒收；旺季入库要排两周。",
               "ZH-2": "日本站退货。化妆品要做进口备案，没有备案的货会被海关扣。"}
    text = ("日本站卖美妆，物流要注意：\n"  # a preamble: not advice
            "- FBA 入仓要提前预约，外箱贴标不规范会被拒收 [ZH-1]\n"
            "- 化妆品需做进口备案，未备案会被海关扣货 [ZH-2]\n"
            "- 普通货代不熟悉美妆类目的监管要求，容易出问题 [ZH-1]\n"  # a real id on a sentence that is in no snippet
            "- 断货后 listing 权重会掉 [ZH-9]\n"  # an id that was never given
            "- 知乎内容没有覆盖：认证细节")
    kept, dropped = _grounded(text, sources)
    assert kept.splitlines() == ["- FBA 入仓要提前预约，外箱贴标不规范会被拒收 [ZH-1]", "- 化妆品需做进口备案，未备案会被海关扣货 [ZH-2]", "- 知乎内容没有覆盖：认证细节"]
    assert dropped == ["日本站卖美妆，物流要注意：", "- 普通货代不熟悉美妆类目的监管要求，容易出问题 [ZH-1]", "- 断货后 listing 权重会掉 [ZH-9]"]
    # a real id is nineteen digits: it must not dilute the score (the first live run dropped every faithful bullet)
    long_id = "ZH-1161468250253999577"
    source = "日本跨境卖家大概率都被日本物流坑过。日本清关严、逆算严、稽查严。贪便宜找小货代，一单翻车。很多商家被低价吸引，入仓后才被收取体积重费、燃油附加费。"
    kept, dropped = _grounded(f"- 日本清关严、逆算严，勿贪低价货代，看清体积重、燃油等附加费明细 [{long_id}]", {long_id: source})
    assert kept.startswith("- 日本清关严") and dropped == [] and "ZH" not in "".join(_pairs(f"x [{long_id}]"))


# ---------------------------------------------------------------- fakes
class FakeZhihu:
    """Routes by path. Search returns 12 distinct snippets per query; 直答 cites the first two ids it was given."""

    def __init__(self, fail_search_after: int | None = None):
        self.calls = []
        self.fail_search_after = fail_search_after

    def __call__(self, method, url, headers, params, body, timeout):
        self.calls.append(url)
        if url.endswith("/zhihu_search"):
            searches = sum(1 for u in self.calls if u.endswith("/zhihu_search"))
            if self.fail_search_after is not None and searches > self.fail_search_after:
                return 200, {"Code": 30001, "Message": "quota exhausted"}
            query = params["Query"]
            items = [{"ContentID": f"{abs(hash(query)) % 10**8}{i:02d}", "Title": f"{query} 的讨论 {i}", "ContentText": "<em>" + SNIPPETS[i % len(SNIPPETS)] + "</em>",
                      "Url": f"https://www.zhihu.com/question/{100 + i % 3}/answer/{abs(hash(query)) % 10**6}{i}", "VoteUpCount": 100 - i, "AuthorityLevel": str(1 + i % 3)} for i in range(12)]
            return 200, {"Code": 0, "Data": {"Items": items}}
        if url.endswith("/question_answers"):
            return 200, {"Code": 0, "Data": {"Items": [{"ContentToken": f"qa{params['QuestionUrl'][-3:]}{i}", "Summary": SNIPPETS[(i + 2) % len(SNIPPETS)], "Url": params["QuestionUrl"] + f"/answer/9{i}"} for i in range(5)], "Paging": {"IsEnd": True}}}
        if url.endswith("/chat/completions"):
            # advice rewritten off the first two snippets it was given, so that each bullet reads off the one it cites
            prompt = body["messages"][-1]["content"]
            bullets = [f"- {match.group(2).split('。')[0][:24]} [{match.group(1)}]" for match in re.finditer(r"\[(ZH-[A-Za-z0-9_\-]+)\] [^\n]*\n([^\n]+)", prompt)]
            return 200, {"choices": [{"message": {"content": "\n".join(bullets[:2] + ["- 知乎内容没有覆盖：认证细节"])}}]}
        if url.endswith("/global_search"):
            return 200, {"Code": 0, "Data": {"Items": [{"Title": "Review", "ContentText": "nice", "Url": "https://example.com/a"}]}}
        return 200, {"Code": 0, "Data": {}}


class FakeLLM:
    """Planner: insight + mismatch, then ask_veterans, then stop. Writer: per-attempt behaviour from `reports`."""

    def __init__(self, reports=("good",), planner_fails=False):
        self.reports = list(reports)
        self.planner_fails = planner_fails
        self.planner_round = 0
        self.draft_calls = 0
        self.writer_calls = 0

    def __call__(self, method, url, headers, params, body, timeout):
        if "tools" in body:
            if self.planner_fails:
                return 500, {"error": "boom"}
            self.planner_round += 1
            rounds = {
                1: [("market_insight", {"market": "JP", "category": "beauty"}), ("mismatch_card", {"market": "JP", "category": "beauty"})],
                2: [("ask_veterans", {"question": "日本站物流和外箱有什么要求", "market": "JP", "category": "beauty"})],
            }
            calls = rounds.get(self.planner_round)
            if not calls:
                return 200, {"choices": [{"message": {"content": "证据够了，报告突出质地与外箱。"}}]}
            return 200, {"choices": [{"message": {"content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a, ensure_ascii=False)}} for i, (n, a) in enumerate(calls)]}}]}
        prompt = body["messages"][-1]["content"]
        if "【改写范围】" in prompt:
            self.draft_calls += 1
            return 503, {"error": "draft generation unavailable in this fixture"}
        self.writer_calls += 1
        behaviour = self.reports.pop(0) if self.reports else "bad"
        evidence = json.loads(prompt.split("【证据列表】\n", 1)[1].splitlines()[0])
        first = evidence[0]["id"]
        cite = first if behaviour == "good" else "NOPE-1"
        sections = [{"id": sid, "title": sid, "paragraphs": [f"结论 [{cite}]"]} for sid in ("summary", "voices", "mismatch", "veterans", "distribution")]
        sections.append({"id": "limits", "title": "局限", "paragraphs": ["词典不处理否定"]})
        return 200, {"choices": [{"message": {"content": json.dumps({"sections": sections}, ensure_ascii=False)}}]}


@pytest.fixture
def make_agent(tmp_path):
    from app.store import Store

    counter = iter(range(100))

    def build(zhihu_transport=None, llm_transport=None):
        n = next(counter)  # every agent gets its own LLM cache, so fake replies are never served from another agent's cache
        secret = Settings(zhihu_access_secret="test-secret", zhihu_api_base="https://example.invalid") if zhihu_transport is not None else Settings()
        store = Store(secret, scratch_dir=tmp_path / f"scratch{n}")  # snapshots land in the temp dir, never in build/
        store.zhihu.transport = zhihu_transport or store.zhihu.transport
        store.zhihu.cache = FileCache(tmp_path / f"zc{n}")
        store._zhihu_sides.clear()
        store._web_sides.clear()
        llm = LLMClient(Settings(llm_base_url="https://llm.invalid", llm_api_key="k", llm_model="fake") if llm_transport else Settings(), FileCache(tmp_path / f"lc{n}"), llm_transport) if llm_transport else LLMClient(Settings(), FileCache(tmp_path / f"lc{n}"))
        return Agent(store, llm=llm, runs_dir=tmp_path / f"runs{n}"), store

    return build


# ---------------------------------------------------------------- end to end
@needs_build
def test_no_keys_still_runs_every_required_step_with_a_cited_report(make_agent):
    agent, _ = make_agent()
    events = list(agent.run({"task": TASK}))
    final = events[-1]
    tools = [e["tool"] for e in events if e["type"] == "tool_end"]
    assert tools[:2] == ["market_insight", "mismatch_card"] and "localize_copy" in tools and "ask_veterans" in tools
    assert final["type"] == "final" and final["validation"]["ok"] and final["report"]["writer"] == "template"
    assert next(e for e in events if e["type"] == "tool_end" and e["tool"] == "ask_veterans")["status"] == "skipped"
    assert final["views"]["mismatch"]["domestic_source"]["source"] == "amazon_cn"
    assert agent.load(final["run_id"])["stats"]["tool_calls"] == len(tools)


@needs_build
def test_zhihu_becomes_the_domestic_end_and_veterans_advice_is_cited(make_agent):
    transport = FakeZhihu()
    agent, store = make_agent(zhihu_transport=transport)
    final = agent.run_to_end({"task": TASK})
    card = final["views"]["mismatch"]
    assert card["domestic_source"]["source"] == "zhihu" and card["basis"] == "share_of_voice"
    cells = [e for b in ("both_care", "only_overseas", "only_domestic") for e in card[b]]
    assert cells and any(e["domestic_evidence"] and e["domestic_evidence"][0]["url"].startswith("https://www.zhihu.com/") for e in cells)
    veterans = final["views"]["veterans"]
    assert veterans["mode"] == "zhida" and veterans["validation"]["ok"]
    assert final["validation"]["ok"], final["validation"]["problems"]
    assert any(item["kind"] == "zhihu" for item in final["evidence"])
    assert store.zhihu_voice.snapshot_path("beauty").exists()  # live results are kept as the offline snapshot
    assert any(u.endswith("/question_answers") for u in transport.calls)


@needs_build
def test_quota_exhaustion_trips_the_breaker_and_falls_back_to_snapshot(make_agent):
    agent, store = make_agent(zhihu_transport=FakeZhihu())
    store.zhihu_side("beauty")  # fills the snapshot
    tripping = FakeZhihu(fail_search_after=0)
    store.zhihu.transport = tripping
    store.zhihu.cache = FileCache(store.zhihu.cache.directory.parent / "fresh")
    side = store.zhihu_side("beauty", refresh=True)
    assert side["status"] == "snapshot" and side["available"]
    searches = [u for u in tripping.calls if u.endswith("/zhihu_search")]
    assert len(searches) == 1  # the first 30001 stops the loop; the breaker keeps the rest away
    assert store.zhihu.tripped("zhihu_search")


@needs_build
def test_llm_planner_tool_calls_are_executed_and_report_validates(make_agent):
    llm = FakeLLM(reports=("good",))
    agent, _ = make_agent(zhihu_transport=FakeZhihu(), llm_transport=llm)
    events = list(agent.run({"task": TASK}))
    final = events[-1]
    tools = [e["tool"] for e in events if e["type"] == "tool_end"]
    assert events[0]["brain"] == "llm"
    assert tools[:3] == ["market_insight", "mismatch_card", "ask_veterans"]
    assert any(e["type"] == "guardrail" for e in events)  # claim_check and localize_copy were required and added
    assert "localize_copy" in tools
    assert llm.draft_calls == 1
    assert final["report"]["writer"] == "llm" and final["validation"]["ok"]


@needs_build
def test_llm_report_gets_one_rewrite_then_falls_back_to_template(make_agent):
    agent, _ = make_agent(llm_transport=FakeLLM(reports=("bad", "good")))
    final = agent.run_to_end({"task": TASK})
    assert final["report"]["writer"] == "llm"
    agent2, _ = make_agent(llm_transport=FakeLLM(reports=("bad", "bad")))
    events = list(agent2.run({"task": TASK}))
    validate = next(e for e in events if e["type"] == "validate")
    assert len(validate["attempts"]) == 2 and validate["writer"] == "template" and "NOPE-1" in validate["fallback_reason"]
    assert events[-1]["validation"]["ok"]


@needs_build
def test_planner_failure_falls_back_to_rule_plan(make_agent):
    agent, _ = make_agent(llm_transport=FakeLLM(planner_fails=True))
    events = list(agent.run({"task": TASK}))
    assert any(e["type"] == "fallback" for e in events)
    assert "mismatch_card" in [e["tool"] for e in events if e["type"] == "tool_end"]
