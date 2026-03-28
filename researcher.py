"""
Topic Researcher — gathers real facts before content is generated.

For each trending topic, this module:
1. Uses the RSS article snippet already fetched by trends
2. Searches DuckDuckGo for additional context
3. Uses GPT to synthesize a structured research brief

The brief is then fed to the generator so content is grounded in reality.
"""

import logging
import os
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import requests

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

from newsapi import NewsApiClient
from openai import OpenAI

from config import Config
from intelligence import (
    classify_topic_bucket,
    get_source_preference_mode,
    research_cache_path,
    score_source,
    source_sort_key,
    topic_fatigue,
)
from trends import Trend

logger = logging.getLogger(__name__)
RESEARCH_CACHE_VERSION = 3

NEWSAPI_QUERY_SUFFIX = (
    ' AND ("war" OR conflict OR geopolitics OR diplomacy OR sanctions OR military OR ceasefire '
    'OR missile OR NATO OR "United Nations" OR Ukraine OR Russia OR China OR Taiwan OR Iran '
    'OR Israel OR Palestine OR Gaza OR Syria OR Yemen OR "North Korea")'
)
INDEPENDENT_NEWS_DOMAINS = [
    "responsiblestatecraft.org",
    "dropsitenews.com",
    "theintercept.com",
    "newarab.com",
    "mondoweiss.net",
    "972mag.com",
    "jacobin.com",
    "consortiumnews.com",
]
GDELT_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
THE_NEWS_API_SEARCH_URL = "https://api.thenewsapi.com/v1/news/all"


def _query_terms(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if len(token) > 2 and token not in {"the", "and", "for", "with", "from", "into", "that"}
    }


def _gdelt_query(query: str) -> str:
    return f"{query} sourcelang:english"


def _gdelt_matches_query(query: str, title: str) -> bool:
    title_norm = " ".join(re.findall(r"[a-z0-9]+", title.lower()))
    terms = _query_terms(query)
    matches = sum(1 for term in terms if re.search(r"\b" + re.escape(term) + r"\b", title_norm))
    return matches >= 1


@dataclass
class ResearchBrief:
    topic: str
    topic_bucket: str
    fatigue: dict[str, object]
    key_facts: str        # Bullet-point summary of key facts
    what_changed: str
    main_actors: str
    immediate_risk: str
    why_now: str
    uncertainties: str
    sources: list[str]    # URLs used
    source_details: list[dict[str, str]]
    context: str          # Background context
    angles: str           # Suggested tweet angles
    raw_snippets: str     # Raw text from search results
    lead_image_url: str = ""


def _cache_is_fresh(cached_at: str, max_age_minutes: int = 30) -> bool:
    """Return True when cached research is recent enough to reuse."""
    if not cached_at:
        return False
    try:
        cached_time = datetime.fromisoformat(cached_at)
    except ValueError:
        return False
    if cached_time.tzinfo is None:
        cached_time = cached_time.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - cached_time <= timedelta(minutes=max_age_minutes)


def _load_cached_brief(trend: Trend) -> ResearchBrief | None:
    """Load a recent cached brief for this topic if available."""
    cache_path = research_cache_path(trend.title)
    if not cache_path.exists():
        return None
    try:
        with open(cache_path) as handle:
            payload = json.load(handle)
        if payload.get("version") != RESEARCH_CACHE_VERSION:
            return None
        if not _cache_is_fresh(payload.get("cached_at", "")):
            return None
        brief = payload.get("brief", {})
        normalized_sources = []
        for item in brief.get("source_details", []):
            normalized_sources.append(_build_source_record(
                title=item.get("title", ""),
                url=item.get("url", ""),
                published=item.get("published", ""),
                source=item.get("source", ""),
                image_url=item.get("image_url", ""),
            ))
        brief["source_details"] = normalized_sources
        return ResearchBrief(**brief)
    except Exception:
        return None


def _save_cached_brief(trend: Trend, brief: ResearchBrief) -> None:
    """Persist research output for quick reuse on regenerations."""
    cache_path = research_cache_path(trend.title)
    payload = {
        "version": RESEARCH_CACHE_VERSION,
        "topic": trend.title,
        "cached_at": datetime.now(timezone.utc).isoformat(),
        "brief": {
            "topic": brief.topic,
            "topic_bucket": brief.topic_bucket,
            "fatigue": brief.fatigue,
            "key_facts": brief.key_facts,
            "what_changed": brief.what_changed,
            "main_actors": brief.main_actors,
            "immediate_risk": brief.immediate_risk,
            "why_now": brief.why_now,
            "uncertainties": brief.uncertainties,
            "sources": brief.sources,
            "source_details": brief.source_details,
            "context": brief.context,
            "angles": brief.angles,
            "raw_snippets": brief.raw_snippets,
            "lead_image_url": brief.lead_image_url,
        },
    }
    with open(cache_path, "w") as handle:
        json.dump(payload, handle, indent=2)


