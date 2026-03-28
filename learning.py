"""
Local learning loop for the content agent.

Builds a small strategy memory from historical runs and recent tweet engagement,
then feeds those lessons back into generation choices.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from intelligence import load_recent_results
from monitor import check_recent_tweets

LEARNING_DIR = Path(".cache")
LEARNING_PATH = LEARNING_DIR / "learning_state.json"


def _extract_twitter_payload(item: dict) -> dict:
    twitter = item.get("content", {}).get("twitter", {})
    return twitter if isinstance(twitter, dict) else {}


def _recent_twitter_texts(results: list[dict], limit: int = 8) -> list[str]:
    texts = []
    for item in results:
        twitter = _extract_twitter_payload(item)
        text = (twitter.get("text") or "").strip()
        if text:
            texts.append(text)
        for post in twitter.get("thread", []) or []:
            if isinstance(post, str) and post.strip():
                texts.append(post.strip())
        if len(texts) >= limit:
            break
    return texts[:limit]


def _source_mix_profile(item: dict) -> str:
    sources = item.get("sources", []) or []
    counts = {"independent": 0, "wire": 0, "mainstream": 0, "other": 0}
    for source in sources:
        category = source.get("category", "other")
        if category in counts:
            counts[category] += 1
        else:
            counts["other"] += 1

    independent = counts["independent"]
    wire = counts["wire"]
    mainstream = counts["mainstream"]

    if independent > 0 and wire > 0 and mainstream == 0:
        return "independent+wire"
    if independent > 0 and wire == 0 and mainstream == 0:
        return "independent-only"
    if wire > 0 and independent == 0 and mainstream == 0:
        return "wire-only"
    if mainstream > 0 and independent == 0 and wire == 0:
        return "mainstream-only"
    if independent > 0 and mainstream > 0 and wire == 0:
        return "independent+mainstream"
    if independent > 0 and wire > 0 and mainstream > 0:
        return "mixed-three-way"
    if independent > mainstream and independent >= wire:
        return "independent-leaning"
    if mainstream > independent and mainstream >= wire:
        return "mainstream-leaning"
    if wire > 0:
        return "wire-leaning"
    return "other"


def _bucket_metrics_from_results(results: list[dict]) -> dict:
    mode_counts = Counter()
    voice_counts = Counter()
    bucket_counts = Counter()
    source_mix_counts = Counter()

    for item in results:
        twitter = _extract_twitter_payload(item)
        if twitter.get("mode"):
            mode_counts[twitter["mode"]] += 1
        if twitter.get("voice"):
            voice_counts[twitter["voice"]] += 1
        bucket_counts[item.get("topic_bucket", "general")] += 1
        source_mix_counts[_source_mix_profile(item)] += 1

    return {
        "mode_counts": dict(mode_counts),
        "voice_counts": dict(voice_counts),
        "bucket_counts": dict(bucket_counts),
        "source_mix_counts": dict(source_mix_counts),
    }


def _build_engagement_map(results: list[dict], hot_tweets: list) -> dict:
    engagement_by_topic = defaultdict(list)
    for tweet in hot_tweets:
        engagement_by_topic[tweet.topic].append(tweet.engagement_score)

    mode_scores = defaultdict(list)
    voice_scores = defaultdict(list)
    bucket_scores = defaultdict(list)
    source_mix_scores = defaultdict(list)

    for item in results:
        topic = item.get("topic", "")
        scores = engagement_by_topic.get(topic, [])
        if not scores:
            continue
        avg = sum(scores) / len(scores)

        twitter = _extract_twitter_payload(item)
        mode_scores[twitter.get("mode", "unknown")].append(avg)
        voice_scores[twitter.get("voice", "unknown")].append(avg)
        bucket_scores[item.get("topic_bucket", "general")].append(avg)
        source_mix_scores[_source_mix_profile(item)].append(avg)

    def summarize(table: dict[str, list[float]]) -> dict[str, dict[str, float]]:
        summary = {}
        for key, values in table.items():
            if not values:
                continue
            summary[key] = {
                "average_score": round(sum(values) / len(values), 2),
                "samples": len(values),
            }
        return summary

    return {
        "mode_scores": summarize(mode_scores),
        "voice_scores": summarize(voice_scores),
        "bucket_scores": summarize(bucket_scores),
        "source_mix_scores": summarize(source_mix_scores),
    }


def _derive_lessons(strategy: dict) -> list[str]:
    lessons = []

    best_mode = max(
        (
            (name, data)
            for name, data in strategy.get("engagement", {}).get("mode_scores", {}).items()
            if name != "unknown" and data.get("samples", 0) > 0 and data.get("average_score", 0) > 0
        ),
        key=lambda item: item[1]["average_score"],
        default=None,
    )
    if best_mode:
        lessons.append(
            f"{best_mode[0]} posts are currently leading with an average engagement score of {best_mode[1]['average_score']}."
        )

    best_voice = max(
        (
            (name, data)
            for name, data in strategy.get("engagement", {}).get("voice_scores", {}).items()
            if name != "unknown" and data.get("samples", 0) > 0 and data.get("average_score", 0) > 0
        ),
        key=lambda item: item[1]["average_score"],
        default=None,
    )
    if best_voice:
        lessons.append(
            f"The {best_voice[0]} voice is performing best lately with an average score of {best_voice[1]['average_score']}."
        )

    top_bucket = max(
        (
            (name, data)
            for name, data in strategy.get("engagement", {}).get("bucket_scores", {}).items()
            if name != "unknown" and data.get("samples", 0) > 0 and data.get("average_score", 0) > 0
        ),
        key=lambda item: item[1]["average_score"],
        default=None,
    )
    if top_bucket:
        lessons.append(
            f"{top_bucket[0]} topics are drawing the strongest response right now."
        )

    best_source_mix = max(
        (
            (name, data)
            for name, data in strategy.get("engagement", {}).get("source_mix_scores", {}).items()
            if name != "other" and data.get("samples", 0) > 0 and data.get("average_score", 0) > 0
        ),
        key=lambda item: item[1]["average_score"],
        default=None,
    )
    if best_source_mix:
        lessons.append(
            f"{best_source_mix[0]} briefs are performing best lately with an average engagement score of {best_source_mix[1]['average_score']}."
        )

    fatigue_buckets = [
        bucket for bucket, count in strategy.get("counts", {}).get("bucket_counts", {}).items()
        if count >= 4
    ]
    if fatigue_buckets:
        lessons.append(
            f"Watch for repetition in these buckets: {', '.join(sorted(fatigue_buckets))}."
        )

    if not strategy.get("engagement", {}).get("mode_scores"):
        mode_counts = strategy.get("counts", {}).get("mode_counts", {})
        filtered_counts = {k: v for k, v in mode_counts.items() if k != "unknown"}
        if filtered_counts:
            leading_mode = max(filtered_counts.items(), key=lambda item: item[1])[0]
            lessons.append(
                f"Not enough engagement data yet, but the operation is currently leaning on {leading_mode} most often."
            )

    if not lessons:
        lessons.append("Not enough historical signal yet. Keep collecting approvals and engagement.")

    return lessons


def analyze_learning_state() -> dict:
    results = load_recent_results(limit=40)
    try:
        hot_tweets = check_recent_tweets(hours=72)
    except Exception:
        hot_tweets = []

    counts = _bucket_metrics_from_results(results)
    engagement = _build_engagement_map(results, hot_tweets)

    preferred_mode_order = sorted(
        engagement.get("mode_scores", {}).items(),
        key=lambda item: item[1]["average_score"],
        reverse=True,
    )
    preferred_voice_order = sorted(
        engagement.get("voice_scores", {}).items(),
        key=lambda item: item[1]["average_score"],
        reverse=True,
    )
    preferred_source_mix_order = sorted(
        engagement.get("source_mix_scores", {}).items(),
        key=lambda item: item[1]["average_score"],
        reverse=True,
    )

    strategy = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "engagement": engagement,
        "recent_texts": _recent_twitter_texts(results, limit=8),
        "preferences": {
            "mode_order": [name for name, _ in preferred_mode_order],
            "voice_order": [name for name, _ in preferred_voice_order],
            "source_mix_order": [name for name, _ in preferred_source_mix_order],
        },
    }
    strategy["lessons"] = _derive_lessons(strategy)
    return strategy


def save_learning_state(strategy: dict | None = None) -> dict:
    LEARNING_DIR.mkdir(parents=True, exist_ok=True)
    strategy = strategy or analyze_learning_state()
    with open(LEARNING_PATH, "w") as handle:
        json.dump(strategy, handle, indent=2)
    return strategy


def load_learning_state(refresh: bool = False) -> dict:
    if refresh or not LEARNING_PATH.exists():
        return save_learning_state()
    try:
        with open(LEARNING_PATH) as handle:
            return json.load(handle)
    except Exception:
        return save_learning_state()


def learning_guidance_for_generation() -> str:
    strategy = load_learning_state()
    lessons = strategy.get("lessons", [])
    preference_bits = []
    if strategy.get("preferences", {}).get("mode_order"):
        preference_bits.append(
            f"Preferred formats based on recent performance: {', '.join(strategy['preferences']['mode_order'])}."
        )
    if strategy.get("preferences", {}).get("voice_order"):
        preference_bits.append(
            f"Preferred voices based on recent performance: {', '.join(strategy['preferences']['voice_order'])}."
        )
    if strategy.get("preferences", {}).get("source_mix_order"):
        preference_bits.append(
            f"Preferred source mixes based on recent performance: {', '.join(strategy['preferences']['source_mix_order'])}."
        )
    recent_texts = strategy.get("recent_texts", [])[:5]
    repetition_bits = []
    if recent_texts:
        repetition_bits.append("Avoid repeating the openings, cadence, or sentence skeleton of these recent posts:")
        repetition_bits.extend(f"- {text[:140]}" for text in recent_texts)
    return "\n".join(["Recent learning:"] + [f"- {lesson}" for lesson in lessons + preference_bits] + repetition_bits)
