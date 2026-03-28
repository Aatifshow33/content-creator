"""
OpenAI-powered content generator.

Uses research briefs to generate fact-based, platform-optimized content.
"""

import logging
import os
import random
import re
from datetime import date
from openai import OpenAI

from config import Config
from learning import learning_guidance_for_generation, load_learning_state
from intelligence import get_source_preference_mode, source_sort_key
from trends import Trend
from researcher import ResearchBrief

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an elite geopolitical writer for a high-signal current affairs account.

Your job is not to sound viral. Your job is to sound like someone who actually understands the situation.

Your style:
- Situation-aware, concrete, and analytically sharp
- Grounded in the latest reported development, not generic opinion
- Specific about actors, places, institutions, and stakes
- Capable of uncertainty: you distinguish confirmed facts from emerging reports
- Never padded with empty pundit phrasing or fake gravitas

IMPORTANT:
- You will be given a RESEARCH BRIEF with real, current facts. Use those facts.
- Do NOT invent events, names, quotes, casualty counts, motives, or timelines.
- If the brief is thin, write narrowly and cautiously rather than filling space with generic commentary."""

VOICE_PROMPTS = {
    "analyst": "Sound like a high-signal geopolitical analyst: precise, calm, strategic, fact-dense.",
    "explainer": "Sound like a sharp explainer: clear, memorable, accessible, but still authoritative.",
    "urgent": "Sound urgent and timely without becoming sensational. Lead with what changed and why it matters.",
    "measured": "Sound measured and sober. Attribute emerging facts carefully and avoid overclaiming.",
}

EDITORIAL_RULES = """Editorial rules:
- Use specific names, dates, places, or institutions when available.
- Prefer verified facts from the brief and the listed sources.
- Do not invent casualty counts, quotes, or motive.
- If a fact is new, disputed, or still emerging, you may mention it only with cautious attribution such as 'reportedly', 'according to', or 'preliminary reports indicate'.
- Avoid absolute certainty when facts are still developing.
- Avoid stale filler like 'this is huge' or 'the world is watching'.
- Do not write like a generic pundit. Every post should make clear what changed, who is involved, and why it matters now."""

GENERIC_TWEET_PHRASES = [
    "this is huge",
    "the world is watching",
    "everything just changed",
    "one to watch",
    "make no mistake",
    "let that sink in",
    "this says a lot",
    "worth watching",
    "the real story",
    "the bigger story",
    "the bigger question",
    "this tells you everything",
]

SOFT_ABSTRACT_OPENINGS = [
    "the important shift",
    "the shift here",
    "the bigger story",
    "the bigger question",
    "what this does is",
    "what this means is",
    "the signal here",
    "the notable shift",
]

WEAK_ENDING_PATTERNS = [
    r"\breportedly\.$",
    r"\bhit\.$",
    r"\bstrikes?\.$",
    r"\battacks?\.$",
    r"\bpressing\.$",
    r"\bpushing\.$",
    r"\bquit\.$",
]

SINGLE_TWEET_TEMPLATES = [
    "development_lede",
    "strategic_implication",
    "risk_frame",
    "actor_signal",
]

SOURCE_LINK_TEMPLATES = [
    "verified_development",
    "source_anchored_implication",
    "agreement_or_move",
    "watch_this_signal",
]

TEMPLATE_INSTRUCTIONS = {
    "development_lede": "Start by naming the concrete new development in the first 6-10 words. Do not start with the person's travel, visit, or generic action.",
    "strategic_implication": "Start with the implication first, using a phrase like 'What this does is' or 'The shift here is' without sounding cheesy.",
    "risk_frame": "Start with the immediate risk or exposure created by the development, not with the actor's travel or meeting.",
    "actor_signal": "Start with what the actor's move or warning signals, not with 'X just did Y'.",
    "verified_development": "Start with the verified new development itself. Do not begin with 'X's tour' or 'X used'.",
    "source_anchored_implication": "Start with what the source confirms, then give the implication in the second clause.",
    "agreement_or_move": "Lead with the signed deal, warning, strike, or move itself. Do not lead with biography or travel framing.",
    "watch_this_signal": "Lead with the signal this sends about the next phase of the situation, then anchor it to the reported development.",
}


def _get_client() -> OpenAI:
    """Build the OpenAI client lazily so fresh env values are respected on each run."""
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY", Config.OPENAI_API_KEY))


def _generate(messages: list[dict]) -> str:
    response = _get_client().chat.completions.create(
        model=Config.OPENAI_MODEL,
        max_completion_tokens=4096,
        messages=[{"role": "system", "content": SYSTEM_PROMPT}] + messages,
    )
    return (response.choices[0].message.content or "").strip()


def _normalize_output(text: str) -> str:
    """Normalize model output to a cleaner single string."""
    cleaned = text.strip().strip('"').strip("'").strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


def _coerce_tweet(text: str, fallback_topic: str) -> str:
    """Keep tweet-like outputs compact and within the hard X limit."""
    cleaned = _normalize_output(text).replace("\n", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = f"{fallback_topic} #geopolitics"
    if len(cleaned) <= 280:
        return cleaned

    truncated = cleaned[:280].rstrip()
    if truncated and truncated[-1].isalnum():
        truncated = re.sub(r"\s+\S*$", "", truncated).rstrip()
    return truncated or cleaned[:280].rstrip()


def _choose_voice() -> str:
    choices = Config.CONTENT_VOICES or ["analyst"]
    learning = load_learning_state()
    learned_order = learning.get("preferences", {}).get("voice_order", [])
    for preferred in learned_order:
        if preferred in choices:
            return preferred
    return random.choice(choices)


def _choose_twitter_format(brief: ResearchBrief) -> str:
    choices = Config.TWITTER_FORMATS or ["single"]
    learning = load_learning_state()
    learned_order = learning.get("preferences", {}).get("mode_order", [])
    if _is_mainstream_heavy(brief) and "source_link" in choices:
        return "source_link"
    if brief.fatigue.get("level") == "high" and "source_link" in choices:
        return "source_link"
    if brief.topic_bucket in {"conflict", "humanitarian"} and "thread" in choices:
        return random.choice(["thread", "single"])
    for preferred in learned_order:
        if preferred in choices:
            return preferred
    return random.choice(choices)


def _short_source_urls(brief: ResearchBrief, limit: int = 2) -> list[str]:
    urls = []
    for item in _preferred_sources(brief, limit=max(limit, 3)):
        url = item.get("url", "")
        if url and url not in urls:
            urls.append(url)
        if len(urls) >= limit:
            break
    if len(urls) < limit:
        for url in brief.sources:
            if url and url not in urls:
                urls.append(url)
            if len(urls) >= limit:
                break
    return urls


def _preferred_sources(brief: ResearchBrief, limit: int = 3) -> list[dict]:
    """Return a diversified set of preferred sources according to the source-bias mode."""
    ranked = sorted(brief.source_details, key=source_sort_key)
    if not ranked:
        return []

    diversified = []
    seen_domains = set()
    seen_categories = set()

    preferred_category_orders = {
        "independent-first": ["independent", "wire", "established", "unknown", "mainstream"],
        "balanced": ["independent", "wire", "established", "unknown", "mainstream"],
        "wire-first": ["wire", "independent", "established", "unknown", "mainstream"],
    }
    category_order = preferred_category_orders.get(get_source_preference_mode(), preferred_category_orders["independent-first"])

    for category in category_order:
        for item in ranked:
            domain = item.get("domain", "")
            item_category = item.get("category", "unknown")
            if item_category != category or domain in seen_domains:
                continue
            diversified.append(item)
            seen_domains.add(domain)
            seen_categories.add(item_category)
            break
        if len(diversified) >= limit:
            return diversified[:limit]

    for item in ranked:
        domain = item.get("domain", "")
        if domain in seen_domains:
            continue
        diversified.append(item)
        seen_domains.add(domain)
        if len(diversified) >= limit:
            break

    return diversified[:limit]


def _source_counts(brief: ResearchBrief) -> dict[str, int]:
    counts = {"independent": 0, "wire": 0, "mainstream": 0, "other": 0}
    for item in brief.source_details:
        category = item.get("category", "unknown")
        if category in counts:
            counts[category] += 1
        else:
            counts["other"] += 1
    return counts


def _is_mainstream_heavy(brief: ResearchBrief) -> bool:
    counts = _source_counts(brief)
    if get_source_preference_mode() != "independent-first":
        return False
    return counts["mainstream"] > counts["independent"]


def _source_prompt_bias(brief: ResearchBrief) -> str:
    counts = _source_counts(brief)
    mode = get_source_preference_mode()
    preferred_sources = _preferred_sources(brief, limit=3)
    lines = [
        f"Source preference mode: {mode}.",
        (
            f"Current source mix: independent={counts['independent']}, "
            f"wire={counts['wire']}, mainstream={counts['mainstream']}."
        ),
        "Prefer independent reporting angles first when they are supported by the brief.",
        "Use wire services as factual anchors, not as the dominant editorial framing.",
        "Aim for source diversity: prefer one strong reporting source, one factual anchor, and one distinct analytical angle when the brief supports it.",
    ]
    if preferred_sources:
        lines.append(
            "Current preferred source mix: " +
            ", ".join(f"{item.get('domain', '')} ({item.get('category', 'unknown')})" for item in preferred_sources)
        )
    if _is_mainstream_heavy(brief):
        lines.append("The current brief leans mainstream-heavy, so push harder toward the independent-source angle and cite the strongest non-mainstream source first.")
    return "\n".join(lines)


def _validate_tweet_text(text: str) -> str:
    """Apply small cleanup passes to tweet text."""
    cleaned = _normalize_output(text).replace("\n", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"(#\w+)(?:\s+\1\b)+", r"\1", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:Verified|Source|Sources)\s*:\s*$", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned


def _briefing_snapshot(trend: Trend, brief: ResearchBrief) -> str:
    """Build a compact, situation-aware snapshot for the writer."""
    facts = [line.strip("- ").strip() for line in brief.key_facts.splitlines() if line.strip()][:5]
    facts_block = "\n".join(f"- {fact}" for fact in facts) if facts else f"- {trend.title}"
    sources = _preferred_sources(brief, limit=3)
    source_block = ", ".join(
        f"{item.get('domain', '')} ({item.get('category', 'unknown')})"
        for item in sources
    ) or "No preferred sources available"
    return f"""TODAY'S DATE:
{date.today().isoformat()}

