"""Stage 3, insight detection.

Input : the voice rows of one market and category (the comparison market is handled by the caller)
Process: sentiment share; aspect mentions split by sentiment; cluster the negative and the positive
         texts into pain points and selling points, each with representative quotes; every quote keeps
         its voice_id so a later step can cite it
Output: one JSON document per market and category (cached under build/insights/ by the store)

Clustering uses char n-gram TF-IDF + SVD + k-means, which needs no tokenizer and so works for every
language here. Cluster labels come from word-level tokens instead (character bigrams for Chinese and
Japanese), scored by how much more common a token is inside the cluster than outside.
"""
from __future__ import annotations

import re
import time
import unicodedata
import warnings
from collections import Counter
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from app.config import CATEGORY_NAMES, MARKETS
from app.rule_engine import AspectDetector, normalise_language
from app.sentiment import SentimentModels

CONSUMER_KINDS = ("review", "comment")
INSIGHT_VERSION = 2
LATIN_TOKEN = re.compile(r"[^\W\d_]{3,}")
LATIN_TOKEN_SHORT = re.compile(r"[^\W\d_]{2,}")
IDEOGRAPH = re.compile(r"[\u3400-\u9fff]")
JA_SKIP_POS = {"助詞", "助動詞", "記号", "補助記号", "接続詞", "感動詞", "連体詞", "接頭辞", "空白"}
JA_SKIP_NOUN_SUBCLASSES = {"非自立", "代名詞", "数", "接尾"}
JA_USE_BASE_FORM = {"動詞", "形容詞"}
STOPWORDS = {
    "en": set("the and for with that this have has was were not but are you your from they them their very really just been had will would could should about after before because other more most some any all also than then when what which who how why his her its our".split()),
    "de": set("der die das und mit dem den einer eine einem einen nicht aber sind für von sehr wirklich schon hatte haben wird würde kann muss nach bevor weil andere mehr meisten einige alle auch als dann wenn was welche".split()),
    "fr": set("le la les et pour avec que qui dans pas mais sont vous votre très vraiment déjà avait ont serait pourrait autre plus quelques tout tous aussi quand quoi lequel parce cette ces".split()),
    "es": set("el la los las para con que pero son usted muy realmente ya había tienen sería podría otro más algunos todo todos también cuando porque este esta estos estas".split()),
    "vi": set("và của cho với rằng này nhưng rất đã được những khi nào vì cũng các một".split()),
    # Chinese and Japanese entries are whole words already, so the list is short: only generic review
    # vocabulary that appears everywhere regardless of topic.
    "zh": set("但是 之后 有点 不错 还是 这个 那个 一个 没有 什么 可以 已经 比较 觉得 时候 知道 需要 感觉 东西 产品 使用 一直 非常 特别 喜欢 一点 第一 适合 整体 推荐 不是 而且 为什么 就是 不过 应该 希望 以后 第一次".split()),
    "ja": set("する ある いる なる れる られる いう やる もらう くれる いく おく みる しまう だす 思う 感じる 自分 商品 購入 使用 使う 買う 人 とき 今回 とても あまり 少し ちょっと そう そんな こんな まだ だいたい なんか ほんと いい 良い よい 悪い ない てる 気 くる 今 できる 使える 気に入る 残念".split()),
}
_JIEBA = None
_TAGGER = None


def _zh_tokens(text: str) -> list[str]:
    global _JIEBA
    if _JIEBA is None:
        warnings.filterwarnings("ignore", category=SyntaxWarning)  # jieba 0.42 emits regex escape warnings on import
        import jieba  # imported lazily so the service still starts if the tokenizer is missing

        jieba.setLogLevel(60)
        _JIEBA = jieba
    return [token for token in _JIEBA.lcut(text) if len(token) >= 2 and IDEOGRAPH.search(token)]


