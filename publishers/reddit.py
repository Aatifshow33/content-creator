import logging
import praw
from config import Config

logger = logging.getLogger(__name__)


def post_to_reddit(title: str, body: str) -> dict:
    """
    Submit a self (text) post to the configured subreddits.
    Returns {"success": bool, "results": list}
    """
    if not all([Config.REDDIT_CLIENT_ID, Config.REDDIT_CLIENT_SECRET,
                Config.REDDIT_USERNAME, Config.REDDIT_PASSWORD]):
        return {"success": False, "error": "Reddit credentials not configured"}

    try:
        reddit = praw.Reddit(
            client_id=Config.REDDIT_CLIENT_ID,
            client_secret=Config.REDDIT_CLIENT_SECRET,
            username=Config.REDDIT_USERNAME,
            password=Config.REDDIT_PASSWORD,
            user_agent=Config.REDDIT_USER_AGENT,
        )

        results = []
        for sub_name in Config.REDDIT_SUBREDDITS:
            try:
                subreddit = reddit.subreddit(sub_name)
                submission = subreddit.submit(title=title, selftext=body)
                url = f"https://reddit.com{submission.permalink}"
                logger.info(f"Reddit r/{sub_name}: posted → {url}")
                results.append({"subreddit": sub_name, "url": url, "id": submission.id})
            except praw.exceptions.APIException as e:
                logger.warning(f"Reddit r/{sub_name} failed: {e}")
                results.append({"subreddit": sub_name, "error": str(e)})

        success = any("url" in r for r in results)
        return {"success": success, "results": results}

    except Exception as e:
        logger.error(f"Reddit post failed: {e}")
        return {"success": False, "error": str(e)}
