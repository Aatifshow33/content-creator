"""
Live trend detection — curated sources for geopolitical news.

Sources (in priority order):
1. RSS feeds from Reuters, AP, BBC World, Al Jazeera (always fresh, free)
2. X/Twitter trending topics (via API)
3. DuckDuckGo News (backup)
4. Hardcoded fallbacks (last resort)
"""

import logging
import re
from dataclasses import dataclass, field
import requests

import feedparser
import tweepy
from newsapi import NewsApiClient

try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

from config import Config
from intelligence import get_source_preference_mode, score_source, source_sort_key

logger = logging.getLogger(__name__)
THE_NEWS_API_TOP_URL = "https://api.thenewsapi.com/v1/news/top"
THE_NEWS_API_SEARCH_URL = "https://api.thenewsapi.com/v1/news/all"


@dataclass
class Trend:
    title: str
    source: str
    score: float = 1.0
    description: str = ""
    url: str = ""
    keywords: list[str] = field(default_factory=list)
    published: str = ""  # When the article was published
    image_url: str = ""
    relevance_explanation: str = ""


# ─── RSS Feed URLs ───────────────────────────────────────────────────────────

RSS_FEEDS = {
    # Non-US-mainstream global coverage
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",

    # Geopolitics-focused
    "Foreign Affairs": "https://www.foreignaffairs.com/rss.xml",
    "War on the Rocks": "https://warontherocks.com/feed/",
}

# Keywords to filter for geopolitical/conflict relevance
GEO_STRONG_KEYWORDS = [
    "war", "conflict", "military", "troops", "attack", "strike", "bomb",
    "ceasefire", "nuclear", "sanctions", "nato", "united nations",
    "invasion", "occupation", "rebel", "insurgent", "coup",
    "russia", "ukraine", "china", "taiwan", "iran", "israel", "palestine",
    "gaza", "hamas", "hezbollah", "syria", "yemen", "houthi", "north korea",
    "missile", "drone", "airstrike", "casualties", "refugee", "humanitarian",
    "diplomat", "summit", "alliance", "treaty", "trade war",
    "geopolit", "defense", "pentagon", "kremlin", "xi jinping", "putin",
    "zelensk", "netanyahu", "weapon", "arms", "deploy", "escalat", "tension",
]

GEO_WEAK_KEYWORDS = [
    "peace", "protest", "tariff", "crisis", "election", "vote", "trump", "biden",
]

GEO_ACTOR_KEYWORDS = [
    "iran", "israel", "palestine", "gaza", "russia", "ukraine", "china", "taiwan",
    "syria", "yemen", "houthi", "hezbollah", "hamas", "north korea", "south korea",
    "nato", "united nations", "eu", "kremlin", "pentagon", "white house",
    "xi jinping", "putin", "zelensky", "zelensk", "netanyahu", "erdogan",
]

GEO_ACTION_KEYWORDS = [
    "attack", "strike", "missile", "drone", "ceasefire", "sanctions", "invasion",
    "occupation", "talks", "summit", "diplomacy", "alliance", "treaty", "troops",
    "military", "defense", "nuclear", "humanitarian", "refugee", "aid", "probe",
    "rights", "war", "conflict", "airstrike", "retaliation", "tariff", "embargo",
]

NON_GEO_KEYWORDS = [
    "oscars", "academy awards", "hollywood", "movie", "film", "tv", "television",
    "celebrity", "music", "album", "concert", "box office", "theater", "streaming",
    "football", "soccer", "basketball", "baseball", "tennis", "olympics",
    "airport", "airports", "shutdown", "stocks", "earnings", "iphone", "android",
]

SPORTS_CONTEXT_KEYWORDS = [
    "world cup", "warm-up", "goal", "goals", "friendly", "match", "defeat", "beat",
    "wins", "win", "coach", "team", "player", "players", "tournament", "league",
]

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "that", "the", "to", "with",
}

NEWSAPI_QUERY = (
    '("war" OR conflict OR geopolitics OR diplomacy OR sanctions OR military OR ceasefire '
    'OR missile OR NATO OR "United Nations" OR Ukraine OR Russia OR China OR Taiwan OR Iran '
    'OR Israel OR Palestine OR Gaza OR Syria OR Yemen OR "North Korea")'
)
GDELT_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_TRENDS_QUERIES = [
    "iran",
    "israel gaza",
    "ukraine russia",
    "china taiwan",
    "yemen houthi",
]
THE_NEWS_API_TREND_QUERIES = [
    "iran",
    "ukraine",
    "gaza",
]


