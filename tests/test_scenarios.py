"""The scenario packs: 卖货 keeps its review corpus, 接单 and 迎客 run the same engine with the receiver side
built from 全网搜索. No network and no credentials: Zhihu, 全网搜索 and the LLM are fake transports."""
from __future__ import annotations

import json
import re
import time
from types import SimpleNamespace

import pytest

from app.agent import Agent
from app.agent.composer import deterministic_report, validate_report
from app.agent.evidence import EvidenceLedger
from app.agent.planner import deterministic_plan, parse_task
from app.agent.tools import tools_for
from app import content, distribution
from app.config import RULES_DIR, Settings
from app.content import inquiry_gap, validate_draft
from app.inquiry import requirements
from app.llm import LLMClient
from app.rule_engine import CJK, ClaimRuleEngine
from app.scenario import load_scenarios
from app.store import Store
from app.zhihu import FileCache

SCENARIOS = load_scenarios()
INQUIRY = ("We are interested in your air fryers. Please quote FOB Shenzhen for 1,000 pcs, "
           "and confirm CE and GS certification, lead time and payment terms.")
REPLY = "您好，我们是佛山专业家电厂家，价格优惠，质量第一，欢迎订购"
B2B_TASK = f"我在佛山做小家电出口，收到德国采购商的询盘「{INQUIRY}」，回复草稿「{REPLY}」，德国采购商还看重什么？"
GBA_TASK = "我在深圳开牙科诊所，想吸引港客，文案「进口种植牙 2980 元一颗，无痛微创，院长亲诊，微信预约」，香港顾客最在意什么？"
MISSING = ["lead_time", "certification", "payment_terms", "logistics_terms"]  # what the reply draft leaves out, in lexicon order

# What the two sides say in the fakes. The sender side (Zhihu, simplified) talks price and booking; the
# receiver side (全网搜索, traditional Cantonese) talks qualification, follow-up and crossing the border.
ZH_SNIPPETS = [
    "深圳牙科诊所价格便宜很多，种植牙优惠力度大，性价比高。",
    "港客来做牙，预约很方便，微信小程序就能约，流程简单。",
    "诊所服务态度好，环境也不错，收费透明，港人都说划算。",
    "进口种植体质量好，医生技术专业，效果不错，预约要趁早。",
    "做港客生意价格要实惠，美团团购优惠多，预约电话打得通。",
    "港人北上消费主要看价格，其次方便预约，服务态度也很重要。",
]
WEB_SNIPPETS = [
    "深圳牙醫收費平，不過要睇醫生有冇註冊，資質好先敢去做。",
    "過關好方便，口岸附近就有，用支付寶得，八達通唔一定得。",
    "做完之後要跟進，覆診同售後保障好緊要，唔係出事冇人理。",
    "醫生有註冊，服務態度好，環境乾淨，但係等位等咗好耐。",
    "北上睇牙最緊係資質同監管保障，價錢平之餘都要有保險。",
    "口岸過關快，地鐵直達，預約方便，質素唔錯，值得再嚟。",
]


SIMPLIFIED_WEB_SNIPPETS = [  # mainland pages about the same customers, in the simplified script
    "深圳牙科诊所价格便宜，预约很方便，服务态度也好。",
    "港人北上消费主要看价格，过关也方便，口岸附近就有。",
]

EN_WEB_SNIPPETS = [  # what sourcing guides tell buyers to check (接单: the receiver side is English)
    "Ask for CE and GS test reports before you pay: certification is the first thing to verify.",
    "Negotiate the MOQ and the lead time in writing; a 30% deposit by T/T is common, the balance before shipment.",
    "Book a third-party inspection before the goods leave the factory; quality control is not optional.",
    "A supplier who refuses a sample or a factory audit is a red flag: vet them and ask for references.",
    "FOB Shenzhen is the usual terms; check what the freight and customs clearance will add.",
]


class FakeZhihu:
    """知乎搜索 returns `per_query` snippets of the sender pool (plus 回答摘要 under the top questions);
    全网搜索 returns `per_query` pages of the receiver pool: `zhihu_per_query` of them on zhuanlan.zhihu.com,
    `local_per_query` on www.tkww.hk (a host of the scenario's receiver list), the rest on example.com, and
    the first `undated_per_query` of the non-Zhihu ones without an EditTime; 直答 cites the first two ids."""

    def __init__(self, per_query: int = 10, web_fails_after: int | None = None, web_pool: list[str] | None = None,
                 local_per_query: int = 0, zhihu_per_query: int = 0, undated_per_query: int = 0, en_web_pool: list[str] | None = None):
        self.per_query = per_query
        self.web_fails_after = web_fails_after
        self.web_pool = web_pool or WEB_SNIPPETS
        self.en_web_pool = en_web_pool or EN_WEB_SNIPPETS
        self.local_per_query = local_per_query
        self.zhihu_per_query = zhihu_per_query
        self.undated_per_query = undated_per_query
        self.calls: list[str] = []
        self.filters: list[str | None] = []

    def __call__(self, method, url, headers, params, body, timeout):
        self.calls.append(url)
        if url.endswith("/zhihu_search"):
            query = params["Query"]
            items = [{"ContentID": f"z{abs(hash(query)) % 10**6}{i:02d}", "Title": f"{query} 的讨论 {i}", "ContentText": "<em>" + ZH_SNIPPETS[i % len(ZH_SNIPPETS)] + "</em>",
                      "Url": f"https://www.zhihu.com/question/{100 + i % 3}/answer/{abs(hash(query)) % 10**6}{i}", "VoteUpCount": 100 - i, "AuthorityLevel": "1"} for i in range(self.per_query)]
            return 200, {"Code": 0, "Data": {"Items": items}}
        if url.endswith("/global_search"):
            if self.web_fails_after is not None and sum(1 for u in self.calls if u.endswith("/global_search")) > self.web_fails_after:
                return 200, {"Code": 30001, "Message": "quota exhausted"}
            self.filters.append(params.get("Filter"))  # the product is expected never to send one
            query = params["Query"]
            pool = self.en_web_pool if not CJK.search(query) else self.web_pool
            items = []
            for i in range(self.per_query):
                if i < self.zhihu_per_query:
                    host = "https://zhuanlan.zhihu.com/p"
                elif i < self.zhihu_per_query + self.local_per_query:
                    host = "https://www.tkww.hk"
                else:
                    host = "https://example.com"
                undated = self.zhihu_per_query <= i < self.zhihu_per_query + self.undated_per_query
                items.append({"Title": f"{query} guide {i}", "ContentText": pool[i % len(pool)], "Url": f"{host}/{abs(hash(query)) % 10**6}/{i}",
                              "EditTime": None if undated else int(time.time())})
            return 200, {"Code": 0, "Data": {"Items": items}}
        if url.endswith("/question_answers"):
            return 200, {"Code": 0, "Data": {"Items": [{"ContentToken": f"qa{params['QuestionUrl'][-3:]}{i}", "Summary": ZH_SNIPPETS[(i + 2) % len(ZH_SNIPPETS)], "Url": params["QuestionUrl"] + f"/answer/9{i}"} for i in range(5)], "Paging": {"IsEnd": True}}}
        if url.endswith("/chat/completions"):
            # advice rewritten off the first two snippets it was given, so that each bullet reads off the one it cites
            bullets = [f"- {match.group(2).split('。')[0][:24]} [{match.group(1)}]" for match in re.finditer(r"\[(ZH-[A-Za-z0-9_\-]+)\] [^\n]*\n([^\n]+)", body["messages"][-1]["content"])]
            return 200, {"choices": [{"message": {"content": "\n".join(bullets[:2] + ["- 知乎内容没有覆盖：资质细节"])}}]}
        return 200, {"Code": 0, "Data": {}}


