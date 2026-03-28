"""
Content Agent — Main Orchestrator

Flow:
  1. Fetch LIVE trending topics (DuckDuckGo News, Google News RSS)
  2. Let user pick which topics to write about
  3. For each chosen topic:
     a. Research it (search web, gather facts)
     b. Generate content using research brief
     c. Show preview and let user approve/reject/regenerate
     d. Post only if approved

Usage:
  python agent.py              # Interactive mode (default) — approve each post
  python agent.py --dry-run    # Generate content but never post
  python agent.py --auto       # Skip approval, post everything (use with caution)
"""

import sys
import json
import logging
import datetime
from pathlib import Path

from config import Config
from intelligence import build_postmortem
from learning import save_learning_state
from trends import get_top_trends, Trend
from researcher import research_topic, ResearchBrief
from generator import generate_all_content
from publishers import (
    post_to_twitter,
    post_to_linkedin,
    post_to_wordpress,
    post_to_reddit,
    post_to_youtube,
    post_to_instagram,
)

# ─── Logging setup ────────────────────────────────────────────────────────────
log_dir = Path("logs")
log_dir.mkdir(exist_ok=True)
log_file = log_dir / f"agent_{datetime.date.today()}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(log_file),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("agent")


# ─── Topic Selection ─────────────────────────────────────────────────────────

def _select_topics(trends: list[Trend]) -> list[Trend]:
    """Let user pick which topics to research and post about."""
    print(f"\n{'=' * 60}")
    print("📰  LIVE TRENDING TOPICS")
    print("=" * 60)

    for i, t in enumerate(trends, 1):
        source_tag = f"[{t.source}]"
        print(f"\n  {i}. {t.title}")
        print(f"     {source_tag}")
        if t.description:
            desc = t.description[:120] + "..." if len(t.description) > 120 else t.description
            print(f"     {desc}")

    print(f"\n{'─' * 60}")
    print("Enter topic numbers to use (e.g. '1,3,5'), 'all', or 'q' to quit:")

    choice = input("> ").strip().lower()

    if choice in ("q", "quit"):
        return []
    if choice == "all":
        return trends

    try:
        indices = [int(x.strip()) - 1 for x in choice.split(",")]
        selected = [trends[i] for i in indices if 0 <= i < len(trends)]
        return selected
    except (ValueError, IndexError):
        print("Invalid selection. Using first topic.")
        return trends[:1]


# ─── Content Preview & Approval ─────────────────────────────────────────────

def _preview_and_approve(content: dict, trend: Trend, brief: ResearchBrief) -> str:
    """
    Show content preview and get user decision.
    Returns: 'approve', 'reject', 'regenerate', or 'quit'
    """
    print(f"\n{'=' * 60}")
    print(f"📝  CONTENT PREVIEW — {trend.title}")
    print("=" * 60)

    # Show research summary
    print(f"\n📊  RESEARCH BRIEF:")
    print(f"{'─' * 40}")
    print(f"  Bucket: {brief.topic_bucket}")
    fatigue_level = brief.fatigue.get("level", "fresh")
    print(f"  Topic fatigue: {fatigue_level}")
    if brief.key_facts:
        # Show first few facts
        facts = brief.key_facts.strip().split("\n")[:5]
        for fact in facts:
            print(f"  {fact}")
    print(f"  Sources: {len(brief.sources)} articles analyzed")
    for source in brief.source_details[:3]:
        source_line = source.get("title") or source.get("url", "")
        published = f" ({source.get('published')})" if source.get("published") else ""
        credibility = source.get("credibility_tier", "unknown")
        print(f"  - Source: {source_line}{published} [{credibility}]")
        if source.get("url"):
            print(f"    {source['url']}")
    print(f"{'─' * 40}")

    # Show generated content
    for platform in ["twitter", "linkedin", "wordpress", "reddit", "youtube", "instagram"]:
        if platform not in content:
            continue

        print(f"\n--- {platform.upper()} ---")
        if platform == "twitter":
            twitter_payload = content["twitter"]
            mode = twitter_payload.get("mode", "single")
            voice = twitter_payload.get("voice", "analyst")
            print(f"Mode: {mode} | Voice: {voice}")
            if mode == "thread":
                roles = twitter_payload.get("thread_roles", [])
                for i, post in enumerate(twitter_payload.get("thread", []), 1):
                    role = roles[i - 1]["role"] if i - 1 < len(roles) else f"part_{i}"
                    print(f"  {i}. [{role}] {post}")
                    print(f"     [{len(post)}/280 chars]")
            else:
                tweet = twitter_payload.get("text", "")
                print(f"{tweet}")
                print(f"  [{len(tweet)}/280 chars]")
            if twitter_payload.get("source_urls"):
                print("  Verified sources:")
                for url in twitter_payload["source_urls"][:2]:
                    print(f"    {url}")
            for source in twitter_payload.get("source_details", [])[:2]:
                print(f"  Preferred source: {source.get('domain', '')} [{source.get('credibility_tier', 'unknown')}]")
            image_url = twitter_payload.get("image", {}).get("image_url", "")
            if image_url:
                print(f"  Image: {image_url}")
        elif platform == "wordpress":
            wp = content["wordpress"]
            print(f"Title: {wp['title']}")
            print(f"Meta: {wp['meta']}")
            print(f"Content: {wp['content'][:300]}...")
        elif platform == "reddit":
            rd = content["reddit"]
            print(f"Title: {rd['title']}")
            print(f"Body:\n{rd['body']}")
        else:
            print(content[platform])

    print(f"\n{'=' * 60}")
    print("Actions:")
    print("  [a] Approve & post")
    print("  [s] Skip this topic")
    print("  [r] Regenerate (new take, same research)")
    print("  [e] Edit tweet manually")
    print("  [q] Quit agent")

    choice = input("\n> ").strip().lower()

    if choice in ("a", "approve", "y", "yes"):
        return "approve"
    elif choice in ("r", "regenerate", "regen"):
        return "regenerate"
    elif choice in ("e", "edit"):
        return "edit"
    elif choice in ("q", "quit"):
        return "quit"
    else:
        return "reject"


