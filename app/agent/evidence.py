"""The evidence ledger: every fact the agent may state has an id here, and every citation must resolve.

Kinds and id shapes (all stable across runs, so a cached report still points at the same things):
    cluster   JP-beauty-pain-1, JP-beauty-sell-2     pain or selling-point clusters from the reviews
    praise    JP-beauty-praise-texture_feel          four- or five-star reviews that name one aspect (since 2026-12-01)
    quote     marc:ja_0996280                         a single review behind a cluster
    cell      MM-only_overseas-texture_feel           one cell of the mismatch card
    zhihu     ZH-1903044959663284716                  a Zhihu answer, article or answer summary
    web       WEB-<hash>                              a 全网搜索 result
    inquiry   INQ-certification                       an aspect the buyer asked about in the inquiry
    rule      RULE-absolute_claim                     a claim-risk rule hit
    note      NOTE-mainland_platform                  a wording note (advice for the receiver's ears, not a risk)
    norm      JPN__etiquette__002__008                a CultureLens norm (real norm field only)
    platform  PF-amazon_listing                       a distribution rule entry
    step      STEP-market_signals                     what a step returned, or why it was skipped or degraded

Numbers are evidence too: register_number() keeps every figure a tool produced, so a generated text can be
checked for percentages that do not come from any tool.
"""
from __future__ import annotations

import re

from app.ids import web_id  # noqa: F401 - re-exported: tools.py and the composer import it from here

CITATION = re.compile(r"\[([A-Za-z0-9_:\-]+(?:\s*[,，、]\s*[A-Za-z0-9_:\-]+)*)\]")
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def split_citation(group: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,，、]", group) if part.strip()]


def citations_in(text: str) -> list[str]:
    found = []
    for group in CITATION.findall(text or ""):
        found.extend(split_citation(group))
    return found


class EvidenceLedger:
    def __init__(self):
        self.items: dict[str, dict] = {}
        self.numbers: set[str] = set()

    def add(self, evidence_id: str, kind: str, title: str, text: str = "", url: str | None = None, source: str = "", **meta) -> str:
        evidence_id = str(evidence_id)
        if evidence_id not in self.items:
            self.items[evidence_id] = {"id": evidence_id, "kind": kind, "title": str(title or "")[:120], "text": str(text or "")[:400],
                                       "url": url, "source": source, **meta}
        return evidence_id

    def __contains__(self, evidence_id: str) -> bool:
        return evidence_id in self.items

    def __len__(self) -> int:
        return len(self.items)

    def register_number(self, value) -> None:
        """Remember a figure a tool produced. Shares (0-1) are stored as the percentages a writer would print."""
        if value is None:
            return
        try:
            number = float(value)
        except (TypeError, ValueError):
            return
        candidates = [number * 100] if 0 <= number <= 1 else [number]
        for candidate in candidates:
            for digits in (0, 1):
                self.numbers.add(f"{round(candidate, digits):.{digits}f}")

    def unknown_percentages(self, text: str) -> list[str]:
        """Percentages in `text` that no tool produced (both 0 and 1 decimal roundings are accepted)."""
        unknown = []
        for raw in PERCENT.findall(text or ""):
            number = float(raw)
            if f"{number:.0f}" not in self.numbers and f"{number:.1f}" not in self.numbers:
                unknown.append(raw + "%")
        return unknown

    def compact(self, limit: int = 120, text_chars: int = 140) -> list[dict]:
        """What a model sees: id, kind, title and a short text."""
        return [{"id": item["id"], "kind": item["kind"], "title": item["title"], "text": item["text"][:text_chars]} for item in list(self.items.values())[:limit]]

    def as_list(self) -> list[dict]:
        return list(self.items.values())
