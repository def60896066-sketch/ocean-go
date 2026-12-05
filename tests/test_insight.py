"""Insight detection on a small synthetic voice table, so the logic is tested without the big build."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.insight import InsightParams, cluster_texts, fill_sentiment, mismatch, tokenize, compute_insight
from app.rule_engine import AspectDetector
from app.scenario import load_scenarios
from app.sentiment import SentimentModels, label_from_probability


def consumer_detector() -> AspectDetector:
    """The 卖货 lexicon, as the review pipeline uses it."""
    return load_scenarios()["ecommerce"].detector


@pytest.fixture(scope="module")
def detector() -> AspectDetector:
    return consumer_detector()


def make_frame() -> pd.DataFrame:
    rows = []
    shipping = ["快递太慢了，等了半个月才到货", "物流信息一直不动，发货慢", "收到的时候包装破损，瓶子漏了", "配送延迟，客服也不回复"]
    scent = ["香味很好闻，不刺鼻，很清新", "味道清淡好闻，用着舒服", "香气温和清淡，非常喜欢"]
    texture = ["质地清爽好吸收，不黏腻", "肤感水润温和，吸收很快", "质地轻盈不油腻，皮肤很舒服"]
    for i in range(40):
        rows.append(("neg", shipping[i % len(shipping)] + f" 第{i}条"))
    for i in range(30):
        rows.append(("pos", scent[i % len(scent)] + f" 第{i}条"))
        rows.append(("pos", texture[i % len(texture)] + f" 第{i}条"))
    for i in range(10):
        rows.append(("neu", f"就是普通的产品，没什么特别的感觉 第{i}条"))
    frame = pd.DataFrame(rows, columns=["sentiment", "text"])
    frame["voice_id"] = [f"t:{i}" for i in range(len(frame))]
    frame["market"] = "CN"
    frame["source"] = "test"
    frame["kind"] = "review"
    frame["language"] = "zh"
    frame["category"] = "beauty"
    frame["rating"] = frame["sentiment"].map({"neg": 1.0, "neu": 3.0, "pos": 5.0})
    for column in ("likes", "url", "date", "split"):
        frame[column] = None
    return frame


def test_label_from_probability_has_a_mixed_band():
    assert label_from_probability([0.9, 0.5, 0.1, float("nan")]) == ["pos", "mixed", "neg", None]


def test_tokenize_uses_words_for_chinese_and_japanese():
    assert "香味" in tokenize("香味很好闻，但是用了之后脸有点泛红刺痛", "zh")
    assert "但是" not in tokenize("香味很好闻，但是用了之后脸有点泛红刺痛", "zh")
    ja = tokenize("肌に合わず赤みが出ました。パッケージが破れていた。", "ja")
    assert "赤み" in ja and "破れる" in ja and "合う" in ja
    assert "が" not in ja


def test_fill_sentiment_keeps_rating_labels_and_uses_model_for_the_rest():
    frame = make_frame()
    unrated = frame.iloc[:5].copy()
    unrated["rating"] = np.nan
    unrated["sentiment"] = None
    unrated = unrated.astype({"sentiment": "object"})

    class FakeModels(SentimentModels):
        def __init__(self):
            super().__init__()
            self.metrics = {"models": {"zh": {}}}

        def predict(self, texts, language, max_chars=300):
            return ["neg"] * len(texts)

    labelled = fill_sentiment(unrated, FakeModels())
    assert labelled["sentiment"].tolist() == ["neg"] * 5
    assert labelled["sentiment_source"].tolist() == ["model"] * 5


def test_cluster_labels_follow_the_clusters_members():
    frame = make_frame()
    matrix = consumer_detector().matrix(frame["text"], frame["language"])
    negative = frame[frame["sentiment"] == "neg"]
    clusters = cluster_texts(negative, matrix, 2, InsightParams(min_docs_to_cluster=10, min_docs_per_cluster=5), "CN-beauty-pain", consumer_detector())
    assert clusters and sum(c["rows"] for c in clusters) == len(negative)
    labels = {a["aspect"] for c in clusters for a in c["aspects"]}
    assert labels & {"shipping_delivery", "packaging", "customer_service"}
    assert "scent" not in labels and "texture_feel" not in labels
    assert all(c["quotes"] and c["quotes"][0]["voice_id"].startswith("t:") for c in clusters)
    assert [c["insight_id"] for c in clusters] == ["CN-beauty-pain-1", "CN-beauty-pain-2"]


def test_compute_insight_counts_and_labels():
    frame = make_frame()
    params = InsightParams(min_docs_to_cluster=10, min_docs_per_cluster=5, pain_clusters=2, praise_clusters=2)
    insight = compute_insight(frame, "CN", "beauty", consumer_detector(), SentimentModels(), params)
    overview = insight["overview"]
    assert overview["sentiment"] == {"pos": 60, "neu": 10, "mixed": 0, "neg": 40, "unlabelled": 0}
    assert overview["neg_share_of_rated"] == round(40 / 110, 4)
    aspects = {a["aspect"]: a for a in insight["aspects"]}
    assert aspects["shipping_delivery"]["neg"] == 40 and aspects["scent"]["pos"] == 30
    assert aspects["scent"]["neg_share"] == 0.0
    assert aspects["scent"]["share"] == round(30 / 110, 4)
    assert sum(c["rows"] for c in insight["pain_points"]) == 40
    pain_labels = {a["aspect"] for c in insight["pain_points"] for a in c["aspects"]}
    assert pain_labels <= {"shipping_delivery", "packaging", "customer_service"}
    sell_labels = {a["aspect"] for c in insight["selling_points"] for a in c["aspects"]}
    assert sell_labels == {"scent", "texture_feel"}
    assert set(insight["evidence"]) == {q["voice_id"] for c in insight["pain_points"] + insight["selling_points"] for q in c["quotes"]}


def test_insight_cleans_before_sampling_and_exposes_aspect_denominator(detector):
    text = "香味很好闻，这款精华用起来很舒服 SAMPLE"
    frame = make_frame().iloc[:4].copy()
    frame["text"] = [text, text.replace("SAMPLE", "ｓａｍｐｌｅ  "), text, "太短"]
    frame["sentiment"] = ["neg", "neg", "pos", "neg"]
    frame["rating"] = [1, 1, 5, 1]
    result = compute_insight(frame, "CN", "beauty", detector, SentimentModels(), InsightParams(max_docs=2))
    assert result["overview"]["sample"] == {
        "input_rows": 4, "excluded_short": 1, "excluded_duplicate": 1, "eligible_rows": 2, "sampled_out": 0,
    }
    scent = next(row for row in result["aspects"] if row["aspect"] == "scent")
    assert scent["mentions"] == scent["decisive_rows"] == 2
    assert scent["neg_share"] == 0.5
    assert {row["voice_id"] for row in scent["examples"]} == {"t:0", "t:2"}


def test_compute_insight_without_consumer_rows_is_seller_language():
    frame = pd.DataFrame(
        {
            "voice_id": ["t:1", "t:2"], "market": ["VN", "VN"], "source": ["tiki", "tiki"], "kind": ["listing", "listing"],
            "language": ["vi", "vi"], "category": ["beauty", "beauty"], "text": ["Kem dưỡng da trắng da, dưỡng ẩm sâu", "Sữa rửa mặt trị mụn, làm sạch da"],
            "rating": [None, None], "sentiment": [None, None], "likes": [None, None], "url": [None, None], "date": [None, None], "split": [None, None],
        }
    )
    insight = compute_insight(frame, "VN", "beauty", consumer_detector(), SentimentModels())
    assert insight["profile"] == "seller_language"
    assert insight["pain_points"] == [] and insight["seller_terms"]
    assert any("卖家" in note for note in insight["limitations"])


def test_mismatch_buckets_follow_the_share_ratio():
    def side(market, order):
        return {"market": market, "aspects": [{"aspect": a, "label_zh": a, "share": 0.2 - i * 0.02, "mentions": 100 - i * 10, "neg_share": 0.5 + i * 0.05} for i, a in enumerate(order)]}

    overseas = side("JP", ["scent", "texture_feel", "price", "efficacy", "appearance_design", "shipping_delivery"])
    domestic = side("CN", ["price", "efficacy", "packaging", "shipping_delivery", "authenticity", "scent"])
    result = mismatch(overseas, domestic, min_share=0.03)
    assert [e["aspect"] for e in result["both_care"]] == ["price", "efficacy"]  # ratios 0.80 and 0.78
    assert [e["aspect"] for e in result["only_overseas"]] == ["scent", "texture_feel", "appearance_design"]  # 2.0, 19.0 (absent at home), 12.0
    assert [e["aspect"] for e in result["only_domestic"]] == ["shipping_delivery", "packaging", "authenticity"]  # ratios 0.71, 0.05, 0.08; ordered by combined share
    gaps = {g["aspect"]: g["gap"] for g in result["negative_share_gaps"]}
    assert gaps == {"scent": -0.25, "price": 0.10, "efficacy": 0.10, "shipping_delivery": 0.10}  # aspects missing on one side are not compared
    assert result["negative_share_gaps"][0]["aspect"] == "scent"  # ordered by absolute gap


def test_mismatch_does_not_call_an_aspect_everywhere_discussed_overseas_only():
    # A rank-based rule put 气味香味 (19% vs 15%) under "only overseas" because the home top five were taken by others.
    overseas = {"market": "JP", "aspects": [
        {"aspect": "scent", "label_zh": "气味", "share": 0.19, "mentions": 1684, "neg_share": 0.36},
        {"aspect": "texture_feel", "label_zh": "质地", "share": 0.186, "mentions": 1646, "neg_share": 0.33},
        {"aspect": "price", "label_zh": "价格", "share": 0.177, "mentions": 1570, "neg_share": 0.32},
        {"aspect": "packaging", "label_zh": "包装", "share": 0.067, "mentions": 591, "neg_share": 0.53},
    ]}
    domestic = {"market": "CN", "aspects": [
        {"aspect": "packaging", "label_zh": "包装", "share": 0.24, "mentions": 2371, "neg_share": 0.49},
        {"aspect": "price", "label_zh": "价格", "share": 0.153, "mentions": 1508, "neg_share": 0.27},
        {"aspect": "scent", "label_zh": "气味", "share": 0.148, "mentions": 1457, "neg_share": 0.33},
        {"aspect": "tiny", "label_zh": "冷门", "share": 0.015, "mentions": 150, "neg_share": 0.5},
    ]}
    result = mismatch(overseas, domestic)
    assert [e["aspect"] for e in result["both_care"]] == ["scent", "price"]
    assert [e["aspect"] for e in result["only_overseas"]] == ["texture_feel"]
    assert [e["aspect"] for e in result["only_domestic"]] == ["packaging"]
    assert "tiny" not in {e["aspect"] for bucket in ("both_care", "only_overseas", "only_domestic") for e in result[bucket]}
    assert "提及率之比" in result["method"]
