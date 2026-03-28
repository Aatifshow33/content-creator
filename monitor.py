"""
Engagement Monitor — tracks tweet performance and detects hot topics.

Checks your recent tweets, identifies which ones are getting traction,
and generates follow-up content to ride the momentum.
"""

import json
import logging
import datetime
from pathlib import Path
from dataclasses import dataclass

import tweepy

from config import Config

logger = logging.getLogger(__name__)

RESULTS_DIR = Path("logs")


@dataclass
class HotTweet:
    tweet_id: str
    text: str
    topic: str
    likes: int = 0
    retweets: int = 0
    replies: int = 0
    impressions: int = 0
    engagement_score: float = 0.0
    url: str = ""
    posted_at: str = ""

    @property
    def is_hot(self) -> bool:
        return self.engagement_score >= Config.HEAT_THRESHOLD

    @property
    def heat_level(self) -> str:
        if self.engagement_score >= Config.HEAT_THRESHOLD * 3:
            return "🔥🔥🔥 VIRAL"
        elif self.engagement_score >= Config.HEAT_THRESHOLD * 2:
            return "🔥🔥 BLAZING"
        elif self.engagement_score >= Config.HEAT_THRESHOLD:
            return "🔥 HOT"
        elif self.engagement_score >= Config.HEAT_THRESHOLD * 0.5:
            return "🌡️ WARMING"
        else:
            return "❄️ COLD"


def recommend_followup_styles(tweet: HotTweet) -> list[str]:
    """Rank follow-up styles based on current engagement shape."""
    styles = []
    if tweet.replies >= max(tweet.likes * 0.25, 3):
        styles.append("question")
    if tweet.retweets >= max(tweet.likes * 0.2, 2):
        styles.append("thread")
    if tweet.heat_level.startswith("🔥🔥"):
        styles.append("update")
    styles.append("deeper")
    styles.extend(["update", "thread", "question"])

    ordered = []
    for style in styles:
        if style not in ordered:
            ordered.append(style)
    return ordered


def _get_client() -> tweepy.Client:
    return tweepy.Client(
        bearer_token=Config.TWITTER_BEARER_TOKEN,
        consumer_key=Config.TWITTER_API_KEY,
        consumer_secret=Config.TWITTER_API_SECRET,
        access_token=Config.TWITTER_ACCESS_TOKEN,
        access_token_secret=Config.TWITTER_ACCESS_TOKEN_SECRET,
    )


def _calculate_engagement_score(likes: int, retweets: int, replies: int, impressions: int) -> float:
    """
    Weighted engagement score.
    Retweets are worth more (amplification), replies show conversation,
    likes are baseline engagement.
    """
    score = (likes * 1.0) + (retweets * 3.0) + (replies * 2.0)

    # Bonus for high impression-to-engagement ratio
    if impressions > 0:
        rate = (likes + retweets + replies) / impressions
        if rate > 0.05:  # >5% engagement rate is excellent
            score *= 1.5
        elif rate > 0.02:  # >2% is good
            score *= 1.2

    return score


def check_recent_tweets(hours: int = 24) -> list[HotTweet]:
    """
    Fetch your recent tweets and their engagement metrics.
    Returns list sorted by engagement score (hottest first).
    """
    try:
        client = _get_client()

        # Get authenticated user's ID
        me = client.get_me()
        if not me or not me.data:
            logger.error("Could not get authenticated user")
            return []

        user_id = me.data.id

        # Fetch recent tweets with metrics
        since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)
        # Twitter API requires RFC3339 format with Z suffix
        since_str = since.strftime("%Y-%m-%dT%H:%M:%SZ")

        tweets = client.get_users_tweets(
            id=user_id,
            max_results=20,
            start_time=since_str,
            tweet_fields=["created_at", "public_metrics", "text"],
        )

        if not tweets or not tweets.data:
            logger.info("No recent tweets found")
            return []

        hot_tweets = []
        for tweet in tweets.data:
            metrics = tweet.public_metrics or {}
            likes = metrics.get("like_count", 0)
            retweets = metrics.get("retweet_count", 0)
            replies = metrics.get("reply_count", 0)
            impressions = metrics.get("impression_count", 0)

            score = _calculate_engagement_score(likes, retweets, replies, impressions)

            # Try to match to a topic from our logs
            topic = _find_topic_for_tweet(tweet.text)

            hot_tweets.append(HotTweet(
                tweet_id=str(tweet.id),
                text=tweet.text,
                topic=topic,
                likes=likes,
                retweets=retweets,
                replies=replies,
                impressions=impressions,
                engagement_score=score,
                url=f"https://twitter.com/i/web/status/{tweet.id}",
                posted_at=str(tweet.created_at) if tweet.created_at else "",
            ))

        # Sort by engagement score
        hot_tweets.sort(key=lambda t: t.engagement_score, reverse=True)

        return hot_tweets

    except Exception as e:
        logger.error(f"Failed to check tweets: {e}")
        return []


