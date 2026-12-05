"""Round two (2026-12-02): 对照稿, the next letter after a reply, the answer back to Zhihu, and the inquiry check
inside the agent. All with fake transports: no network, no credentials."""
from __future__ import annotations

import json
import re

import pytest

from app import answers, gloss, revise
from app.agent.tools import about, question_words
from app.config import Settings
from app.scenario import load_scenarios

SCENARIOS = load_scenarios()
JA_DRAFT = {"title": "ナイアシンアミド配合 フェイシャルセラム 30ml [JP-beauty-praise-scent]", "bullets": ["心地よい香りで、毎日のケアが楽しい [JP-beauty-praise-scent]", "すっと使える使用感 [JP-beauty-praise-texture_feel]"],
            "description": "30ml の使いやすいサイズ。大切な方へのギフトにも。", "hashtags": ["セラム"], "cites": ["JP-beauty-praise-scent"], "notes": "モデルの説明"}
SOURCE = "烟酰胺美白淡斑精华 30ml，香氛怡人，临床验证 7 天见效，销量第一，送礼首选"
INQUIRY = "We are interested in your air fryers. Please quote FOB Shenzhen for 1,000 pcs, and confirm CE and GS certification, lead time and payment terms."
REPLY = {"subject": "Re: Air fryers – FOB Shenzhen for 1,000 pcs", "greeting": "Dear Purchasing Team,", "body": ["Thank you for your inquiry. FOB Shenzhen for 1,000 pcs is to be confirmed [INQ-R1] [INQ-R2].",
         "Before we quote: could you share the end use and your market [INQ-Q1]? When do you need the goods [INQ-Q2]?"], "cites": ["INQ-R1", "INQ-R2", "INQ-Q1", "INQ-Q2"], "notes": "x"}


class FakeLLM:
    """Answers chat_json from a function of (system, user); counts the calls."""

    def __init__(self, reply):
        self.reply, self.configured, self.calls, self.prompts = reply, True, 0, []

    def chat_json(self, system, user, temperature=0.2, max_tokens=2000):
        self.calls += 1
        self.prompts.append((system, user))
        return self.reply(system, user, self.calls)


def numbered(user: str) -> list[tuple[int, str]]:
    """The sentences the programme numbered in the draft section of a gloss prompt."""
    section = user.split("稿】", 1)[1].split("【上一版不合格", 1)[0]
    return [(int(n), text.strip()) for n, text in re.findall(r"^(\d+)\. (.+)$", section, re.MULTILINE)]


# ---------------------------------------------------------------- 对照稿
def test_sentences_keep_citations_with_their_sentence_and_units_cover_the_draft():
    assert gloss.sentences("香りが良い [JP-1]。使いいやすい！\nギフトにも。") == ["香りが良い [JP-1]。", "使いいやすい！", "ギフトにも。"]
    assert gloss.sentences("Light and quick. 30ml. Fits in a bag") == ["Light and quick.", "30ml. Fits in a bag"]  # "30ml." is not an end; the last sentence runs to the end
    assert gloss.sentences("Thanks [INQ-R1] [INQ-Q1]  ") == ["Thanks [INQ-R1] [INQ-Q1]"]
    units = gloss.units(JA_DRAFT)
    assert [u["n"] for u in units] == [1, 2, 3, 4, 5] and [u["field"] for u in units] == ["title", "bullets", "bullets", "description", "description"]
    assert units[0]["index"] == 0 and units[1]["index"] == 0 and units[2]["index"] == 1 and units[3]["text"] == "30ml の使いやすいサイズ。" and units[4]["text"] == "大切な方へのギフトにも。"
    assert gloss.units({"hashtags": ["a"], "cites": ["x"], "notes": "n"}) == []


def glosser(zh_for, orig=None):
    def reply(system, user, call):
        return {"glosses": [{"n": n, "zh": zh_for.get(n, f"第{n}句的中文"), "orig": (orig or {}).get(n, [])} for n, _ in numbered(user)]}
    return reply


def test_glosses_are_checked_number_by_number(tmp_path):
    from app.store import Store

    store = Store(Settings(), scratch_dir=tmp_path)
    llm = FakeLLM(glosser({1: "烟酰胺精华 30ml，香气怡人", 2: "香味令人舒适，每天的护理都很开心", 3: "使用感清爽", 4: "30ml 的量刚刚好", 5: "也适合送礼"}, {1: [1], 4: [1]}))
    result = gloss.gloss(store, "ecommerce", "JP", JA_DRAFT, SOURCE, llm)
    assert result["ok"] and result["coverage"] == {"total": 5, "glossed": 5, "failed": 0} and result["language_name"] == "日语"
    assert [u["zh"] for u in result["units"]][0] == "烟酰胺精华 30ml，香气怡人" and result["units"][0]["orig"] == [1] and result["units"][1]["orig"] == [] and result["new"] == 3
    assert result["source"][0].startswith("烟酰胺美白淡斑精华 30ml") and "【日语稿】" in llm.prompts[0][1] and "1. ナイアシンアミド配合" in llm.prompts[0][1]
    assert result["units"][0]["text"].endswith("[JP-beauty-praise-scent]")  # the citations stay on the sentence, the gloss has none