def _ja_tokens(text: str) -> list[str]:
    global _TAGGER
    if _TAGGER is None:
        import fugashi
        import ipadic

        _TAGGER = fugashi.GenericTagger(ipadic.MECAB_ARGS)  # Tagger() only accepts UniDic; IPAdic needs GenericTagger
    tokens = []
    for word in _TAGGER(text):
        feature = word.feature
        pos = feature[0]
        if pos in JA_SKIP_POS or (pos == "名詞" and feature[1] in JA_SKIP_NOUN_SUBCLASSES):
            continue
        token = feature[6] if pos in JA_USE_BASE_FORM else word.surface  # base form: 合わず -> 合う, 破れていた -> 破れる
        if len(token) >= 2 or (pos == "名詞" and IDEOGRAPH.search(token)):
            tokens.append(token)
    return tokens


@dataclass(frozen=True)
class InsightParams:
    max_docs: int = 20_000  # texts analysed per market and category; the rest is only counted
    pain_clusters: int = 6
    praise_clusters: int = 4
    min_docs_to_cluster: int = 40
    min_docs_per_cluster: int = 25
    top_terms: int = 8
    quotes_per_cluster: int = 3
    mismatch_min_share: float = 0.03  # aspects below this on both sides are not compared
    seed: int = 0


def tokenize(text: str, language: str | None) -> list[str]:
    """Word-level tokens for readable cluster labels."""
    if not isinstance(text, str) or not text:
        return []
    if language == "zh":
        tokens = _zh_tokens(text)
    elif language == "ja":
        tokens = _ja_tokens(text)
    else:
        tokens = (LATIN_TOKEN_SHORT if language == "vi" else LATIN_TOKEN).findall(text)
    stop = STOPWORDS.get(language or "", STOPWORDS["en"])
    return [token.lower() for token in tokens if token.lower() not in stop]


def _presence_matrix(texts: pd.Series, languages: pd.Series) -> tuple[sparse.csr_matrix, list[str]]:
    token_rows = [set(tokenize(text, language)) for text, language in zip(texts, languages)]
    counter: Counter = Counter()
    for row in token_rows:
        counter.update(row)
    minimum = max(3, int(0.015 * len(texts)))
    vocabulary = [token for token, count in counter.items() if count >= minimum]
    index = {token: i for i, token in enumerate(vocabulary)}
    row_ind, col_ind = [], []
    for row_number, row in enumerate(token_rows):
        for token in row:
            column = index.get(token)
            if column is not None:
                row_ind.append(row_number)
                col_ind.append(column)
    matrix = sparse.csr_matrix((np.ones(len(row_ind)), (row_ind, col_ind)), shape=(len(texts), len(vocabulary)))
    return matrix, vocabulary


def _cell(frame: pd.DataFrame, column: str, row: int):
    """A scalar from the frame with pandas' missing values turned into None. `nan or None` returns nan, so this is needed."""
    if column not in frame.columns:
        return None
    value = frame[column].iat[row]
    return None if pd.isna(value) else value


def _quotes(frame: pd.DataFrame, members: np.ndarray, similarity: np.ndarray, cluster: int, count: int) -> list[dict]:
    ordered = members[np.argsort(-similarity[members, cluster])]
    lengths = frame["text"].str.len().to_numpy()
    chosen: list[int] = []
    # Prefer quotes long enough to read and short enough to scan; relax twice rather than show nothing.
    for lo, hi in ((40, 240), (20, 400), (1, 4000)):
        for row in ordered:
            if len(chosen) >= count:
                break
            if lo <= lengths[row] <= hi and row not in chosen:
                chosen.append(int(row))
        if len(chosen) >= count:
            break
    quotes = []
    for row in chosen:
        rating, likes = _cell(frame, "rating", row), _cell(frame, "likes", row)
        quotes.append(
            {
                "voice_id": frame["voice_id"].iat[row],
                "text": frame["text"].iat[row][:240],
                "url": _cell(frame, "url", row),
                "rating": float(rating) if rating is not None else None,
                "likes": int(likes) if likes is not None else None,
            }
        )
    return quotes