def _find_topic_for_tweet(tweet_text: str) -> str:
    """Try to match a tweet back to its original topic from our result logs."""
    tweet_lower = tweet_text.lower()

    # Check recent result files
    result_files = sorted(RESULTS_DIR.glob("results_*.json"), reverse=True)[:5]

    for rf in result_files:
        try:
            with open(rf) as f:
                payload = json.load(f)
            results = payload.get("results", payload) if isinstance(payload, dict) else payload
            for r in results:
                twitter_content = r.get("content", {}).get("twitter", "")
                logged_texts = []
                if isinstance(twitter_content, str):
                    logged_texts = [twitter_content]
                elif isinstance(twitter_content, dict):
                    if twitter_content.get("text"):
                        logged_texts.append(twitter_content["text"])
                    logged_texts.extend(twitter_content.get("thread", []))

                if any(text.lower() in tweet_lower for text in logged_texts if text):
                    return r.get("topic", "")
                # Also check if tweet text overlaps significantly with the topic
                topic = r.get("topic", "").lower()
                topic_words = set(topic.split())
                tweet_words = set(tweet_lower.split())
                if len(topic_words.intersection(tweet_words)) >= 3:
                    return r.get("topic", "")
        except Exception:
            continue

    # If no match, use first ~50 chars as topic
    return tweet_text[:50] + "..."


def display_dashboard(hot_tweets: list[HotTweet], hours: int = 24) -> None:
    """Show engagement dashboard."""
    print(f"\n{'=' * 70}")
    print(f"📊  ENGAGEMENT DASHBOARD — Last {hours} hours")
    print(f"{'=' * 70}")

    if not hot_tweets:
        print("\n  No recent tweets found.")
        return

    for i, tweet in enumerate(hot_tweets, 1):
        print(f"\n  {i}. {tweet.heat_level}  (score: {tweet.engagement_score:.0f})")
        print(f"     ❤️ {tweet.likes}  🔁 {tweet.retweets}  💬 {tweet.replies}  👀 {tweet.impressions:,}")
        # Show truncated tweet
        text = tweet.text[:100] + "..." if len(tweet.text) > 100 else tweet.text
        print(f"     \"{text}\"")
        print(f"     {tweet.url}")

    print(f"\n{'─' * 70}")

    # Highlight hot topics
    hot = [t for t in hot_tweets if t.is_hot]
    if hot:
        print(f"\n  🔥 {len(hot)} tweet(s) are HOT — follow-up content recommended!")
        for t in hot:
            print(f"     • {t.topic}")
    else:
        warm = [t for t in hot_tweets if t.engagement_score >= Config.HEAT_THRESHOLD * 0.5]
        if warm:
            print(f"\n  🌡️ {len(warm)} tweet(s) warming up — keep an eye on these")
        else:
            print(f"\n  ❄️ No hot tweets yet. Keep posting!")

    print(f"{'=' * 70}")


def select_hot_topics(hot_tweets: list[HotTweet]) -> list[HotTweet]:
    """Let user pick which hot tweets to create follow-ups for."""
    hot = [t for t in hot_tweets if t.engagement_score >= Config.HEAT_THRESHOLD * 0.3]

    if not hot:
        print("\nNo tweets with enough engagement for follow-ups yet.")
        return []

    print(f"\nWhich tweet(s) do you want to follow up on?")
    print(f"Enter numbers (e.g. '1,2'), or 'q' to quit:")

    choice = input("> ").strip().lower()

    if choice in ("q", "quit"):
        return []

    try:
        indices = [int(x.strip()) - 1 for x in choice.split(",")]
        return [hot[i] for i in indices if 0 <= i < len(hot)]
    except (ValueError, IndexError):
        return []