def test_a_gloss_that_adds_a_number_or_a_claim_is_asked_for_again_and_marked_when_it_still_fails(tmp_path):
    from app.store import Store

    store = Store(Settings(), scratch_dir=tmp_path)
    bad = {1: "烟酰胺精华 50ml，美白淡斑", 2: "香味好", 3: "使用感清爽", 4: "30ml", 5: "送礼"}
    better = {**bad, 1: "烟酰胺精华 30ml，美白淡斑", 4: "30ml 的量"}  # the number is fixed, the claim is not; a gloss with no Chinese in it is not a gloss
    llm = FakeLLM(lambda system, user, call: glosser(better if call > 1 else bad)(system, user, call))
    result = gloss.gloss(store, "ecommerce", "JP", JA_DRAFT, SOURCE, llm)
    assert llm.calls == 2 and "【上一版不合格的句子" in llm.prompts[1][1] and "多出了原句没有的数字：50" in llm.prompts[1][1]
    assert [u["ok"] for u in result["units"]] == [False, True, True, True, True] and not result["ok"]
    assert "多出了原句没有的说法：美白（美白祛斑抗皱类功效宣称）" in result["units"][0]["problem"] and result["coverage"]["failed"] == 1
    assert result["units"][0]["zh"] == "烟酰胺精华 30ml，美白淡斑" and "多出了原句没有的数字" not in result["units"][0]["problem"]


def test_gloss_without_a_model_for_a_chinese_draft_or_from_a_failing_model(tmp_path):
    from app.store import Store
    from app.llm import LLMError

    store = Store(Settings(), scratch_dir=tmp_path)
    assert gloss.gloss(store, "ecommerce", "JP", JA_DRAFT, SOURCE, None)["error"].startswith("大模型未配置")
    skipped = gloss.gloss(store, "gba_life", "HK", {"title": "港人北上", "body": "人均60蚊"}, "", FakeLLM(glosser({})))
    assert skipped["skipped"] and skipped["error"] == "稿子是中文，不需要中文意思。" and not skipped["ok"]
    broken = gloss.gloss(store, "ecommerce", "JP", JA_DRAFT, SOURCE, FakeLLM(lambda s, u, c: (_ for _ in ()).throw(LLMError("LLM 输出不是合法 JSON"))))
    assert not broken["ok"] and "模型没有给出可用的中文意思" in broken["error"]
    quotes = gloss.gloss_quotes(FakeLLM(lambda system, user, call: {"glosses": [{"n": 1, "zh": "香味很好，想再买"}]}), ["香りがよくてリピートしたい"], "日语")
    assert quotes["ok"] and quotes["glosses"][1]["zh"] == "香味很好，想再买"
    assert gloss.gloss_quotes(None, ["香り"], "日语")["ok"] is False and gloss.gloss_quotes(FakeLLM(glosser({})), [], "日语") == {"ok": True, "glosses": {}}


# ---------------------------------------------------------------- the next letter
def letter(reply, subject="Air fryer AF-200 – GS certificate and packing options", body=None):
    return {"subject": subject, "greeting": "Dear Mr Weber,", "body": body or ["Thank you for your time last week. The GS certificate for model AF-200 is attached again [INQ-certification].",
            "For the quotation to match what you compare: is the 1,000 pcs the right quantity to price [INQ-R2]?"], "cites": ["INQ-certification", "INQ-R2"], "notes": "no new promises"}


