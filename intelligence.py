"""
Shared intelligence helpers for source scoring, topic buckets, fatigue tracking,
research cache keys, and postmortem summaries.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

LOG_DIR = Path("logs")
CACHE_DIR = Path(".cache/research")
SETTINGS_DIR = Path(".cache")
SOURCE_SETTINGS_PATH = SETTINGS_DIR / "source_settings.json"

HIGH_TRUST_DOMAINS = {
    "reuters.com", "apnews.com", "aljazeera.com", "foreignaffairs.com",
    "warontherocks.com", "un.org",
}
MID_TRUST_DOMAINS = {
    "responsiblestatecraft.org", "dropsitenews.com", "theintercept.com",
    "newarab.com", "mondoweiss.net", "972mag.com", "jacobin.com",
    "consortiumnews.com", "tyt.com", "politico.com", "axios.com", "economist.com",
    "middleeasteye.net", "electronicintifada.net", "democracynow.org",
    "scheerpost.com", "truthout.org", "declassifieduk.org", "thecradle.co",
    "thecanary.co", "tribunemag.co.uk", "grayzone.com", "thegrayzone.com",
}
LOW_TRUST_HINTS = {"yahoo.com", "msn.com", "aol.com"}
MAINSTREAM_DEPRIORITIZED_DOMAINS = {
    "bbc.com", "cnn.com", "msnbc.com", "abcnews.go.com", "cbsnews.com",
    "newsweek.com", "theguardian.com", "npr.org", "france24.com",
    "nytimes.com", "wsj.com", "ft.com", "bloomberg.com", "jpost.com",
    "timesofisrael.com", "haaretz.com", "realclearworld.com",
}
COMMENTARY_DEPRIORITIZED_DOMAINS = {
    "realclearworld.com", "commentary.org", "nationalreview.com",
    "spectator.co.uk", "telegraph.co.uk",
}
INDEPENDENT_PRIORITY_DOMAINS = {
    "responsiblestatecraft.org", "dropsitenews.com", "theintercept.com",
    "newarab.com", "mondoweiss.net", "972mag.com", "jacobin.com",
    "consortiumnews.com", "middleeasteye.net", "electronicintifada.net",
    "democracynow.org", "declassifieduk.org",
}
WIRE_SERVICE_DOMAINS = {"reuters.com", "apnews.com", "un.org"}
DEFAULT_SOURCE_PREFERENCE = "independent-first"
SOURCE_PREFERENCE_MODES = {"independent-first", "balanced", "wire-first"}

TOPIC_BUCKETS = {
    "conflict": ["war", "strike", "missile", "troops", "airstrike", "drone", "battle", "assault"],
    "diplomacy": ["summit", "treaty", "talks", "negotiation", "diplomacy", "ceasefire", "alliance"],
    "humanitarian": ["refugee", "humanitarian", "civilians", "casualties", "aid", "famine", "displaced"],
    "sanctions": ["sanctions", "tariff", "trade war", "embargo"],
    "elections": ["election", "vote", "prime minister", "president"],
    "defense": ["defence", "defense", "military", "arms", "weapon", "nato", "pentagon"],
}


def slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return cleaned or "topic"


def cache_key_for_topic(topic: str) -> str:
    return hashlib.sha1(topic.lower().encode("utf-8")).hexdigest()[:16]


def research_cache_path(topic: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{cache_key_for_topic(topic)}-{slugify(topic)[:40]}.json"


def extract_domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host.removeprefix("www.")


def score_source(url: str, source_name: str = "") -> dict[str, str | int]:
    domain = extract_domain(url)
    tier = "unknown"
    score = 55
    category = "unknown"

    if domain in INDEPENDENT_PRIORITY_DOMAINS:
        tier = "high"
        score = 94
        category = "independent"
    elif domain in WIRE_SERVICE_DOMAINS:
        tier = "high"
        score = 92
        category = "wire"
    elif domain in HIGH_TRUST_DOMAINS:
        tier = "high"
        score = 88
        category = "established"
    elif domain in MID_TRUST_DOMAINS:
        tier = "medium"
        score = 78
        category = "independent"
    elif domain in MAINSTREAM_DEPRIORITIZED_DOMAINS:
        tier = "medium"
        score = 60
        category = "mainstream"
    elif domain in COMMENTARY_DEPRIORITIZED_DOMAINS:
        tier = "low"
        score = 50
        category = "mainstream"
    elif any(hint in domain for hint in LOW_TRUST_HINTS):
        tier = "low"
        score = 45
        category = "aggregator"
    elif domain:
        tier = "medium"
        score = 68
        category = "unknown"

    return {
        "domain": domain or source_name.lower(),
        "tier": tier,
        "score": score,
        "category": category,
    }


def load_source_settings() -> dict[str, str]:
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    if not SOURCE_SETTINGS_PATH.exists():
        return {"mode": DEFAULT_SOURCE_PREFERENCE}
    try:
        with open(SOURCE_SETTINGS_PATH) as handle:
            payload = json.load(handle)
        mode = payload.get("mode", DEFAULT_SOURCE_PREFERENCE)
        if mode not in SOURCE_PREFERENCE_MODES:
            mode = DEFAULT_SOURCE_PREFERENCE
        return {"mode": mode}
    except Exception:
        return {"mode": DEFAULT_SOURCE_PREFERENCE}


def save_source_settings(mode: str) -> dict[str, str]:
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    normalized = mode if mode in SOURCE_PREFERENCE_MODES else DEFAULT_SOURCE_PREFERENCE
    payload = {"mode": normalized}
    with open(SOURCE_SETTINGS_PATH, "w") as handle:
        json.dump(payload, handle, indent=2)
    return payload


def get_source_preference_mode() -> str:
    return load_source_settings().get("mode", DEFAULT_SOURCE_PREFERENCE)


def source_sort_key(source: dict[str, str], mode: str | None = None) -> tuple[int, int, str]:
    mode = mode or get_source_preference_mode()
    category = source.get("category", "unknown")
    if mode == "wire-first":
        category_order = ["wire", "independent", "established", "unknown", "mainstream", "aggregator"]
    elif mode == "balanced":
        category_order = ["independent", "wire", "established", "unknown", "mainstream", "aggregator"]
    else:
        category_order = ["independent", "wire", "established", "unknown", "mainstream", "aggregator"]
    category_rank = {name: idx for idx, name in enumerate(category_order)}.get(category, 6)
    return (category_rank, -int(source.get("credibility_score", "0")), source.get("domain", ""))


def classify_topic_bucket(text: str) -> str:
    lowered = text.lower()
    counts = {
        bucket: sum(1 for keyword in keywords if keyword in lowered)
        for bucket, keywords in TOPIC_BUCKETS.items()
    }
    bucket, score = max(counts.items(), key=lambda item: item[1], default=("general", 0))
    return bucket if score > 0 else "general"


def load_recent_results(limit: int = 20) -> list[dict]:
    results = []
    for path in sorted(LOG_DIR.glob("results_*.json"), reverse=True)[:limit]:
        try:
            with open(path) as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                results.extend(payload.get("results", []))
            elif isinstance(payload, list):
                results.extend(payload)
        except Exception:
            continue
    return results


def topic_fatigue(topic: str, bucket: str = "") -> dict[str, object]:
    recent = load_recent_results(limit=20)
    lowered_topic = topic.lower()
    bucket = bucket or classify_topic_bucket(topic)

    same_topic = sum(1 for item in recent if lowered_topic in item.get("topic", "").lower())
    same_bucket = sum(1 for item in recent if item.get("topic_bucket") == bucket)

    level = "fresh"
    if same_topic >= 2 or same_bucket >= 6:
        level = "high"
    elif same_topic >= 1 or same_bucket >= 3:
        level = "warm"

    return {
        "level": level,
        "same_topic_recent": same_topic,
        "same_bucket_recent": same_bucket,
        "bucket": bucket,
    }


def build_postmortem(results: list[dict]) -> dict:
    topics = [item.get("topic", "") for item in results]
    buckets = [item.get("topic_bucket", "general") for item in results]
    twitter_modes = []
    voices = []

    for item in results:
        twitter = item.get("content", {}).get("twitter", {})
        if isinstance(twitter, dict):
            if twitter.get("mode"):
                twitter_modes.append(twitter["mode"])
            if twitter.get("voice"):
                voices.append(twitter["voice"])

    mode_counts = Counter(twitter_modes)
    bucket_counts = Counter(buckets)
    voice_counts = Counter(voices)

    summary = []
    if mode_counts:
        summary.append(f"mix: {', '.join(f'{k}={v}' for k, v in mode_counts.items())}")
    if bucket_counts:
        summary.append(f"buckets: {', '.join(f'{k}={v}' for k, v in bucket_counts.items())}")
    if voice_counts:
        summary.append(f"voices: {', '.join(f'{k}={v}' for k, v in voice_counts.items())}")

    overused_bucket = next((bucket for bucket, count in bucket_counts.items() if count >= 3), "")

    return {
        "summary": " | ".join(summary) if summary else "No content generated.",
        "topics": topics,
        "top_bucket": bucket_counts.most_common(1)[0][0] if bucket_counts else "general",
        "overused_bucket": overused_bucket,
        "mode_counts": dict(mode_counts),
        "voice_counts": dict(voice_counts),
    }