def _query_terms(text: str) -> set[str]:
    """Extract meaningful query terms for source-specific matching."""
    return {
        token
        for token in _normalize_text(text).split()
        if len(token) > 2 and token not in STOPWORDS
    }


def _gdelt_query(query: str) -> str:
    """Bias GDELT toward English-language results for a focused query."""
    return f"{query} sourcelang:english"


def _gdelt_relevant(query: str, title: str, description: str = "") -> bool:
    """Use a query-aware gate so GDELT noise does not weaken global filtering."""
    score, parts = _geopolitical_score(title, description)
    if score < 0:
        return False

    query_terms = _query_terms(query)
    haystack = _normalize_text(f"{title} {description}")
    query_matches = sum(1 for term in query_terms if re.search(r"\b" + re.escape(term) + r"\b", haystack))

    if query_matches >= 1 and (parts.get("actors", 0) >= 1 or parts.get("actions", 0) >= 1 or parts.get("strong", 0) >= 1):
        return True

    if query_matches >= 2:
        return True

    return _is_geopolitical(title, description)


def _thenewsapi_candidate(
    article: dict[str, str],
    query: str,
) -> tuple[Trend | None, dict[str, str] | None]:
    """Normalize and filter a TheNewsAPI article using source and relevance rules."""
    title = (article.get("title") or "").strip()
    if not title:
        return None, None

    normalized_title = _normalize_text(title)
    description = (article.get("description") or article.get("snippet") or "")[:300]
    query_matches = sum(
        1 for term in _query_terms(query)
        if re.search(r"\b" + re.escape(term) + r"\b", normalized_title)
    )
    relevance_score, relevance_parts = _geopolitical_score(title, description)
    source_meta = score_source(article.get("url", "") or "", article.get("source", "") or "TheNewsAPI")
    source_mode = get_source_preference_mode()

    # Reject weak mainstream/commentary items unless they are clearly on-topic.
    if source_mode == "independent-first" and source_meta["category"] == "mainstream":
        return None, None
    if source_meta["category"] == "mainstream" and relevance_score < 12 and query_matches < 2:
        return None, None
    if source_meta["category"] in {"unknown", "aggregator"} and relevance_score < 10 and query_matches < 2:
        return None, None
    if relevance_score < 0:
        return None, None
    if not _is_geopolitical(title, description) and query_matches == 0:
        return None, None
    if query_matches == 0 and source_meta["category"] not in {"independent", "wire", "established"}:
        return None, None
    if query_matches == 0 and relevance_score < 30:
        return None, None
    if relevance_parts.get("actors", 0) == 0 and relevance_parts.get("actions", 0) == 0 and query_matches < 2:
        return None, None

    explanation = _relevance_explanation(title, description)
    if query_matches:
        explanation = f"{explanation} · query {query}"
    explanation = f"{explanation} · {source_meta['category']}"

    base_score = 89.0
    category_bonus = {
        "independent": 4.0,
        "wire": 3.0,
        "established": 1.0,
        "unknown": -1.0,
        "mainstream": -4.0,
        "aggregator": -8.0,
    }.get(str(source_meta["category"]), 0.0)

    trend = Trend(
        title=title,
        source=f"thenewsapi/{article.get('source', '') or 'TheNewsAPI'}",
        score=base_score + category_bonus + min(relevance_score / 10.0, 5.0),
        description=description,
        url=article.get("url", "") or "",
        keywords=sorted(_significant_words(title)),
        published=article.get("published_at", "") or "",
        image_url=article.get("image_url", "") or "",
        relevance_explanation=explanation,
    )
    return trend, {
        "domain": str(source_meta["domain"]),
        "credibility_score": str(source_meta["score"]),
        "category": str(source_meta["category"]),
    }