def test_the_next_letter_follows_the_rules_of_its_case(tmp_path, monkeypatch):
    import app.content as content

    from test_scenarios import FakeZhihu, wired_store, B2B_TASK, INQUIRY as RICH
    from app.agent.planner import parse_task

    store = wired_store(tmp_path, FakeZhihu())
    task = parse_task({"task": B2B_TASK})
    gap = content.inquiry_gap(store.scenario("foreign_trade").detector, task["inquiry"], task["product_text"], store.scenario("foreign_trade").raw["quote_elements"])
    strategy = {"lead_with": [], "add_points": [], "de_emphasize": [], "address_pain_points": [], "must_answer": [], "open_requirements": [], "ask_back": []}
    seen = {}

    def fake_reply(system, user, call):
        seen["user"] = user
        if call == 1:  # too long, two questions, a template phrase, a promise nobody made
            return {"subject": "Follow up on quote", "greeting": "Dear Sir/Madam,", "body": ["Just following up on our quote. Did you get my email? We can offer 2,000 pcs at USD 9.70 with delivery in 25 days.", "Is that quantity right? And is the price okay [INQ-moq]?"], "cites": ["INQ-moq"], "notes": "x"}
        return letter(None)
    llm = FakeLLM(fake_reply)
    result = revise.followup(store, "DE", "appliance", task["product_text"], REPLY, "no_reply", "foreign_trade", task["inquiry"], "", (), llm)
    assert result["ok"] and result["kind"] == "no_reply" and result["label"] == "报价后没回音" and result["validation"]["attempts"] == 2
    assert result["validation"]["words"] <= 120 and result["validation"]["questions"] == 1
    assert "只问一个问题" in seen["user"] and "不发「收到没有」" in seen["user"] and "上一封回复" in seen["user"] and "30ml" not in seen["user"]
    problems = llm.prompts[1][1].split("问题如下", 1)[1]
    assert "套话「Just following up on」" in problems and "主题太空" in problems and "问句有 3 个" in problems and "引用了不存在的证据编号：['INQ-moq']" in problems
    assert revise.followup(store, "DE", "appliance", task["product_text"], REPLY, "price_pushback", "foreign_trade", task["inquiry"], "", (), FakeLLM(lambda s, u, c: letter(None)))["ok"]
    assert revise.followup(store, "DE", "appliance", task["product_text"], REPLY, "no_such_kind", "foreign_trade", task["inquiry"], "", (), llm)["error"].startswith("没有「no_such_kind」")
    assert revise.followup(store, "DE", "appliance", task["product_text"], REPLY, "no_reply", "foreign_trade", task["inquiry"], "", (), None)["error"].startswith("大模型未配置")
    # a letter that keeps failing is not returned
    stubborn = FakeLLM(lambda s, u, c: {"subject": "Follow up", "greeting": "Dear Sir/Madam,", "body": ["Did you get my email?"], "cites": []})
    failed = revise.followup(store, "DE", "appliance", task["product_text"], REPLY, "no_reply", "foreign_trade", task["inquiry"], "", (), stubborn)
    assert not failed["ok"] and failed["draft"] is None and stubborn.calls == 2 and failed["validation"]["attempts"] == 2


# ---------------------------------------------------------------- the answer back to Zhihu
EVIDENCE = [
    {"id": "JP-beauty-pain-1", "kind": "cluster", "title": "痛点：气味香味", "text": "香味太浓，闻久了头晕。", "url": "https://www.example.jp/reviews/1"},
    {"id": "ZH-1161468250253999577", "kind": "zhihu", "title": "发货到日本怎么选物流不踩坑", "text": "日本清关严、逆算严。", "url": "https://zhuanlan.zhihu.com/p/2099425758087222635"},
    {"id": "MM-only_overseas-shipping_delivery", "kind": "cell", "title": "卖点错位卡·只有日本消费者在意·物流到货", "text": "日本消费者提及 8% 对 国内 0%", "url": None},
    {"id": "STEP-ask_veterans", "kind": "step", "title": "步骤·问过来人", "text": "完成：召回 8 条", "url": None},
]
VIEWS = {"mismatch": {"only_overseas": [{"label_zh": "物流到货", "overseas_share": 0.075, "domestic_share": 0.004, "cell_id": "MM-only_overseas-shipping_delivery"}]}}


def test_the_answer_back_to_zhihu_cites_what_the_run_established_and_renders_references(tmp_path):
    from app.store import Store

    store = Store(Settings(), scratch_dir=tmp_path)
    answer = "物流上要注意清关 [ZH-1161468250253999577]。日本消费者很在意到货状态，这次对比里物流到货的提及率是 8% [MM-only_overseas-shipping_delivery]。香味方面，有评论说香味太浓 [JP-beauty-pain-1]。" + "总之，先看顾客在意什么，再决定文案怎么写，再决定怎么发货。" * 6
    seen = {}

    def reply(system, user, call):
        seen["user"] = user
        if call == 1:
            return {"answer": answer.replace("[MM-only_overseas-shipping_delivery]", "[MM-nope]").replace("8%", "80%"), "cites": []}
        return {"answer": answer, "cites": []}
    llm = FakeLLM(reply)
    result = answers.answer_draft(store, "ecommerce", "JP", {"scenario_name": "卖货：跨境电商", "market_name": "日本", "category_name": "美妆", "product_text": SOURCE}, {"title": "日本站卖美妆，物流要注意什么？", "url": "https://www.zhihu.com/question/1"},
                                  EVIDENCE, VIEWS, llm)
    assert result["ok"] and llm.calls == 2 and result["validation"]["cited"] == ["JP-beauty-pain-1", "MM-only_overseas-shipping_delivery", "ZH-1161468250253999577"]
    assert "STEP-ask_veterans" not in seen["user"] and "物流到货（日本提及 8%" in seen["user"] and "问题】日本站卖美妆" in seen["user"]
    assert "引用了不存在的证据编号：['MM-nope']" in llm.prompts[1][1] and "证据里没有的数字：80" in llm.prompts[1][1]
    rendered = result["rendered"]
    assert "[1]" in rendered and "[2]" in rendered and "参考来源" in rendered and "1. 发货到日本怎么选物流不踩坑 https://zhuanlan.zhihu.com/p/2099425758087222635" in rendered
    assert [r["id"] for r in result["references"]] == ["ZH-1161468250253999577", "MM-only_overseas-shipping_delivery", "JP-beauty-pain-1"]
    assert result["note"].startswith("回答草稿由模型根据这次运行的证据写成")