def _edit_content(content: dict) -> dict:
    """Let user manually edit content (currently supports Twitter)."""
    if "twitter" in content:
        twitter_payload = content["twitter"]
        if twitter_payload.get("mode") == "thread":
            print("\nCurrent thread:")
            for i, post in enumerate(twitter_payload.get("thread", []), 1):
                print(f"  {i}. {post}")
            print("\nType replacement text for tweet 1 (or press Enter to keep current):")
            new_tweet = input("> ").strip()
            if new_tweet:
                twitter_payload["thread"][0] = new_tweet[:280]
                twitter_payload["text"] = twitter_payload["thread"][0]
                print(f"  ✓ Thread opener updated [{len(twitter_payload['thread'][0])}/280 chars]")
        else:
            current_text = twitter_payload.get("text", "")
            print(f"\nCurrent tweet:\n{current_text}")
            print(f"\nType new tweet (or press Enter to keep current):")
            new_tweet = input("> ").strip()
            if new_tweet:
                twitter_payload["text"] = new_tweet[:280]
                print(f"  ✓ Tweet updated [{len(twitter_payload['text'])}/280 chars]")
    return content


# ─── Publishing ──────────────────────────────────────────────────────────────

def _publish(content: dict, dry_run: bool) -> dict:
    """Post content to all enabled platforms. Returns results dict."""
    results = {}

    platform_actions = {
        "twitter": lambda: post_to_twitter(content["twitter"]),
        "linkedin": lambda: post_to_linkedin(content["linkedin"]),
        "wordpress": lambda: post_to_wordpress(
            title=content["wordpress"]["title"],
            content=content["wordpress"]["content"],
            meta_description=content["wordpress"].get("meta", ""),
        ),
        "reddit": lambda: post_to_reddit(
            content["reddit"]["title"], content["reddit"]["body"]
        ),
        "youtube": lambda: post_to_youtube(content["youtube"]),
        "instagram": lambda: post_to_instagram(content["instagram"]),
    }

    for platform, action in platform_actions.items():
        if not Config.is_platform_enabled(platform):
            continue
        if platform not in content:
            continue

        if dry_run:
            logger.info(f"  [DRY RUN] Would post to {platform.capitalize()}")
            results[platform] = {"success": True, "dry_run": True}
        else:
            try:
                result = action()
                status = "✓" if result.get("success") else "✗"
                url = result.get("url", "")
                detail = f" → {url}" if url else f" — {result.get('error', 'unknown error')}"
                print(f"  {status} {platform.capitalize()}{detail}")
                results[platform] = result
            except Exception as e:
                print(f"  ✗ {platform.capitalize()} error: {e}")
                results[platform] = {"success": False, "error": str(e)}

    return results


# ─── Main Run ────────────────────────────────────────────────────────────────