def _geopolitical_score(title: str, description: str = "") -> tuple[int, dict[str, int]]:
    """Return a context-aware relevance score and its components."""
    text = f"{title} {description}".lower()

    def has_keyword(keyword: str) -> bool:
        pattern = r"\b" + re.escape(keyword).replace(r"\ ", r"\s+") + r"\b"
        return re.search(pattern, text) is not None

    if any(has_keyword(kw) for kw in NON_GEO_KEYWORDS):
        return -100, {"blocked_non_geo": 1}

    strong_matches = sum(1 for kw in GEO_STRONG_KEYWORDS if has_keyword(kw))
    weak_matches = sum(1 for kw in GEO_WEAK_KEYWORDS if has_keyword(kw))
    actor_matches = sum(1 for kw in GEO_ACTOR_KEYWORDS if has_keyword(kw))
    action_matches = sum(1 for kw in GEO_ACTION_KEYWORDS if has_keyword(kw))
    sports_matches = sum(1 for kw in SPORTS_CONTEXT_KEYWORDS if has_keyword(kw))

    score = 0
    score += strong_matches * 4
    score += weak_matches * 2
    score += actor_matches * 3
    score += action_matches * 3
    score -= sports_matches * 5

    if actor_matches >= 1 and action_matches >= 1:
        score += 6
    elif actor_matches >= 2:
        score += 4
    elif action_matches >= 2:
        score += 3

    if sports_matches >= 2 and actor_matches == 0:
        score -= 8

    return score, {
        "strong": strong_matches,
        "weak": weak_matches,
        "actors": actor_matches,
        "actions": action_matches,
        "sports": sports_matches,
    }


def _is_geopolitical(title: str, description: str = "") -> bool:
    """Check if an article is geopolitically relevant."""
    score, parts = _geopolitical_score(title, description)
    if score < 0:
        return False

    if parts.get("actors", 0) >= 1 and parts.get("actions", 0) >= 1:
        return True

    if parts.get("strong", 0) >= 2:
        return True

    return score >= 7


def _relevance_explanation(title: str, description: str = "") -> str:
    score, parts = _geopolitical_score(title, description)
    if score < 0:
        return "blocked by non-geopolitical keywords"

    bits = [f"score {score}"]
    if parts.get("actors"):
        bits.append(f"actors {parts['actors']}")
    if parts.get("actions"):
        bits.append(f"actions {parts['actions']}")
    if parts.get("strong"):
        bits.append(f"strong {parts['strong']}")
    if parts.get("weak"):
        bits.append(f"weak {parts['weak']}")
    if parts.get("sports"):
        bits.append(f"sports penalty {parts['sports']}")
    return " · ".join(bits)


def _normalize_text(text: str) -> str:
    """Normalize text for duplicate comparisons."""
    lowered = re.sub(r"[^\w\s]", " ", text.lower())
    return " ".join(lowered.split())


def _significant_words(text: str) -> set[str]:
    """Extract non-trivial words for fuzzy deduplication."""
    return {
        word for word in _normalize_text(text).split()
        if len(word) > 2 and word not in STOPWORDS
    }


def _extract_feed_image(entry) -> str:
    """Extract a representative image URL from RSS metadata when available."""
    media_thumbnail = entry.get("media_thumbnail") or []
    if media_thumbnail:
        return media_thumbnail[0].get("url", "")

    media_content = entry.get("media_content") or []
    if media_content:
        return media_content[0].get("url", "")

    for link in entry.get("links", []):
        href = link.get("href", "")
        link_type = link.get("type", "")
        if href and link_type.startswith("image/"):
            return href

    return ""


# ─── Source 1: RSS Feeds ─────────────────────────────────────────────────────

def fetch_rss_trends() -> list[Trend]:
    """Fetch from curated RSS feeds — most reliable source."""
    trends = []
    seen_titles = set()

    for feed_name, feed_url in RSS_FEEDS.items():
        try:
            feed = feedparser.parse(feed_url)

            if feed.bozo and not feed.entries:
                logger.warning(f"  RSS [{feed_name}]: failed to parse")
                continue

            count = 0
            for entry in feed.entries[:15]:  # Check top 15 per feed
                title = entry.get("title", "").strip()
                if not title:
                    continue

                # Skip duplicates
                title_lower = title.lower()
                if title_lower in seen_titles:
                    continue

                description = entry.get("summary", entry.get("description", ""))[:300]

                # Filter for geopolitical relevance
                if not _is_geopolitical(title, description):
                    continue

                seen_titles.add(title_lower)
                count += 1

                # Parse publish date
                published = ""
                if entry.get("published"):
                    published = entry["published"]
                elif entry.get("updated"):
                    published = entry["updated"]

                trends.append(Trend(
                    title=title,
                    source=f"rss/{feed_name}",
                    score=95.0,  # High score — these are reliable
                    description=description,
                    url=entry.get("link", ""),
                    keywords=title.lower().split()[:6],
                    published=published,
                    image_url=_extract_feed_image(entry),
                    relevance_explanation=_relevance_explanation(title, description),
                ))

            if count > 0:
                logger.info(f"  RSS [{feed_name}]: {count} relevant articles")

        except Exception as e:
            logger.warning(f"  RSS [{feed_name}] failed: {e}")
            continue

    logger.info(f"RSS feeds total: {len(trends)} geopolitical articles")
    return trends


