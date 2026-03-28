"""
Live dashboard and local studio for the content agent.

Usage:
  ./venv/bin/python dashboard.py
  ./venv/bin/python dashboard.py --port 8080
"""

from __future__ import annotations

import json
import sys
import threading
import uuid
import copy
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from agent import _publish  # noqa: F401
from generator import generate_all_content
from intelligence import (
    build_postmortem,
    get_source_preference_mode,
    load_recent_results,
    save_source_settings,
)
from learning import load_learning_state, save_learning_state
from monitor import check_recent_tweets, recommend_followup_styles
from researcher import research_topic
from trends import Trend, get_top_trends

LOG_DIR = Path("logs")
REFRESH_MS = 30000
STUDIO_SESSIONS: dict[str, dict] = {}
STUDIO_LOCK = threading.Lock()


def _load_recent_runs(limit: int = 20) -> list[dict]:
    runs = []
    for path in sorted(LOG_DIR.glob("results_*.json"), reverse=True)[:limit]:
        try:
            with open(path) as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                items = payload.get("results", [])
                postmortem = payload.get("postmortem", {})
            else:
                items = payload
                postmortem = build_postmortem(items)
            runs.append({
                "file": path.name,
                "created_at": path.stem.replace("results_", ""),
                "items": items,
                "postmortem": postmortem,
            })
        except Exception:
            continue
    return runs


def _serialize_tweets() -> list[dict]:
    tweets = []
    for tweet in check_recent_tweets(hours=48):
        record = asdict(tweet)
        record["heat_level"] = tweet.heat_level
        record["recommended_styles"] = recommend_followup_styles(tweet)
        tweets.append(record)
    return tweets


def _summarize_runs(runs: list[dict]) -> dict:
    items = [item for run in runs for item in run["items"]]
    approved = sum(1 for item in items if item.get("approved"))
    posted = sum(
        1
        for item in items
        for outcome in item.get("platforms", {}).values()
        if outcome.get("success")
    )
    threads = sum(
        1
        for item in items
        if isinstance(item.get("content", {}).get("twitter"), dict)
        and item["content"]["twitter"].get("mode") == "thread"
    )
    source_link_posts = sum(
        1
        for item in items
        if isinstance(item.get("content", {}).get("twitter"), dict)
        and item["content"]["twitter"].get("mode") == "source_link"
    )

    results = load_recent_results(limit=30)
    bucket_counts = {}
    mode_counts = {}
    voice_counts = {}
    source_category_counts = {}
    fatigue_warnings = []

    for item in results:
        bucket = item.get("topic_bucket", "general")
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1

        twitter = item.get("content", {}).get("twitter", {})
        if isinstance(twitter, dict):
            mode = twitter.get("mode", "unknown")
            voice = twitter.get("voice", "unknown")
            mode_counts[mode] = mode_counts.get(mode, 0) + 1
            voice_counts[voice] = voice_counts.get(voice, 0) + 1

        fatigue = item.get("fatigue", {})
        if fatigue.get("level") == "high":
            fatigue_warnings.append({
                "topic": item.get("topic", ""),
                "bucket": fatigue.get("bucket", ""),
                "same_bucket_recent": fatigue.get("same_bucket_recent", 0),
            })
        for source in item.get("sources", []):
            category = source.get("category", "unknown")
            source_category_counts[category] = source_category_counts.get(category, 0) + 1

    return {
        "total_runs": len(runs),
        "topics_processed": len(items),
        "approved": approved,
        "posted": posted,
        "threads": threads,
        "source_link_posts": source_link_posts,
        "bucket_counts": bucket_counts,
        "mode_counts": mode_counts,
        "voice_counts": voice_counts,
        "source_category_counts": source_category_counts,
        "fatigue_warnings": fatigue_warnings[:5],
        "last_updated": datetime.now().isoformat(timespec="seconds"),
    }


def _serialize_trends(limit: int = 8) -> list[dict]:
    trends = get_top_trends(n=limit)
    return [asdict(trend) for trend in trends]


def _build_payload() -> dict:
    runs = _load_recent_runs()
    return {
        "summary": _summarize_runs(runs),
        "runs": runs[:10],
        "tweets": _serialize_tweets(),
        "learning": load_learning_state(),
        "source_settings": {"mode": get_source_preference_mode()},
        "studio_queue": _serialize_studio_queue(),
    }


def _parse_preview_request(body: dict) -> Trend:
    return Trend(
        title=body.get("title", ""),
        source=body.get("source", "studio"),
        score=float(body.get("score", 1.0)),
        description=body.get("description", ""),
        url=body.get("url", ""),
        keywords=body.get("keywords", []),
        published=body.get("published", ""),
        image_url=body.get("image_url", ""),
    )


def _serialize_session(session: dict) -> dict:
    return {
        "id": session["id"],
        "trend": asdict(session["trend"]),
        "brief": asdict(session["brief"]),
        "content": session["content"],
        "advisory": _build_session_advisory(session),
        "comparison": _build_session_comparison(session),
        "status": session["status"],
        "created_at": session["created_at"],
        "updated_at": session["updated_at"],
        "last_action": session.get("last_action", ""),
    }


def _serialize_studio_queue() -> list[dict]:
    with STUDIO_LOCK:
        sessions = sorted(
            STUDIO_SESSIONS.values(),
            key=lambda item: item["created_at"],
            reverse=True,
        )
        return [
            {
                "id": session["id"],
                "title": session["trend"].title,
                "status": session["status"],
                "mode": session["content"].get("twitter", {}).get("mode", "single"),
                "voice": session["content"].get("twitter", {}).get("voice", "analyst"),
                "recommended_action": _build_session_advisory(session)["recommended_action"],
                "updated_at": session["updated_at"],
            }
            for session in sessions
        ]


def _create_studio_session(trend: Trend) -> dict:
    brief = research_topic(trend)
    content = generate_all_content(trend, brief)
    session = {
        "id": uuid.uuid4().hex[:12],
        "trend": trend,
        "brief": brief,
        "content": content,
        "status": "draft",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "last_action": "generated",
        "history": [],
    }
    with STUDIO_LOCK:
        STUDIO_SESSIONS[session["id"]] = session
    return session


def _get_session(session_id: str) -> dict:
    with STUDIO_LOCK:
        session = STUDIO_SESSIONS.get(session_id)
    if not session:
        raise KeyError(f"Unknown session: {session_id}")
    return session


def _touch_session(session: dict, action: str) -> None:
    session["updated_at"] = datetime.now().isoformat(timespec="seconds")
    session["last_action"] = action


def _capture_variant(session: dict, label: str) -> None:
    twitter = session.get("content", {}).get("twitter", {})
    if not isinstance(twitter, dict):
        return
    history = session.setdefault("history", [])
    history.append({
        "label": label,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "twitter": copy.deepcopy(twitter),
    })
    session["history"] = history[-4:]


def _build_session_comparison(session: dict) -> dict:
    history = session.get("history", [])
    if not history:
        return {}
    previous = history[-1]
    current = session.get("content", {}).get("twitter", {})
    if not isinstance(current, dict):
        return {}
    prev_twitter = previous.get("twitter", {})
    if not isinstance(prev_twitter, dict):
        return {}
    current_parts = current.get("thread") if current.get("mode") == "thread" else [current.get("text", "")]
    previous_parts = prev_twitter.get("thread") if prev_twitter.get("mode") == "thread" else [prev_twitter.get("text", "")]
    return {
        "label": previous.get("label", "previous"),
        "captured_at": previous.get("captured_at", ""),
        "previous_mode": prev_twitter.get("mode", ""),
        "current_mode": current.get("mode", ""),
        "previous_preview": [part for part in previous_parts[:2] if part],
        "current_preview": [part for part in current_parts[:2] if part],
    }


