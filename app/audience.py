"""Narrow category feedback to a named product type, with traceable examples."""
from __future__ import annotations

import re
from numbers import Real
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.evidence import EvidenceLedger
    from app.scenario import Scenario


def focus_for(scenario: Scenario, task: dict, market: str, category: str) -> dict | None:
    """Use the description of the product when it exists, then the task text."""
    text = task.get("product_text") or task.get("task") or ""
    return next((focus for focus in scenario.raw.get("audience_focus", [])
                 if focus["market"] == market and focus["category"] == category
                 and re.search(focus["product"], text, re.IGNORECASE)
                 and not re.search(focus["product_exclude"], text, re.IGNORECASE)), None)


def scoped_audience(frame, detector, focus: dict, ledger: EvidenceLedger) -> dict:
    """Collect on-topic review sentences and count distinct reviews per aspect."""
    corpus = frame[frame["kind"].eq("review") & frame["language"].eq(focus["language"]) & frame["source"].eq(focus["source"])]
    corpus = corpus.dropna(subset=["text"]).drop_duplicates(subset=["text"])
    product = re.compile(focus["match"], re.IGNORECASE)
    exclude = re.compile(focus["exclude"], re.IGNORECASE)
    matched = 0
    examples = {item["aspect"]: [] for item in focus["aspects"]}
    extra_words = {item["aspect"]: item.get("keywords", []) for item in focus["aspects"]}
    selected = corpus[corpus["text"].str.contains(product, na=False)]
    for row in selected.itertuples():
        if exclude.search(row.text):
            continue
        # Count the aspect where the product is named, rather than elsewhere in a long review.
        sentences = [sentence.strip() for sentence in re.split(r"[。！？\n]|(?<=[.!?])\s+", row.text)
                     if product.search(sentence)]
        if not sentences:
            continue
        matched += 1
        hits = {}
        for sentence in sentences:
            product_positions = [match.start() for match in product.finditer(sentence)]
            matches = detector.matches(sentence, focus["language"])
            for aspect, words in extra_words.items():
                terms = set(matches.get(aspect, [])) | set(words)
                distance = min((abs(start - hit.start()) for term in terms for hit in re.finditer(re.escape(term), sentence)
                                for start in product_positions), default=1000)
                if distance <= 64 and (aspect not in hits or distance < hits[aspect][0]):
                    hits[aspect] = distance, sentence
        for aspect, (distance, sentence) in hits.items():
            examples[aspect].append((distance, sentence, row))

    source_label = focus["source_label"]
    insights = []
    for item in focus["aspects"]:
        aspect = item["aspect"]
        entries = examples[aspect]
        if not entries:
            continue
        _, quote, row = min(entries, key=lambda hit: (not 18 <= len(hit[1]) <= 130, hit[0], abs(len(hit[1]) - 55), hit[2].voice_id))
        voice_id = str(row.voice_id)
        quote = quote if len(quote) <= 180 else quote[:179] + "…"
        evidence_id = f"AUD-{focus['id']}-{aspect}"
        url = row.url if isinstance(row.url, str) else None
        ledger.add(evidence_id, "audience", f"{focus['label']}评论 · {item['label']}", quote, url, source_label,
                   voice_id=voice_id, rows=len(entries), scope=focus["label"], aspect=aspect)
        ratings = [rating for _, _, hit in entries if isinstance(rating := getattr(hit, "rating", None), Real)]
        insights.append({"aspect": aspect, "label": item["label"], "action": item["action"], "question": item["question"],
                         "id": evidence_id, "evidence_id": evidence_id, "voice_id": voice_id,
                         "mentions": len(entries),
                         "low_star_reviews": sum(rating in (1, 2) for rating in ratings),
                         "rated_reviews": sum(rating in (1, 2, 3, 4, 5) for rating in ratings),
                         "quote": quote, "url": url})

    return {"label": focus["label"], "source_label": source_label,
            "scanned": len(corpus), "matched": matched, "insights": insights,
            "method": "在历史评论里筛选商品类型，并统计附近出现的讨论维度。按去重后的评论计数，未按商品编号归组。"}