def cluster_texts(frame: pd.DataFrame, matrix: pd.DataFrame, k: int, params: InsightParams, prefix: str, detector: AspectDetector) -> list[dict]:
    """Cluster the texts of `frame` and describe each cluster. `matrix` must hold the aspect columns of the
    frame's parent; it is aligned to `frame` by index, because cluster members are positions inside `frame`."""
    texts = frame["text"].astype(str)
    n = len(frame)
    if n < params.min_docs_to_cluster:
        return []
    k = min(k, n // params.min_docs_per_cluster, texts.nunique())
    if k < 2:
        return []
    try:
        features = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=80_000, min_df=3, max_df=0.6, sublinear_tf=True).fit_transform(texts)
    except ValueError as error:
        if any(message in str(error) for message in ("empty vocabulary", "After pruning", "max_df corresponds")):
            return []
        raise
    components = min(64, n - 1, features.shape[1] - 1)
    if components < 1:
        return []
    reduced = normalize(TruncatedSVD(n_components=components, random_state=params.seed).fit_transform(features))
    model = KMeans(n_clusters=k, n_init=4, random_state=params.seed).fit(reduced)
    labels = model.labels_
    similarity = reduced @ model.cluster_centers_.T

    presence, vocabulary = _presence_matrix(texts, frame["language"])
    aspects = matrix.loc[frame.index]
    overall = np.asarray(presence.mean(axis=0)).ravel()
    aspect_overall = aspects.mean().to_numpy()
    clusters = []
    for cluster in np.unique(labels):
        members = np.flatnonzero(labels == cluster)
        inside = np.asarray(presence[members].mean(axis=0)).ravel()
        lift = inside - overall
        candidates = np.flatnonzero(inside >= 0.08)
        top = candidates[np.argsort(-lift[candidates])][: params.top_terms]
        aspect_inside = aspects.iloc[members].mean().to_numpy()
        aspect_lift = aspect_inside - aspect_overall
        aspect_candidates = np.flatnonzero(aspect_inside >= 0.05)
        aspect_top = aspect_candidates[np.argsort(-aspect_lift[aspect_candidates])][:2]
        clusters.append(
            {
                "insight_id": f"{prefix}-{cluster}",
                "rows": int(len(members)),
                "share": round(len(members) / n, 4),
                "terms": [vocabulary[i] for i in top],
                "aspects": [
                    {"aspect": aspects.columns[i], "label_zh": detector.labels[aspects.columns[i]], "share_in_cluster": round(float(aspect_inside[i]), 3), "share_overall": round(float(aspect_overall[i]), 3)}
                    for i in aspect_top
                    if aspect_inside[i] > 0
                ],
                "quotes": _quotes(frame, members, similarity, cluster, params.quotes_per_cluster),
            }
        )
    clusters.sort(key=lambda item: -item["rows"])
    for number, cluster in enumerate(clusters, 1):
        cluster["insight_id"] = f"{prefix}-{number}"
    return clusters


def fill_sentiment(frame: pd.DataFrame, models: SentimentModels) -> pd.DataFrame:
    """Rated rows keep their rating-based label; the rest is labelled by the model of its language."""
    frame = frame.copy()
    frame["sentiment"] = frame["sentiment"].astype("object")
    missing = frame["sentiment"].isna()
    for language, group in frame[missing].groupby(frame.loc[missing, "language"], dropna=True):
        frame.loc[group.index, "sentiment"] = pd.Series(models.predict(group["text"].tolist(), language), index=group.index, dtype="object")
    frame["sentiment_source"] = np.where(frame["rating"].notna(), "rating", np.where(frame["sentiment"].notna(), "model", "none"))
    return frame


def prepare_consumers(frame: pd.DataFrame, params: InsightParams, kinds: tuple[str, ...] = CONSUMER_KINDS) -> tuple[pd.DataFrame, dict]:
    """Clean before sampling so repeated and unusable rows cannot take slots in the analysis."""
    raw = frame[frame["kind"].isin(kinds)]
    keys = raw["text"].fillna("").map(lambda text: " ".join(unicodedata.normalize("NFKC", text).casefold().split()))
    usable = raw.loc[keys.str.len() >= 15]
    signature = usable[["language", "rating"]].assign(text=keys.loc[usable.index])
    unique = usable.loc[~signature.duplicated()]
    consumers = unique.sample(n=params.max_docs, random_state=params.seed) if len(unique) > params.max_docs else unique
    return consumers, {
        "input_rows": len(raw),
        "excluded_short": len(raw) - len(usable),
        "excluded_duplicate": len(usable) - len(unique),
        "eligible_rows": len(unique),
        "sampled_out": len(unique) - len(consumers),
    }