def _build_session_advisory(session: dict) -> dict:
    brief = session["brief"]
    twitter = session["content"].get("twitter", {})
    learning = load_learning_state()
    preferred_modes = learning.get("preferences", {}).get("mode_order", [])
    preferred_voices = learning.get("preferences", {}).get("voice_order", [])
    sources = brief.source_details or []
    high_trust = sum(1 for source in sources if source.get("credibility_tier") == "high")
    avg_score = 0
    if sources:
        avg_score = round(
            sum(int(source.get("credibility_score", "0")) for source in sources[:3]) / min(len(sources), 3)
        )

    confidence = 52
    reasons = []
    risk_flags = []

    if high_trust >= 2:
        confidence += 18
        reasons.append("Multiple high-trust sources are supporting this draft.")
    elif sources:
        confidence += 8
        reasons.append("The draft is grounded in sourced reporting, but the source mix is not top tier-heavy.")
    else:
        confidence -= 18
        risk_flags.append("No source details are attached to this draft.")

    fatigue = brief.fatigue or {}
    fatigue_level = fatigue.get("level", "fresh")
    if fatigue_level == "high":
        confidence -= 18
        risk_flags.append(f"This topic is close to recent output in the {fatigue.get('bucket', brief.topic_bucket)} bucket.")
    elif fatigue_level == "warm":
        confidence -= 8
        risk_flags.append("This topic is warming up in the recent mix and may feel familiar.")
    else:
        confidence += 6
        reasons.append("Topic fatigue is low, so this should add variety to the feed.")

    mode = twitter.get("mode", "single")
    voice = twitter.get("voice", "analyst")
    if preferred_modes and mode == preferred_modes[0]:
        confidence += 8
        reasons.append(f"{mode} is the top-performing recent format in your learning loop.")
    elif preferred_modes and mode not in preferred_modes[:2]:
        confidence -= 5
        risk_flags.append(f"{mode} is not one of the top two preferred formats lately.")

    if preferred_voices and voice == preferred_voices[0]:
        confidence += 6
        reasons.append(f"{voice} is the strongest recent voice based on current learning.")
    elif preferred_voices and voice not in preferred_voices[:2]:
        confidence -= 4
        risk_flags.append(f"{voice} is not one of the strongest recent voices.")

    if mode == "source_link":
        confidence += 4
        reasons.append("Source-link format gives developing stories a cleaner verification path.")
    if mode == "thread":
        parts = twitter.get("thread", [])
        if len(parts) >= 3:
            confidence += 4
            reasons.append("The thread format has enough room to deliver context and a clearer close.")
        else:
            confidence -= 3
            risk_flags.append("This thread is short enough that a single post might compete with it.")

    if avg_score < 70 and sources:
        confidence -= 7
        risk_flags.append("The source mix is usable, but credibility is not especially strong.")

    independent_count = sum(1 for source in sources if source.get("category") == "independent")
    mainstream_count = sum(1 for source in sources if source.get("category") == "mainstream")
    if mainstream_count > independent_count and mainstream_count > 0:
        confidence -= 9
        risk_flags.append("This draft currently leans more mainstream than independent.")

    confidence = max(15, min(96, confidence))
    if confidence >= 78:
        risk_band = "low risk"
    elif confidence >= 60:
        risk_band = "medium risk"
    else:
        risk_band = "high risk"

    if confidence >= 80 and fatigue_level == "fresh":
        recommended_action = "publish now"
    elif fatigue_level == "high":
        recommended_action = "too close to recent topic"
    elif confidence < 60:
        recommended_action = "needs edit"
    else:
        recommended_action = "review carefully"

    return {
        "confidence": confidence,
        "risk_band": risk_band,
        "recommended_action": recommended_action,
        "mainstream_heavy": mainstream_count > independent_count,
        "reasons": reasons[:4],
        "risk_flags": risk_flags[:4],
        "source_strength": {
            "high_trust_count": high_trust,
            "average_score": avg_score,
            "total_sources": len(sources),
            "independent_count": independent_count,
            "mainstream_count": mainstream_count,
        },
    }


def _apply_text_edits_to_twitter_payload(twitter: dict, texts: list[str]) -> dict:
    if twitter.get("mode") == "thread":
        twitter["thread"] = [text[:280] for text in texts if text.strip()] or twitter.get("thread", [])
        if twitter["thread"]:
            twitter["text"] = twitter["thread"][0]
    else:
        if texts:
            twitter["text"] = texts[0][:280]
    return twitter


def _refresh_session_if_mainstream_heavy(session: dict, texts: list[str] | None = None) -> None:
    advisory = _build_session_advisory(session)
    if get_source_preference_mode() != "independent-first" or not advisory.get("mainstream_heavy"):
        return
    _force_independent_refresh(session, texts, label="pre-approval independent refresh")


def _force_independent_refresh(session: dict, texts: list[str] | None = None, label: str = "independent-angle refresh") -> None:
    current_twitter = copy.deepcopy(session["content"].get("twitter", {}))
    _capture_variant(session, label)

    session["brief"] = research_topic(session["trend"], force_refresh=True)
    regenerated = generate_all_content(session["trend"], session["brief"])
    next_twitter = regenerated.get("twitter", {}) if isinstance(regenerated, dict) else {}

    if isinstance(current_twitter, dict) and isinstance(next_twitter, dict):
        if texts:
            next_twitter["mode"] = current_twitter.get("mode", next_twitter.get("mode", "single"))
            next_twitter["voice"] = current_twitter.get("voice", next_twitter.get("voice", "analyst"))
            next_twitter = _apply_text_edits_to_twitter_payload(next_twitter, texts)
        session["content"]["twitter"] = next_twitter


def _save_studio_result(session: dict, approved: bool, publish_results: dict | None = None) -> dict:
    result = {
        "topic": session["trend"].title,
        "topic_bucket": session["brief"].topic_bucket,
        "fatigue": session["brief"].fatigue,
        "source": session["trend"].source,
        "timestamp": datetime.now().isoformat(),
        "platforms": publish_results or {},
        "content": session["content"],
        "sources": session["brief"].source_details[:5],
        "approved": approved,
    }
    postmortem = build_postmortem([result])
    learning_state = save_learning_state()
    results_file = LOG_DIR / f"results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(results_file, "w") as handle:
        json.dump({"results": [result], "postmortem": postmortem, "learning": learning_state}, handle, indent=2, default=str)
    return result