# ─── Source 2: X/Twitter Trending ────────────────────────────────────────────

def fetch_x_trends() -> list[Trend]:
    """Fetch trending topics from X/Twitter."""
    if not all([Config.TWITTER_API_KEY, Config.TWITTER_API_SECRET,
                Config.TWITTER_ACCESS_TOKEN, Config.TWITTER_ACCESS_TOKEN_SECRET]):
        logger.warning("  X trends: credentials not configured")
        return []

    try:
        # Use Twitter API v1.1 for trends (v2 doesn't have trends endpoint on free tier)
        auth = tweepy.OAuth1UserHandler(
            Config.TWITTER_API_KEY,
            Config.TWITTER_API_SECRET,
            Config.TWITTER_ACCESS_TOKEN,
            Config.TWITTER_ACCESS_TOKEN_SECRET,
        )
        api = tweepy.API(auth)

        # WOEID 1 = Worldwide, 23424977 = US
        try:
            worldwide = api.get_place_trends(id=1)
        except Exception:
            # Try US trends if worldwide fails
            try:
                worldwide = api.get_place_trends(id=23424977)
            except Exception as e:
                logger.warning(f"  X trends API failed (may need Basic tier): {e}")
                return []

        trends = []
        if worldwide and len(worldwide) > 0:
            for t in worldwide[0].get("trends", []):
                name = t.get("name", "")
                if not name or name.startswith("#") and len(name) < 4:
                    continue

                # Filter for geopolitical relevance
                if not _is_geopolitical(name):
                    continue

                tweet_volume = t.get("tweet_volume") or 0
                trends.append(Trend(
                    title=name.lstrip("#"),
                    source="x/trending",
                    score=min(100.0, 80.0 + (tweet_volume / 100000)),
                    description=f"Trending on X with {tweet_volume:,} tweets" if tweet_volume else "Trending on X",
                    url=t.get("url", ""),
                    keywords=name.lower().split(),
                    relevance_explanation=_relevance_explanation(name, ""),
                ))

        logger.info(f"  X trends: {len(trends)} geopolitical topics")
        return trends

    except Exception as e:
        logger.warning(f"  X trends failed: {e}")
        return []


# ─── Source 3: DuckDuckGo News (backup) ──────────────────────────────────────

def fetch_ddg_news(niche: str = "") -> list[Trend]:
    """Backup: fetch from DuckDuckGo News search."""
    try:
        query = niche if niche else "world conflicts wars geopolitics"
        trends = []
        seen_titles = set()

        with DDGS() as ddgs:
            try:
                results = ddgs.news(query, max_results=10, timelimit="d")
                for r in results:
                    title = r.get("title", "").strip()
                    title_lower = title.lower()
                    if title_lower in seen_titles or not title:
                        continue

                    description = r.get("body", "")[:300]
                    if not _is_geopolitical(title, description):
                        continue

                    seen_titles.add(title_lower)

                    trends.append(Trend(
                        title=title,
                        source="duckduckgo_news",
                        score=85.0,
                        description=description,
                        url=r.get("url", ""),
                        keywords=query.split(),
                        relevance_explanation=_relevance_explanation(title, description),
                    ))
            except Exception as e:
                logger.warning(f"  DDG search failed: {e}")

        logger.info(f"  DuckDuckGo News: {len(trends)} articles")
        return trends

    except Exception as e:
        logger.warning(f"  DuckDuckGo News failed: {e}")
        return []