def aspect_table(frame: pd.DataFrame, matrix: pd.DataFrame, detector: AspectDetector, negated: dict[str, int] | None = None) -> list[dict]:
    n = len(frame)
    rows = []
    for aspect_id in matrix.columns:
        mentions = int(matrix[aspect_id].sum())
        if mentions == 0:
            continue
        subset = frame[matrix[aspect_id]]
        counts = subset["sentiment"].value_counts()
        labelled = int(subset["sentiment"].isin(["pos", "neg", "neu"]).sum())
        negative = int(counts.get("neg", 0))
        row = {
            "aspect": aspect_id,
            "label_zh": detector.labels[aspect_id],
            "mentions": mentions,
            "share": round(mentions / n, 4),
            "neg": negative,
            "neu": int(counts.get("neu", 0)),
            "mixed": int(counts.get("mixed", 0)),
            "pos": int(counts.get("pos", 0)),
            "decisive_rows": labelled,
            "neg_share": round(negative / labelled, 4) if labelled else None,
        }
        if negated is not None:
            row["negated"] = int(negated.get(aspect_id, 0))
        rows.append(row)
    rows.sort(key=lambda row: -row["share"])
    return rows


def aspect_examples(frame: pd.DataFrame, matrix: pd.DataFrame, aspect: str, detector: AspectDetector) -> list[dict]:
    """Keep excerpts anchored around a lexicon hit, with both low and high rated voices when available."""
    hits = frame.loc[matrix[aspect]]
    examples = []
    for sentiment in ("neg", "pos", "neu", "mixed", None):
        group = hits[hits["sentiment"].isna() if sentiment is None else hits["sentiment"].eq(sentiment)]
        for _, row in group.head(2).iterrows():
            language = normalise_language(row["language"])
            pattern = detector.patterns[aspect].get(language) or detector.patterns[aspect].get("en")
            text = row["text"]
            negation = detector.negation.get(aspect, {}).get(language)
            excluded = [item.span() for item in negation.finditer(text)] if negation else []
            match = next((item for item in pattern.finditer(text)
                          if not any(lo <= item.start() and item.end() <= hi for lo, hi in excluded)), None)
            if match is None:
                continue
            start = max(0, match.start() - 64)
            end = min(len(text), max(start + 200, match.end() + 64))
            examples.append({
                "voice_id": row["voice_id"], "source": row["source"], "sentiment": sentiment,
                "rating": None if pd.isna(row["rating"]) else float(row["rating"]),
                "url": None if pd.isna(row.get("url")) else row["url"],
                "text": ("…" if start else "") + text[start:end] + ("…" if end < len(text) else ""),
            })
    return examples


def top_terms(frame: pd.DataFrame, limit: int = 20) -> list[dict]:
    counter: Counter = Counter()
    for text, language in zip(frame["text"], frame["language"]):
        counter.update(set(tokenize(text, language)))
    return [{"term": token, "docs": count} for token, count in counter.most_common(limit)]


