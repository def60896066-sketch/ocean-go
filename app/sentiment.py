"""Stage 2a, the model half: per-language sentiment classifiers trained on review stars.

Why this is useful: Amazon reviews carry a star rating, but TikTok comments and Zhihu snippets do not.
The rated reviews are the supervision; the resulting models label the unrated text.

Design note: a three-way neg / neu / pos model was tried first and the neutral class scored F1 0.37 on
Japanese, because a three-star review usually has no single sentiment. So the model is binary
(negative = 1-2 stars, positive = 4-5 stars) and predictions inside a confidence band are reported
as "mixed" instead of being forced to one side.

The band is 0.30-0.70, chosen with scripts/calibrate_band.py on the Japanese model before looking at any
downstream result. Rule: take the narrowest band that puts at least a quarter of real three-star reviews
into "mixed". Measured on the Japanese test split (4,000 rated + 1,000 three-star rows):

    band        decisive rows   accuracy on those   three-star in band
    0.40-0.60        94.4%              0.930              13.0%
    0.35-0.65        91.3%              0.940              20.1%
    0.30-0.70        88.3%              0.948              28.1%   <- chosen
    0.25-0.75        84.9%              0.954              35.6%
    0.20-0.80        80.0%              0.963              43.5%

The model is confident on text it should be unsure about: even a very wide band catches less than half of
the three-star reviews. Treat "mixed" as a lower bound on neutrality, and remember the model only labels
text without a star rating; rated reviews keep their rating-based label.

Input : build/voice.parquet rows from MARC that have a star rating, grouped by language
Process: char n-gram TF-IDF (char_wb 2-4) + logistic regression, one model per language,
         trained on MARC's train split and scored on its untouched test split
Output: build/models/sentiment_<lang>.joblib and build/models/sentiment_metrics.json

Run: python -m app.sentiment                              (trains every language)
     python -m app.sentiment --languages ja --rows 5000   (quick try)
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.pipeline import Pipeline

from app.config import MODELS_DIR, VOICE_PATH

LABELS = ["neg", "pos"]  # order matters: index 1 is the positive class
MIXED = "mixed"
POS_THRESHOLD = 0.7
NEG_THRESHOLD = 0.3
LANGUAGES = ("en", "zh", "ja", "de", "fr", "es")
METRICS_PATH = MODELS_DIR / "sentiment_metrics.json"


def make_pipeline(max_features: int = 100_000, c: float = 6.0) -> Pipeline:
    """char_wb n-grams need no tokenizer, which is why one design works for Japanese, German and Vietnamese alike."""
    return Pipeline(
        [
            ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), max_features=max_features, min_df=2, sublinear_tf=True, lowercase=True)),
            ("clf", LogisticRegression(C=c, max_iter=1000)),
        ]
    )


def _load(frame_language: str) -> pd.DataFrame:
    table = pq.read_table(
        VOICE_PATH,
        columns=["source", "language", "split", "sentiment", "text"],
        filters=[("source", "=", "amazon"), ("language", "=", frame_language), ("split", "in", ["train", "test"])],
    )
    frame = table.to_pandas()
    return frame[frame["text"].notna()]


def label_from_probability(p_positive, pos_threshold: float = POS_THRESHOLD, neg_threshold: float = NEG_THRESHOLD) -> list[str | None]:
    labels = []
    for value in np.atleast_1d(p_positive):
        if np.isnan(value):
            labels.append(None)
        elif value >= pos_threshold:
            labels.append("pos")
        elif value <= neg_threshold:
            labels.append("neg")
        else:
            labels.append(MIXED)
    return labels


def train_language(language: str, rows: int, max_chars: int, seed: int) -> tuple[Pipeline, dict]:
    frame = _load(language)
    rated = frame[frame["sentiment"].isin(LABELS)]
    train = rated[rated["split"] == "train"]
    if len(train) > rows:
        train = train.sample(n=rows, random_state=seed)
    test = rated[rated["split"] == "test"]
    neutral = frame[(frame["split"] == "test") & (frame["sentiment"] == "neu")]
    if len(neutral) > 2000:
        neutral = neutral.sample(n=2000, random_state=seed)

    pipeline = make_pipeline()
    pipeline.fit(train["text"].str.slice(0, max_chars), train["sentiment"])

    test_probability = pipeline.predict_proba(test["text"].str.slice(0, max_chars))[:, 1]
    predicted = label_from_probability(test_probability)
    decisive = np.array([label is not None and label != MIXED for label in predicted])
    report = classification_report(test["sentiment"].to_numpy()[decisive], np.array(predicted)[decisive], labels=LABELS, output_dict=True, zero_division=0)
    neutral_probability = pipeline.predict_proba(neutral["text"].str.slice(0, max_chars))[:, 1]
    neutral_labels = label_from_probability(neutral_probability)
    metrics = {
        "accuracy_on_decisive": round(float(accuracy_score(test["sentiment"].to_numpy()[decisive], np.array(predicted)[decisive])), 4),
        "macro_f1_on_decisive": round(float(f1_score(test["sentiment"].to_numpy()[decisive], np.array(predicted)[decisive], labels=LABELS, average="macro")), 4),
        "f1_on_decisive": {label: round(float(report[label]["f1-score"]), 4) for label in LABELS},
        "decisive_share": round(float(decisive.mean()), 4),
        "three_star_landing_in_mixed_band": round(float(np.mean(np.array(neutral_labels) == MIXED)), 4),
        "three_star_landing_positive": round(float(np.mean(np.array(neutral_labels) == "pos")), 4),
        "three_star_landing_negative": round(float(np.mean(np.array(neutral_labels) == "neg")), 4),
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "three_star_rows": int(len(neutral)),
        "max_chars": max_chars,
        "band": [NEG_THRESHOLD, POS_THRESHOLD],
    }
    return pipeline, metrics


def train(languages=LANGUAGES, rows: int = 40_000, max_chars: int = 300, seed: int = 0) -> dict:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    all_metrics = json.loads(METRICS_PATH.read_text(encoding="utf-8")) if METRICS_PATH.exists() else {"models": {}}
    all_metrics["design"] = "binary neg/pos with a mixed band; see module docstring"
    for language in languages:
        started = time.time()
        pipeline, metrics = train_language(language, rows, max_chars, seed)
        joblib.dump(pipeline, MODELS_DIR / f"sentiment_{language}.joblib")
        metrics["trained_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        metrics["seconds"] = round(time.time() - started, 1)
        all_metrics["models"][language] = metrics
        METRICS_PATH.write_text(json.dumps(all_metrics, ensure_ascii=False, indent=1), encoding="utf-8")
        print(
            f"{language}: decisive accuracy {metrics['accuracy_on_decisive']:.3f} on {metrics['decisive_share']:.0%} of test rows, "
            f"three-star reviews in mixed band {metrics['three_star_landing_in_mixed_band']:.0%}, {metrics['train_rows']:,} train rows, {metrics['seconds']}s"
        )
    return all_metrics


class SentimentModels:
    """Loads models lazily, one language at a time. Where no model exists, predict() returns None."""

    def __init__(self, models_dir: Path = MODELS_DIR):
        self.models_dir = models_dir
        self._pipelines: dict[str, Pipeline | None] = {}
        self.errors: dict[str, str] = {}
        self.metrics = json.loads(METRICS_PATH.read_text(encoding="utf-8")) if METRICS_PATH.exists() else {"models": {}}

    def languages(self) -> list[str]:
        return sorted(self.metrics.get("models", {}))

    def _pipeline(self, language: str | None) -> Pipeline | None:
        if not language or language not in self.languages() or language in self.errors:
            return None
        if language not in self._pipelines:
            self._pipelines[language] = joblib.load(self.models_dir / f"sentiment_{language}.joblib")
        return self._pipelines[language]

    def probability_positive(self, texts, language: str | None, max_chars: int = 300) -> np.ndarray:
        series = pd.Series(list(texts), dtype="object").fillna("").astype(str).str.slice(0, max_chars)
        try:
            pipeline = self._pipeline(language)
            if pipeline is None or series.empty:
                return np.full(len(series), np.nan)
            return pipeline.predict_proba(series)[:, 1]
        except Exception as error:  # noqa: BLE001 - e.g. a model pickled by another scikit-learn version
            # Leave the text unlabelled instead of failing the whole request; /api/health reports the error.
            self.errors[language] = f"{type(error).__name__}: {str(error)[:160]}"
            self._pipelines[language] = None
            return np.full(len(series), np.nan)

    def predict(self, texts, language: str | None, max_chars: int = 300) -> list[str | None]:
        return label_from_probability(self.probability_positive(texts, language, max_chars))


def main() -> int:
    parser = argparse.ArgumentParser(description="Train the per-language sentiment models.")
    parser.add_argument("--languages", nargs="*", default=list(LANGUAGES))
    parser.add_argument("--rows", type=int, default=40_000, help="training rows per language")
    parser.add_argument("--max-chars", type=int, default=300, help="truncate each text to this many characters")
    args = parser.parse_args()
    train(args.languages, args.rows, args.max_chars)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
