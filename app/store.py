"""Runtime state for the API: the voice table, the detectors, the models, and cached insights.

voice frames are read from build/voice.parquet with filters; the table is sorted by market and category,
so a request for one market and category only touches the row groups it needs.
Insights are computed on first request and cached as JSON under build/insights/.

The ends of the card come from two places:
  review markets   Store.side()            the voice table of that market (卖货: 日本、德国……)
  web markets      Store.receiver_side()    全网搜索 in the receiver's language (卖货: 越南；接单、迎客: 全部市场)
  the sender side  Store.sender_side()      Zhihu, for every scenario
"""
from __future__ import annotations

import json
import re
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from app.config import BUILD_DIR, CATALOG_PATH, DATASETS, INSIGHTS_DIR, MARKETS, MODELS_DIR, RULES_DIR, Settings, VOICE_PATH
from app.ids import safe_name
from app.insight import INSIGHT_VERSION, InsightParams, aspect_table, compute_insight, fill_sentiment, mismatch, prepare_consumers
from app.rule_engine import AspectDetector, ClaimRuleEngine, CultureRetriever, load_yaml
from app.scenario import Scenario, load_scenarios
from app.sentiment import SentimentModels
from app.zhihu import ZhihuClient
from app.zhihu_voice import SNAPSHOT_DIR, WEB_SNAPSHOT_DIR, WebVoice, ZhihuVoice

ZHIHU_SIDE_TTL = 6 * 3600  # same as the search cache; a fresher side would only re-read the same cache
UNAVAILABLE_TTL = 300  # a side that could not be built is tried again after this, not after six hours
DOMESTIC_SOURCES = {
    "amazon_cn": "中文亚马逊评论（国内代理口径）",
    "zhihu": "知乎站内讨论",
}
SIDE_INFO = ("status", "reason", "rows", "queries", "errors", "api_calls", "cached_calls", "snapshot_rows", "dropped", "excluded", "left_out", "relaxed", "local_rows", "passes")
NOTES_CAVEAT = "用语提示是经验提示，不是从数据里得出的结论；要不要改由人判断"


class NotBuilt(RuntimeError):
    """build/ is missing; run `python -m app.pipeline build` first."""


def _memo(cache: dict, key, collect, refresh: bool = False) -> dict:
    cached = cache.get(key)
    if cached and not refresh and time.time() - cached[0] < (ZHIHU_SIDE_TTL if cached[1].get("available") else UNAVAILABLE_TTL):
        return cached[1]
    side = collect()
    cache[key] = (time.time(), side)
    return side