class FakeLLM:
    """A planner that follows a fixed script of tool calls per round, and a writer that cites the first evidence
    id it is shown, or `reply` when the call is for generated copy (a chat_json call without tools)."""

    def __init__(self, rounds: dict[int, list[tuple[str, dict]]], draft: dict | None = None):
        self.rounds = rounds
        self.draft = draft
        self.round = 0
        self.prompts: list[str] = []
        self.schemas: list[dict] = []

    def __call__(self, method, url, headers, params, body, timeout):
        if "tools" in body:
            self.round += 1
            self.schemas = body["tools"]
            self.prompts.append(body["messages"][0]["content"] + "\n" + body["messages"][-1]["content"])  # what the planner is told, system and task
            calls = self.rounds.get(self.round)
            if not calls:
                return 200, {"choices": [{"message": {"content": "证据够了。"}}]}
            return 200, {"choices": [{"message": {"content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}} for i, (name, args) in enumerate(calls)]}}]}
        self.prompts.append(body["messages"][-1]["content"])
        if not body["messages"][0]["content"].startswith("你是「Ocean go」的报告撰写人"):  # a request for generated copy
            if self.draft is None:
                return 200, {"choices": [{"message": {"content": "not json"}}]}
            return 200, {"choices": [{"message": {"content": json.dumps(self.draft, ensure_ascii=False)}}]}
        evidence = json.loads(body["messages"][-1]["content"].split("【证据列表】\n", 1)[1].splitlines()[0])
        first = evidence[0]["id"]
        sections = [{"id": sid, "title": sid, "paragraphs": [f"结论 [{first}]"]} for sid in ("summary", "voices", "mismatch", "copy", "veterans", "distribution")]
        sections.append({"id": "limits", "title": "局限", "paragraphs": ["词典不处理否定"]})
        return 200, {"choices": [{"message": {"content": json.dumps({"sections": sections}, ensure_ascii=False)}}]}


def wired(store: Store, transport, cache_dir) -> Store:
    store.zhihu.transport = transport
    store.zhihu.cache = FileCache(cache_dir)
    return store


@pytest.fixture
def make(tmp_path):
    counter = iter(range(100))

    def build(transport: FakeZhihu | None = None, llm: FakeLLM | None = None):
        number = next(counter)
        secret = Settings(zhihu_access_secret="test-secret", zhihu_api_base="https://example.invalid") if transport is not None else Settings()
        store = Store(secret, scratch_dir=tmp_path / f"scratch{number}")  # snapshots land in the temp dir, never in build/
        if transport is not None:
            wired(store, transport, tmp_path / f"zc{number}")
        llm_settings = Settings(llm_base_url="https://llm.invalid", llm_api_key="k", llm_model="fake") if llm is not None else Settings()
        return Agent(store, llm=LLMClient(llm_settings, FileCache(tmp_path / f"lc{number}"), llm), runs_dir=tmp_path / f"runs{number}"), store

    return build


class DraftLLM:
    """Stands in for the copy-writing model: returns one fixed draft and remembers what it was asked."""

    def __init__(self, draft: dict):
        self.draft, self.configured, self.system, self.user = draft, True, None, None

    def chat_json(self, system, user, **_):
        self.system, self.user = system, user
        return self.draft


# ---------------------------------------------------------------- the packs themselves
def test_three_packs_cover_the_official_groups():
    assert set(SCENARIOS) == {"ecommerce", "foreign_trade", "gba_life"}
    assert {scenario.official for scenario in SCENARIOS.values()} == {"跨境电商", "湾区外贸", "粤港澳双城生活"}
    assert SCENARIOS["ecommerce"].web_markets == ("VN",) and SCENARIOS["ecommerce"].markets[0] == "JP"
    assert set(SCENARIOS["foreign_trade"].web_markets) == set(SCENARIOS["foreign_trade"].markets)  # no review corpus anywhere
    assert SCENARIOS["gba_life"].markets == ("HK", "MO") and SCENARIOS["gba_life"].uses_web("MO")
    assert SCENARIOS["foreign_trade"].detector.languages == ("en", "zh") and SCENARIOS["gba_life"].detector.languages == ("yue", "zh")
    for scenario in SCENARIOS.values():
        public = scenario.public()
        assert public["id"] == scenario.id and public["examples"] and {m["id"] for m in public["markets"]} == set(scenario.markets) | set(scenario.open_markets)


def test_consumer_lexicon_moved_unchanged():
    detector = SCENARIOS["ecommerce"].detector
    assert len(detector.labels) == 13 and detector.labels["texture_feel"] == "质地肤感" and detector.languages == ("de", "en", "es", "fr", "ja", "vi", "zh")
    assert detector.detect("It irritated my skin and caused a rash", "en") == ["skin_reaction"]
    assert detector.detect("the cap broke", "en") == ["packaging"] and detector.detect("the capacity is fine", "en") == []
    assert SCENARIOS["ecommerce"].veteran_queries("JP", SCENARIOS["ecommerce"].subject("beauty")) == ["日本 跨境电商 美妆 经验", "亚马逊日本站 美妆 卖家", "日本市场 美妆 出海 踩坑"]


def test_b2b_lexicon_reads_the_inquiry_and_the_reply():
    detector = SCENARIOS["foreign_trade"].detector
    assert {"certification", "lead_time", "payment_terms", "price_quote", "logistics_terms"} <= set(detector.detect(INQUIRY, "en"))
    assert "moq" not in detector.detect(INQUIRY, "en")  # "1,000 pcs" is a quantity, not the words 起订量 / MOQ: the lexicon does not guess
    assert detector.detect(REPLY, "zh") == ["price_quote", "quality_control"]
    assert detector.detect("We need a certain quality and good communication", "en") == ["quality_control", "communication"]  # "certain" is not "certif"


def test_gba_lexicon_reads_simplified_and_cantonese():
    detector = SCENARIOS["gba_life"].detector
    assert detector.detect("进口种植牙 2980 元一颗，无痛微创，院长亲诊，微信预约", "zh") == ["booking", "authenticity"]
    assert {"price_value", "credential", "queue_wait"} <= set(detector.detect("深圳牙醫收費平，醫生有冇註冊，等位等咗好耐", "yue"))
    assert detector.detect("排隊好耐", "zh") == [] and detector.detect("排队很久", "yue") == []  # the two scripts do not leak into each other


def test_scenario_claims_apply_only_in_their_scenario():
    text = "进口种植牙 2980 元一颗，无痛微创，院长亲诊，微信预约"
    base = {flag["rule_id"] for flag in ClaimRuleEngine(RULES_DIR / "claims_rules.yaml").check(text, "JP")}
    gba = {flag["rule_id"] for flag in ClaimRuleEngine(RULES_DIR / "claims_rules.yaml", SCENARIOS["gba_life"].extra_claims).check(text, "HK")}
    assert base == set() and gba == {"treatment_guarantee", "origin_credential"}


def test_query_templates_fill_from_the_scenario():
    trade, gba = SCENARIOS["foreign_trade"], SCENARIOS["gba_life"]
    assert "how to vet LED lighting suppliers in China" in trade.receiver_queries("US", trade.subject("lighting"))
    assert "importing LED lighting from China to Germany certification requirements" in trade.receiver_queries("DE", trade.subject("lighting"))
    assert "first time importer mistakes buying LED lighting from China" in trade.receiver_queries("US", trade.subject("lighting")) and len(trade.receiver_queries("US", trade.subject("lighting"))) == 8
    assert trade.receiver_queries("JP", trade.subject("led"))[0] == "how to vet led suppliers in China"  # free text is used as given
    assert gba.receiver_queries("MO", gba.subject("food"))[0] == "澳門人 北上 珠海 餐廳 心得" and gba.receiver_queries("HK", gba.subject("dental"))[0] == "香港人 北上 深圳 牙科 心得"
    assert gba.subject("宠物医院").name == "宠物医院" and gba.subject("").id == "dental"  # free text, and the default


# ---------------------------------------------------------------- understanding the task
def test_parse_task_reads_scenario_inquiry_and_copy():
    task = parse_task({"task": B2B_TASK})
    assert task["scenario"] == "foreign_trade" and task["market"] == "DE" and task["category"] == "appliance"
    assert task["inquiry"] == INQUIRY and task["product_text"] == REPLY
    assert task["readings"]["scenario"] == "从文本识别" and task["readings"]["inquiry"] == "从文本识别" and not task["has_reviews"]
    assert task["labels"]["receiver"] == "德国采购商" and task["labels"]["card_name"] == "在意点错位卡"
    assert [step["tool"] for step in deterministic_plan(task)] == ["market_signals", "mismatch_card", "inquiry_gap", "claim_check", "culture_norms", "localize_copy", "ask_veterans", "distribution_plan"]


def test_parse_task_defaults_and_explicit_choices():
    task = parse_task({"task": "帮我看看"})
    assert task["scenario"] == "ecommerce" and task["readings"]["scenario"] == "默认值" and task["has_reviews"]
    task = parse_task({"task": "深圳的餐厅想做港人生意", "scenario": "ecommerce", "market": "HK"})  # an explicit scenario wins, and the market must be one of its own
    assert task["scenario"] == "ecommerce" and task["market"] == "JP" and task["readings"]["market"].startswith("默认值")
    task = parse_task({"task": B2B_TASK, "scenario": "gba_life", "category": "牙科诊所"})  # a subject may be given by name; here the English quotation is a copy
    assert task["scenario"] == "gba_life" and task["category"] == "dental" and task["inquiry"] is None and task["product_text"] == INQUIRY
    assert parse_task({"task": "客户抱怨物流慢，怎么办"})["scenario"] == "ecommerce"  # "客户" is not a 接单 word
    assert parse_task({"task": "珠海的商场想做澳门顾客的生意"})["market"] == "MO"
    assert parse_task({"task": "香港读研值不值"})["scenario"] == "gba_life"
    assert parse_task({"task": "给美国买家的开发信：Dear John, we offer competitive prices."})["product_text"].startswith("Dear John")


def test_inquiry_gap_names_what_was_asked_and_left_out():
    gap = inquiry_gap(SCENARIOS["foreign_trade"].detector, INQUIRY, REPLY)
    asked = {row["aspect"]: row for row in gap["asked"]}
    assert set(asked) == {"price_quote", "logistics_terms", "certification", "lead_time", "payment_terms"}
    assert gap["answered"] == ["price_quote"] and gap["missing"] == MISSING
    assert asked["certification"]["matches"] == ["CE", "GS", "certification"] and asked["certification"]["evidence"] == "INQ-certification"
    assert "confirm CE and GS certification" in asked["certification"]["context"][0]
    assert inquiry_gap(SCENARIOS["foreign_trade"].detector, None, REPLY) is None
    assert inquiry_gap(SCENARIOS["foreign_trade"].detector, "Please send your catalogue.", REPLY)["asked"] == []  # nothing in the lexicon: nothing claimed


# ---------------------------------------------------------------- the generated copy
def test_generated_copy_is_checked_for_language_and_citations():
    evidence = {"MM-only_overseas-credential": {}, "INQ-moq": {}}
    claims = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml")
    post, reply = ("title", "bullets", "body", "cites"), ("subject", "greeting", "body", "cites")
    good = {"title": "深圳牙科點揀好 [MM-only_overseas-credential]", "bullets": ["醫生資質要睇清"], "body": "預約方便", "cites": ["MM-only_overseas-credential"]}
    assert validate_draft(good, evidence, "yue", claims, "HK", post)["ok"]
    simplified = {**good, "body": "价格便宜，服务态度好"}
    assert any("简体字" in problem for problem in validate_draft(simplified, evidence, "yue", claims, "HK", post)["problems"])
    english_only = {"title": "Great clinic", "bullets": [], "body": "Book now", "cites": ["MM-only_overseas-credential"]}
    assert "不是繁体中文" in validate_draft(english_only, evidence, "yue", claims, "HK", post)["problems"][0]
    english = {"subject": "Quotation for air fryers [INQ-moq]", "greeting": "Dear Mr Smith,", "body": ["Lead time: to be confirmed [INQ-moq]"], "cites": ["INQ-moq"]}
    assert validate_draft(english, evidence, "en", claims, "DE", reply)["ok"]
    assert "汉字" in validate_draft({**english, "body": ["交期待定 [INQ-moq]"]}, evidence, "en", claims, "DE", reply)["problems"][0]
    assert "缺少字段" in validate_draft({"subject": "x"}, evidence, "en", claims, "DE", reply)["problems"][0]


# ---------------------------------------------------------------- the receiver side from 全网搜索
def wired_store(tmp_path, transport) -> Store:
    store = Store(Settings(zhihu_access_secret="s", zhihu_api_base="https://example.invalid"), scratch_dir=tmp_path / "scratch")
    return wired(store, transport, tmp_path / "cache")


def test_web_side_counts_mentions_without_sentiment(tmp_path):
    store = wired_store(tmp_path, FakeZhihu())
    side = store.receiver_side("gba_life", "HK", "dental")
    assert side["available"] and side["source"] == "web" and side["market"] == "HK" and side["rows"] == 60
    aspects = {row["aspect"]: row for row in side["aspects"]}
    assert {"credential", "border_transport", "aftercare", "booking"} <= set(aspects) and all(row["neg_share"] is None for row in side["aspects"])
    assert all(row["url"].startswith("https://example.com/") and row["evidence_id"].startswith("WEB-") for rows in side["examples"].values() for row in rows)
    assert store.web_voice("gba_life").snapshot_path(("HK", "dental")).exists()
    assert side["queries"] == SCENARIOS["gba_life"].receiver_queries("HK", SCENARIOS["gba_life"].subject("dental"))


def test_web_side_refuses_to_compare_on_a_handful_of_snippets(tmp_path):
    store = wired_store(tmp_path, FakeZhihu(per_query=2))
    side = store.receiver_side("gba_life", "HK", "dental")
    assert not side["available"] and side["rows"] == 12 and "少于 30 条" in side["reason"]  # two pages per query, six queries
    card = store.web_card("gba_life", "HK", "dental")
    assert card["status"] == "unavailable" and "香港顾客一侧没有建起来" in card["reason"]


def test_web_side_falls_back_to_its_snapshot_when_the_quota_trips(tmp_path):
    store = wired_store(tmp_path, FakeZhihu())
    assert store.receiver_side("gba_life", "HK", "dental")["available"]  # fills the snapshot
    tripping = FakeZhihu(web_fails_after=0)
    wired(store, tripping, tmp_path / "fresh")
    side = store.receiver_side("gba_life", "HK", "dental", refresh=True)
    assert side["status"] == "snapshot" and side["available"] and "离线快照" in side["reason"]
    assert len([url for url in tripping.calls if url.endswith("/global_search")]) == 1  # the first 30001 stops the loop
    assert store.zhihu.tripped("global_search") and not store.zhihu.tripped("zhihu_search")


def test_web_card_aligns_the_two_snippet_sides(tmp_path):
    store = wired_store(tmp_path, FakeZhihu())
    card = store.web_card("gba_life", "HK", "dental")
    assert card["status"] == "ok" and card["basis"] == "share_of_voice"
    assert "香港顾客" in card["method"] and "内地商家" in card["method"]
    assert {entry["aspect"] for entry in card["only_overseas"]} >= {"credential", "aftercare", "border_transport"}  # what the customers' side talks about
    assert "price_value" in {entry["aspect"] for entry in card["only_domestic"]}  # what the merchants' side talks about
    cells = [entry for bucket in ("both_care", "only_overseas", "only_domestic") for entry in card[bucket]]
    for entry in cells:
        assert entry["cell_id"].startswith("MM-") and entry["cell_id"].endswith("-" + entry["aspect"])
        assert all(row["source"] == "web" for row in entry["overseas_evidence"]) and all(row["source"] == "zhihu" for row in entry["domestic_evidence"])
        assert bool(entry["overseas_evidence"]) == (entry["overseas_share"] > 0) and bool(entry["domestic_evidence"]) == (entry["domestic_share"] > 0)  # each side shows its own words, and only when it said something
    assert all(entry["overseas_evidence"] for entry in card["only_overseas"]) and all(entry["domestic_evidence"] for entry in card["only_domestic"])
    assert card["domestic_source"]["source"] == "zhihu" and card["receiver_source"]["source"] == "web"


# ---------------------------------------------------------------- end to end
def test_tools_exist_only_where_they_apply():
    assert "inquiry_gap" not in tools_for(SCENARIOS["ecommerce"]) and "inquiry_gap" in tools_for(SCENARIOS["foreign_trade"])
    # a scenario with no review market anywhere is not offered market_insight: it would only be skipped, and waste a planner call
    assert set(tools_for(SCENARIOS["gba_life"])) == {"mismatch_card", "market_signals", "claim_check", "culture_norms", "localize_copy", "ask_veterans", "distribution_plan"}
    assert "market_insight" in tools_for(SCENARIOS["ecommerce"]) and "market_insight" not in tools_for(SCENARIOS["foreign_trade"])
    schema = tools_for(SCENARIOS["gba_life"])["mismatch_card"].schema(SCENARIOS["gba_life"])
    assert schema["function"]["parameters"]["properties"]["market"]["enum"] == ["HK", "MO"]  # the planner is offered this scenario's markets only
    assert schema["function"]["parameters"]["properties"]["category"]["enum"] == list(SCENARIOS["gba_life"].subjects)


def test_without_keys_the_thin_scenarios_still_write_an_honest_report(make):
    agent, _ = make()
    events = list(agent.run({"task": B2B_TASK}))
    final = events[-1]
    tools = [event["tool"] for event in events if event["type"] == "tool_end"]
    assert tools == ["market_signals", "mismatch_card", "inquiry_gap", "claim_check", "culture_norms", "localize_copy", "ask_veterans", "distribution_plan"]
    assert final["validation"]["ok"] and final["task"]["scenario"] == "foreign_trade"
    steps = {event["tool"]: event for event in events if event["type"] == "tool_end"}
    assert steps["market_signals"]["status"] == "skipped" and "ZHIHU_ACCESS_SECRET" in steps["market_signals"]["note"]
    assert steps["mismatch_card"]["status"] == "skipped" and "德国采购商一侧没有建起来" in steps["mismatch_card"]["note"]
    assert steps["inquiry_gap"]["status"] == "ok" and "没有答：交期与产能、认证与合规、付款方式、贸易条款与物流" in steps["inquiry_gap"]["summary"]
    assert "绝对化用语 ← 「第一」" in steps["claim_check"]["summary"] and "RULE-absolute_claim" in steps["claim_check"]["evidence"]  # 质量第一
    assert steps["ask_veterans"]["status"] == "skipped" and steps["localize_copy"]["status"] == "ok"
    content = final["views"]["content"]
    assert [row["aspect"] for row in content["strategy"]["must_answer"]] == MISSING
    assert content["mode"] == "template" and content["template"]["working_title"].endswith("德国的回复")
    assert [platform["id"] for platform in final["views"]["distribution"]["platforms"]] == ["email", "linkedin", "b2b_platform", "trade_fair"]
    sections = {section["id"]: section for section in final["report"]["sections"]}
    assert "mismatch" not in sections and sections["copy"]["title"] == "改回复"  # no card without Zhihu, and the report says so instead of inventing one
    assert any("补答" in paragraph["text"] and "[INQ-certification]" in paragraph["text"] for paragraph in sections["copy"]["paragraphs"])
    assert any("没有出错位卡" in paragraph["text"] for paragraph in sections["summary"]["paragraphs"])
    assert any("询盘解析是词典识别" in paragraph["text"] for paragraph in sections["limits"]["paragraphs"])
    gba = agent.run_to_end({"task": GBA_TASK})
    assert gba["validation"]["ok"] and gba["task"]["scenario"] == "gba_life" and gba["task"]["market"] == "HK"
    assert any("规范库有香港的条目，没有澳门的条目" in paragraph["text"] for paragraph in gba["report"]["sections"][-1]["paragraphs"])
    assert [platform["id"] for platform in gba["views"]["distribution"]["platforms"]] == ["xiaohongshu", "instagram", "facebook_page", "openrice", "google_business"]


def test_with_zhihu_the_thin_scenarios_build_a_card_with_evidence_on_both_sides(make):
    agent, _ = make(FakeZhihu())
    events = list(agent.run({"task": GBA_TASK}))
    final = events[-1]
    assert final["validation"]["ok"], final["validation"]["problems"]
    card = final["views"]["mismatch"]
    assert card["status"] == "ok" and card["domestic_source"]["source"] == "zhihu" and card["receiver_source"]["source"] == "web"
    kinds = {item["kind"] for item in final["evidence"]}
    assert {"web", "zhihu", "cell", "rule", "platform"} <= kinds and "inquiry" not in kinds
    assert {"RULE-treatment_guarantee", "RULE-origin_credential"} <= {item["id"] for item in final["evidence"] if item["kind"] == "rule"}
    assert final["views"]["veterans"]["mode"] == "zhida" and final["views"]["content"]["strategy"]["add_points"]
    # the questions those recalled answers sit under are listed as places to answer on Zhihu, each with its link
    step = next(event for event in events if event["type"] == "tool_end" and event["tool"] == "distribution_plan")
    assert "知乎上可以回答的问题 3 个" in step["summary"] and step["status"] == "ok"
    assert {item["id"] for item in final["evidence"] if item["kind"] == "zhihu_question"} == {"ZQ-1", "ZQ-2", "ZQ-3"}
    assert all(item["url"].startswith("https://www.zhihu.com/question/") for item in final["views"]["distribution"]["zhihu_questions"]["questions"])
    report = json.dumps(final["report"], ensure_ascii=False)
    assert "香港顾客" in report and "内地商家" in report and "照镜子：在意点错位卡" in report and "[WEB-" in report
    b2b = agent.run_to_end({"task": B2B_TASK})
    assert b2b["validation"]["ok"], b2b["validation"]["problems"]
    assert b2b["views"]["mismatch"]["status"] == "ok" and {item["kind"] for item in b2b["evidence"]} >= {"web", "zhihu", "cell", "inquiry", "platform"}
    assert [row["aspect"] for row in b2b["views"]["content"]["strategy"]["must_answer"]] == MISSING


# ---------------------------------------------------------------- round 2: what the inquiry spells out
RICH_INQUIRY = ("We are interested in your air fryers. Please quote FOB Shenzhen for 1,000 pcs, and confirm CE and GS certification, "
                "lead time (about 30-35 days) and payment terms. Our target price is USD 5.50 per unit; we can pay 30% deposit "
                "and 70% balance against B/L. Also need 2 x 40HQ containers of the slow cookers and ISO 9001.")
RICH_REPLY = "FOB Shenzhen price is good; lead time 35 days; T/T; CE available"


def test_inquiry_requirements_are_read_with_their_words_and_checked_against_the_reply():
    rows = requirements(RICH_INQUIRY, RICH_REPLY)
    assert [(r["id"], r["kind"], r["value"]) for r in rows] == [
        ("INQ-R1", "incoterm", "FOB Shenzhen"), ("INQ-R2", "quantity", "1,000 pcs"), ("INQ-R3", "certification", "CE"), ("INQ-R4", "certification", "GS"),
        ("INQ-R5", "lead_time", "30-35 days"), ("INQ-R6", "price", "USD 5.50"), ("INQ-R7", "payment", "30% deposit"), ("INQ-R8", "payment", "70% balance"),
        ("INQ-R9", "quantity", "2 × 40HQ containers"), ("INQ-R10", "certification", "ISO 9001"),
    ]
    read = {r["id"]: r for r in rows}
    assert read["INQ-R1"]["answered"] and read["INQ-R1"]["answer"] == "FOB"       # the same code, in a reply that may be in another language
    assert read["INQ-R5"]["answered"] and read["INQ-R5"]["answer"] == "35 days"  # one end of the range is enough
    assert not read["INQ-R2"]["answered"] and not read["INQ-R4"]["answered"] and not read["INQ-R6"]["answered"]
    assert "Please quote FOB Shenzhen" in read["INQ-R1"]["context"]                 # every row shows the words it was read from
    assert all(not r["answered"] for r in requirements(RICH_INQUIRY, None))      # no reply yet: nothing is answered


def test_inquiry_requirements_do_not_see_what_is_not_there():
    assert requirements("Please send your catalogue and price list. What is your best price?", "catalogue attached") == []
    # a question about lead time and payment is an aspect, not a requirement: no number is given
    assert [r["value"] for r in requirements(INQUIRY, REPLY)] == ["FOB Shenzhen", "1,000 pcs", "CE", "GS"]
    assert "moq" not in SCENARIOS["foreign_trade"].detector.detect(INQUIRY, "en")  # "1,000 pcs" is a quantity, never called the MOQ


def test_inquiry_requirements_in_chinese_and_in_awkward_writings():
    chinese = "你好，我们想采购空气炸锅 5000 台，报 CIF 汉堡价，需要有 CE 和 GS 认证，交货期 45 天以内，付款 30% 定金，尾款见提单。目标价 12 美元。"
    assert [(r["kind"], r["value"]) for r in requirements(chinese, "我们出厂价优惠")] == [
        ("quantity", "5000 台"), ("incoterm", "CIF"), ("certification", "CE"), ("certification", "GS"), ("lead_time", "45 天"), ("payment", "30% 定金"), ("price", "12 美元")]
    containers = requirements("We need one 20ft container of mixed items and 3 x 40' HC containers. Target price around US$4.25.", "OK")
    assert [r["value"] for r in containers] == ["20 ft container", "3 × 40' HC containers", "US$4.25"]  # not forty containers, and not read twice
    assert [r["value"] for r in requirements("Our team has sold to CEBU stores since 2015. Payment by PayPal is fine, net 30.", "We accept PayPal.")] == ["PayPal", "net 30"]


def test_inquiry_tool_reports_requirements_and_registers_their_evidence(make):
    agent, _ = make()
    events = list(agent.run({"task": f"我在佛山做小家电出口，收到德国采购商的询盘「{RICH_INQUIRY}」，回复草稿「{RICH_REPLY}」，德国采购商还看重什么？"}))
    final = events[-1]
    step = next(e for e in events if e["type"] == "tool_end" and e["tool"] == "inquiry_gap")
    assert step["summary"].startswith("询盘体检：B 级（先问清再报价），比价型（给了数量，没有说用在哪）。有数量；有规格；没有用途；没有需要的日期；没有公司信息。")
    assert "报价前要问清（询盘里没有说）：用途和市场[INQ-Q1]、需要的日期[INQ-Q2]、包装和贴牌[INQ-Q3]" in step["summary"]  # since 2026-12-02: ask back, not only answer
    assert {"INQ-Q1", "INQ-Q2", "INQ-Q3"} <= {item["id"] for item in final["evidence"]} and final["views"]["inquiry_gap"]["check"]["kind"] == "price_check"
    assert "询盘里写明的要素：FOB Shenzhen[INQ-R1]、1,000 pcs[INQ-R2]、CE[INQ-R3]、GS[INQ-R4]" in step["summary"]
    assert "回复草稿提到了：FOB Shenzhen、CE、30-35 days" in step["summary"]
    assert "没有提到：1,000 pcs、GS、USD 5.50、30% deposit、70% balance、2 × 40HQ containers、ISO 9001" in step["summary"]
    assert {f"INQ-R{n}" for n in range(1, 11)} <= {item["id"] for item in final["evidence"]}
    assert final["task"]["inquiry"] == RICH_INQUIRY and final["task"]["product_text"] == RICH_REPLY  # an English draft after an English inquiry is the draft
    assert final["validation"]["ok"], final["validation"]["problems"]
    assert [row["value"] for row in final["views"]["content"]["strategy"]["open_requirements"]] == ["1,000 pcs", "GS", "USD 5.50", "30% deposit", "70% balance", "2 × 40HQ containers", "ISO 9001"]
    report = json.dumps(final["report"], ensure_ascii=False)
    assert "询盘写明了 10 项要素，回复草稿没有提到：1,000 pcs [INQ-R2]" in report and "必须写进回复的要素（询盘里写明的）" in report


# ---------------------------------------------------------------- what goes back to Zhihu
def test_zhihu_questions_are_real_linked_and_kept_to_the_topic(tmp_path):
    """问题推荐 matches single words: a title is kept only when it carries the topic's first word and one of
    the others. The questions 问过来人 found answers under are listed first, each once."""
    class Recommending(FakeZhihu):
        """FakeZhihu whose 问题推荐 answers with `items`, or with a 30001 when `fails`."""

        def __init__(self, items=None, fails=False):
            super().__init__()
            self.items, self.fails, self.topics = items or [], fails, []

        def __call__(self, method, url, headers, params, body, timeout):
            if url.endswith("/question_recommendations"):
                self.topics.append(params["Query"])
                return (200, {"Code": 30001, "Message": "rate limit exceeded"}) if self.fails else (200, {"Code": 0, "Data": {"Items": self.items}})
            return super().__call__(method, url, headers, params, body, timeout)

    ecommerce, trade, gba = SCENARIOS["ecommerce"], SCENARIOS["foreign_trade"], SCENARIOS["gba_life"]
    assert ecommerce.topic_query("JP", ecommerce.subject("beauty")) == "亚马逊 跨境电商" and trade.topic_query("DE", trade.subject("appliance")) == "外贸 询盘 回复"
    assert gba.topic_query("MO", gba.subject("dental")) == "澳門人 北上" and "日本" not in ecommerce.topic_query("JP", ecommerce.subject("beauty"))  # trade words, never a market name
    transport = Recommending([
        {"Title": "亚马逊跨境电商可靠吗？", "Url": "https://www.zhihu.com/question/392130509"},
        {"Title": "现在亚马逊跨境电商好做吗？ - 知乎", "Url": "https://www.zhihu.com/question/494961204?utm=1"},
        {"Title": "为什么日本要发动战争？", "Url": "https://www.zhihu.com/question/1"},           # neither word: what a market name in the topic brings back
        {"Title": "新手做跨境电商选哪个平台最合适？", "Url": "https://www.zhihu.com/question/2"},  # no 亚马逊: the first word is the anchor
    ])
    store = wired_store(tmp_path, transport)
    recalled = [{"title": "日本站物流要注意什么", "url": "https://www.zhihu.com/question/494961204", "votes": 45}]
    asked = distribution.zhihu_questions(store, ecommerce, "JP", ecommerce.subject("beauty"), recalled)
    assert transport.topics == ["亚马逊 跨境电商"] and asked["configured"] and asked["recommended"] == 4
    assert [(q["title"], q["votes"], q["via"]) for q in asked["questions"]] == [
        ("日本站物流要注意什么", 45, "问过来人召回的回答"),
        ("亚马逊跨境电商可靠吗？", None, "按主题「亚马逊 跨境电商」推荐"),  # 494961204 is already listed from the recalled answers
    ]
    assert "推荐了 4 个问题" in asked["note"] and "由你判断" in asked["note"]
    off_topic = Recommending([{"Title": "香港的消费为什么贵？", "Url": "https://www.zhihu.com/question/9"}])
    asked = distribution.zhihu_questions(wired_store(tmp_path / "mo", off_topic), gba, "MO", gba.subject("dental"))
    assert asked["questions"] == [] and off_topic.topics == ["澳門人 北上"] and "没有带相关词的" in asked["note"]
    plain = Store(Settings(), scratch_dir=tmp_path / "plain")
    assert distribution.zhihu_questions(plain, ecommerce, "JP", ecommerce.subject("beauty")) == {
        "configured": False, "topic": "亚马逊 跨境电商", "questions": [], "recommended": 0, "note": "知乎 Access Secret 未配置：没有取问题推荐。"}
    asked = distribution.zhihu_questions(plain, ecommerce, "JP", ecommerce.subject("beauty"), recalled)
    assert [q["title"] for q in asked["questions"]] == ["日本站物流要注意什么"] and "召回的问题照常列出" in asked["note"]
    asked = distribution.zhihu_questions(wired_store(tmp_path / "x", Recommending(fails=True)), trade, "DE", trade.subject("appliance"))
    assert asked["questions"] == [] and asked["note"].startswith("问题推荐没有取到（30001")  # an API error is reported, not raised
    assert distribution.zhihu_questions(SimpleNamespace(scenarios={}), ecommerce, "JP", ecommerce.subject("beauty"))["configured"] is False  # a stand-in store without a client


# ---------------------------------------------------------------- round 2: the receiver's own voice
def test_a_snippet_without_an_authority_level_stays_none(tmp_path):
    """回答摘要 carry no AuthorityLevel. Held in a plain list column pandas would turn the None into NaN,
    and "NaN" is what json.dumps writes for it, which no browser can parse."""
    import math

    from app.zhihu_voice import answer_row, search_row

    voice = wired_store(tmp_path, FakeZhihu()).voice("foreign_trade")
    rows = [search_row({"ContentID": "s1", "Title": " t ", "ContentText": "x", "Url": "https://www.zhihu.com/question/1/answer/1", "AuthorityLevel": "2", "VoteUpCount": 3}, "q"),
            answer_row({"ContentToken": "a1", "Summary": "摘要", "Url": "https://www.zhihu.com/question/1/answer/91"}, "https://www.zhihu.com/question/1", "标题")]
    frame = voice.frame(rows)
    assert frame["authority"].tolist() == ["2", None] and frame["likes"].tolist() == [3, None] and math.isnan(frame["rating"][0])
    matrix = voice.detector.matrix(frame["text"], frame["language"])
    examples = voice.examples(frame, matrix)
    assert all(row["authority"] is None or row["authority"] == "2" for rows in examples.values() for row in rows) and "NaN" not in json.dumps(examples)


def test_web_side_keeps_only_traditional_script_pages(tmp_path):
    store = wired_store(tmp_path, FakeZhihu(per_query=20, web_pool=WEB_SNIPPETS[:3] + SIMPLIFIED_WEB_SNIPPETS))
    side = store.receiver_side("gba_life", "HK", "dental")
    assert side["available"] and side["rows"] == 72 and side["dropped"] == 48  # 120 pages: 72 traditional kept, 48 mainland pages left out
    assert store.web_voice("gba_life").admits("深圳牙醫收費平，醫生有註冊") and not store.web_voice("gba_life").admits("深圳牙科诊所价格便宜，服务态度好")
    assert store.web_voice("gba_life").admits("OpenRice 推介：排隊唔耐")  # no simplified-only character: kept
    # a receiver who writes English or Vietnamese: a page in Chinese is someone else talking about them
    assert not store.web_voice("foreign_trade").admits("深圳牙科诊所价格便宜") and not store.web_voice("ecommerce").admits("深圳牙科诊所价格便宜")
    assert store.web_voice("foreign_trade").admits("Ask for a 30% deposit and the balance against the B/L") and store.web_voice("ecommerce").admits("Mỹ phẩm này dùng khá ổn")
    trade = wired_store(tmp_path / "trade", FakeZhihu(en_web_pool=ZH_SNIPPETS))  # Chinese pages answering an English query
    side = trade.receiver_side("foreign_trade", "DE", "appliance")
    assert not side["available"] and side["dropped"] == 80 and "另有 80 条中文页面未计入" in side["left_out"] and not trade.web_voice("foreign_trade").since  # eight queries, ten pages each
    few = wired_store(tmp_path / "few", FakeZhihu(web_pool=SIMPLIFIED_WEB_SNIPPETS))
    side = few.receiver_side("gba_life", "HK", "dental")
    assert not side["available"] and side["dropped"] == 60 and "另有 60 条简体页面未计入" in side["reason"]  # nothing admitted
    assert side["left_out"] and side["relaxed"] and side["local_rows"] == 0


def test_web_side_never_sends_a_filter_and_is_built_from_local_hosts_when_they_are_enough(tmp_path):
    transport = FakeZhihu(per_query=20, local_per_query=14)
    store = wired_store(tmp_path, transport)
    side = store.receiver_side("gba_life", "HK", "dental")
    assert len(transport.filters) == 6 and not any(transport.filters)  # one unfiltered call per query: host== and publish_time are applied here
    assert side["rows"] == 84 and not side["relaxed"] and side["local_rows"] == 84  # 14 local pages per query reach the 2 × 30 it takes to use local hosts alone
    assert side["passes"] == [{"scope": "本地站点", "rows": 84}] and side["reason"] is None
    hosts = SCENARIOS["gba_life"].local_hosts()
    assert {"tkww.hk", "takungpao.com.hk", "weekendhk.com", "exmoo.com"} <= set(hosts)  # the hosts that are in the search index, checked 2026-12-02
    assert not {"lihkg.com", "openrice.com", "xiaohongshu.com", "hk01.com"} & set(hosts)  # ...and the ones that are not
    assert SCENARIOS["foreign_trade"].local_hosts() == () and SCENARIOS["ecommerce"].local_hosts() == ()  # no local hosts named: the whole web, not relaxed
    voice = store.web_voice("gba_life")
    assert voice.is_local({"url": "https://www.tkww.hk/a"}) and voice.is_local({"url": "https://m.tkww.hk/a"}) and not voice.is_local({"url": "https://example.com/a"})
    assert not voice.is_local({"url": "https://nottkww.hk/a"})  # a suffix, not a substring
    assert store.web_voice("foreign_trade").is_local({"url": "https://example.com/a"}) is False and SCENARIOS["ecommerce"].raw.get("receiver_since_days") is None


def test_web_side_widens_to_the_whole_web_when_local_hosts_are_thin(tmp_path):
    transport = FakeZhihu(local_per_query=2)
    store = wired_store(tmp_path, transport)
    side = store.receiver_side("gba_life", "HK", "dental")
    assert not any(transport.filters)
    assert side["available"] and side["relaxed"] and side["local_rows"] == 12 and side["rows"] == 60  # one pass, split into local and the rest
    assert "本地站点只找到 12 条，已放宽到全网" in side["reason"] and [p["scope"] for p in side["passes"]] == ["本地站点", "全网"]
    card = store.web_card("gba_life", "HK", "dental")
    assert card["receiver_source"]["scope"] == "全网" and card["receiver_source"]["downgraded"] is True  # less surely the customers' own voice


def test_web_side_leaves_out_zhihu_pages_and_pages_it_cannot_date(tmp_path):
    transport = FakeZhihu(per_query=20, local_per_query=14, zhihu_per_query=4, undated_per_query=2)
    store = wired_store(tmp_path, transport)
    side = store.receiver_side("gba_life", "HK", "dental")
    # 120 pages: 24 on Zhihu (the sender side's source, whatever their script), 12 without a date, 84 admitted
    # of which 72 on local hosts: enough to use local hosts alone
    assert side["available"] and side["rows"] == 72 and side["local_rows"] == 72 and not side["relaxed"]
    assert side["excluded"] == {"知乎页面": 24, "没有发布时间": 12} and side["left_out"] == "；另有 24 条知乎页面、12 条过早或没有发布时间的页面未计入"
    assert all(not row["url"].startswith("https://zhuanlan.zhihu.com/") for row in store.web_voice("gba_life").load_snapshot(("HK", "dental")))  # never snapshotted either
    voice = store.web_voice("gba_life")
    old = {"url": "https://www.tkww.hk/a", "edit_time": int(time.time()) - 4 * 365 * 86400}
    assert voice.excluded(old) == "发布太早" and voice.excluded({"url": "https://zhuanlan.zhihu.com/p/1", "edit_time": None}) == "知乎页面"  # Zhihu first: it is not a date question
    assert voice.excluded({"url": "https://www.zhihu.com/question/1", "edit_time": int(time.time())}) == "知乎页面" and voice.excluded({"url": "https://example.com/a", "edit_time": int(time.time())}) is None
    assert voice.admits("深圳牙科診所 價格便宜 香港長者醫療券適用")  # the script rule alone would keep a clinic's traditional marketing; the host rule is what keeps it out


def test_a_widened_receiver_side_is_reported_as_such(make):
    agent, _ = make(FakeZhihu(local_per_query=2))
    events = list(agent.run({"task": GBA_TASK}))
    step = next(e for e in events if e["type"] == "tool_end" and e["tool"] == "market_signals")
    assert step["status"] == "degraded" and "本地站点只找到 12 条，已放宽到全网" in step["summary"]
    report = json.dumps(events[-1]["report"], ensure_ascii=False)
    assert "本地站点不足，已放宽到全网" in report and events[-1]["validation"]["ok"]


# ---------------------------------------------------------------- round 2: wording notes
def test_wording_notes_belong_to_their_scenario(tmp_path):
    store = Store(Settings(), scratch_dir=tmp_path)
    copy = "美团团购更优惠，预约要带身份证，可用医保，开发票，微信小程序预约"
    notes = {n["rule_id"]: n for n in store.notes_for("gba_life").check(copy, "HK")}
    assert set(notes) == {"mainland_platform", "mainland_id", "mainland_medical", "mainland_receipt", "mainland_booking"}
    assert notes["mainland_platform"]["match"] == "美团" and notes["mainland_platform"]["severity"] == "note"
    assert "经验提示" in notes["mainland_platform"]["caveat"] and "内地平台" in notes["mainland_platform"]["note"]
    assert store.notes_for("foreign_trade").check(copy, "DE") == [] and store.notes_for("ecommerce").check(copy, "JP") == []
    assert store.claims_for("gba_life").check(copy, "HK") == []  # advice is kept apart from claim risks
    assert "不等于违规" in store.claims_for("gba_life").check("质量第一", "HK")[0]["caveat"]  # ...and a claim is still a claim


def test_wording_notes_reach_the_report_and_the_copy_prompt(make, monkeypatch):
    agent, _ = make()
    task = "我在深圳开牙科诊所，文案「进口种植牙 2980 元一颗，美团团购更优惠，预约要带身份证」，香港顾客最在意什么？"
    events = list(agent.run({"task": task}))
    final = events[-1]
    step = next(e for e in events if e["type"] == "tool_end" and e["tool"] == "claim_check")
    assert "「美团」内地平台[NOTE-mainland_platform]" in step["summary"] and "「身份证」内地证件和手机号[NOTE-mainland_id]" in step["summary"]
    assert {"NOTE-mainland_platform", "NOTE-mainland_id", "RULE-origin_credential"} <= {item["id"] for item in final["evidence"]}
    assert "RULE-treatment_guarantee" not in {item["id"] for item in final["evidence"]}  # this copy makes no promise of a cure
    assert {item["kind"] for item in final["evidence"]} >= {"note", "rule"}
    copy_section = next(s for s in final["report"]["sections"] if s["id"] == "copy")
    assert any("用语提示（经验提示，由人判断）" in p["text"] and "[NOTE-mainland_id]" in p["text"] for p in copy_section["paragraphs"])
    assert final["validation"]["ok"], final["validation"]["problems"]
    # and the model that writes the copy is told about them
    _, store = make()
    fake = DraftLLM({"title": "x [MM-none]", "bullets": [], "body": "x", "cites": ["MM-none"]})
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    content.generate(store, "HK", "dental", "进口种植牙 2980 元一颗，美团团购更优惠，预约要带身份证", scenario_id="gba_life", use_llm=True)
    assert "【用语提示（经验提示，是否要改由人判断）】" in fake.user and "「美团」内地平台" in fake.user and "「身份证」内地证件和手机号" in fake.user
    assert fake.system.startswith("你是面向港澳顾客的本地化文案助手") and "用语提示" in fake.system


# ---------------------------------------------------------------- round 2: generated copy for the two new artifacts
def test_reply_draft_is_checked_against_the_inquiry_and_told_what_is_still_open(tmp_path, monkeypatch):
    store = wired_store(tmp_path, FakeZhihu())
    draft = {"subject": "Quotation for air fryers [INQ-R1]", "greeting": "Dear Mr Weber,",
             "body": ["FOB Shenzhen for 1,000 pcs is to be confirmed [INQ-R2]", "CE and GS certification: to be confirmed [INQ-R4]", "Lead time of 35 days [INQ-R5]",
                      "Before we quote: could you share the end use and your market [INQ-Q1]? When do you need the goods [INQ-Q2]? Is neutral packaging fine [INQ-Q3]?"],
             "cites": ["INQ-R1", "INQ-R2", "INQ-R4", "INQ-R5", "INQ-Q1", "INQ-Q2", "INQ-Q3"], "notes": "Facts not in the inquiry are marked to be confirmed"}
    fake = DraftLLM(draft)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(store, "DE", "appliance", RICH_REPLY, scenario_id="foreign_trade", inquiry=RICH_INQUIRY)
    assert result["mode"] == "llm" and result["validation"]["ok"], result["validation"]
    assert fake.system.startswith("你是外贸函电助手") and "湾区外贸业务员" in fake.system and "to be confirmed" in fake.system
    demanded = fake.user.split("【必须写进回复的要素")[1].split("\n")[0]
    assert "1,000 pcs[INQ-R2]" in demanded and "GS[INQ-R4]" in demanded and "USD 5.50[INQ-R6]" in demanded
    assert "INQ-R1]" not in demanded and "INQ-R5]" not in demanded  # what the draft already answers is not demanded again (INQ-R10 is another matter)
    assert set(result["evidence"]) >= {f"INQ-R{n}" for n in range(1, 11)} | {"INQ-certification"} and result["wording"] == []
    # since 2026-12-02: the inquiry check, and what the reply has to ask back
    ask = fake.user.split("【回信时要问清的事")[1].split("\n\n")[0]
    assert "[INQ-Q1] 用途和市场：Could you share the end use" in ask and "[INQ-Q2] 需要的日期：When do you need the goods?" in ask and "[INQ-Q3] 包装和贴牌" in ask
    check = result["inquiry_gap"]["check"]
    assert check["grade"] == "B" and check["kind"] == "price_check" and check["company"] is None
    assert check["grade_reason"] == "有数量；有规格；没有用途；没有需要的日期；没有公司信息"  # the containers count as a specification
    assert {e["key"]: e["found"] for e in check["elements"]}["destination"] is False  # FOB Shenzhen says where it leaves, not where it goes
    assert [q["id"] for q in result["strategy"]["ask_back"]] == ["INQ-Q1", "INQ-Q2", "INQ-Q3"] and {"INQ-Q1", "INQ-Q2", "INQ-Q3"} <= set(result["evidence"])
    assert result["template"]["ask_back"][0]["ask_en"].startswith("Could you share the end use")
    without = {**draft, "body": draft["body"][:3]}
    fake.draft = without
    result = content.generate(store, "DE", "appliance", RICH_REPLY, scenario_id="foreign_trade", inquiry=RICH_INQUIRY)
    assert result["mode"] == "template" and any("没有问到询盘里没有说的事：INQ-Q1" in p for p in result["validation"]["problems"])  # a reply that only quotes is not accepted


def test_reply_draft_in_the_wrong_language_or_with_invented_citations_falls_back(tmp_path, monkeypatch):
    store = wired_store(tmp_path, FakeZhihu())
    cases = [
        ({"subject": "报价 [INQ-R1]", "greeting": "您好", "body": ["交期待定 [INQ-R2]"], "cites": ["INQ-R1"]}, "汉字"),
        ({"subject": "Quotation [INQ-R99]", "greeting": "Dear", "body": ["x [INQ-R99]"], "cites": ["INQ-R99"]}, "不存在"),
        ({"subject": "Quotation", "greeting": "Dear", "body": ["No citation here"], "cites": []}, "没有任何证据"),
    ]
    for draft, problem in cases:
        monkeypatch.setattr(content, "LLMClient", lambda settings, d=draft: DraftLLM(d))
        result = content.generate(store, "DE", "appliance", RICH_REPLY, scenario_id="foreign_trade", inquiry=RICH_INQUIRY)
        assert result["mode"] == "template" and any(problem in p for p in result["validation"]["problems"]), (draft, result["validation"])
        assert result["template"]["open_requirements"] and result["template"]["working_title"].endswith("德国的回复")


def test_a_reply_that_opens_like_a_mass_email_is_rewritten_once(tmp_path, monkeypatch):
    store = wired_store(tmp_path, FakeZhihu())
    good = {"subject": "Air fryers AF-200: FOB Shenzhen quote and GS certificate", "greeting": "Hello,",
            "body": ["FOB Shenzhen for 1,000 pcs is to be confirmed [INQ-R2].", "CE and GS certification: to be confirmed [INQ-R4].",
                     "Could you share the end use and your market [INQ-Q1]? When do you need the goods [INQ-Q2]? Is neutral packaging fine [INQ-Q3]?"],
            "cites": ["INQ-R2", "INQ-R4", "INQ-Q1", "INQ-Q2", "INQ-Q3"], "notes": "x"}
    worn = {**good, "greeting": "Dear Sir or Madam,", "body": ["We are a professional air fryer manufacturer with over 10 years' experience. Hope to hear from you soon.", *good["body"]]}
    calls = []

    class Sequence(DraftLLM):
        def chat_json(self, system, user, **_):
            calls.append((system, user))
            return worn if len(calls) == 1 else good
    monkeypatch.setattr(content, "LLMClient", lambda settings: Sequence(good))
    result = content.generate(store, "DE", "appliance", RICH_REPLY, scenario_id="foreign_trade", inquiry=RICH_INQUIRY)
    assert result["mode"] == "llm" and result["validation"]["ok"] and result["validation"]["attempts"] == 2 and result["draft"]["greeting"] == "Hello,"
    assert "没有署名就用 Hello," in calls[0][0] and "套话，换个公司名谁都成立" in calls[1][1] and "Dear Sir or Madam" in calls[1][1]  # the rewrite was told why


def test_post_draft_is_checked_for_simplified_characters_and_gets_wording_suggestions(tmp_path, monkeypatch):
    store = wired_store(tmp_path, FakeZhihu())
    copy = "进口种植牙 2980 元一颗，美团团购更优惠，微信预约"
    cell = store.web_card("gba_life", "HK", "dental")["only_overseas"][0]["cell_id"]
    good = {"title": f"深圳牙科點揀好 [{cell}]", "bullets": [f"醫生資質要睇清 [{cell}]", "可以打車嚟，埋單可以用支付寶"], "body": "預約方便", "cites": [cell]}
    fake = DraftLLM(good)
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(store, "HK", "dental", copy, scenario_id="gba_life")
    assert result["mode"] == "llm", result["validation"]
    assert [w["term"] for w in result["wording"]] == ["打車"] and "call 車" in result["wording"][0]["suggest"]  # 埋單 is already the local word
    monkeypatch.setattr(content, "LLMClient", lambda settings: DraftLLM({**good, "body": "价格便宜，服务态度好"}))
    result = content.generate(store, "HK", "dental", copy, scenario_id="gba_life")
    assert result["mode"] == "template" and any("简体字" in p for p in result["validation"]["problems"])


# ---------------------------------------------------------------- round 2: the model-led path for 接单
def test_llm_planner_can_run_the_trade_scenario(make):
    llm = FakeLLM({1: [("market_signals", {}), ("mismatch_card", {}), ("inquiry_gap", {"inquiry": INQUIRY})],
                   2: [("ask_veterans", {"question": "德国采购商看重什么"}), ("localize_copy", {"product_text": REPLY})]})
    agent, _ = make(FakeZhihu(), llm=llm)
    events = list(agent.run({"task": B2B_TASK}))
    final = events[-1]
    tools = [e["tool"] for e in events if e["type"] == "tool_end"]
    assert events[0]["brain"] == "llm" and tools[:3] == ["market_signals", "mismatch_card", "inquiry_gap"] and "localize_copy" in tools and "ask_veterans" in tools
    assert any(e["type"] == "guardrail" for e in events)  # claim_check was required and added
    assert final["report"]["writer"] == "llm" and final["validation"]["ok"], final["validation"]["problems"]
    offered = {tool["function"]["name"]: tool for tool in llm.schemas}
    assert "inquiry_gap" in offered and set(offered) == set(tools_for(SCENARIOS["foreign_trade"]))  # the planner is offered exactly this scenario's tools
    enum = offered["mismatch_card"]["function"]["parameters"]["properties"]["market"]["enum"]
    assert enum[:5] == ["DE", "US", "JP", "FR", "ES"] and {"GB", "SA", "BR"} <= set(enum)  # open markets are ordinary web markets for 接单 (2026-12-04)
    assert offered["localize_copy"]["function"]["parameters"]["properties"]["category"]["enum"] == list(SCENARIOS["foreign_trade"].subjects)
    assert "当前场景是接单：湾区外贸" in llm.prompts[0] and "inquiry_gap" in llm.prompts[0] and INQUIRY in llm.prompts[0]  # the planner is told the scenario, its tools and the inquiry
    assert "1. 第一步调用 market_signals" in llm.prompts[0] and "market_insight 这个工具）" in llm.prompts[0]  # and is told that this scenario has no market_insight
    assert '"zhihu_configured": true' in llm.prompts[0] and "zhihu_configured 为 false 时" in llm.prompts[0]  # told when Zhihu is missing, so it stops spending calls on it
    assert [r["value"] for r in final["views"]["content"]["strategy"]["open_requirements"]] == ["FOB Shenzhen", "1,000 pcs", "CE", "GS"]  # the Chinese draft names none of them


# ---------------------------------------------------------------- with a model, when almost everything is missing
def test_a_skipped_step_is_itself_evidence_the_report_can_cite(make):
    agent, _ = make()
    final = agent.run_to_end({"task": GBA_TASK})
    steps = {item["id"]: item for item in final["evidence"] if item["kind"] == "step"}
    assert {"STEP-market_signals", "STEP-mismatch_card", "STEP-ask_veterans", "STEP-claim_check"} <= set(steps)
    assert "跳过" in steps["STEP-market_signals"]["text"] and steps["STEP-claim_check"]["text"].startswith("完成：")  # every step's outcome, not only the failures
    ledger = EvidenceLedger()
    for item in final["evidence"]:
        ledger.add(item["id"], item["kind"], item["title"], item.get("text", ""), item.get("url"), item.get("source", ""))
    about_the_run = {"sections": [{"id": "summary", "title": "结论先行", "paragraphs": ["香港顾客一侧没有建起来，全网搜索被跳过 [STEP-market_signals]。", "宣称检查已完成 [STEP-claim_check]。"]}]}
    assert validate_report(about_the_run, ledger, {"summary"})["ok"]  # a sentence about the run cites the step, not an unrelated id
    # a paragraph that says in so many words that nothing was found makes no claim: it need not cite, and must not be made to
    honest = {"sections": [{"id": "summary", "title": "结论先行", "paragraphs": ["PSE 认证要注意什么：本次没有证据，无法判断。"]}]}
    assert validate_report(honest, ledger, {"summary"})["ok"]
    assert "没有引用" in " ".join(validate_report({"sections": [{"id": "summary", "title": "t", "paragraphs": ["PSE 认证需要 PSE 标志。"]}]}, ledger, {"summary"})["problems"])


def test_a_draft_whose_citations_sit_only_in_its_list_still_makes_a_valid_report():
    labels = {"receiver": "德国消费者", "sender": "国内", "copy_label": "商品文案", "card_name": "卖点错位卡", "copy_step_title": "改文案"}
    task = {"market_name": "德国", "category_name": "无线与数码配件", "market": "DE", "category": "wireless", "labels": labels}
    strategy = {"aspects_in_copy": [], "lead_with": [], "add_points": [], "de_emphasize": [], "address_pain_points": []}
    ledger = EvidenceLedger()
    ledger.add("RULE-absolute_claim", "rule", "绝对化用语")
    content = {"strategy": strategy, "claim_flags": [], "culture": {"status": "no_evidence", "reason": "测试"}, "mode": "llm", "llm": {"configured": True},
               "draft": {"title": "Bluetooth-Kopfhörer", "bullets": ["Gute Qualität"], "description": "", "cites": ["RULE-absolute_claim"]}}
    report = deterministic_report(task, {"content": content}, [])
    assert validate_report(report, ledger, {"summary", "copy", "limits"})["ok"]  # the draft line carries the listed citation itself
    uncited = deterministic_report(task, {"content": {**content, "draft": {"title": "Bluetooth-Kopfhörer", "bullets": [], "cites": []}}}, [])
    assert validate_report(uncited, ledger, {"summary", "copy", "limits"})["ok"]  # and with nothing to cite the line is honest about it


def test_the_model_is_not_asked_to_write_a_report_when_nothing_was_found(make):
    llm = FakeLLM({1: [("market_signals", {})], 2: []})
    agent, _ = make(llm=llm)  # no Zhihu key: every tool that needs the receiver side is skipped
    events = list(agent.run({"task": "香港顾客到深圳看牙，最在意什么？"}))
    final = events[-1]
    validate = next(e for e in events if e["type"] == "validate")
    assert events[0]["brain"] == "llm" and final["report"]["writer"] == "template" and final["validation"]["ok"]
    assert validate["attempts"] == [] and "没有任何一步拿到证据" in validate["fallback_reason"]
    assert len(llm.prompts) == 2 and all(item["kind"] == "step" for item in final["evidence"])  # two planner rounds, no writing request


def test_copy_is_rewritten_by_the_model_only_with_something_citable(tmp_path, monkeypatch):
    store = wired_store(tmp_path, FakeZhihu(web_fails_after=0))  # the quota trips on the first search: no card, in a fresh store
    assert store.web_card("gba_life", "HK", "food")["status"] != "ok"
    fake = DraftLLM({"title": "x", "bullets": [], "body": "x", "cites": []})
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    plain = content.generate(store, "HK", "food", "地道粤菜，人均 60", scenario_id="gba_life")
    assert fake.user is None and plain["mode"] == "template" and "没有做模型改写" in plain["validation"]["skipped"]  # nothing to cite: the model is not asked
    flagged = content.generate(store, "HK", "food", "地道粤菜，人均 60，美团团购更优惠", scenario_id="gba_life")
    assert fake.user is not None and "【改写范围】本次没有错位卡" in fake.user and "【引用规矩】" in fake.user and '"aspects_in_copy"' not in fake.user
    good = DraftLLM({"title": "地道粵菜，人均 $60 [NOTE-mainland_platform]", "bullets": ["訂枱請致電或 WhatsApp [NOTE-mainland_platform]"], "body": "地道粵菜，人均 $60。", "cites": ["NOTE-mainland_platform"]})
    monkeypatch.setattr(content, "LLMClient", lambda settings: good)
    result = content.generate(store, "HK", "food", "地道粤菜，人均 60，美团团购更优惠", scenario_id="gba_life")
    assert result["mode"] == "llm" and result["validation"]["ok"], result["validation"]  # a change that cites the note that justified it passes
    inventing = DraftLLM({"title": "地道粵菜 [price_value]", "bullets": [], "body": "人均 $60。", "cites": ["price_value"]})
    monkeypatch.setattr(content, "LLMClient", lambda settings: inventing)
    result = content.generate(store, "HK", "food", "地道粤菜，人均 60，美团团购更优惠", scenario_id="gba_life")
    assert result["mode"] == "template" and any("不存在" in p for p in result["validation"]["problems"])  # an aspect code is not an evidence id