def compute_insight(frame: pd.DataFrame, market: str, category: str, detector: AspectDetector, models: SentimentModels, params: InsightParams | None = None) -> dict:
    params = params or InsightParams()
    started = time.time()
    meta = MARKETS.get(market, {})
    total = len(frame)
    consumers, sample = prepare_consumers(frame, params)
    sellers = frame[frame["kind"] == "listing"]
    consumers = fill_sentiment(consumers, models)
    matrix, negated = detector.matrix_with_negated(consumers["text"], consumers["language"])

    sentiment_counts = consumers["sentiment"].value_counts()
    rated = consumers["sentiment"].isin(["pos", "neg", "neu"])
    dates = consumers["date"].dropna()
    negative = consumers[consumers["sentiment"] == "neg"]
    positive = consumers[consumers["sentiment"] == "pos"]
    pain = cluster_texts(negative, matrix, params.pain_clusters, params, f"{market}-{category}-pain", detector)
    praise = cluster_texts(positive, matrix, params.praise_clusters, params, f"{market}-{category}-sell", detector)

    aspects = aspect_table(consumers, matrix, detector, negated)
    for aspect in aspects:
        aspect["examples"] = aspect_examples(consumers, matrix, aspect["aspect"], detector)
    insight = {
        "version": INSIGHT_VERSION,
        "market": market,
        "market_name": meta.get("name", market),
        "category": category,
        "category_name": CATEGORY_NAMES.get(category, category),
        "language": meta.get("language"),
        "profile": "consumer_voice" if len(consumers) else "seller_language",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "params": asdict(params),
        "overview": {
            "rows_total": int(total),
            "rows_consumer": int(len(consumers)),
            "rows_listing": int(len(sellers)),
            "sample": sample,
            "aspect_coverage": int(matrix.any(axis=1).sum()),
            "analysis_sources": {str(k): int(v) for k, v in consumers["source"].value_counts().items()},
            "sentiment_sources": {str(k): int(v) for k, v in consumers["sentiment_source"].value_counts().items()},
            "sources": {str(k): int(v) for k, v in frame["source"].value_counts().items()},
            "sentiment": {label: int(sentiment_counts.get(label, 0)) for label in ("pos", "neu", "mixed", "neg")} | {"unlabelled": int(consumers["sentiment"].isna().sum())},
            "neg_share_of_rated": round(float((consumers.loc[rated, "sentiment"] == "neg").mean()), 4) if rated.any() else None,
            "labelled_by_model": int((consumers["sentiment_source"] == "model").sum()),
            "date_range": [dates.min(), dates.max()] if len(dates) else None,
        },
        "aspects": aspects,
        "pain_points": pain,
        "selling_points": praise,
        "seller_terms": top_terms(sellers) if len(sellers) else [],
        "limitations": limitations(market, consumers, sellers),
        "seconds": round(time.time() - started, 2),
    }
    evidence = {}
    for cluster in pain + praise:
        for quote in cluster["quotes"]:
            evidence[quote["voice_id"]] = {"text": quote["text"], "url": quote["url"], "rating": quote["rating"], "likes": quote["likes"]}
    insight["evidence"] = evidence
    return insight


def limitations(market: str, consumers: pd.DataFrame, sellers: pd.DataFrame) -> list[str]:
    notes = [
        "维度词典是 v1：命中表示评论提到了这个方面，不表示评价好坏。「温和不刺激」这类夸奖式否定不再计入提及，"
        "被排除的条数记在各维度行的 negated 字段里；词典只处理了常见短语，各语言命中宽度不同，提及数仍是近似。",
    ]
    if market == "GLOBAL":
        notes.append("TikTok 样本的受众遍布多国，不能当作某一个国家的消费者。")
    if market == "VN":
        notes.append("越南目前只有商品文案，没有消费者评论；下面的内容反映卖家怎么写，不反映消费者怎么想。")
    if len(consumers) and consumers["sentiment_source"].eq("model").any():
        notes.append("没有评分的文本由情感模型打标签，模型在 0.30 到 0.70 之间的判断记为混合。")
    if len(consumers) and consumers["sentiment_source"].eq("none").any():
        notes.append(f"有 {int(consumers['sentiment_source'].eq('none').sum())} 条文本的语言没有对应的情感模型，未打情感标签。")
    return notes


def share_of_voice(side: dict) -> dict:
    """Re-express each aspect's share as its part of all aspect mentions on that side (sums to 1).

    Needed when the two sides are different kinds of text. A Zhihu answer summary is long and touches many
    aspects at once, an Amazon review is short; raw mention rates would then say "Zhihu cares more about
    everything". Share of voice compares what each side talks about relative to its own total."""
    total = sum(row["mentions"] for row in side["aspects"]) or 1
    return {**side, "aspects": [{**row, "rate": row["share"], "share": round(row["mentions"] / total, 4)} for row in side["aspects"]]}