SITUATION SNAPSHOT:
- Topic bucket: {brief.topic_bucket}
- Fatigue level: {brief.fatigue.get('level', 'fresh')}
- Main story: {trend.title}
- What changed: {brief.what_changed}
- Main actors: {brief.main_actors}
- Immediate risk: {brief.immediate_risk}
- Why now: {brief.why_now}
- What is still uncertain: {brief.uncertainties}
- Context: {brief.context}

KEY REPORTED DEVELOPMENTS:
{facts_block}

BEST SOURCE MIX:
{source_block}
"""


def _pick_template(options: list[str], brief: ResearchBrief, mode: str) -> str:
    """Choose a writing template while avoiding recent overuse."""
    learning = load_learning_state()
    recent_texts = " ".join(learning.get("recent_texts", [])[:6]).lower()
    preferred = list(options)

    if mode == "source_link" and "agreement" in (brief.what_changed or "").lower():
        preferred = ["agreement_or_move", "verified_development", "source_anchored_implication", "watch_this_signal"]
    elif mode == "single" and brief.fatigue.get("level") == "high":
        preferred = ["risk_frame", "strategic_implication", "development_lede", "actor_signal"]

    for template in preferred:
        if template.replace("_", " ") not in recent_texts:
            return template
    return random.choice(options)


def _tweet_quality_flags(text: str, trend: Trend, brief: ResearchBrief) -> list[str]:
    """Heuristics for catching generic or fake-sounding drafts."""
    lowered = text.lower()
    flags = []
    learning = load_learning_state()

    for phrase in GENERIC_TWEET_PHRASES:
        if phrase in lowered:
            flags.append(f"uses generic phrase '{phrase}'")
            break

    has_anchor = any(
        token in lowered
        for token in [t.lower() for t in _significant_tokens_for_quality(trend, brief)]
    )
    if not has_anchor:
        flags.append("lacks a concrete actor, place, or issue from the brief")

    if len(text.split()) < 10:
        flags.append("too short to carry real analytical content")

    if "?" in text and len(text.split()) < 18:
        flags.append("leans on a vague rhetorical question instead of reporting the situation")

    current_opening = " ".join(re.findall(r"\w+", lowered)[:8])
    for recent in learning.get("recent_texts", [])[:5]:
        recent_opening = " ".join(re.findall(r"\w+", recent.lower())[:8])
        if current_opening and current_opening == recent_opening:
            flags.append("reuses the opening pattern of a recent post")
            break

    return flags


def _significant_tokens_for_quality(trend: Trend, brief: ResearchBrief) -> list[str]:
    tokens = []
    tokens.extend(re.findall(r"\b[A-Z][a-zA-Z][a-zA-Z]+\b", trend.title))
    for line in brief.key_facts.splitlines()[:4]:
        tokens.extend(re.findall(r"\b[A-Z][a-zA-Z][a-zA-Z]+\b", line))
    for line in [brief.what_changed, brief.main_actors, brief.immediate_risk, brief.why_now]:
        tokens.extend(re.findall(r"\b[A-Z][a-zA-Z][a-zA-Z]+\b", line))
    return [token for token in tokens if len(token) > 3][:8]


def _candidate_score(text: str, trend: Trend, brief: ResearchBrief) -> int:
    """Prefer concrete, non-generic candidates with stronger anchors."""
    score = 0
    lowered = text.lower()
    flags = _tweet_quality_flags(text, trend, brief)
    score -= len(flags) * 8

    tokens = _significant_tokens_for_quality(trend, brief)
    score += sum(1 for token in tokens if token.lower() in lowered) * 3

    if any(char.isdigit() for char in text):
        score += 2
    if len(text.split()) >= 14:
        score += 2
    if ":" in text:
        score += 1
    if "reportedly" in lowered or "according to" in lowered:
        score += 1
    for phrase in SOFT_ABSTRACT_OPENINGS:
        if lowered.startswith(phrase):
            score -= 6
            break
    for pattern in WEAK_ENDING_PATTERNS:
        if re.search(pattern, lowered):
            score -= 10
            break
    if len(text) > 260:
        score -= 3
    return score


def _extract_candidates(raw: str) -> list[str]:
    candidates = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^(?:CANDIDATE|OPTION)\s*\d+\s*:", stripped, flags=re.IGNORECASE):
            candidates.append(stripped.split(":", 1)[1].strip())
        elif re.match(r"^\d+\.\s+", stripped):
            candidates.append(re.sub(r"^\d+\.\s+", "", stripped).strip())
    if not candidates:
        blocks = [block.strip() for block in raw.split("\n\n") if block.strip()]
        candidates.extend(blocks[:5])
    return [_validate_tweet_text(candidate) for candidate in candidates if candidate.strip()]


def _generate_ranked_tweet(base_prompt: str, trend: Trend, brief: ResearchBrief) -> str:
    """Generate multiple candidates and pick the strongest one."""
    candidate_prompt = f"""{base_prompt}