class Store:
    def __init__(self, settings: Settings | None = None, params: InsightParams | None = None, scratch_dir: Path | None = None):
        """scratch_dir: where the snippet collectors keep their offline snapshots. None means build/; tests pass a temp dir."""
        self.settings = settings or Settings.from_env()
        self.params = params or InsightParams()
        self.scenarios: dict[str, Scenario] = load_scenarios()
        self.detector: AspectDetector = self.scenarios["ecommerce"].detector  # the review pipeline's lexicon: 卖货
        self._claim_engines: dict[str, ClaimRuleEngine] = {}
        self._note_engines: dict[str, ClaimRuleEngine] = {}
        self.claims = self.claims_for("ecommerce")
        self.culture = CultureRetriever(DATASETS["culturelens"], RULES_DIR / "culture_bridge.yaml")
        self.sentiment = SentimentModels()
        self.distribution_rules = self.scenarios["ecommerce"].channels  # the 卖货 channels, for /api/distribution
        self.loop = load_yaml(RULES_DIR / "business_loop.yaml")
        self._catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8")) if CATALOG_PATH.exists() else None
        self._sides: dict[tuple[str, str], dict] = {}
        self._zhihu_sides: dict = {}
        self._web_sides: dict = {}
        self._voices: dict[str, ZhihuVoice] = {}
        self._web_voices: dict[str, WebVoice] = {}
        self._scratch = Path(scratch_dir) if scratch_dir else None
        self._ja_loaded, self._ja_vocabulary = False, None
        self.hashtags_path = BUILD_DIR / "tiktok_hashtags.json"
        self.zhihu = ZhihuClient(self.settings)
        self.zhihu_voice = ZhihuVoice(self.zhihu, self.scenarios["ecommerce"], self.sentiment, snapshot_dir=self._snapshots(SNAPSHOT_DIR))

    @property
    def built(self) -> bool:
        return VOICE_PATH.exists() and self._catalog is not None

    @property
    def catalog(self) -> dict:
        if self._catalog is None:
            raise NotBuilt("voice table not built")
        return self._catalog

    # ---------- scenarios ----------
    def scenario(self, scenario_id: str) -> Scenario:
        try:
            return self.scenarios[scenario_id]
        except KeyError:
            raise ValueError(f"没有这个场景：{scenario_id}") from None

    def claims_for(self, scenario_id: str) -> ClaimRuleEngine:
        """The shared advertising-claim rules plus what the scenario adds."""
        if scenario_id not in self._claim_engines:
            self._claim_engines[scenario_id] = ClaimRuleEngine(RULES_DIR / "claims_rules.yaml", self.scenario(scenario_id).extra_claims)
        return self._claim_engines[scenario_id]

    def notes_for(self, scenario_id: str) -> ClaimRuleEngine:
        """The scenario's wording notes on the copy: sayings the receiver may not share. They are advice, not risks."""
        if scenario_id not in self._note_engines:
            self._note_engines[scenario_id] = ClaimRuleEngine(list(self.scenario(scenario_id).raw.get("copy_notes") or ()), caveat=NOTES_CAVEAT)
        return self._note_engines[scenario_id]

    def _snapshots(self, default: Path) -> Path:
        return self._scratch / default.parent.name / default.name if self._scratch else default

    def voice(self, scenario_id: str) -> ZhihuVoice:
        """The Zhihu end (sender side) of a scenario."""
        if scenario_id == "ecommerce":
            return self.zhihu_voice
        if scenario_id not in self._voices:
            self._voices[scenario_id] = ZhihuVoice(self.zhihu, self.scenario(scenario_id), self.sentiment, snapshot_dir=self._snapshots(SNAPSHOT_DIR))
        return self._voices[scenario_id]

    def web_voice(self, scenario_id: str) -> WebVoice:
        """The 全网搜索 end (receiver side) of a scenario."""
        if scenario_id not in self._web_voices:
            self._web_voices[scenario_id] = WebVoice(self.zhihu, self.scenario(scenario_id), snapshot_dir=self._snapshots(WEB_SNAPSHOT_DIR))
        return self._web_voices[scenario_id]

    # ---------- the voice table ----------
    def frame(self, market: str, category: str = "all") -> pd.DataFrame:
        if not VOICE_PATH.exists():
            raise NotBuilt("voice table not built")
        filters = [("market", "=", market)]
        if category != "all":
            filters.append(("category", "=", category))
        return pq.read_table(VOICE_PATH, filters=filters).to_pandas()

    def markets(self) -> list[dict]:
        rows = self.catalog["counts"]
        markets = sorted({row["market"] for row in rows})
        return [
            {"market": m, "rows": sum(r["rows"] for r in rows if r["market"] == m), "sources": sorted({r["source"] for r in rows if r["market"] == m})}
            for m in markets
        ]

    def categories(self, market: str | None = None) -> list[dict]:
        rows = [r for r in self.catalog["counts"] if market is None or r["market"] == market]
        totals: dict[str, int] = {}
        for row in rows:
            key = str(row["category"])
            totals[key] = totals.get(key, 0) + int(row["rows"])
        return sorted(({"category": k, "rows": v} for k, v in totals.items()), key=lambda item: -item["rows"])

    def side(self, market: str, category: str) -> dict:
        """Aspect table of one market and category (no clustering), memoised: used for mismatch and compare.

        Also carries what the compare page needs to state its own caveat: the star distribution (the
        balanced-sampling evidence), the time window if the corpus has dates, the source mix, and the
        negative example texts per aspect for the drill-down."""
        key = (market, category)
        if key not in self._sides:
            frame = self.frame(market, category)
            consumers, _ = prepare_consumers(frame, self.params, ("review", "comment", "snippet"))
            consumers = fill_sentiment(consumers, self.sentiment)
            matrix, negated = self.detector.matrix_with_negated(consumers["text"], consumers["language"])
            negative = consumers[consumers["sentiment"] == "neg"]
            # praise that names the aspect: what a "lead with X" line may cite, instead of a whole cluster whose first
            # quotes may be about something else (a beauty cluster mixes nail polish, tweezers and hair care)
            positive = consumers[(consumers["sentiment"] == "pos") & (consumers["rating"].isna() | (consumers["rating"] >= 4))]
            self._sides[key] = {
                "market": market,
                "source": "amazon_cn" if market == "CN" else "reviews",
                "rows": int(len(consumers)),
                "sources": {str(name): int(n) for name, n in frame["source"].value_counts().items()},
                "with_rating": int(consumers["rating"].notna().sum()),
                "neg_rows": int(len(negative)),
                "star_dist": self._star_dist(consumers),
                "date_range": self._date_range(consumers),
                "aspects": aspect_table(consumers, matrix, self.detector, negated),
                "examples": self._examples(consumers, matrix),
                "examples_neg": self._examples(negative, matrix.loc[negative.index]),
                "examples_pos": self._praise(positive, matrix.loc[positive.index]),
            }
        return self._sides[key]

    @staticmethod
    def _star_dist(frame: pd.DataFrame) -> dict | None:
        """How the ratings of this side are distributed. Under MARC's balanced sampling every star sits near
        20%: the very fact the page shows, which is why the absolute negative rates must not cross markets."""
        ratings = frame["rating"].dropna()
        if not len(ratings):
            return None
        counts = ratings.value_counts()
        total = int(len(ratings))
        return {"rated": total, "stars": {str(star): {"n": int(counts.get(float(star), 0)), "p": round(counts.get(float(star), 0) / total, 4)} for star in range(1, 6)}}

    @staticmethod
    def _date_range(frame: pd.DataFrame) -> list[str] | None:
        dates = frame["date"].dropna()
        return [str(dates.min()), str(dates.max())] if len(dates) else None

    @staticmethod
    def _examples(frame: pd.DataFrame, matrix: pd.DataFrame, per_aspect: int = 2) -> dict[str, list[dict]]:
        """Readable example texts for every aspect, so a mismatch cell can show the domestic side's own words."""
        lengths = frame["text"].str.len()
        readable = (lengths >= 30) & (lengths <= 200)
        result = {}
        for aspect in matrix.columns:
            hits = frame[matrix[aspect] & readable]
            result[aspect] = [
                {"evidence_id": row.voice_id, "excerpt": row.text[:160], "url": row.url if isinstance(row.url, str) else None,
                 "rating": None if pd.isna(row.rating) else float(row.rating), "source": str(row.source)}
                for row in hits.head(per_aspect).itertuples()
            ]
        return result

    @staticmethod
    def _praise(frame: pd.DataFrame, matrix: pd.DataFrame, per_aspect: int = 3) -> dict[str, list[dict]]:
        """Positive reviews that are about one aspect: five stars before four, reviews that name one or two aspects
        before those that name many (a review praising six things is weak support for any one), short before long.
        The first evaluation showed why: the first positive hit for 容量 was a review asking for a bigger bottle."""
        lengths = frame["text"].str.len()
        readable = (lengths >= 20) & (lengths <= 180)
        breadth = matrix.sum(axis=1)
        stars = frame["rating"].fillna(4)
        result = {}
        for aspect in matrix.columns:
            hits = frame[matrix[aspect] & readable]
            if hits.empty:
                result[aspect] = []
                continue
            order = pd.DataFrame({"stars": -stars.loc[hits.index], "breadth": breadth.loc[hits.index], "length": lengths.loc[hits.index]}).sort_values(["stars", "breadth", "length"])
            result[aspect] = [
                {"evidence_id": row.voice_id, "excerpt": row.text[:160], "url": row.url if isinstance(row.url, str) else None,
                 "rating": None if pd.isna(row.rating) else float(row.rating), "source": str(row.source)}
                for row in hits.loc[order.index[:per_aspect]].itertuples()
            ]
        return result

    # ---------- the two ends of the card ----------
    def sender_side(self, scenario_id: str, market: str | None, subject_id: str, refresh: bool = False) -> dict:
        """The Zhihu end of a scenario, memoised. 卖货's Zhihu queries do not depend on the market, so its key is the category alone."""
        scenario = self.scenario(scenario_id)
        key = subject_id if scenario_id == "ecommerce" else (market, subject_id)
        return _memo(self._zhihu_sides, (scenario_id, key), lambda: self.voice(scenario_id).side(key), refresh)

    def zhihu_side(self, category: str, refresh: bool = False) -> dict:
        """The Zhihu end of 卖货, memoised: the domestic end of the review-based card, and /api/zhihu/domestic."""
        return self.sender_side("ecommerce", None, category, refresh)

    def receiver_side(self, scenario_id: str, market: str, subject_id: str, refresh: bool = False) -> dict:
        """The receiver end: the market's review table, or, for a market without one, 全网搜索 (memoised)."""
        scenario = self.scenario(scenario_id)
        if not scenario.uses_web(market):
            return self.side(market, subject_id)
        return _memo(self._web_sides, (scenario_id, market, subject_id), lambda: self.web_voice(scenario_id).side((market, subject_id)), refresh)

    def domestic_side(self, category: str, source: str = "auto") -> tuple[dict, dict]:
        """The domestic end of the mismatch card, and a note saying where it came from and why.

        source: "auto" (Zhihu when it has enough usable content, else Chinese Amazon reviews),
                "zhihu" (same fallback, but the fallback is reported as a downgrade), "amazon_cn"."""
        source = (source or "auto").lower()
        note: dict = {"requested": source}
        if source in ("auto", "zhihu"):
            zhihu = self.zhihu_side(category)
            note["zhihu"] = {k: zhihu.get(k) for k in SIDE_INFO}
            if zhihu.get("available"):
                return zhihu, {**note, "source": "zhihu", "label": DOMESTIC_SOURCES["zhihu"], "status": zhihu["status"], "downgraded": zhihu["status"] != "live"}
            note["fallback_reason"] = zhihu.get("reason")
        side = self.side("CN", category)
        return side, {**note, "source": "amazon_cn", "label": DOMESTIC_SOURCES["amazon_cn"], "status": "local", "downgraded": source == "zhihu"}

    # ---------- insights and cards ----------
    @staticmethod
    def insight_path(market: str, category: str) -> Path:
        return INSIGHTS_DIR / f"{safe_name(market)}__{safe_name(category)}.json"

    def insight(self, market: str, category: str, refresh: bool = False, domestic: str | None = "auto") -> dict:
        """domestic: "auto" / "zhihu" / "amazon_cn" for the domestic end (CN is accepted as amazon_cn), another
        market code to compare two review markets, or None / "" for no mismatch card."""
        path = self.insight_path(market, category)
        data = None
        if not refresh and path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("version") == INSIGHT_VERSION and cached.get("params") == asdict(self.params):
                data = cached
        if data is None:
            data = compute_insight(self.frame(market, category), market, category, self.detector, self.sentiment, self.params)
            data.pop("evidence", None)  # evidence lives with the quotes; no need to duplicate it on disk
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write to a temp file and swap it in, so a concurrent reader never sees a half-written cache.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
                temp = Path(file.name)
                json.dump(data, file, ensure_ascii=False, indent=1)
            try:
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        data = json.loads(json.dumps(data))  # the cached file is shared between requests; never hand out the cached object
        if domestic and domestic.upper() != market.upper():
            try:
                data["mismatch"] = self.mismatch_card(data, category, domestic)
            except Exception as error:  # noqa: BLE001 - the comparison market is an add-on, not the main result
                data["mismatch"] = {"status": "unavailable", "reason": f"{type(error).__name__}: {error}"}
        return data

    def mismatch_card(self, insight: dict, category: str, domestic: str) -> dict:
        key = domestic.lower()
        if key == "cn":
            key = "amazon_cn"
        if key in ("auto", "zhihu", "amazon_cn"):
            side, note = self.domestic_side(category, key)
        elif domestic.upper() in MARKETS:
            side, note = self.side(domestic.upper(), category), {"source": "reviews", "label": f"{MARKETS[domestic.upper()]['name']}评论", "status": "local", "downgraded": False}
        else:
            raise ValueError(f"未知的对照来源：{domestic}")
        basis = "share_of_voice" if side.get("source") == "zhihu" else "mention_rate"
        card = mismatch(data_side(insight), side, self.params.mismatch_min_share, basis=basis)
        card["domestic_source"] = note
        card["domestic_rows"] = side.get("rows")
        attach_evidence(card, insight, side, self.detector)
        return card

    def web_card(self, scenario_id: str, market: str, subject_id: str) -> dict:
        """The card of a web market: the receiver side from 全网搜索 against the Zhihu side, both as share of voice.

        Both sides are snippets of different lengths, so mention rates would say the longer side cares more about
        everything. Nothing is compared unless both sides could be built; the reason names the side that could not."""
        scenario = self.scenario(scenario_id)
        receiver = self.receiver_side(scenario_id, market, subject_id)
        sender = self.sender_side(scenario_id, market, subject_id)
        base = {"overseas_market": market, "domestic_market": "CN"}
        for side, who in ((receiver, scenario.receiver_label(market)), (sender, scenario.sender_side_label)):
            if not side.get("available"):
                return {**base, "status": "unavailable", "reason": f"{who}一侧没有建起来：{side.get('reason')}",
                        "receiver_source": {k: receiver.get(k) for k in SIDE_INFO}, "domestic_source": {"source": "zhihu", **{k: sender.get(k) for k in SIDE_INFO}}}
        card = mismatch(receiver, sender, self.params.mismatch_min_share, basis="share_of_voice", names=(scenario.receiver_label(market), scenario.sender_side_label))
        card["status"] = "ok"
        card["receiver_source"] = {"source": "web", "label": "全网搜索", "scope": "全网" if receiver.get("relaxed") else ("本地站点" if scenario.local_hosts() else "全网"),
                                   "downgraded": receiver["status"] != "live" or bool(receiver.get("relaxed")), **{k: receiver.get(k) for k in SIDE_INFO}}
        card["domestic_source"] = {"source": "zhihu", "label": DOMESTIC_SOURCES["zhihu"], "requested": "auto", "downgraded": sender["status"] != "live",
                                   **{k: sender.get(k) for k in SIDE_INFO}}
        card["domestic_rows"] = sender["rows"]
        card["receiver_rows"] = receiver["rows"]
        attach_snippet_evidence(card, receiver, sender)
        return card

    def tiktok_hashtags(self) -> dict:
        if self.hashtags_path.exists():
            return json.loads(self.hashtags_path.read_text(encoding="utf-8"))
        return {"all": [], "beauty": [], "note": "build/tiktok_hashtags.json 不存在，运行 python -m app.pipeline build 生成"}

    def japanese_vocabulary(self) -> set[str] | None:
        """Every pair of adjacent kanji seen in a sample of the Japanese reviews: what written Japanese about
        products looks like. A kanji pair in a Japanese draft that never occurs here was not learned from
        Japanese text. Built once (a few seconds) and kept under build/models/ja_bigrams.txt; None without the
        voice table."""
        if not self._ja_loaded:
            self._ja_loaded = True
            path = MODELS_DIR / "ja_bigrams.txt"
            try:
                if path.exists():
                    self._ja_vocabulary = set(path.read_text(encoding="utf-8").split())
                else:
                    frame = self.frame("JP", "all").query("language == 'ja'").head(60_000)
                    text = "\n".join(frame["text"].astype(str))
                    self._ja_vocabulary = {match.group(1) for match in re.finditer(r"(?=([\u3400-\u9fff]{2}))", text)}
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("\n".join(sorted(self._ja_vocabulary)), encoding="utf-8")
            except (NotBuilt, OSError):
                self._ja_vocabulary = None
        return self._ja_vocabulary