def test_an_answer_with_claims_too_few_sources_or_too_little_evidence_is_refused(tmp_path):
    from app.store import Store

    store = Store(Settings(), scratch_dir=tmp_path)
    short = answers.answer_draft(store, "ecommerce", "JP", {}, {"title": "q"}, EVIDENCE[:1], {}, FakeLLM(glosser({})))
    assert short["error"].startswith("这次运行的证据太少")
    praising = "这款精华销量第一，临床验证 7 天见效 [JP-beauty-pain-1]。" + "物流方面要注意清关和到货状态。" * 10
    refused = answers.answer_draft(store, "ecommerce", "JP", {}, {"title": "q"}, EVIDENCE, {}, FakeLLM(lambda s, u, c: {"answer": praising, "cites": []}))
    assert not refused["ok"] and "引用的证据不足两条" in refused["validation"]["problems"] and any("带进了宣称：「销量第一」" in p for p in refused["validation"]["problems"])
    no_model = answers.answer_draft(store, "ecommerce", "JP", {}, {"title": "q"}, EVIDENCE, {}, None)
    assert no_model["error"].startswith("大模型未配置")


def test_a_snapshot_line_with_a_unicode_line_separator_inside_is_read_whole(tmp_path):
    from app.scenario import load_scenarios
    from app.zhihu_voice import ZhihuVoice

    voice = ZhihuVoice(None, load_scenarios()["ecommerce"], None, snapshot_dir=tmp_path, min_rows=5)
    path = voice.snapshot_path("beauty")
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"content_id": "a", "kind": "search", "query": "q", "title": "t", "text": "第一行第二行", "url": "https://www.zhihu.com/question/1/answer/1"},
            {"content_id": "b", "kind": "search", "query": "q", "title": "t", "text": "普通的一行", "url": "https://www.zhihu.com/question/1/answer/2"}]
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")  # json keeps U+2028 as is
    loaded = voice.load_snapshot("beauty")
    assert [row["content_id"] for row in loaded] == ["a", "b"] and loaded[0]["text"] == "第一行第二行"  # a Zhihu answer did this to the pain corpus on 2026-12-02


# ---------------------------------------------------------------- what the page is told about a scenario
def test_the_scenario_offers_its_next_letters_to_the_page():
    offered = SCENARIOS["foreign_trade"].public()["followups"]
    assert [item["id"] for item in offered] == ["no_reply", "price_pushback", "after_sample"] and offered[0]["label"] == "报价后没回音" and "一到两周" in offered[0]["when"]
    assert SCENARIOS["ecommerce"].public()["followups"] == [] and SCENARIOS["gba_life"].public()["followups"] == []  # only the exporter writes letters
    assert [e["label"] for e in SCENARIOS["gba_life"].examples][0] == "深圳餐饮 · 港客"  # the card's button runs the first example: the one whose receiver side can be built


# ---------------------------------------------------------------- what makes a Zhihu result about the task
def test_a_zhihu_result_is_about_the_task_by_its_subject_words_or_the_question_words():
    words = ["牙科", *question_words("我在深圳开牙科诊所，想吸引港客，香港顾客最在意什么？")]
    assert "牙科" in words and {"港客", "顾客", "香港"} <= set(words)  # the question's own words, as jieba cuts them
    assert about({"Title": "港客北上看牙避坑指南", "ContentText": "收费不透明"}, words) and not about({"Title": "在广州创业经验分享", "ContentText": "开公司第一步"}, words)  # "深圳" is a word of the question; Guangzhou is not
    assert about({"Title": "发货到日本怎么选物流不踩坑", "ContentText": "日本清关严"}, ["美妆", *question_words("日本站物流要注意什么？")])  # the logistics answer, though it never says 美妆
    assert not about({"Title": "招聘：日语人才", "ContentText": "亚马逊日本站运营专员"}, ["美妆", "护肤"])