def fetch_newsapi_trends(niche: str = "") -> list[Trend]:
    """Fetch trend candidates from NewsAPI when a key is configured."""
    if not Config.NEWS_API_KEY:
        logger.debug("  NewsAPI: key not configured, skipping")
        return []

    query = f"({niche}) AND {NEWSAPI_QUERY}" if niche else NEWSAPI_QUERY

    try:
        client = NewsApiClient(api_key=Config.NEWS_API_KEY)
        response = client.get_everything(
            q=query,
            language="en",
            sort_by="publishedAt",
            page_size=20,
        )
    except Exception as e:
        logger.info("  NewsAPI unavailable, continuing with RSS/DDG sources")
        logger.debug(f"  NewsAPI request failed: {e}")
        return []

    trends = []
    seen_titles = set()

    for article in response.get("articles", []):
        title = (article.get("title") or "").strip()
        if not title:
            continue

        normalized_title = _normalize_text(title)
        if not normalized_title or normalized_title in seen_titles:
            continue

        description = (article.get("description") or article.get("content") or "")[:300]
        if not _is_geopolitical(title, description):
            continue

        seen_titles.add(normalized_title)
        source_name = article.get("source", {}).get("name") or "NewsAPI"

        trends.append(Trend(
            title=title,
            source=f"newsapi/{source_name}",
            score=90.0,
            description=description,
            url=article.get("url", ""),
            keywords=sorted(_significant_words(title)),
            published=article.get("publishedAt", ""),
            image_url=article.get("urlToImage", "") or "",
            relevance_explanation=_relevance_explanation(title, description),
        ))

    logger.info(f"  NewsAPI: {len(trends)} articles")
    return trends