HTML = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Content Agent Studio</title>
  <style>
    :root {
      --bg: #efe5d6;
      --bg-deep: #e2d1bb;
      --surface: rgba(255, 249, 240, 0.94);
      --surface-strong: rgba(255, 252, 247, 0.98);
      --ink: #171411;
      --muted: #6d655a;
      --line: rgba(105, 84, 58, 0.18);
      --accent: #8a3318;
      --accent-soft: rgba(138, 51, 24, 0.1);
      --good: #2f5b45;
      --warn: #8f6123;
      --shadow: 0 20px 44px rgba(47, 31, 16, 0.08);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      color: var(--ink);
      font-family: "Iowan Old Style", "Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif;
      background:
        radial-gradient(circle at top left, rgba(138, 51, 24, 0.16), transparent 26%),
        radial-gradient(circle at top right, rgba(72, 47, 31, 0.1), transparent 22%),
        linear-gradient(180deg, #f7efe4 0%, var(--bg) 56%, var(--bg-deep) 100%);
    }
    .shell {
      max-width: 1380px;
      margin: 0 auto;
      padding: 22px 18px 48px;
    }
    .hero {
      display: grid;
      grid-template-columns: 1.35fr 0.65fr;
      gap: 18px;
      margin-bottom: 20px;
    }
    .hero-main, .hero-side, .panel {
      background: var(--surface);
      border: 1px solid var(--line);
      border-radius: 28px;
      box-shadow: var(--shadow);
      backdrop-filter: blur(12px);
    }
    .hero-main {
      padding: 34px;
      min-height: 300px;
      background:
        linear-gradient(120deg, rgba(255,255,255,0.28), rgba(255,255,255,0)),
        url("https://images.unsplash.com/photo-1521295121783-8a321d551ad2?auto=format&fit=crop&w=1400&q=80") center/cover;
      position: relative;
      overflow: hidden;
    }
    .hero-main::after {
      content: "";
      position: absolute;
      inset: 0;
      background: linear-gradient(90deg, rgba(20,15,11,0.84), rgba(20,15,11,0.32));
    }
    .hero-copy {
      position: relative;
      z-index: 1;
      max-width: 610px;
      color: #fff9f3;
    }
    .eyebrow, .small {
      color: var(--muted);
      font-size: 12px;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }
    .hero .eyebrow {
      color: rgba(255, 250, 243, 0.78);
    }
    h1, h2, h3 { margin: 0; }
    h1 {
      font-size: clamp(46px, 5.4vw, 76px);
      line-height: 0.92;
      margin-top: 12px;
      letter-spacing: -0.04em;
    }
    .hero-copy p {
      margin: 16px 0 0;
      line-height: 1.5;
      max-width: 520px;
      color: rgba(255,250,243,0.88);
      font-size: 16px;
    }
    .hero-side {
      padding: 24px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      background:
        linear-gradient(180deg, rgba(255,252,247,0.98), rgba(249, 239, 226, 0.96));
    }
    .metrics {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 12px;
      margin-top: 18px;
    }
    .metric {
      padding: 16px;
      border-radius: 20px;
      background: rgba(255, 255, 255, 0.66);
      border: 1px solid var(--line);
    }
    .metric strong {
      display: block;
      font-size: 34px;
      margin-top: 6px;
      letter-spacing: -0.03em;
    }
    .tabs {
      display: flex;
      gap: 8px;
      margin: 20px 0 16px;
      flex-wrap: wrap;
    }
    .tab {
      border: 0;
      background: rgba(255,255,255,0.56);
      border: 1px solid var(--line);
      padding: 10px 16px;
      border-radius: 999px;
      color: var(--ink);
      cursor: pointer;
      font: inherit;
    }
    .tab.active {
      background: var(--accent);
      color: #fff8f2;
      border-color: var(--accent);
    }
    .view {
      display: none;
      grid-template-columns: 1.06fr 0.94fr;
      gap: 18px;
    }
    .view.active {
      display: grid;
    }
    .panel {
      padding: 22px;
      background: var(--surface-strong);
    }
    .panel + .panel {
      margin-top: 18px;
    }
    .filters {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      margin: 16px 0 18px;
    }
    select, button, input {
      font: inherit;
    }
    select, input {
      background: #fffdf8;
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 10px 12px;
      min-width: 120px;
    }
    button.action {
      border: 0;
      border-radius: 14px;
      padding: 11px 15px;
      background: var(--accent);
      color: #fff8f1;
      cursor: pointer;
      box-shadow: 0 10px 18px rgba(138, 51, 24, 0.18);
    }
    .run, .tweet, .trend, .source {
      border-top: 1px solid var(--line);
      padding: 16px 0;
    }
    .run:first-of-type, .tweet:first-of-type, .trend:first-of-type, .source:first-of-type {
      border-top: 0;
      padding-top: 0;
    }
    .pill {
      display: inline-block;
      padding: 4px 10px;
      border-radius: 999px;
      background: var(--accent-soft);
      color: var(--accent);
      font-size: 11px;
      margin-right: 6px;
      margin-top: 6px;
      letter-spacing: 0.06em;
      text-transform: uppercase;
    }
    .pill.good { background: rgba(50,92,67,0.12); color: var(--good); }
    .pill.warn { background: rgba(142,93,31,0.12); color: var(--warn); }
    .bar-row {
      margin-top: 14px;
    }
    .bar-label {
      display: flex;
      justify-content: space-between;
      font-size: 13px;
      margin-bottom: 4px;
      color: var(--muted);
    }
    .bar {
      height: 10px;
      border-radius: 999px;
      background: rgba(142,65,36,0.12);
      overflow: hidden;
    }
    .bar > span {
      display: block;
      height: 100%;
      border-radius: inherit;
      background: linear-gradient(90deg, #b4572d, #6f2613);
    }
    .warning {
      padding: 16px;
      border-radius: 18px;
      background: rgba(142,93,31,0.09);
      border: 1px solid rgba(142,93,31,0.16);
      margin-top: 14px;
    }
    .studio-grid {
      display: grid;
      grid-template-columns: 0.82fr 1.18fr;
      gap: 18px;
    }
    .studio-stack {
      display: grid;
      gap: 18px;
    }
    .studio-rail {
      display: grid;
      gap: 18px;
    }
    .studio-command {
      padding: 18px 20px;
      border-radius: 24px;
      border: 1px solid var(--line);
      background:
        linear-gradient(135deg, rgba(255,255,255,0.82), rgba(249, 238, 224, 0.92));
      box-shadow: inset 0 1px 0 rgba(255,255,255,0.6);
    }
    .studio-command-grid {
      display: grid;
      grid-template-columns: 1.3fr 0.7fr;
      gap: 16px;
      align-items: end;
    }
    .studio-command-copy h2 {
      font-size: 34px;
      letter-spacing: -0.04em;
      line-height: 0.95;
      margin-top: 8px;
    }
    .studio-command-copy p {
      margin: 10px 0 0;
      color: var(--muted);
      line-height: 1.5;
      max-width: 56ch;
    }
    .source-control {
      display: flex;
      gap: 10px;
      align-items: center;
      flex-wrap: wrap;
      margin-top: 14px;
    }
    .studio-command-metrics {
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 10px;
    }
    .signal {
      padding: 14px 16px;
      border-radius: 18px;
      background: rgba(255,255,255,0.66);
      border: 1px solid var(--line);
    }
    .signal strong {
      display: block;
      margin-top: 6px;
      font-size: 24px;
      letter-spacing: -0.04em;
    }
    .trend button {
      margin-top: 10px;
    }
    .trend-meta {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 10px;
    }
    .queue-item {
      padding: 16px 18px;
      border: 1px solid transparent;
      border-radius: 20px;
      background: rgba(255,255,255,0.46);
      cursor: pointer;
      transition: transform 140ms ease, border-color 140ms ease, background 140ms ease;
    }
    .queue-item + .queue-item {
      margin-top: 10px;
    }
    .queue-item:hover {
      transform: translateY(-1px);
      border-color: rgba(138, 51, 24, 0.14);
      background: rgba(255,255,255,0.74);
    }
    .queue-item.active {
      border-color: rgba(138, 51, 24, 0.22);
      background:
        linear-gradient(180deg, rgba(255,250,245,0.98), rgba(248,239,228,0.98));
      box-shadow: 0 10px 24px rgba(41, 28, 14, 0.05);
    }
    .queue-item.active h3 {
      color: var(--accent);
    }
    .queue-head {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: start;
    }
    .queue-count {
      min-width: 68px;
      text-align: right;
      color: var(--muted);
      font-size: 12px;
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }
    .queue-foot {
      display: flex;
      justify-content: space-between;
      gap: 10px;
      align-items: center;
      margin-top: 12px;
      color: var(--muted);
      font-size: 13px;
    }
    .queue-badges {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      margin-top: 8px;
    }
    .queue-status {
      color: var(--accent);
      font-weight: 600;
    }
    .decision-chip {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 8px 12px;
      border-radius: 999px;
      background: rgba(23,20,17,0.04);
      border: 1px solid var(--line);
      font-size: 12px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
    }
    .decision-chip.good {
      background: rgba(50,92,67,0.12);
      color: var(--good);
    }
    .decision-chip.warn {
      background: rgba(142,93,31,0.12);
      color: var(--warn);
    }
    .decision-chip.risk {
      background: rgba(138, 51, 24, 0.12);
      color: var(--accent);
    }
    .editor-label {
      display: block;
      margin-top: 16px;
      font-size: 12px;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--muted);
    }
    textarea.editor {
      width: 100%;
      min-height: 110px;
      margin-top: 8px;
      border-radius: 16px;
      border: 1px solid var(--line);
      background: #fffdf8;
      padding: 14px;
      font: inherit;
      line-height: 1.5;
      resize: vertical;
    }
    .studio-actions {
      display: flex;
      gap: 10px;
      flex-wrap: wrap;
      margin-top: 18px;
    }
    button.secondary {
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 11px 15px;
      background: rgba(255,255,255,0.7);
      color: var(--ink);
      cursor: pointer;
    }
    .status-note {
      margin-top: 12px;
      color: var(--muted);
      font-size: 14px;
    }
    .preview-hero {
      display: grid;
      grid-template-columns: 164px 1fr;
      gap: 16px;
      margin-bottom: 18px;
    }
    .preview-image {
      width: 100%;
      aspect-ratio: 4 / 3;
      object-fit: cover;
      border-radius: 20px;
      border: 1px solid var(--line);
      background: #efe6d7;
    }
    .thread-line {
      margin-top: 10px;
      padding-left: 14px;
      border-left: 2px solid var(--accent-soft);
    }
    .source-list {
      margin-top: 16px;
    }
    .preview-ribbon {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
      margin-bottom: 18px;
    }
    .preview-ribbon .signal strong {
      font-size: 20px;
    }
    .advisory-grid {
      display: grid;
      grid-template-columns: 0.92fr 1.08fr;
      gap: 14px;
      margin-bottom: 18px;
    }
    .advisory-card, .compare-card {
      padding: 16px 18px;
      border-radius: 22px;
      border: 1px solid var(--line);
      background: rgba(255,255,255,0.62);
    }
    .advisory-score {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: end;
      margin-bottom: 12px;
    }
    .advisory-score strong {
      font-size: 40px;
      line-height: 0.9;
      letter-spacing: -0.05em;
    }
    .advisory-list {
      display: grid;
      gap: 8px;
    }
    .advisory-line {
      padding-left: 12px;
      border-left: 2px solid var(--accent-soft);
      color: var(--muted);
      line-height: 1.45;
      font-size: 14px;
    }
    .compare-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
      margin-top: 12px;
    }
    .compare-pane {
      padding: 12px;
      border-radius: 16px;
      background: rgba(23,20,17,0.03);
      border: 1px solid var(--line);
    }
    .compare-pane strong {
      display: block;
      margin-top: 6px;
      font-size: 13px;
      line-height: 1.45;
      letter-spacing: normal;
    }
    .source a {
      color: var(--accent);
      text-decoration: none;
    }
    .mix-strip {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 10px;
    }
    .mix-note {
      margin-top: 10px;
      color: var(--muted);
      font-size: 13px;
      line-height: 1.45;
    }
    .source-row {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: start;
    }
    .source-tags {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .kicker {
      color: var(--accent);
      text-transform: uppercase;
      font-size: 11px;
      letter-spacing: 0.16em;
    }
    .muted {
      color: var(--muted);
      line-height: 1.5;
    }
    .section-head {
      display: flex;
      justify-content: space-between;
      align-items: end;
      gap: 16px;
      margin-bottom: 8px;
    }
    .history-toggle {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 4px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: rgba(255,255,255,0.72);
    }
    .toggle-chip {
      border: 0;
      background: transparent;
      padding: 8px 12px;
      border-radius: 999px;
      cursor: pointer;
      color: var(--muted);
    }
    .toggle-chip.active {
      background: var(--accent);
      color: #fff7f1;
    }
    .run {
      display: grid;
      grid-template-columns: 112px 1fr;
      gap: 16px;
      align-items: start;
    }
    .run-time {
      color: var(--muted);
      font-size: 12px;
      line-height: 1.45;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      padding-top: 4px;
    }
    .run-card {
      padding: 4px 0 2px;
    }
    .run-title {
      font-size: 34px;
      line-height: 0.95;
      letter-spacing: -0.035em;
      margin-top: 2px;
    }
    .run-meta {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 10px;
    }
    .run-foot {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: center;
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px dashed var(--line);
    }
    .run-mini {
      display: flex;
      gap: 10px;
      align-items: center;
      color: var(--muted);
      font-size: 13px;
    }
    .run-thumb {
      width: 68px;
      height: 68px;
      object-fit: cover;
      border-radius: 16px;
      border: 1px solid var(--line);
      background: #eadfce;
    }
    .source-strip {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      margin-top: 12px;
    }
    .source-chip {
      padding: 6px 10px;
      border-radius: 999px;
      background: rgba(23, 20, 17, 0.04);
      border: 1px solid var(--line);
      font-size: 12px;
      color: var(--muted);
    }
    .panel-title {
      font-size: 28px;
      letter-spacing: -0.03em;
    }
    .panel-sub {
      margin-top: 6px;
      font-size: 14px;
      color: var(--muted);
      line-height: 1.5;
    }
    .tweet-board {
      display: grid;
      gap: 14px;
      margin-top: 8px;
    }
    .tweet-card {
      padding: 16px 16px 14px;
      border-radius: 22px;
      background:
        linear-gradient(180deg, rgba(255,255,255,0.9), rgba(249,240,229,0.95));
      border: 1px solid var(--line);
      box-shadow: 0 14px 28px rgba(41, 28, 14, 0.06);
    }
    .tweet-card.hot {
      background:
        linear-gradient(180deg, rgba(255,248,243,0.96), rgba(248,232,220,0.94));
      border-color: rgba(138, 51, 24, 0.22);
    }
    .tweet-top {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: start;
    }
    .tweet-badges {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
    .tweet-score {
      min-width: 72px;
      text-align: right;
    }
    .tweet-score strong {
      display: block;
      font-size: 32px;
      line-height: 0.9;
      letter-spacing: -0.04em;
    }
    .tweet-body {
      margin-top: 12px;
      font-size: 17px;
      line-height: 1.5;
    }
    .tweet-stats {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
      margin-top: 14px;
    }
    .tweet-stat {
      padding: 10px 10px 8px;
      border-radius: 16px;
      background: rgba(23,20,17,0.03);
      border: 1px solid var(--line);
    }
    .tweet-stat strong {
      display: block;
      font-size: 18px;
      margin-top: 4px;
      letter-spacing: -0.03em;
    }
    .tweet-actions {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: center;
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px dashed var(--line);
    }
    .tweet-reco {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
    @media (max-width: 980px) {
      .hero, .view, .studio-grid, .studio-command-grid {
        grid-template-columns: 1fr;
      }
      .preview-hero {
        grid-template-columns: 1fr;
      }
      .preview-ribbon {
        grid-template-columns: 1fr;
      }
      .advisory-grid {
        grid-template-columns: 1fr;
      }
      .compare-grid {
        grid-template-columns: 1fr;
      }
      .run {
        grid-template-columns: 1fr;
      }
      .run-time {
        padding-top: 0;
      }
      .tweet-stats {
        grid-template-columns: repeat(2, 1fr);
      }
    }
  </style>
</head>
<body>
  <div class="shell">
    <div class="hero">
      <section class="hero-main">
        <div class="hero-copy">
          <div class="eyebrow">Local Studio · refreshes every 30 seconds</div>
          <h1>Build a sharper geopolitical publishing rhythm.</h1>
          <p>Track your content mix, watch topic fatigue, compare voices and formats, and spin up browser previews from live headlines without leaving the machine.</p>
        </div>
      </section>
      <aside class="hero-side">
        <div>
          <div class="eyebrow">Session pulse</div>
          <h2 id="updatedAt">Loading…</h2>
          <div class="metrics" id="headlineMetrics"></div>
        </div>
        <div class="muted">Visual thesis: editorial operations room, warm paper surfaces, one strong image plane, and dense utility copy instead of debug chrome.</div>
      </aside>
    </div>

    <div class="tabs">
      <button class="tab" data-tab="dashboard">Dashboard</button>
      <button class="tab active" data-tab="studio">Studio</button>
    </div>

    <section class="view" id="dashboardView">
      <div>
        <div class="panel">
          <div class="section-head">
            <div>
              <h2 class="panel-title">Run Ledger</h2>
              <div class="panel-sub">By default, this shows the latest version of each topic so repeat dry runs or retries do not clutter the board.</div>
            </div>
            <div class="history-toggle">
              <button class="toggle-chip active" id="latestMode">Latest Topics</button>
              <button class="toggle-chip" id="historyMode">Full History</button>
            </div>
          </div>
          <div class="filters">
            <select id="modeFilter">
              <option value="all">All modes</option>
            </select>
            <select id="bucketFilter">
              <option value="all">All buckets</option>
            </select>
            <select id="voiceFilter">
              <option value="all">All voices</option>
            </select>
          </div>
          <div id="runs"></div>
        </div>
      </div>
      <div>
        <div class="panel">
          <h2 class="panel-title">Mix Analysis</h2>
          <div class="panel-sub">Format, bucket, and voice balance across the whole operation.</div>
          <div id="mixCharts"></div>
          <div id="fatigueWarnings"></div>
        </div>
        <div class="panel">
          <div style="display:flex;justify-content:space-between;align-items:end;gap:12px;">
            <div>
              <h2 class="panel-title">Learning Loop</h2>
              <div class="panel-sub">What the system thinks it is learning from your history and live metrics.</div>
            </div>
            <button class="action" id="refreshLearning">Refresh learning</button>
          </div>
          <div id="learningPanel"></div>
        </div>
        <div class="panel">
          <h2 class="panel-title">Live Tweet Heat</h2>
          <div class="panel-sub">Recent post performance with recommended next-move formats.</div>
          <div id="tweets"></div>
        </div>
      </div>
    </section>

    <section class="view active" id="studioView">
      <div class="studio-grid">
        <div class="studio-rail">
          <div class="studio-command">
            <div class="studio-command-grid">
              <div class="studio-command-copy">
                <div class="kicker">Operations cockpit</div>
                <h2>Queue first. Approve fast. Keep the mix intentional.</h2>
                <p>Pull live headlines into the review queue, keep one active draft in focus, and work the edit, approve, and publish loop without dropping back to the terminal.</p>
                <div class="source-control">
                  <label class="small" for="sourceMode">Source bias</label>
                  <select id="sourceMode">
                    <option value="independent-first">Independent-first</option>
                    <option value="balanced">Balanced</option>
                    <option value="wire-first">Wire-first</option>
                  </select>
                  <span class="small" id="sourceModeHint">New drafts will use this preference.</span>
                </div>
              </div>
              <div class="studio-command-metrics" id="studioSignals"></div>
            </div>
          </div>
          <div class="panel">
            <div class="section-head">
              <div>
                <div class="kicker">Queued drafts</div>
                <h2 class="panel-title">Review Queue</h2>
              </div>
            </div>
            <div id="studioQueue"></div>
          </div>
        </div>
        <div class="studio-stack">
          <div class="panel">
            <div style="display:flex;justify-content:space-between;align-items:end;gap:16px;">
              <div>
                <div class="kicker">Live headlines</div>
                <h2>Trend Intake</h2>
              </div>
              <button class="action" id="refreshTrends">Refresh trends</button>
            </div>
            <div id="trends"></div>
          </div>
          <div class="panel">
            <div class="kicker">Browser approval cockpit</div>
            <h2 id="previewTitle">Pick a live trend</h2>
            <div class="muted" id="previewHint">Generate a draft, edit it, regenerate it, then approve or publish from this panel.</div>
            <div id="preview"></div>
          </div>
        </div>
      </div>
    </section>
  </div>

  <script>
    const refreshMs = __REFRESH_MS__;
    let dashboardData = null;
    let trendData = [];
    let historyMode = "latest";
    let selectedSessionId = null;

    function escapeHtml(value) {
      return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;");
    }

    function metricCard(label, value) {
      return `<div class="metric"><div class="small">${escapeHtml(label)}</div><strong>${escapeHtml(value)}</strong></div>`;
    }

    function makeBarRows(title, data) {
      const entries = Object.entries(data || {});
      if (!entries.length) return "";
      const max = Math.max(...entries.map(([, value]) => value), 1);
      return `
        <div class="bar-group">
          <div class="kicker">${escapeHtml(title)}</div>
          ${entries.map(([label, value]) => `
            <div class="bar-row">
              <div class="bar-label"><span>${escapeHtml(label)}</span><span>${escapeHtml(value)}</span></div>
              <div class="bar"><span style="width:${(value / max) * 100}%"></span></div>
            </div>
          `).join("")}
        </div>
      `;
    }

    function renderSummary(summary) {
      document.getElementById("updatedAt").textContent = `Last updated ${escapeHtml(summary.last_updated)}`;
      document.getElementById("headlineMetrics").innerHTML = [
        metricCard("Runs", summary.total_runs),
        metricCard("Topics", summary.topics_processed),
        metricCard("Threads", summary.threads),
        metricCard("Source-link", summary.source_link_posts),
        metricCard("Approved", summary.approved),
        metricCard("Posted", summary.posted),
      ].join("");
      document.getElementById("mixCharts").innerHTML = [
        makeBarRows("Formats", summary.mode_counts),
        makeBarRows("Buckets", summary.bucket_counts),
        makeBarRows("Voices", summary.voice_counts),
        makeBarRows("Source Mix", summary.source_category_counts),
      ].join("");

      document.getElementById("fatigueWarnings").innerHTML = summary.fatigue_warnings?.length
        ? `<div class="warning"><strong>Overuse watch</strong><div class="small" style="margin-top:6px;">${summary.fatigue_warnings.map((item) => `${escapeHtml(item.topic)} (${escapeHtml(item.bucket)} × ${escapeHtml(item.same_bucket_recent)})`).join("<br>")}</div></div>`
        : "";
    }

    function renderLearning(learning) {
      const lessons = learning?.lessons || [];
      const generatedAt = learning?.generated_at || "unknown";
      const modePref = learning?.preferences?.mode_order || [];
      const voicePref = learning?.preferences?.voice_order || [];
      const sourceMixPref = learning?.preferences?.source_mix_order || [];
      document.getElementById("learningPanel").innerHTML = `
        <div class="small">Last refresh ${escapeHtml(generatedAt)}</div>
        <div style="margin-top:10px;">
          ${lessons.map((lesson) => `<div class="thread-line">${escapeHtml(lesson)}</div>`).join("") || '<div class="small">No lessons yet.</div>'}
        </div>
        <div style="margin-top:14px;">
          ${modePref.length ? `<span class="pill good">formats: ${escapeHtml(modePref.join(" → "))}</span>` : ""}
          ${voicePref.length ? `<span class="pill good">voices: ${escapeHtml(voicePref.join(" → "))}</span>` : ""}
          ${sourceMixPref.length ? `<span class="pill good">source mix: ${escapeHtml(sourceMixPref.join(" → "))}</span>` : ""}
        </div>
      `;
    }

    function renderSourceSettings(sourceSettings) {
      const mode = sourceSettings?.mode || "independent-first";
      document.getElementById("sourceMode").value = mode;
      const hint = {
        "independent-first": "Independent reporting is prioritized, with wires as backup.",
        "balanced": "Independent and wire sources are kept closer together.",
        "wire-first": "Wire services are prioritized for speed and verification.",
      }[mode] || "New drafts will use this preference.";
      document.getElementById("sourceModeHint").textContent = hint;
    }

    function renderStudioSignals(queue) {
      const active = queue.find((item) => item.id === selectedSessionId) || queue[0] || null;
      const readyCount = queue.filter((item) => ["draft", "edited"].includes(item.status)).length;
      const publishedCount = queue.filter((item) => item.status === "published").length;
      document.getElementById("studioSignals").innerHTML = [
        `<div class="signal"><div class="small">Queue depth</div><strong>${escapeHtml(queue.length)}</strong></div>`,
        `<div class="signal"><div class="small">Ready now</div><strong>${escapeHtml(readyCount)}</strong></div>`,
        `<div class="signal"><div class="small">Published</div><strong>${escapeHtml(publishedCount)}</strong></div>`,
        `<div class="signal"><div class="small">Active draft</div><strong>${escapeHtml(active ? active.mode : "none")}</strong></div>`,
      ].join("");
    }

    function dedupeLatestTopicItems(items) {
      const seen = new Set();
      const deduped = [];
      for (const entry of items) {
        const key = `${(entry.item.topic || "").trim().toLowerCase()}|${entry.item.topic_bucket || "general"}`;
        if (!key || seen.has(key)) continue;
        seen.add(key);
        deduped.push(entry);
      }
      return deduped;
    }

    function populateFilters(summary) {
      const filters = [
        ["modeFilter", summary.mode_counts],
        ["bucketFilter", summary.bucket_counts],
        ["voiceFilter", summary.voice_counts],
      ];
      filters.forEach(([id, values]) => {
        const select = document.getElementById(id);
        const current = select.value || "all";
        select.innerHTML = `<option value="all">All ${id.replace("Filter","").toLowerCase()}s</option>` +
          Object.keys(values || {}).map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`).join("");
        select.value = Object.keys(values || {}).includes(current) ? current : "all";
      });
    }

    function passesFilters(item) {
      const twitter = item.content?.twitter || {};
      const mode = typeof twitter === "object" ? twitter.mode : "legacy";
      const voice = typeof twitter === "object" ? twitter.voice : "legacy";
      const bucket = item.topic_bucket || "general";
      return (
        (document.getElementById("modeFilter").value === "all" || document.getElementById("modeFilter").value === mode) &&
        (document.getElementById("voiceFilter").value === "all" || document.getElementById("voiceFilter").value === voice) &&
        (document.getElementById("bucketFilter").value === "all" || document.getElementById("bucketFilter").value === bucket)
      );
    }

    function renderRuns(runs) {
      let items = runs
        .flatMap((run) => run.items.map((item) => ({ run, item })))
        .sort((a, b) => String(b.item.timestamp || "").localeCompare(String(a.item.timestamp || "")))
        .filter(({ item }) => passesFilters(item));

      if (historyMode === "latest") {
        items = dedupeLatestTopicItems(items);
      }

      document.getElementById("runs").innerHTML = items.length ? items.map(({ run, item }) => {
        const twitter = item.content?.twitter || {};
        const mode = typeof twitter === "object" ? twitter.mode : "legacy";
        const voice = typeof twitter === "object" ? twitter.voice : "legacy";
        const image = typeof twitter === "object" ? twitter.image?.image_url : "";
        const sourceDomains = typeof twitter === "object" ? (twitter.source_details || []).map((source) => source.domain || source.source).filter(Boolean).slice(0, 2) : [];
        const summary = run.postmortem?.summary || "";
        const time = item.timestamp || run.created_at;
        return `
          <div class="run">
            <div class="run-time">${escapeHtml(time)}</div>
            <div class="run-card">
              <h3 class="run-title">${escapeHtml(item.topic)}</h3>
              <div class="run-meta">
                <span class="pill">${escapeHtml(mode)}</span>
                <span class="pill">${escapeHtml(voice)}</span>
                <span class="pill ${item.approved ? "good" : "warn"}">${item.approved ? "approved" : "skipped"}</span>
                <span class="pill">${escapeHtml(item.topic_bucket || "general")}</span>
              </div>
              ${sourceDomains.length ? `<div class="source-strip">${sourceDomains.map((domain) => `<span class="source-chip">${escapeHtml(domain)}</span>`).join("")}</div>` : ""}
              <div class="muted" style="margin-top:10px;">${escapeHtml(summary)}</div>
              <div class="run-foot">
                <div class="run-mini">
                  ${image ? `<img class="run-thumb" src="${escapeHtml(image)}" alt="${escapeHtml(item.topic)}">` : ""}
                  <div>
                    <div>${historyMode === "latest" ? "Latest saved version" : "Historical result snapshot"}</div>
                    <div class="small" style="margin-top:4px;">File: ${escapeHtml(run.file)}</div>
                  </div>
                </div>
                <div class="run-mini">
                  ${image ? `<a href="${escapeHtml(image)}" target="_blank">image</a>` : ""}
                </div>
              </div>
            </div>
          </div>
        `;
      }).join("") : `<div class="small">No runs match the current filters.</div>`;
    }

    function renderTweets(tweets) {
      document.getElementById("tweets").innerHTML = tweets.length ? `
        <div class="tweet-board">
          ${tweets.map((tweet) => `
        <article class="tweet-card ${tweet.heat_level.includes("🔥") ? "hot" : ""}">
          <div class="tweet-top">
            <div>
              <div class="tweet-badges">
                <span class="pill ${tweet.heat_level.includes("🔥") ? "warn" : ""}">${escapeHtml(tweet.heat_level)}</span>
                <span class="pill">${escapeHtml(tweet.topic || "recent topic")}</span>
              </div>
              <div class="small" style="margin-top:8px;">Suggested next move</div>
              <div class="tweet-reco" style="margin-top:6px;">
                ${tweet.recommended_styles.map((style) => `<span class="pill">${escapeHtml(style)}</span>`).join("")}
              </div>
            </div>
            <div class="tweet-score">
              <div class="small">Score</div>
              <strong>${escapeHtml(Math.round(tweet.engagement_score || 0))}</strong>
            </div>
          </div>
          <div class="tweet-body">${escapeHtml(tweet.text)}</div>
          <div class="tweet-stats">
            <div class="tweet-stat"><div class="small">Likes</div><strong>${escapeHtml(tweet.likes)}</strong></div>
            <div class="tweet-stat"><div class="small">Retweets</div><strong>${escapeHtml(tweet.retweets)}</strong></div>
            <div class="tweet-stat"><div class="small">Replies</div><strong>${escapeHtml(tweet.replies)}</strong></div>
            <div class="tweet-stat"><div class="small">Impressions</div><strong>${escapeHtml(tweet.impressions)}</strong></div>
          </div>
          <div class="tweet-actions">
            <div class="small">Live performance snapshot</div>
            <a href="${escapeHtml(tweet.url)}" target="_blank">Open tweet</a>
          </div>
        </article>
      `).join("")}
        </div>
      ` : `<div class="small">No recent tweets found.</div>`;
    }

    function renderTrends(trends) {
      document.getElementById("trends").innerHTML = trends.map((trend, index) => `
        <div class="trend">
          <div class="small">${escapeHtml(trend.source)}</div>
          <h3 style="margin-top:6px;">${escapeHtml(trend.title)}</h3>
          <div class="muted" style="margin-top:6px;">${escapeHtml(trend.description || "")}</div>
          <div class="trend-meta">
            ${trend.published ? `<span class="pill">${escapeHtml(String(trend.published).slice(0, 10))}</span>` : ""}
            ${trend.score ? `<span class="pill">score ${escapeHtml(Number(trend.score).toFixed(1))}</span>` : ""}
          </div>
          ${trend.relevance_explanation ? `<div class="small" style="margin-top:8px;">why it passed: ${escapeHtml(trend.relevance_explanation)}</div>` : ""}
          <button class="action" data-index="${index}" style="margin-top:10px;">Add to queue</button>
        </div>
      `).join("");

      document.querySelectorAll("[data-index]").forEach((button) => {
        button.addEventListener("click", async () => {
          const trend = trendData[Number(button.dataset.index)];
          await createPreviewSession(trend);
        });
      });
    }

    function renderQueue(queue) {
      document.getElementById("studioQueue").innerHTML = queue.length ? queue.map((item) => `
        <div class="queue-item ${item.id === selectedSessionId ? "active" : ""}" data-session="${item.id}">
          <div class="queue-head">
            <div class="small">${escapeHtml(item.updated_at)}</div>
            <div class="queue-count">draft</div>
          </div>
          <h3 style="margin-top:8px;">${escapeHtml(item.title)}</h3>
          <div class="queue-badges">
            <span class="pill">${escapeHtml(item.mode)}</span>
            <span class="pill">${escapeHtml(item.voice)}</span>
          </div>
          <div class="queue-foot">
            <div class="queue-status">${escapeHtml(item.status)}</div>
            <div class="decision-chip ${item.recommended_action === "publish now" ? "good" : item.recommended_action === "needs edit" ? "risk" : "warn"}">${escapeHtml(item.recommended_action)}</div>
          </div>
        </div>
      `).join("") : '<div class="small">No queued drafts yet.</div>';

      renderStudioSignals(queue);

      document.querySelectorAll("[data-session]").forEach((node) => {
        node.addEventListener("click", async () => {
          selectedSessionId = node.dataset.session;
          await loadSession(selectedSessionId);
        });
      });
    }

    function previewMarkup(payload) {
      const twitter = payload.content.twitter;
      const image = twitter?.image?.image_url || payload.brief.lead_image_url || "";
      const sourceDetails = payload.brief.source_details || [];
      const thread = twitter?.thread || [];
      const threadRoles = twitter?.thread_roles || [];
      const advisory = payload.advisory || {};
      const comparison = payload.comparison || {};
      const sourcePattern = sourceDetails.length
        ? sourceDetails.map((source) => source.category || "unknown").join(" + ")
        : "no sources yet";
      const threadEditors = twitter.mode === "thread"
        ? thread.map((text, index) => `
            <label class="editor-label">Thread ${index + 1}${threadRoles[index]?.role ? ` · ${escapeHtml(threadRoles[index].role)}` : ""}</label>
            <textarea class="editor" data-thread-index="${index}">${escapeHtml(text)}</textarea>
          `).join("")
        : `
            <label class="editor-label">Tweet Copy</label>
            <textarea class="editor" data-thread-index="0">${escapeHtml(twitter.text)}</textarea>
          `;

      return `
        <div class="preview-ribbon">
          <div class="signal"><div class="small">Format</div><strong>${escapeHtml(twitter.mode)}</strong></div>
          <div class="signal"><div class="small">Voice</div><strong>${escapeHtml(twitter.voice)}</strong></div>
          <div class="signal"><div class="small">Status</div><strong>${escapeHtml(payload.status)}</strong></div>
        </div>
        <div class="advisory-grid">
          <div class="advisory-card">
            <div class="kicker">Editorial advisory</div>
            <div class="advisory-score">
              <div>
                <div class="decision-chip ${advisory.recommended_action === "publish now" ? "good" : advisory.recommended_action === "needs edit" ? "risk" : "warn"}">${escapeHtml(advisory.recommended_action || "review carefully")}</div>
                <div class="small" style="margin-top:10px;">${escapeHtml(advisory.risk_band || "medium risk")}</div>
              </div>
              <div style="text-align:right;">
                <div class="small">Confidence</div>
                <strong>${escapeHtml(advisory.confidence ?? "--")}</strong>
              </div>
            </div>
            <div class="advisory-list">
              ${(advisory.reasons || []).map((line) => `<div class="advisory-line">${escapeHtml(line)}</div>`).join("")}
              ${(advisory.risk_flags || []).map((line) => `<div class="advisory-line">${escapeHtml(line)}</div>`).join("")}
            </div>
            <div style="margin-top:12px;">
              <span class="pill good">independent ${escapeHtml(advisory.source_strength?.independent_count ?? 0)}</span>
              <span class="pill warn">mainstream ${escapeHtml(advisory.source_strength?.mainstream_count ?? 0)}</span>
              <span class="pill">sources ${escapeHtml(advisory.source_strength?.total_sources ?? 0)}</span>
            </div>
            <div class="mix-note">brief source mix: ${escapeHtml(sourcePattern)}</div>
          </div>
          <div class="compare-card">
            <div class="kicker">Variant compare</div>
            ${comparison.previous_preview?.length ? `
              <div class="small" style="margin-top:8px;">Last saved variant: ${escapeHtml(comparison.label || "previous")} · ${escapeHtml(comparison.captured_at || "")}</div>
              <div class="compare-grid">
                <div class="compare-pane">
                  <div class="small">Previous · ${escapeHtml(comparison.previous_mode || "")}</div>
                  <strong>${escapeHtml((comparison.previous_preview || []).join(" "))}</strong>
                </div>
                <div class="compare-pane">
                  <div class="small">Current · ${escapeHtml(comparison.current_mode || "")}</div>
                  <strong>${escapeHtml((comparison.current_preview || []).join(" "))}</strong>
                </div>
              </div>
            ` : `
              <div class="small" style="margin-top:10px;">No alternate variant yet. Regenerate to compare this draft against the previous version.</div>
            `}
          </div>
        </div>
        <div class="preview-hero">
          ${image ? `<img class="preview-image" src="${escapeHtml(image)}" alt="${escapeHtml(payload.trend.title)}">` : `<div class="preview-image"></div>`}
          <div>
            <div class="kicker">${escapeHtml(payload.brief.topic_bucket)} · ${escapeHtml(payload.brief.fatigue.level || "fresh")}</div>
            <h3 style="margin-top:6px;">${escapeHtml(payload.trend.title)}</h3>
            <div class="muted" style="margin-top:8px;">${escapeHtml(payload.brief.context || "")}</div>
            <div style="margin-top:10px;">
              <span class="pill">${escapeHtml(twitter.mode)}</span>
              <span class="pill">${escapeHtml(twitter.voice)}</span>
            </div>
          </div>
        </div>
        <div class="source-list">
          <div class="kicker">Preferred sources</div>
          <div class="mix-strip">
            <span class="pill good">independent ${escapeHtml(advisory.source_strength?.independent_count ?? 0)}</span>
            <span class="pill">wire ${escapeHtml((sourceDetails.filter((source) => source.category === "wire")).length)}</span>
            <span class="pill warn">mainstream ${escapeHtml(advisory.source_strength?.mainstream_count ?? 0)}</span>
          </div>
          ${sourceDetails.map((source) => `
            <div class="source">
              <div class="source-row">
                <div>
                  <div><strong>${escapeHtml(source.title || source.domain)}</strong></div>
                  <div class="small">${escapeHtml(source.domain || "")} · ${escapeHtml(source.credibility_tier || "unknown")} · ${escapeHtml(source.published || "")}</div>
                </div>
                <div class="source-tags">
                  <span class="pill ${source.category === "independent" ? "good" : source.category === "mainstream" ? "warn" : ""}">${escapeHtml(source.category || "unknown")}</span>
                </div>
              </div>
              <div class="small"><a href="${escapeHtml(source.url)}" target="_blank">${escapeHtml(source.url)}</a></div>
            </div>
          `).join("")}
        </div>
        ${threadEditors}
        <div class="studio-actions">
          ${advisory.mainstream_heavy ? '<button class="secondary" id="independentAngle">Stronger Independent Angle</button>' : ''}
          <button class="secondary" id="regenerateSession">Regenerate</button>
          <button class="secondary" id="saveDraft">Save edits</button>
          <button class="secondary" id="skipSession">Skip</button>
          <button class="action" id="approveDryRun">Approve only</button>
          <button class="action" id="publishSession">Approve & publish</button>
        </div>
        <div class="status-note">Session status: ${escapeHtml(payload.status)} · Last action: ${escapeHtml(payload.last_action || "generated")}</div>
      `;
    }

    function bindPreviewActions() {
      const collectTexts = () => Array.from(document.querySelectorAll("textarea.editor")).map((node) => node.value.trim());

      document.getElementById("saveDraft")?.addEventListener("click", async () => {
        const texts = collectTexts();
        await fetch("/api/session/edit", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId, texts }),
        });
        await loadDashboard();
        await loadSession(selectedSessionId);
      });

      document.getElementById("independentAngle")?.addEventListener("click", async () => {
        const texts = collectTexts();
        await fetch("/api/session/independent-angle", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId, texts }),
        });
        await loadDashboard();
        await loadSession(selectedSessionId);
      });

      document.getElementById("regenerateSession")?.addEventListener("click", async () => {
        await fetch("/api/session/regenerate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId }),
        });
        await loadDashboard();
        await loadSession(selectedSessionId);
      });

      document.getElementById("skipSession")?.addEventListener("click", async () => {
        await fetch("/api/session/skip", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId }),
        });
        await loadDashboard();
        await loadSession(selectedSessionId);
      });

      document.getElementById("approveDryRun")?.addEventListener("click", async () => {
        const texts = collectTexts();
        const response = await fetch("/api/session/approve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId, texts, publish: false }),
        });
        await response.json();
        await loadDashboard();
        await loadSession(selectedSessionId);
      });

      document.getElementById("publishSession")?.addEventListener("click", async () => {
        const texts = collectTexts();
        const response = await fetch("/api/session/approve", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: selectedSessionId, texts, publish: true }),
        });
        await response.json();
        await loadDashboard();
        await loadSession(selectedSessionId);
      });
    }

    async function createPreviewSession(trend) {
      document.querySelectorAll(".tab").forEach((tab) => tab.classList.remove("active"));
      document.querySelectorAll(".view").forEach((view) => view.classList.remove("active"));
      document.querySelector('[data-tab="studio"]').classList.add("active");
      document.getElementById("studioView").classList.add("active");
      document.getElementById("previewTitle").textContent = trend.title;
      document.getElementById("preview").innerHTML = '<div class="small">Generating preview…</div>';
      const response = await fetch("/api/session/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(trend),
      });
      const payload = await response.json();
      selectedSessionId = payload.id;
      renderQueue(dashboardData?.studio_queue || []);
      await loadDashboard();
      await loadSession(selectedSessionId);
    }

    async function loadSession(sessionId) {
      const response = await fetch(`/api/session?id=${encodeURIComponent(sessionId)}`);
      const payload = await response.json();
      selectedSessionId = payload.id;
      document.getElementById("previewTitle").textContent = payload.trend.title;
      document.getElementById("preview").innerHTML = previewMarkup(payload);
      bindPreviewActions();
    }

    async function loadDashboard() {
      const response = await fetch("/api/data");
      dashboardData = await response.json();
      renderSummary(dashboardData.summary);
      renderLearning(dashboardData.learning);
      renderSourceSettings(dashboardData.source_settings);
      populateFilters(dashboardData.summary);
      renderRuns(dashboardData.runs);
      renderTweets(dashboardData.tweets);
      const queue = dashboardData.studio_queue || [];
      if (!selectedSessionId || !queue.some((item) => item.id === selectedSessionId)) {
        selectedSessionId = queue[0]?.id || null;
      }
      renderQueue(queue);
      if (selectedSessionId) {
        await loadSession(selectedSessionId);
      } else {
        document.getElementById("previewTitle").textContent = "Pick a live trend";
        document.getElementById("preview").innerHTML = "";
      }
    }

    async function loadTrends() {
      const response = await fetch("/api/trends?limit=8");
      trendData = await response.json();
      renderTrends(trendData);
    }

    document.querySelectorAll(".tab").forEach((button) => {
      button.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach((tab) => tab.classList.remove("active"));
        document.querySelectorAll(".view").forEach((view) => view.classList.remove("active"));
        button.classList.add("active");
        document.getElementById(`${button.dataset.tab}View`).classList.add("active");
      });
    });

    ["modeFilter", "bucketFilter", "voiceFilter"].forEach((id) => {
      document.getElementById(id).addEventListener("change", () => renderRuns(dashboardData.runs));
    });

    document.getElementById("refreshTrends").addEventListener("click", loadTrends);
    document.getElementById("sourceMode").addEventListener("change", async (event) => {
      await fetch("/api/source-preference", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: event.target.value }),
      });
      await loadDashboard();
    });
    document.getElementById("refreshLearning").addEventListener("click", async () => {
      await fetch("/api/learning/refresh", { method: "POST" });
      await loadDashboard();
    });
    document.getElementById("latestMode").addEventListener("click", () => {
      historyMode = "latest";
      document.getElementById("latestMode").classList.add("active");
      document.getElementById("historyMode").classList.remove("active");
      renderRuns(dashboardData.runs);
    });
    document.getElementById("historyMode").addEventListener("click", () => {
      historyMode = "history";
      document.getElementById("historyMode").classList.add("active");
      document.getElementById("latestMode").classList.remove("active");
      renderRuns(dashboardData.runs);
    });

    loadDashboard();
    loadTrends();
    setInterval(loadDashboard, refreshMs);
  </script>
</body>
</html>
""".replace("__REFRESH_MS__", str(REFRESH_MS))


class DashboardHandler(BaseHTTPRequestHandler):
    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: object, status: int = 200) -> None:
        self._send(status, "application/json; charset=utf-8", json.dumps(payload, default=str).encode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path in {"/", "/index.html"}:
            self._send(200, "text/html; charset=utf-8", HTML.encode("utf-8"))
            return
        if path == "/api/data":
            self._send_json(_build_payload())
            return
        if path == "/api/trends":
            query = parse_qs(parsed.query)
            limit = int(query.get("limit", ["8"])[0])
            self._send_json(_serialize_trends(limit=limit))
            return
        if path == "/api/session":
            query = parse_qs(parsed.query)
            session_id = query.get("id", [""])[0]
            self._send_json(_serialize_session(_get_session(session_id)))
            return
        self._send(404, "text/plain; charset=utf-8", b"Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")

            if parsed.path == "/api/learning/refresh":
                self._send_json(save_learning_state())
                return

            if parsed.path == "/api/source-preference":
                self._send_json(save_source_settings(body.get("mode", "")))
                return

            if parsed.path == "/api/session/create":
                trend = _parse_preview_request(body)
                session = _create_studio_session(trend)
                self._send_json(_serialize_session(session))
                return

            if parsed.path == "/api/session/regenerate":
                session = _get_session(body.get("session_id", ""))
                _capture_variant(session, "pre-regenerate")
                session["brief"] = research_topic(session["trend"])
                session["content"] = generate_all_content(session["trend"], session["brief"])
                session["status"] = "draft"
                _touch_session(session, "regenerated")
                self._send_json(_serialize_session(session))
                return

            if parsed.path == "/api/session/independent-angle":
                session = _get_session(body.get("session_id", ""))
                texts = body.get("texts", [])
                twitter = session["content"].get("twitter", {})
                twitter = _apply_text_edits_to_twitter_payload(twitter, texts)
                session["content"]["twitter"] = twitter
                _force_independent_refresh(session, texts, label="stronger independent angle")
                session["status"] = "draft"
                _touch_session(session, "independent-angle")
                self._send_json(_serialize_session(session))
                return

            if parsed.path == "/api/session/edit":
                session = _get_session(body.get("session_id", ""))
                texts = body.get("texts", [])
                twitter = session["content"].get("twitter", {})
                twitter = _apply_text_edits_to_twitter_payload(twitter, texts)
                session["content"]["twitter"] = twitter
                session["status"] = "edited"
                _touch_session(session, "edited")
                self._send_json(_serialize_session(session))
                return

            if parsed.path == "/api/session/skip":
                session = _get_session(body.get("session_id", ""))
                session["status"] = "skipped"
                _touch_session(session, "skipped")
                result = _save_studio_result(session, approved=False, publish_results={})
                self._send_json({"session": _serialize_session(session), "result": result})
                return

            if parsed.path == "/api/session/approve":
                session = _get_session(body.get("session_id", ""))
                texts = body.get("texts", [])
                twitter = session["content"].get("twitter", {})
                twitter = _apply_text_edits_to_twitter_payload(twitter, texts)
                session["content"]["twitter"] = twitter
                _refresh_session_if_mainstream_heavy(session, texts)
                publish = bool(body.get("publish"))
                publish_results = _publish(session["content"], dry_run=not publish)
                session["status"] = "published" if publish else "approved"
                _touch_session(session, "published" if publish else "approved")
                result = _save_studio_result(session, approved=True, publish_results=publish_results)
                self._send_json({"session": _serialize_session(session), "result": result})
                return

            if parsed.path == "/api/preview":
                trend = _parse_preview_request(body)
                brief = research_topic(trend)
                content = generate_all_content(trend, brief)
                self._send_json({
                    "trend": asdict(trend),
                    "brief": asdict(brief),
                    "content": content,
                })
                return

            self._send(404, "text/plain; charset=utf-8", b"Not found")
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)


def main() -> None:
    port = 8000
    if "--port" in sys.argv:
        idx = sys.argv.index("--port")
        if idx + 1 < len(sys.argv):
            port = int(sys.argv[idx + 1])

    server = ThreadingHTTPServer(("127.0.0.1", port), DashboardHandler)
    print(f"Dashboard running at http://127.0.0.1:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