def _get_client() -> OpenAI:
    """Build the OpenAI client lazily so fresh env values are respected on each run."""
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY", Config.OPENAI_API_KEY))


def _dedupe_keep_order(items: list[str]) -> list[str]:
    """Remove duplicates while preserving original order."""
    seen = set()
    unique = []
    for item in items:
        cleaned = item.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        unique.append(cleaned)
    return unique


def _dedupe_source_details(source_details: list[dict[str, str]]) -> list[dict[str, str]]:
    """Remove duplicate source records while preserving order."""
    seen = set()
    unique = []
    for item in source_details:
        url = (item.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        unique.append(_build_source_record(
            title=item.get("title", ""),
            url=url,
            published=item.get("published", ""),
            source=item.get("source", ""),
            image_url=item.get("image_url", ""),
        ))
    return unique


def _build_source_record(
    title: str = "",
    url: str = "",
    published: str = "",
    source: str = "",
    image_url: str = "",
) -> dict[str, str]:
    source_meta = score_source(url, source)
    return {
        "title": title.strip(),
        "url": url.strip(),
        "published": published.strip(),
        "source": source.strip(),
        "image_url": image_url.strip(),
        "domain": str(source_meta["domain"]),
        "credibility_tier": str(source_meta["tier"]),
        "credibility_score": str(source_meta["score"]),
        "category": str(source_meta["category"]),
    }


def _fallback_key_facts(trend: Trend, snippets: list[str]) -> str:
    """Create a minimal fact list if synthesis output is malformed."""
    facts = [f"- Topic: {trend.title}"]
    if trend.published:
        facts.append(f"- Latest source timestamp: {trend.published}")
    if trend.description:
        facts.append(f"- RSS summary: {trend.description[:220]}")
    for snippet in snippets[:2]:
        facts.append(f"- Search result: {snippet[:220]}")
    return "\n".join(facts)


def _fallback_structured_fields(trend: Trend) -> dict[str, str]:
    summary = (trend.description or trend.title).strip()
    return {
        "what_changed": summary or trend.title,
        "main_actors": trend.title,
        "immediate_risk": "Immediate operational risk is unclear from current live sources.",
        "why_now": summary or "This topic is live and still developing.",
        "uncertainties": "Several details may still be developing and require attribution.",
    }


def _search_newsapi(
    query: str,
    page_size: int = 5,
    domains: list[str] | None = None,
) -> tuple[list[str], list[str], list[dict[str, str]]]:
    """Search NewsAPI and return snippet + URL lists."""
    if not Config.NEWS_API_KEY:
        return [], [], []

    try:
        client = NewsApiClient(api_key=Config.NEWS_API_KEY)
        response = client.get_everything(
            q=f"({query}){NEWSAPI_QUERY_SUFFIX}",
            language="en",
            sort_by="publishedAt",
            page_size=page_size,
            domains=",".join(domains) if domains else None,
        )
    except Exception as e:
        logger.info("  NewsAPI research unavailable, falling back to DDG")
        logger.debug(f"NewsAPI search failed for '{query}': {e}")
        return [], [], []

    snippets = []
    sources = []
    source_details = []
    for article in response.get("articles", []):
        title = (article.get("title") or "").strip()
        body = article.get("description") or article.get("content") or ""
        if not title and not body:
            continue
        snippets.append(f"[{title}] {body}".strip())
        if article.get("url"):
            sources.append(article["url"])
            source_details.append(_build_source_record(
                title=title,
                url=article["url"],
                published=article.get("publishedAt", "") or "",
                source=(article.get("source") or {}).get("name", "") or "NewsAPI",
                image_url=article.get("urlToImage", "") or "",
            ))

    return snippets, sources, source_details


def _search_thenewsapi(
    query: str,
    limit: int = 5,
    domains: list[str] | None = None,
) -> tuple[list[str], list[str], list[dict[str, str]]]:
    """Search TheNewsAPI as an optional NewsAPI alternative."""
    if not Config.THE_NEWS_API_TOKEN:
        return [], [], []

    params = {
        "api_token": Config.THE_NEWS_API_TOKEN,
        "search": query,
        "language": "en",
        "limit": str(limit),
        "sort": "published_at",
    }
    if domains:
        params["domains"] = ",".join(domains)

    try:
        response = requests.get(THE_NEWS_API_SEARCH_URL, params=params, timeout=8)
        response.raise_for_status()
        payload = response.json()
    except Exception as e:
        logger.info("  TheNewsAPI research unavailable, continuing to other sources")
        logger.debug(f"TheNewsAPI search failed for '{query}': {e}")
        return [], [], []

    snippets = []
    sources = []
    source_details = []
    for article in payload.get("data", []) or []:
        title = (article.get("title") or "").strip()
        body = (article.get("description") or article.get("snippet") or "").strip()
        url = (article.get("url") or "").strip()
        if not title and not body:
            continue
        snippets.append(f"[{title}] {body}".strip())
        if url:
            sources.append(url)
            source_details.append(_build_source_record(
                title=title,
                url=url,
                published=article.get("published_at", "") or "",
                source=article.get("source", "") or "TheNewsAPI",
                image_url=article.get("image_url", "") or "",
            ))

    return snippets, sources, source_details


def _search_gdelt(query: str, max_records: int = 8) -> tuple[list[str], list[str], list[dict[str, str]]]:
    """Search GDELT DOC API for article context without requiring an API key."""
    params = {
        "query": _gdelt_query(query),
        "mode": "artlist",
        "format": "json",
        "sort": "DateDesc",
        "maxrecords": str(max_records),
    }

    try:
        response = requests.get(GDELT_DOC_API, params=params, timeout=6)
        if response.status_code == 429:
            logger.debug(f"GDELT rate-limited for '{query}', skipping")
            return [], [], []
        response.raise_for_status()
        payload = response.json()
    except Exception as e:
        logger.info("  GDELT research unavailable, continuing to other sources")
        logger.debug(f"GDELT search failed for '{query}': {e}")
        return [], [], []

    snippets = []
    sources = []
    source_details = []
    for article in payload.get("articles", []) or []:
        title = (article.get("title") or "").strip()
        url = (article.get("url") or "").strip()
        body = (article.get("seendate") or "").strip()
        domain = (article.get("domain") or "GDELT").strip()
        language = (article.get("language") or "").strip().lower()
        if not title or not url:
            continue
        if language and language != "english":
            continue
        if not _gdelt_matches_query(query, title):
            continue

        snippet = f"[{title}] {domain} {body}".strip()
        snippets.append(snippet)
        sources.append(url)
        source_details.append(_build_source_record(
            title=title,
            url=url,
            published=article.get("seendate", "") or "",
            source=domain,
            image_url=article.get("socialimage", "") or "",
        ))

    return snippets, sources, source_details


def _independent_search_queries(trend: Trend) -> list[str]:
    return [
        f'{trend.title} analysis',
        f'{trend.title} independent reporting',
        f'{trend.title} geopolitics analysis',
    ]


def _diversify_source_details(source_details: list[dict[str, str]], limit: int = 5) -> list[dict[str, str]]:
    ranked = sorted(source_details, key=source_sort_key)
    if not ranked:
        return []

    diversified = []
    seen_domains = set()
    mode = get_source_preference_mode()
    category_orders = {
        "independent-first": ["independent", "wire", "established", "unknown", "mainstream"],
        "balanced": ["independent", "wire", "established", "unknown", "mainstream"],
        "wire-first": ["wire", "independent", "established", "unknown", "mainstream"],
    }
    category_order = category_orders.get(mode, category_orders["independent-first"])

    for category in category_order:
        for item in ranked:
            domain = item.get("domain", "")
            if item.get("category", "unknown") != category or domain in seen_domains:
                continue
            diversified.append(item)
            seen_domains.add(domain)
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


def research_topic(trend: Trend, force_refresh: bool = False) -> ResearchBrief:
    """
    Research a topic by combining RSS context + web search + GPT synthesis.
    """
    logger.info(f"Researching: '{trend.title}'")
    cached = None if force_refresh else _load_cached_brief(trend)
    if cached:
        logger.info("  Using cached research brief")
        return cached

    topic_bucket = classify_topic_bucket(f"{trend.title} {trend.description}")
    fatigue = topic_fatigue(trend.title, bucket=topic_bucket)

    snippets = []
    sources = []
    source_details: list[dict[str, str]] = []

    # Step 1: Use the RSS description we already have (free, instant)
    if trend.description:
        snippets.append(f"[RSS Source] {trend.title}: {trend.description}")
        if trend.url:
            sources.append(trend.url)
            source_details.append(_build_source_record(
                title=trend.title,
                url=trend.url,
                published=trend.published,
                source=trend.source,
                image_url=trend.image_url,
            ))

    # Step 2: Search for additional context
    search_queries = [
        trend.title,
        f"{trend.title} latest news today",
    ]
    independent_queries = _independent_search_queries(trend)

    gdelt_queries = [trend.title]
    for query in gdelt_queries:
        gdelt_snippets, gdelt_sources, gdelt_source_details = _search_gdelt(query)
        snippets.extend(gdelt_snippets)
        sources.extend(gdelt_sources)
        source_details.extend(gdelt_source_details)

    if len(snippets) < 3:
        fallback_gdelt_query = f"{trend.title} geopolitics"
        gdelt_snippets, gdelt_sources, gdelt_source_details = _search_gdelt(
            fallback_gdelt_query,
            max_records=5,
        )
        snippets.extend(gdelt_snippets)
        sources.extend(gdelt_sources)
        source_details.extend(gdelt_source_details)

    if Config.THE_NEWS_API_TOKEN:
        for query in independent_queries:
            api_snippets, api_sources, api_source_details = _search_thenewsapi(
                query,
                limit=4,
                domains=INDEPENDENT_NEWS_DOMAINS,
            )
            snippets.extend(api_snippets)
            sources.extend(api_sources)
            source_details.extend(api_source_details)
        for query in search_queries:
            api_snippets, api_sources, api_source_details = _search_thenewsapi(query, limit=4)
            snippets.extend(api_snippets)
            sources.extend(api_sources)
            source_details.extend(api_source_details)

    if Config.NEWS_API_KEY:
        for query in independent_queries:
            api_snippets, api_sources, api_source_details = _search_newsapi(
                query,
                page_size=4,
                domains=INDEPENDENT_NEWS_DOMAINS,
            )
            snippets.extend(api_snippets)
            sources.extend(api_sources)
            source_details.extend(api_source_details)
        for query in search_queries:
            api_snippets, api_sources, api_source_details = _search_newsapi(query)
            snippets.extend(api_snippets)
            sources.extend(api_sources)
            source_details.extend(api_source_details)

    if len(snippets) < 6:
        try:
            with DDGS() as ddgs:
                for query in independent_queries + search_queries:
                    try:
                        results = ddgs.news(query, max_results=5, timelimit="d")
                        for r in results:
                            snippet = f"[{r.get('title', '')}] {r.get('body', '')}"
                            snippets.append(snippet)
                            if r.get("url"):
                                sources.append(r["url"])
                                source_details.append(_build_source_record(
                                    title=r.get("title", "") or "",
                                    url=r["url"],
                                    source="ddg",
                                ))
                    except Exception as e:
                        logger.warning(f"Search failed for '{query}': {e}")
                        continue
        except Exception as e:
            logger.warning(f"Search engine init failed: {e}")

    raw_text = "\n\n".join(snippets[:12])

    if not raw_text.strip():
        logger.warning(f"No search results for '{trend.title}' — using trend description")
        raw_text = trend.description or trend.title

    snippets = _dedupe_keep_order(snippets)
    sources = _dedupe_keep_order(sources)
    source_details = _dedupe_source_details(source_details)
    source_details = _diversify_source_details(source_details, limit=5)
    sources = [item["url"] for item in source_details if item.get("url")] + [
        url for url in sources if url not in {item.get("url", "") for item in source_details}
    ]
    raw_text = "\n\n".join(snippets[:12])

    logger.info(f"  Gathered {len(snippets)} snippets from {len(sources)} sources")

    # Step 3: Use GPT to synthesize a research brief
    synthesis_prompt = f"""You are a geopolitical research analyst. Analyze the following search results about "{trend.title}" and produce a structured research brief.

SEARCH RESULTS:
{raw_text}

Produce the following sections:

KEY FACTS:
- List 5-8 specific, verified facts from the search results (names, dates, numbers, events)
- Only include facts that appear in the search results — do not make anything up

WHAT CHANGED:
- 1-2 sentences on the newest concrete development
- Focus on what is different right now, not generic background

MAIN ACTORS:
- 1-3 lines naming the key actors, institutions, or states involved

IMMEDIATE RISK:
- 1-2 sentences on the most immediate strategic, military, diplomatic, or humanitarian risk

WHY NOW:
- 1-2 sentences on why this matters right now

UNCERTAINTIES:
- 1-3 bullets or short lines on what is still unclear, disputed, or developing

CONTEXT:
- 2-3 sentences of background context that helps someone understand why this matters right now

TWEET ANGLES:
- Suggest 3 different angles for a sharp, engaging tweet about this topic
- Each angle should be a different perspective (e.g., strategic analysis, human impact, historical parallel)
- These should sound like a serious current-affairs writer, not a generic commentator

Be concise and factual. Do not add opinions not supported by the search results."""

    try:
        response = _get_client().chat.completions.create(
            model=Config.OPENAI_MODEL,
            max_completion_tokens=2048,
            messages=[
                {"role": "system", "content": "You are a senior geopolitical research analyst. Be precise, factual, and concise."},
                {"role": "user", "content": synthesis_prompt},
            ],
        )
        synthesis = (response.choices[0].message.content or "").strip()
    except Exception as e:
        logger.error(f"  Research synthesis failed: {e}")
        synthesis = (
            f"KEY FACTS:\n- {trend.title}\n- {trend.description}\n\n"
            f"WHAT CHANGED:\n{trend.description or trend.title}\n\n"
            f"MAIN ACTORS:\n{trend.title}\n\n"
            f"IMMEDIATE RISK:\nImmediate risk unclear from current sources.\n\n"
            f"WHY NOW:\n{trend.description or trend.title}\n\n"
            f"UNCERTAINTIES:\n- Details are still developing.\n\n"
            f"CONTEXT:\n{trend.description}\n\n"
            f"TWEET ANGLES:\n- Breaking news angle\n- Analysis angle\n- Impact angle"
        )

    # Parse sections from synthesis
    key_facts = _extract_section(synthesis, "KEY FACTS")
    what_changed = _extract_section(synthesis, "WHAT CHANGED")
    main_actors = _extract_section(synthesis, "MAIN ACTORS")
    immediate_risk = _extract_section(synthesis, "IMMEDIATE RISK")
    why_now = _extract_section(synthesis, "WHY NOW")
    uncertainties = _extract_section(synthesis, "UNCERTAINTIES")
    context = _extract_section(synthesis, "CONTEXT")
    angles = _extract_section(synthesis, "TWEET ANGLES")

    if not key_facts:
        logger.warning("  Research brief missing KEY FACTS section; using fallback facts")
        key_facts = _fallback_key_facts(trend, snippets)
    structured_fallbacks = _fallback_structured_fields(trend)
    if not what_changed:
        what_changed = structured_fallbacks["what_changed"]
    if not main_actors:
        main_actors = structured_fallbacks["main_actors"]
    if not immediate_risk:
        immediate_risk = structured_fallbacks["immediate_risk"]
    if not why_now:
        why_now = structured_fallbacks["why_now"]
    if not uncertainties:
        uncertainties = structured_fallbacks["uncertainties"]
    if not context:
        context = trend.description or "Context unavailable from current live sources."
    if not angles:
        angles = "- Strategic implications\n- Human impact\n- What to watch next"

    logger.info(f"  ✓ Research brief ready")
    brief = ResearchBrief(
        topic=trend.title,
        topic_bucket=topic_bucket,
        fatigue=fatigue,
        key_facts=key_facts,
        what_changed=what_changed,
        main_actors=main_actors,
        immediate_risk=immediate_risk,
        why_now=why_now,
        uncertainties=uncertainties,
        sources=sources[:5],
        source_details=source_details[:5],
        context=context,
        angles=angles,
        raw_snippets=raw_text[:2000],
        lead_image_url=(trend.image_url or next((item["image_url"] for item in source_details if item.get("image_url")), "")),
    )
    _save_cached_brief(trend, brief)
    return brief


def _extract_section(text: str, section_name: str) -> str:
    """Extract a named section from the synthesis output."""
    known_sections = {
        "KEY FACTS",
        "WHAT CHANGED",
        "MAIN ACTORS",
        "IMMEDIATE RISK",
        "WHY NOW",
        "UNCERTAINTIES",
        "CONTEXT",
        "TWEET ANGLES",
    }
    lines = text.split("\n")
    capturing = False
    result = []

    for line in lines:
        normalized_line = line.strip().strip("*").strip()
        header_name = normalized_line[:-1].strip().upper() if normalized_line.endswith(":") else ""

        if header_name == section_name.upper():
            capturing = True
            continue
        elif capturing and header_name in known_sections:
            break
        elif capturing:
            result.append(line)

    cleaned = "\n".join(result).strip()
    return cleaned if cleaned not in {"[]", "N/A", "None"} else ""