Return exactly 4 different candidate tweets.
Make them materially different in opening structure and sentence rhythm.

Format:
CANDIDATE 1: ...
CANDIDATE 2: ...
CANDIDATE 3: ...
CANDIDATE 4: ...
"""
    raw = _generate([{"role": "user", "content": candidate_prompt}])
    candidates = _extract_candidates(raw)
    if not candidates:
        candidates = [_validate_tweet_text(_generate([{"role": "user", "content": base_prompt}]))]

    scored = sorted(
        ((candidate, _candidate_score(candidate, trend, brief)) for candidate in candidates),
        key=lambda item: item[1],
        reverse=True,
    )
    best = scored[0][0]
    flags = _tweet_quality_flags(best, trend, brief)
    if not flags:
        return _coerce_tweet(best, trend.title)

    retry_prompt = f"""{base_prompt}

The previous best candidate was still weak because it:
- """ + "\n- ".join(flags) + """

Write one improved candidate that is more concrete, less generic, and uses a different opening structure.
Output ONLY the tweet text.
"""
    revised = _validate_tweet_text(_generate([{"role": "user", "content": retry_prompt}]))
    revised_score = _candidate_score(revised, trend, brief)
    if revised_score >= scored[0][1]:
        return _coerce_tweet(revised, trend.title)
    return _coerce_tweet(best, trend.title)


def _coerce_tweet_with_reserved_suffix(text: str, fallback_topic: str, suffix: str) -> str:
    """Fit tweet text while reserving space for a required suffix such as a URL."""
    suffix = suffix.strip()
    if not suffix:
        return _coerce_tweet(text, fallback_topic)

    cleaned = _validate_tweet_text(text)
    # Keep aggressive headroom so source-link tweets stay clean and simple.
    reserved = len(suffix) + 32
    max_base_len = max(0, 280 - reserved)
    if len(cleaned) > max_base_len:
        cleaned = cleaned[:max_base_len].rstrip()
        sentence_cut = cleaned.rfind(". ")
        if sentence_cut >= 80:
            cleaned = cleaned[: sentence_cut + 1].rstrip()
        if cleaned and cleaned[-1].isalnum():
            cleaned = re.sub(r"\s+\S*$", "", cleaned).rstrip()
    cleaned = re.sub(
        r"(?:\b(?:is|are|was|were|and|but|or|to|into|of|for|with|from|about|on|at|by|as|than|that|which|while|after|amid|during)\b[\s,:;-]*)+$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).rstrip()
    if "." in cleaned:
        last_period = cleaned.rfind(".")
        if last_period >= 70:
            cleaned = cleaned[: last_period + 1].rstrip()
    elif cleaned and cleaned[-1] not in ".!?":
        cleaned = re.sub(r"(?:\s+\S+){1,3}$", "", cleaned).rstrip(" ,;:-")
        if cleaned and cleaned[-1] not in ".!?":
            cleaned = f"{cleaned}."
    for pattern in WEAK_ENDING_PATTERNS:
        if re.search(pattern, cleaned.lower()):
            cleaned = re.sub(r"(?:\s+\S+){1,4}$", "", cleaned).rstrip(" ,;:-")
            if cleaned and cleaned[-1] not in ".!?":
                cleaned = f"{cleaned}."
            break
    if not cleaned:
        cleaned = fallback_topic[:max_base_len].rstrip()
    return f"{cleaned} {suffix}".strip()


def _build_image_brief(trend: Trend, brief: ResearchBrief) -> dict:
    """Build image metadata for preview/publishing."""
    source_caption = next(
        (
            item.get("title", "")
            for item in brief.source_details
            if item.get("url") == brief.lead_image_url or item.get("image_url") == brief.lead_image_url
        ),
        "",
    )
    return {
        "image_url": brief.lead_image_url or trend.image_url,
        "alt_text": f"Visual for {trend.title}",
        "source_caption": source_caption,
        "prompt": f"Editorial news image illustrating: {trend.title}. Grounded, documentary tone, no text overlay.",
    }


def _thread_roles(posts: list[str]) -> list[dict]:
    """Label each tweet in a thread so the UI can show structure clearly."""
    role_names = ["hook", "context", "what_to_watch", "source_close", "final_note"]
    labeled = []
    for idx, post in enumerate(posts):
        labeled.append({
            "role": role_names[idx] if idx < len(role_names) else f"part_{idx + 1}",
            "text": post,
        })
    return labeled


def _extract_structured_content(raw: str, sections: list[str], body_label: str) -> dict[str, str]:
    """Parse simple TITLE:/META:/BODY: style model outputs safely."""
    result = {section.lower(): "" for section in sections}
    body_lines = []
    current_section = body_label.lower()

    for line in raw.splitlines():
        matched_section = None
        for section in sections:
            prefix = f"{section}:"
            if line.startswith(prefix):
                matched_section = section.lower()
                result[matched_section] = line.replace(prefix, "", 1).strip()
                current_section = matched_section
                break
        if matched_section is None:
            if current_section == body_label.lower():
                body_lines.append(line)
            elif line.strip() and not result[current_section]:
                result[current_section] = line.strip()

    result[body_label.lower()] = "\n".join(body_lines).strip() or raw.strip()
    return result


def _generate_single_tweet(trend: Trend, brief: ResearchBrief, voice: str) -> str:
    template = _pick_template(SINGLE_TWEET_TEMPLATES, brief, mode="single")
    prompt = f"""Write a Twitter/X post about this topic: "{trend.title}"

