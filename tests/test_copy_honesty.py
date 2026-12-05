"""What the copy evaluation of 2026-12-01 changed (scripts/eval_copy.py, docs/评测与迭代_20261201.md).

1. A "lead with X" line cites the aspect's own praise: four- and five-star reviews that name X, focused ones first,
   instead of a whole cluster whose first quotes may be about something else.
2. A listing that presents the category's reviews as the product's own reputation ("好評です", "customers love")
   fails validation. The reviews are not this product's.
3. Aspects the strategy wants but the seller's copy and facts do not state go into `to_confirm` for the seller to
   supply; writing them anyway is a warning for the person, and earns the draft one rewrite that is kept only if it
   writes fewer of them.
"""
from __future__ import annotations

import pandas as pd

from app import content
from app.store import Store as RealStore
from test_content import COPY, FakeLLM, FakeStore

SCENT = {"title": "香りの良い美容液 30ml [JP-beauty-praise-scent]", "bullets": ["心地よい香り [JP-beauty-praise-scent]"], "description": "30ml の美容液。", "hashtags": [],
         "cites": ["JP-beauty-praise-scent"], "to_confirm": ["物流到货"], "notes": ""}


class PraiseStore(FakeStore):
    def side(self, market, category):
        return {"examples_pos": {"scent": [{"evidence_id": "marc:ja_9", "excerpt": "香りがとても好き", "url": None, "rating": 5.0, "source": "marc"}], "price": []}}


def test_praise_is_evidence_and_comes_first_in_the_strategy():
    result = content.generate(PraiseStore(), "JP", "beauty", COPY, use_llm=False)
    praise = result["evidence"]["JP-beauty-praise-scent"]
    assert praise["kind"] == "好评" and praise["quotes"][0]["text"] == "香りがとても好き"
    lead = next(i for i in result["strategy"]["lead_with"] if i["aspect"] == "scent")
    assert lead["evidence"][0] == "JP-beauty-praise-scent" and "JP-beauty-sell-1" in lead["evidence"]
    assert "JP-beauty-praise-price" not in result["evidence"]  # an aspect with no praise gets no id
    plain = content.generate(FakeStore(), "JP", "beauty", COPY, use_llm=False)  # a store without side(): clusters only, as before
    assert not any("-praise-" in key for key in plain["evidence"])


def test_praise_examples_are_focused_five_star_reviews():
    frame = pd.DataFrame({"voice_id": ["a", "b", "c"], "text": ["香りが好き。容量も価格もデザインも全部いい感じで満足しています", "香りがとても好きです、また絶対に買いたいと思います", "香りは普通かな、まあまあ毎日使えています、悪くない"],
                          "rating": [5.0, 5.0, 4.0], "url": [None] * 3, "source": ["marc"] * 3})
    matrix = pd.DataFrame({"scent": [True, True, True], "price": [True, False, False], "size_quantity": [True, False, False], "appearance_design": [True, False, False]})
    picked = [row["evidence_id"] for row in RealStore._praise(frame, matrix)["scent"]]
    assert picked == ["b", "a", "c"]  # five stars first, and of those the one about scent alone


def test_borrowed_praise_fails_and_unstated_aspects_are_flagged():
    detector = FakeStore().scenarios["ecommerce"].detector
    labels = {"scent": "气味香味", "shipping_delivery": "物流到货"}
    problems, warnings = content.honesty_problems({**SCENT, "bullets": ["香りが好評です"]}, "ja", detector, labels, {"scent"})
    assert problems and "好評" in problems[0] and warnings == []
    problems, warnings = content.honesty_problems({**SCENT, "description": "すぐ届く配送で安心 [JP-beauty-sell-1]"}, "ja", detector, labels, {"scent"})
    assert problems == [] and len(warnings) == 1 and "物流到货" in warnings[0] and "待补事实" in warnings[0]  # listed in to_confirm, then written
    _, warnings = content.honesty_problems({**SCENT, "to_confirm": [], "description": "すぐ届く配送で安心"}, "ja", detector, labels, {"scent"})
    assert "原文案和产品事实里没读到" in warnings[0]
    _, warnings = content.honesty_problems({**SCENT, "to_confirm": [], "description": "すぐ届く配送で安心"}, "ja", detector, labels, {"scent", "shipping_delivery"})
    assert warnings == []  # the seller did say it


def test_a_draft_with_unstated_aspects_gets_one_rewrite_kept_only_if_better(monkeypatch):
    writes_shipping = {**SCENT, "to_confirm": [], "description": "パッケージが丈夫で安心 [JP-beauty-praise-scent]"}  # 包装 is in the strategy (收起), not in the copy
    fake = FakeLLM(reply=[writes_shipping, SCENT])
    monkeypatch.setattr(content, "LLMClient", lambda settings: fake)
    result = content.generate(PraiseStore(), "JP", "beauty", COPY)
    assert fake.calls == 2 and result["mode"] == "llm" and result["draft"] == SCENT and result["validation"]["honesty"] == []
    assert "通过了校验，但有几处要改" in fake.prompts[1]
    stubborn = FakeLLM(reply=[writes_shipping, writes_shipping])
    monkeypatch.setattr(content, "LLMClient", lambda settings: stubborn)
    result = content.generate(PraiseStore(), "JP", "beauty", COPY)
    assert stubborn.calls == 2 and result["mode"] == "llm" and result["validation"]["honesty"]  # not better: the first stands, with its warning shown
    clean = FakeLLM(reply=[SCENT])
    monkeypatch.setattr(content, "LLMClient", lambda settings: clean)
    assert content.generate(PraiseStore(), "JP", "beauty", COPY)["mode"] == "llm" and clean.calls == 1  # nothing to fix: one call


def test_to_confirm_is_not_copy():
    assert "to_confirm" in content.META_FIELDS
    assert content.validate_draft({**SCENT, "to_confirm": ["中文的方面名"]}, {"JP-beauty-praise-scent": {}}, "ja", FakeStore().claims, "JP")["ok"]  # Chinese labels there are not a language problem
