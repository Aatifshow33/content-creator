"""
Post to Instagram via the Instagram Graph API (requires Business/Creator account).

Setup:
1. Create a Facebook App at developers.facebook.com
2. Add Instagram Graph API product
3. Connect your Instagram Business/Creator account
4. Generate a long-lived access token
5. Find your Instagram Account ID (Business Account)

Note: Instagram requires an image URL for feed posts.
Use INSTAGRAM_DEFAULT_IMAGE_URL in .env for a branded default image.
"""

import logging
import requests
from config import Config

logger = logging.getLogger(__name__)

GRAPH_API = "https://graph.facebook.com/v19.0"


def post_to_instagram(caption: str, image_url: str = "") -> dict:
    """
    Post a photo to Instagram using the Graph API.
    Returns {"success": bool, "id": str}
    """
    if not Config.INSTAGRAM_ACCESS_TOKEN or not Config.INSTAGRAM_ACCOUNT_ID:
        return {"success": False, "error": "Instagram credentials not configured"}

    photo_url = image_url or Config.INSTAGRAM_DEFAULT_IMAGE_URL
    if not photo_url:
        return {
            "success": False,
            "error": "No image URL provided and INSTAGRAM_DEFAULT_IMAGE_URL not set",
        }

    try:
        # Step 1: Create a media container
        container_url = f"{GRAPH_API}/{Config.INSTAGRAM_ACCOUNT_ID}/media"
        container_params = {
            "image_url": photo_url,
            "caption": caption,
            "access_token": Config.INSTAGRAM_ACCESS_TOKEN,
        }

        container_resp = requests.post(container_url, params=container_params, timeout=30)
        container_resp.raise_for_status()
        container_id = container_resp.json().get("id")

        if not container_id:
            return {"success": False, "error": "Failed to create Instagram media container"}

        # Step 2: Publish the container
        publish_url = f"{GRAPH_API}/{Config.INSTAGRAM_ACCOUNT_ID}/media_publish"
        publish_params = {
            "creation_id": container_id,
            "access_token": Config.INSTAGRAM_ACCESS_TOKEN,
        }

        publish_resp = requests.post(publish_url, params=publish_params, timeout=30)
        publish_resp.raise_for_status()
        post_id = publish_resp.json().get("id", "unknown")

        logger.info(f"Instagram: published post {post_id}")
        return {"success": True, "id": post_id}

    except requests.HTTPError as e:
        error_detail = ""
        try:
            error_detail = e.response.json().get("error", {}).get("message", "")
        except Exception:
            pass
        logger.error(f"Instagram post failed: {e} — {error_detail}")
        return {"success": False, "error": f"{e} {error_detail}".strip()}
    except Exception as e:
        logger.error(f"Instagram post failed: {e}")
        return {"success": False, "error": str(e)}