{_briefing_snapshot(trend, brief)}

RESEARCH BRIEF (use these real facts):
{brief.key_facts}

CONTEXT:
{brief.context}

SUGGESTED ANGLES:
{brief.angles}

VOICE:
{VOICE_PROMPTS.get(voice, VOICE_PROMPTS["analyst"])}

{learning_guidance_for_generation()}

{_source_prompt_bias(brief)}

{EDITORIAL_RULES}

WRITING TEMPLATE:
{template}
Specific instruction:
{TEMPLATE_INSTRUCTIONS[template]}

Requirements:
- Maximum 280 characters total
- Lead with the most important concrete development, not a generic opinion
- Use a fresh opening structure that does not mimic recent posts
- Reference real events, names, or developments from the research
- Include 1-3 relevant hashtags
- Make clear what changed and why it matters now
- Sound like a sharp political analyst, not a news aggregator or generic pundit
- NO affiliate links, NO promotional language
- Pick the most compelling angle from the suggestions above

Output ONLY the tweet text, nothing else."""

    return _generate_ranked_tweet(prompt, trend, brief)


def _generate_source_link_tweet(trend: Trend, brief: ResearchBrief, voice: str) -> str:
    preferred = _preferred_sources(brief, limit=1)
    source_url = preferred[0]["url"] if preferred else ""
    source_domain = preferred[0].get("domain", "") if preferred else ""
    template = _pick_template(SOURCE_LINK_TEMPLATES, brief, mode="source_link")
    prompt = f"""Write a Twitter/X post about this topic: "{trend.title}"