BASIS_LABELS = {"mention_rate": "提及率（提到该维度的文本占比）", "share_of_voice": "声量占比（该维度提及数占全部维度提及数的比例）"}


def mismatch(overseas: dict, domestic: dict, min_share: float = 0.03, high: float = 4 / 3, low: float = 3 / 4, basis: str = "mention_rate", low_sample: int = 5,
             names: tuple[str, str] = ("海外", "国内")) -> dict:
    """Align the two markets by how much each aspect is mentioned.

    `overseas` is the receiver side and `domestic` the sender side; `names` is how the method sentence should call them.

    Rule, chosen before looking at any result: take the aspects that reach `min_share` on at least one side,
    then compare mention shares with 1% smoothing. A ratio between `low` and `high` means both markets care;
    above `high` only the overseas market cares; below `low` only the home market cares.
    A rank-based version was tried first and misread an aspect talked about everywhere on both sides as
    "only overseas" merely because the home market's top five were taken by something else.

    basis="share_of_voice" compares share of voice instead of mention rate; use it when the two sides are
    different kinds of text (reviews against Zhihu answers). Entries whose domestic mentions are below
    `low_sample` are flagged, because one or two snippets can swing a small side."""
    if basis == "share_of_voice":
        overseas, domestic = share_of_voice(overseas), share_of_voice(domestic)
    smoothing = 0.01
    candidates = sorted({row["aspect"] for row in overseas["aspects"] + domestic["aspects"] if row["share"] >= min_share})
    overseas_by = {row["aspect"]: row for row in overseas["aspects"]}
    domestic_by = {row["aspect"]: row for row in domestic["aspects"]}

    def entry(aspect: str) -> dict:
        o, d = overseas_by.get(aspect), domestic_by.get(aspect)
        o_share, d_share = (o or {"share": 0.0})["share"], (d or {"share": 0.0})["share"]
        return {
            "aspect": aspect,
            "label_zh": (o or d)["label_zh"],
            "overseas_share": o_share,
            "domestic_share": d_share,
            "ratio": round((o_share + smoothing) / (d_share + smoothing), 2),
            "overseas_neg_share": o["neg_share"] if o else None,
            "domestic_neg_share": d["neg_share"] if d else None,
            "domestic_mentions": d["mentions"] if d else 0,
            "low_sample": (d["mentions"] if d else 0) < low_sample,
        }

    entries = [entry(aspect) for aspect in candidates]
    by_ratio = lambda pick: sorted((e for e in entries if pick(e["ratio"])), key=lambda e: -(e["overseas_share"] + e["domestic_share"]))  # noqa: E731
    gaps = [
        {**e, "gap": round(e["overseas_neg_share"] - e["domestic_neg_share"], 4)}
        for e in entries
        if e["overseas_neg_share"] is not None and e["domestic_neg_share"] is not None and overseas_by[e["aspect"]]["mentions"] >= 30 and domestic_by[e["aspect"]]["mentions"] >= 30
    ]
    gaps.sort(key=lambda row: -abs(row["gap"]))
    return {
        "overseas_market": overseas["market"],
        "domestic_market": domestic["market"],
        "basis": basis,
        "basis_label": BASIS_LABELS.get(basis, basis),
        "method": f"两侧至少有一方{'声量占比' if basis == 'share_of_voice' else '提及率'}不低于 {min_share:.0%} 的维度，按{'声量占比' if basis == 'share_of_voice' else '提及率'}之比判定：比值在 {low:.2f} 到 {high:.2f} 之间为双端都在意，更高为只有{names[0]}在意，更低为只有{names[1]}在意",
        "both_care": by_ratio(lambda r: low <= r <= high),
        "only_overseas": by_ratio(lambda r: r > high),
        "only_domestic": by_ratio(lambda r: r < low),
        "negative_share_gaps": gaps[:5],
    }