def fetch_thenewsapi_trends(niche: str = "") -> list[Trend]:
    """Fetch trend candidates from TheNewsAPI when a token is configured."""
    if not Config.THE_NEWS_API_TOKEN:
        logger.debug("  TheNewsAPI: token not configured, skipping")
        return []

    trends = []
    ranked_candidates: list[tuple[Trend, dict[str, str]]] = []
    seen_titles = set()
    queries = ([niche.strip()] if niche.strip() else []) + THE_NEWS_API_TREND_QUERIES

    for query in queries:
        try:
            response = requests.get(
                THE_NEWS_API_SEARCH_URL,
                params={
                    "api_token": Config.THE_NEWS_API_TOKEN,
                    "language": "en",
                    "limit": "3",
                    "search": query,
                    "sort": "published_at",
                },
                timeout=8,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as e:
            logger.info("  TheNewsAPI unavailable, continuing with RSS/DDG sources")
            logger.debug(f"  TheNewsAPI request failed for '{query}': {e}")
            continue

        for article in payload.get("data", []) or []:
            trend, source_meta = _thenewsapi_candidate(article, query)
            if not trend or not source_meta:
                continue

            normalized_title = _normalize_text(trend.title)
            if not normalized_title or normalized_title in seen_titles:
                continue

            seen_titles.add(normalized_title)
            ranked_candidates.append((trend, source_meta))

    mode = get_source_preference_mode()
    ranked_candidates.sort(
        key=lambda item: (
            source_sort_key(item[1], mode),
            -item[0].score,
            item[0].title.lower(),
        )
    )
    trends = [trend for trend, _ in ranked_candidates[:10]]

    logger.info(f"  TheNewsAPI: {len(trends)} articles")
    return trends


def fetch_gdelt_trends(niche: str = "") -> list[Trend]:
    """Fetch trend candidates from the public GDELT DOC API.

    The public endpoint is too aggressively rate-limited for multi-query sweeping,
    so we only use it for a single focused niche query.
    """
    trends = []
    seen_titles = set()
    queries = [niche.strip()] if niche.strip() else []

    if not queries:
        logger.info("  GDELT: skipping broad trend sweep on public endpoint")
        return []

    for query in queries:
        try:
            params = {
                "query": _gdelt_query(query),
                "mode": "artlist",
                "format": "json",
                "sort": "DateDesc",
                "maxrecords": "5",
            }
            response = requests.get(GDELT_DOC_API, params=params, timeout=6)
            if response.status_code == 429:
                logger.debug("  GDELT request rate-limited; skipping this pass")
                continue
            response.raise_for_status()
            payload = response.json()
        except Exception as e:
            logger.debug(f"  GDELT request failed for '{query}': {e}")
            continue

        for article in payload.get("articles", []) or []:
            title = (article.get("title") or "").strip()
            if not title:
                continue
            language = (article.get("language") or "").strip().lower()
            if language and language != "english":
                continue

            normalized_title = _normalize_text(title)
            if not normalized_title or normalized_title in seen_titles:
                continue

            description = ((article.get("domain") or "") + " " + (article.get("seendate") or "")).strip()[:300]
            if not _gdelt_relevant(query, title, description):
                continue

            seen_titles.add(normalized_title)
            source_name = article.get("domain") or "GDELT"
            explanation = _relevance_explanation(title, description)
            match_terms = sorted(
                term for term in _query_terms(query)
                if re.search(r"\b" + re.escape(term) + r"\b", normalized_title)
            )
            if match_terms:
                explanation = f"{explanation} · query {', '.join(match_terms[:3])}"

            trends.append(Trend(
                title=title,
                source=f"gdelt/{source_name}",
                score=88.0,
                description=description,
                url=article.get("url", "") or "",
                keywords=sorted(_significant_words(title)),
                published=article.get("seendate", "") or "",
                image_url=article.get("socialimage", "") or "",
                relevance_explanation=explanation,
            ))

    logger.info(f"  GDELT: {len(trends)} articles")
    return trends


# ─── Deduplication & Main Entry ──────────────────────────────────────────────

def deduplicate(trends: list[Trend]) -> list[Trend]:
    """Remove near-duplicate trends by comparing title keywords."""
    unique = []
    seen_signatures: list[set[str]] = []
    seen_titles: set[str] = set()

    for trend in trends:
        normalized_title = _normalize_text(trend.title)
        if not normalized_title or normalized_title in seen_titles:
            continue

        words = _significant_words(trend.title)
        is_duplicate = False

        for seen_words in seen_signatures:
            overlap = words.intersection(seen_words)
            union = words.union(seen_words)
            similarity = (len(overlap) / len(union)) if union else 0.0
            if similarity >= 0.6 or (len(overlap) >= 3 and similarity >= 0.4):
                is_duplicate = True
                break

        if is_duplicate:
            continue

        seen_titles.add(normalized_title)
        seen_signatures.append(words)
        unique.append(trend)

    return unique


def get_top_trends(n: int = 5) -> list[Trend]:
    """Fetch trends from all live sources, dedupe, and return top N."""
    niche = Config.CONTENT_NICHE

    all_trends: list[Trend] = []

    # Primary: RSS feeds (most reliable)
    logger.info("Fetching from RSS feeds...")
    rss = fetch_rss_trends()
    all_trends.extend(rss)

    # Secondary: X/Twitter trending
    logger.info("Fetching from X trends...")
    x_trends = fetch_x_trends()
    all_trends.extend(x_trends)

    # Secondary backup: GDELT broad article search
    logger.info("Fetching from GDELT...")
    gdelt_trends = fetch_gdelt_trends(niche)
    all_trends.extend(gdelt_trends)

    # Additional backup: NewsAPI broad article search
    logger.info("Fetching from NewsAPI...")
    newsapi_trends = fetch_newsapi_trends(niche)
    all_trends.extend(newsapi_trends)

    logger.info("Fetching from TheNewsAPI...")
    thenewsapi_trends = fetch_thenewsapi_trends(niche)
    all_trends.extend(thenewsapi_trends)

    # Backup: DuckDuckGo News
    if len(all_trends) < 5:
        logger.info("Fetching from DuckDuckGo News (backup)...")
        ddg = fetch_ddg_news(niche)
        all_trends.extend(ddg)

    if not all_trends:
        logger.warning("No trends from any live source — using fallbacks")
        all_trends = _fallback_trends()

    # Sort by score descending, deduplicate, return top n
    all_trends.sort(key=lambda t: t.score, reverse=True)
    unique = deduplicate(all_trends)

    logger.info(f"Total: {len(unique)} unique trends, returning top {n}")
    return unique[:n]


def _fallback_trends() -> list[Trend]:
    return [
        Trend(title=t, source="fallback", score=50.0, keywords=t.split(), relevance_explanation="fallback topic")
        for t in [
            "Russia Ukraine war latest developments",
            "Israel Palestine conflict update",
            "US China geopolitical tensions",
            "NATO expansion and global security",
            "Middle East power shifts and alliances",
        ]
    ]