{_briefing_snapshot(trend, brief)}

RESEARCH BRIEF (use these real facts):
{brief.key_facts}

CONTEXT:
{brief.context}

VOICE:
{VOICE_PROMPTS.get(voice, VOICE_PROMPTS["analyst"])}

{learning_guidance_for_generation()}

{_source_prompt_bias(brief)}

PRIMARY VERIFIED SOURCE URL TO INCLUDE:
{source_url}
PRIMARY SOURCE DOMAIN TO PRIVILEGE:
{source_domain}

{EDITORIAL_RULES}

WRITING TEMPLATE:
{template}
Specific instruction:
{TEMPLATE_INSTRUCTIONS[template]}

Requirements:
- Maximum 170 characters before the source URL
- The final post will append the source URL
- Lead with a specific fact or consequence from the current situation
- Use a fresh opening structure that does not mimic recent posts
- Keep the tone tighter and more hard-news than a single-tweet analytical take
- Avoid soft abstract openings like 'the shift here' or 'what this means is'
- Prefer named actors, signed deals, warnings, strikes, treaty moves, or direct policy changes in the opening clause
- Prefer one clean sentence over two clauses if space gets tight
- Mention that the source is verified or point readers to the source naturally
- If an independent source is available, let that source anchor the framing
- Include at most 2 hashtags
- Do not paste any URL inside the generated text

