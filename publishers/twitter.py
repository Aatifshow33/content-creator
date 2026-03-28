import logging
from tempfile import NamedTemporaryFile

import requests
import tweepy
from config import Config

logger = logging.getLogger(__name__)


def _get_clients() -> tuple[tweepy.Client, tweepy.API]:
    client = tweepy.Client(
        consumer_key=Config.TWITTER_API_KEY,
        consumer_secret=Config.TWITTER_API_SECRET,
        access_token=Config.TWITTER_ACCESS_TOKEN,
        access_token_secret=Config.TWITTER_ACCESS_TOKEN_SECRET,
    )
    auth = tweepy.OAuth1UserHandler(
        Config.TWITTER_API_KEY,
        Config.TWITTER_API_SECRET,
        Config.TWITTER_ACCESS_TOKEN,
        Config.TWITTER_ACCESS_TOKEN_SECRET,
    )
    api = tweepy.API(auth)
    return client, api


def _upload_media(api: tweepy.API, image_url: str = "") -> list[str]:
    """Upload remote image URL to X and return media IDs."""
    if not image_url:
        return []

    try:
        response = requests.get(image_url, timeout=30)
        response.raise_for_status()

        suffix = ".jpg"
        content_type = response.headers.get("content-type", "")
        if "png" in content_type:
            suffix = ".png"
        elif "webp" in content_type:
            suffix = ".webp"

        with NamedTemporaryFile(suffix=suffix) as temp_file:
            temp_file.write(response.content)
            temp_file.flush()
            media = api.media_upload(filename=temp_file.name)
            return [media.media_id_string]
    except Exception as e:
        logger.warning(f"Twitter media upload skipped: {e}")
        return []


def post_to_twitter(payload) -> dict:
    """
    Post a tweet or thread using Twitter API v2.
    Returns {"success": bool, "id": str, "url": str}
    """
    if not all([Config.TWITTER_API_KEY, Config.TWITTER_API_SECRET,
                Config.TWITTER_ACCESS_TOKEN, Config.TWITTER_ACCESS_TOKEN_SECRET]):
        return {"success": False, "error": "Twitter credentials not configured"}

    try:
        client, api = _get_clients()
        mode = payload.get("mode", "single") if isinstance(payload, dict) else "single"
        text = payload.get("text", "") if isinstance(payload, dict) else str(payload)
        image_url = ""
        if isinstance(payload, dict):
            image_url = payload.get("image", {}).get("image_url", "")

        media_ids = _upload_media(api, image_url) if image_url else []

        if mode == "thread":
            thread_posts = payload.get("thread", []) if isinstance(payload, dict) else []
            if not thread_posts:
                thread_posts = [text]

            tweet_ids = []
            reply_to = None
            for index, post_text in enumerate(thread_posts):
                kwargs = {"text": post_text[:280]}
                if reply_to:
                    kwargs["in_reply_to_tweet_id"] = reply_to
                if index == 0 and media_ids:
                    kwargs["media_ids"] = media_ids
                response = client.create_tweet(**kwargs)
                reply_to = response.data["id"]
                tweet_ids.append(str(reply_to))

            tweet_id = tweet_ids[0]
            url = f"https://twitter.com/i/web/status/{tweet_id}"
            logger.info(f"Twitter: posted thread starting with {tweet_id}")
            return {"success": True, "id": tweet_id, "url": url, "thread_ids": tweet_ids}

        kwargs = {"text": text[:280]}
        if media_ids:
            kwargs["media_ids"] = media_ids
        response = client.create_tweet(**kwargs)
        tweet_id = response.data["id"]
        url = f"https://twitter.com/i/web/status/{tweet_id}"

        logger.info(f"Twitter: posted tweet {tweet_id}")
        return {"success": True, "id": tweet_id, "url": url, "mode": mode}

    except tweepy.TweepyException as e:
        logger.error(f"Twitter post failed: {e}")
        return {"success": False, "error": str(e)}