def run(dry_run: bool = False, auto: bool = False) -> list[dict]:
    start = datetime.datetime.now()

    print(f"\n{'=' * 60}")
    print(f"🌍  CONTENT AGENT — World Politics & Conflicts")
    print(f"    {start.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"    Platforms: {', '.join(Config.ENABLED_PLATFORMS)}")
    print(f"    Mode: {'Auto-post' if auto else 'Dry run' if dry_run else 'Interactive (approval required)'}")
    print(f"{'=' * 60}")

    # Step 1: Fetch live trends
    logger.info("Fetching live trending topics...")
    trends = get_top_trends(n=Config.TOPICS_PER_RUN)

    if not trends:
        print("\n❌ No trends found. Try again later.")
        return []

    # Step 2: Let user pick topics (unless auto mode)
    if auto:
        selected = trends
    else:
        selected = _select_topics(trends)

    if not selected:
        print("\nNo topics selected. Exiting.")
        return []

    print(f"\n✓ Selected {len(selected)} topic(s)")

    all_results = []

    for trend in selected:
        # Step 3: Research the topic
        print(f"\n{'─' * 60}")
        print(f"🔍  Researching: {trend.title}")
        brief = research_topic(trend)

        # Step 4: Generate content
        print(f"✍️   Generating content...")
        content = generate_all_content(trend, brief)

        if not content:
            print(f"  ✗ No content generated, skipping")
            continue

        # Step 5: Approval flow
        if auto:
            decision = "approve"
        else:
            max_regen = 3
            regen_count = 0
            decision = "regenerate"

            while decision == "regenerate" and regen_count < max_regen:
                if regen_count > 0:
                    print(f"\n🔄  Regenerating (attempt {regen_count + 1}/{max_regen})...")
                    content = generate_all_content(trend, brief)

                decision = _preview_and_approve(content, trend, brief)

                if decision == "edit":
                    content = _edit_content(content)
                    decision = _preview_and_approve(content, trend, brief)

                if decision == "regenerate":
                    regen_count += 1

            if decision == "quit":
                print("\n👋 Quitting agent.")
                break

        # Step 6: Publish (if approved)
        result = {
            "topic": trend.title,
            "topic_bucket": brief.topic_bucket,
            "fatigue": brief.fatigue,
            "source": trend.source,
            "timestamp": datetime.datetime.now().isoformat(),
            "platforms": {},
            "content": {k: v for k, v in content.items()},
            "sources": brief.source_details[:5],
        }

        if decision == "approve":
            print(f"\n📤  Publishing...")
            result["platforms"] = _publish(content, dry_run)
            result["approved"] = True
        else:
            print(f"  ⏭  Skipped: {trend.title}")
            result["approved"] = False

        all_results.append(result)

    # Summary
    _print_summary(all_results, start)
    postmortem = build_postmortem(all_results)
    learning_state = save_learning_state()
    print("\n🧠  POSTMORTEM")
    print("─" * 60)
    print(f"  {postmortem['summary']}")
    if postmortem.get("overused_bucket"):
        print(f"  Overused bucket warning: {postmortem['overused_bucket']}")
    for lesson in learning_state.get("lessons", [])[:3]:
        print(f"  Learning: {lesson}")

    # Save results
    results_file = log_dir / f"results_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(results_file, "w") as f:
        json.dump({"results": all_results, "postmortem": postmortem, "learning": learning_state}, f, indent=2, default=str)
    logger.info(f"Results saved to {results_file}")

    return all_results


def _print_summary(results: list[dict], start: datetime.datetime) -> None:
    duration = datetime.datetime.now() - start
    print(f"\n{'=' * 60}")
    print(f"✅  RUN COMPLETE — {len(results)} topic(s) in {duration.seconds}s")
    print("─" * 60)

    for r in results:
        status = "✓ Posted" if r.get("approved") else "⏭ Skipped"
        print(f"\n  {status}: {r['topic']}")
        for platform, outcome in r.get("platforms", {}).items():
            p_status = "✓" if outcome.get("success") else "✗"
            url = outcome.get("url", "")
            detail = f" → {url}" if url else ""
            print(f"    {p_status} {platform.capitalize()}{detail}")

    print("=" * 60)


def run_monitor(dry_run: bool = False) -> None:
    """
    Monitor mode — check engagement on recent tweets and create follow-ups.
    """
    from monitor import check_recent_tweets, display_dashboard, select_hot_topics, HotTweet, recommend_followup_styles
    from researcher import research_topic
    from generator import generate_followup_tweet
    from trends import Trend

    print(f"\n{'=' * 70}")
    print(f"📊  MONITOR MODE — Checking engagement on your recent tweets")
    print(f"{'=' * 70}")

    # Step 1: Check engagement
    print("\n🔍  Fetching your recent tweets and metrics...")
    hot_tweets = check_recent_tweets(hours=48)

    if not hot_tweets:
        print("\n❌ No recent tweets found. Post some content first!")
        return

    # Step 2: Show dashboard
    display_dashboard(hot_tweets, hours=48)

    # Step 3: Let user pick which ones to follow up on
    selected = select_hot_topics(hot_tweets)
    if not selected:
        print("\nNo tweets selected for follow-up. Exiting.")
        return

    # Step 4: For each selected tweet, research & generate follow-ups
    for tweet in selected:
        print(f"\n{'─' * 70}")
        print(f"🔥  Following up on: \"{tweet.text[:80]}...\"")
        print(f"    {tweet.heat_level} — ❤️ {tweet.likes}  🔁 {tweet.retweets}  💬 {tweet.replies}")

        # Research the topic fresh
        topic_trend = Trend(
            title=tweet.topic,
            source="follow_up",
            description=tweet.text,
        )
        print(f"\n🔍  Researching latest updates on this topic...")
        brief = research_topic(topic_trend)

        # Generate follow-up options
        print(f"✍️   Generating follow-up options...")

        followup_styles = recommend_followup_styles(tweet)
        followups = {}

        for style in followup_styles:
            try:
                followups[style] = generate_followup_tweet(tweet.text, brief, style)
            except Exception as e:
                logger.error(f"  Failed to generate {style}: {e}")

        if not followups:
            print("  ✗ Failed to generate follow-ups")
            continue

        # Show options
        print(f"\n{'=' * 70}")
        print(f"📝  FOLLOW-UP OPTIONS")
        print(f"{'=' * 70}")

        style_labels = {
            "thread": "🧵 THREAD (add new angle)",
            "deeper": "🔬 DEEPER ANALYSIS",
            "update": "📰 FRESH UPDATE",
            "question": "❓ ENGAGEMENT QUESTION",
        }

        style_keys = list(followups.keys())
        for i, style in enumerate(style_keys, 1):
            label = style_labels.get(style, style)
            text = followups[style]
            print(f"\n  {i}. {label}")
            print(f"     \"{text}\"")
            print(f"     [{len(text)}/280 chars]")

        print(f"\n{'─' * 70}")
        print("Pick a follow-up to post (e.g. '1'), 'e' to edit, or 's' to skip:")
        choice = input("> ").strip().lower()

        if choice in ("s", "skip", "q"):
            print("  ⏭  Skipped")
            continue

        if choice == "e":
            print("Type your custom follow-up tweet:")
            custom = input("> ").strip()
            if custom:
                followup_text = custom
            else:
                continue
        else:
            try:
                idx = int(choice) - 1
                followup_text = followups[style_keys[idx]]
            except (ValueError, IndexError):
                print("Invalid choice, skipping")
                continue

        # Confirm before posting
        print(f"\n  Will post as reply to: {tweet.url}")
        print(f"  Tweet: \"{followup_text}\"")

        if dry_run:
            print(f"  [DRY RUN] Would post this reply")
        else:
            confirm = input("  Post? [y/n] > ").strip().lower()
            if confirm in ("y", "yes"):
                try:
                    client = tweepy.Client(
                        consumer_key=Config.TWITTER_API_KEY,
                        consumer_secret=Config.TWITTER_API_SECRET,
                        access_token=Config.TWITTER_ACCESS_TOKEN,
                        access_token_secret=Config.TWITTER_ACCESS_TOKEN_SECRET,
                    )
                    # Post as reply to the original tweet
                    response = client.create_tweet(
                        text=followup_text[:280],
                        in_reply_to_tweet_id=tweet.tweet_id,
                    )
                    reply_id = response.data["id"]
                    print(f"  ✓ Posted → https://twitter.com/i/web/status/{reply_id}")
                except Exception as e:
                    print(f"  ✗ Failed to post: {e}")
            else:
                print("  ⏭  Skipped")

    print(f"\n{'=' * 70}")
    print("✅  Monitor session complete.")
    print("=" * 70)


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    auto = "--auto" in sys.argv
    monitor = "--monitor" in sys.argv

    if monitor:
        run_monitor(dry_run=dry_run)
    else:
        run(dry_run=dry_run, auto=auto)