Output ONLY the tweet text, nothing else."""

    base = _generate_ranked_tweet(prompt, trend, brief)
    return _coerce_tweet_with_reserved_suffix(base, trend.title, source_url) if source_url else _coerce_tweet(base, trend.title)


def _generate_thread_posts(trend: Trend, brief: ResearchBrief, voice: str) -> list[str]:
    preferred_sources = _preferred_sources(brief, limit=2)
    prompt = f"""Write a 3-post Twitter/X thread about this topic: "{trend.title}"

{_briefing_snapshot(trend, brief)}

RESEARCH BRIEF:
{brief.key_facts}

CONTEXT:
{brief.context}

VOICE:
{VOICE_PROMPTS.get(voice, VOICE_PROMPTS["analyst"])}

{learning_guidance_for_generation()}

{_source_prompt_bias(brief)}

TOPIC BUCKET:
{brief.topic_bucket}

FATIGUE SIGNAL:
{brief.fatigue}

PREFERRED SOURCES:
{', '.join(source.get('domain', '') for source in preferred_sources)}

{EDITORIAL_RULES}

Requirements:
- Return exactly 3 tweets
- Each tweet must be 240 characters or less
- Tweet 1 should hook with the most important development
- Tweet 2 should add context or strategic meaning
- Tweet 3 should say what to watch next and lightly anchor to one of the preferred sources
- When possible, frame the thread through the strongest independent source rather than a mainstream recap
- Each tweet should stand on its own but flow as a thread
- Keep hashtags light: 0-2 per tweet
- Avoid generic transitions and filler commentary
- Vary the sentence openings and avoid reusing recent phrasing patterns