def data_side(insight: dict) -> dict:
    """The overseas end of the card, read off an insight document."""
    return {"market": insight["market"], "source": "reviews", "rows": (insight.get("overview") or {}).get("rows_consumer"), "aspects": insight.get("aspects") or []}


MISMATCH_BUCKETS = ("both_care", "only_overseas", "only_domestic")


def _quote_for(cluster: dict, aspect: str, language: str | None, detector) -> dict:
    """The cluster quote that actually talks about `aspect`, so a cell never shows an off-topic example."""
    quotes = cluster.get("quotes") or [{}]
    if detector is not None:
        for quote in quotes:
            if aspect in detector.detect(quote.get("text"), language):
                return quote
    return quotes[0]


def attach_evidence(card: dict, insight: dict, domestic: dict, detector=None, per_side: int = 2) -> None:
    """Give every cell of the card its evidence on both ends: the overseas clusters that carry the aspect
    (with one representative quote each) and the domestic side's own example texts (Zhihu links or reviews)."""
    clusters = [("pain", c) for c in insight.get("pain_points") or []] + [("sell", c) for c in insight.get("selling_points") or []]
    examples = domestic.get("examples") or {}
    for bucket in MISMATCH_BUCKETS:
        for entry in card.get(bucket) or []:
            aspect = entry["aspect"]
            entry["cell_id"] = f"MM-{bucket}-{aspect}"
            carrying = [(kind, c) for kind, c in clusters if any(a["aspect"] == aspect for a in c.get("aspects", []))]
            carrying.sort(key=lambda item: -item[1]["rows"])
            entry["overseas_evidence"] = []
            for kind, c in carrying[:per_side]:
                quote = _quote_for(c, aspect, insight.get("language"), detector)
                entry["overseas_evidence"].append({"evidence_id": c["insight_id"], "kind": kind, "rows": c["rows"], "excerpt": quote.get("text", "")[:160], "voice_id": quote.get("voice_id")})
            entry["domestic_evidence"] = list(examples.get(aspect, []))[: per_side + 1]


def attach_snippet_evidence(card: dict, receiver: dict, sender: dict, per_side: int = 3) -> None:
    """The same for a card whose both ends are snippets: each cell shows what each side said about the aspect."""
    for bucket in MISMATCH_BUCKETS:
        for entry in card.get(bucket) or []:
            aspect = entry["aspect"]
            entry["cell_id"] = f"MM-{bucket}-{aspect}"
            entry["overseas_evidence"] = list((receiver.get("examples") or {}).get(aspect, []))[:per_side]
            entry["domestic_evidence"] = list((sender.get("examples") or {}).get(aspect, []))[:per_side]