Format:
TWEET 1: ...
TWEET 2: ...
TWEET 3: ..."""

    raw = _normalize_output(_generate([{"role": "user", "content": prompt}]))
    posts = []
    for line in raw.splitlines():
        if ":" in line and line.upper().startswith("TWEET"):
            posts.append(line.split(":", 1)[1].strip())
    if len(posts) < 3:
        posts = [chunk.strip() for chunk in raw.split("\n\n") if chunk.strip()]
    posts = [_coerce_tweet(_validate_tweet_text(post), trend.title) for post in posts[:3]]
    if not posts:
        posts = [_generate_single_tweet(trend, brief, voice)]
    return posts


def generate_twitter_post(trend: Trend, brief: ResearchBrief) -> dict:
    """Generate a mixed-format Twitter package grounded in research."""
    voice = _choose_voice()
    format_name = _choose_twitter_format(brief)
    image = _build_image_brief(trend, brief)
    sources = _short_source_urls(brief, limit=2)
    preferred_sources = _preferred_sources(brief, limit=3)

    if format_name == "thread":
        thread_posts = _generate_thread_posts(trend, brief, voice)
        return {
            "mode": "thread",
            "voice": voice,
            "text": thread_posts[0],
            "thread": thread_posts,
            "thread_roles": _thread_roles(thread_posts),
            "source_urls": sources,
            "source_details": preferred_sources,
            "image": image,
        }

    if format_name == "source_link":
        text = _generate_source_link_tweet(trend, brief, voice)
    else:
        text = _generate_single_tweet(trend, brief, voice)

    return {
        "mode": format_name,
        "voice": voice,
        "text": text,
        "thread": [],
        "thread_roles": [],
        "source_urls": sources,
        "source_details": preferred_sources,
        "image": image,
    }


def generate_linkedin_post(trend: Trend, brief: ResearchBrief, blog_url: str = "") -> str:
    cta = f"\n\nEnd with a CTA linking to: {blog_url}" if blog_url else ""

    prompt = f"""Write a LinkedIn post about: "{trend.title}"

RESEARCH BRIEF:
{brief.key_facts}

CONTEXT:
{brief.context}

Requirements:
- 150-300 words
- Professional but engaging analytical tone
- Start with a bold statement or insight (no "I" as first word)
- Reference specific facts from the research
- Share 3 key analytical insights
- End with a question to drive comments
- Include 3-5 relevant hashtags at the end{cta}

Output ONLY the LinkedIn post text, nothing else."""

    return _normalize_output(_generate([{"role": "user", "content": prompt}]))


def generate_wordpress_post(trend: Trend, brief: ResearchBrief) -> dict:
    prompt = f"""Write a full analysis blog post about: "{trend.title}"

RESEARCH BRIEF:
{brief.key_facts}

CONTEXT:
{brief.context}

SOURCES: {', '.join(brief.sources[:3])}

Requirements:
- 800-1200 words
- SEO-friendly H2 and H3 subheadings
- Ground every claim in facts from the research brief
- Analyze causes, implications, and what to watch next
- Include "What This Means" and "What to Watch" sections
- Strong conclusion

Format:
TITLE: [SEO-optimized title]
META: [150-160 char meta description]
CONTENT:
[Full blog post in markdown]"""

    raw = _normalize_output(_generate([{"role": "user", "content": prompt}]))
    parsed = _extract_structured_content(raw, ["TITLE", "META", "CONTENT"], "CONTENT")

    title = parsed["title"] or trend.title
    meta = parsed["meta"]
    content = parsed["content"] or raw

    return {"title": title, "meta": meta, "content": content}


def generate_reddit_post(trend: Trend, brief: ResearchBrief, blog_url: str = "") -> dict:
    cta = f"\n\nEnd with a CTA to: {blog_url}" if blog_url else ""

    prompt = f"""Write a Reddit post about: "{trend.title}"

RESEARCH BRIEF:
{brief.key_facts}

CONTEXT:
{brief.context}

Requirements:
- Title: Curiosity-driven or analytical (max 300 chars)
- Body: 100-250 words with specific facts from the research
- Conversational, analytical tone
- Ask a genuine question at the end
- NO promotional links{cta}

Format:
TITLE: [post title]
BODY:
[post body]"""

    raw = _normalize_output(_generate([{"role": "user", "content": prompt}]))
    parsed = _extract_structured_content(raw, ["TITLE", "BODY"], "BODY")

    return {"title": parsed["title"] or trend.title, "body": parsed["body"] or raw}


def generate_youtube_community_post(trend: Trend, brief: ResearchBrief, blog_url: str = "") -> str:
    link = f"\n\nInclude this link at the end: {blog_url}" if blog_url else ""

    prompt = f"""Write a YouTube Community post about: "{trend.title}"

RESEARCH BRIEF:
{brief.key_facts}

CONTEXT:
{brief.context}

Requirements:
- 100-200 words
- Engaging analytical take
- Reference specific facts
- Ask a question to drive comments
- Use emojis sparingly{link}

Output ONLY the community post text, nothing else."""

    return _normalize_output(_generate([{"role": "user", "content": prompt}]))


def generate_instagram_caption(trend: Trend, brief: ResearchBrief) -> str:
    prompt = f"""Write an Instagram caption about: "{trend.title}"

RESEARCH BRIEF:
{brief.key_facts}

Requirements:
- 100-150 words
- Hook in the first line
- Analytical but accessible
- CTA (save, comment, follow)
- 20-30 relevant hashtags at the end

Output ONLY the caption text with hashtags, nothing else."""

    return _normalize_output(_generate([{"role": "user", "content": prompt}]))


def generate_all_content(trend: Trend, brief: ResearchBrief, blog_url: str = "") -> dict:
    """
    Generate content only for enabled platforms using the research brief.
    """
    enabled = [p.lower() for p in Config.ENABLED_PLATFORMS]

    logger.info(f"Generating content for: '{trend.title}'")

    content = {}

    generators = {
        "twitter": lambda: generate_twitter_post(trend, brief),
        "linkedin": lambda: generate_linkedin_post(trend, brief, blog_url),
        "wordpress": lambda: generate_wordpress_post(trend, brief),
        "reddit": lambda: generate_reddit_post(trend, brief, blog_url),
        "youtube": lambda: generate_youtube_community_post(trend, brief, blog_url),
        "instagram": lambda: generate_instagram_caption(trend, brief),
    }

    for platform, gen_func in generators.items():
        if platform not in enabled:
            continue
        try:
            content[platform] = gen_func()
            logger.info(f"  ✓ {platform.capitalize()}")
        except Exception as e:
            logger.error(f"  ✗ {platform.capitalize()} generation failed: {e}")

    return content


# ─── Follow-up Generation (for hot tweets) ──────────────────────────────────

def generate_followup_tweet(original_tweet: str, brief: ResearchBrief, style: str = "thread") -> str:
    """
    Generate a follow-up tweet for a hot topic.

    Styles:
    - "thread": continuation tweet (add new info/angle)
    - "deeper": deeper analysis of the same event
    - "counter": present the opposing view
    - "update": fresh update on the same story
    - "question": engagement-bait question to the audience
    """
    style_instructions = {
        "thread": "Write a THREAD CONTINUATION — add a new fact, angle, or insight that builds on the original tweet. Start with a connecting phrase.",
        "deeper": "Write a DEEPER ANALYSIS — go beneath the surface. What are the second-order effects? What is everyone missing?",
        "counter": "Write a COUNTERPOINT — present the strongest opposing view or the other side's perspective. Be fair but sharp.",
        "update": "Write a FRESH UPDATE — what's the latest development? What changed since the original tweet?",
        "question": "Write an ENGAGEMENT QUESTION — ask your audience a specific, thought-provoking question about this topic that makes people want to reply.",
    }

    instruction = style_instructions.get(style, style_instructions["thread"])

    prompt = f"""Your previous tweet went viral:
"{original_tweet}"

{instruction}

LATEST RESEARCH ON THIS TOPIC:
{brief.key_facts}

{brief.context}

Requirements:
- Maximum 280 characters
- Reference specific facts from the research
- Must feel like a natural continuation, not a repeat
- Same sharp analytical voice as the original
- Include 1-2 hashtags
- Do NOT repeat what the original tweet already said

Output ONLY the follow-up tweet text, nothing else."""

    return _coerce_tweet(_generate([{"role": "user", "content": prompt}]), brief.topic)


def generate_reply_to_engagement(original_tweet: str, reply_context: str, brief: ResearchBrief) -> str:
    """Generate a reply that keeps the conversation going."""
    prompt = f"""Your tweet:
"{original_tweet}"

Someone replied/engaged with this take. Generate a sharp reply that:
- Adds value (new fact or insight)
- Keeps the conversation going
- Maximum 280 characters
- References the research below

RESEARCH:
{brief.key_facts}

Output ONLY the reply text, nothing else."""

    return _coerce_tweet(_generate([{"role": "user", "content": prompt}]), brief.topic)
