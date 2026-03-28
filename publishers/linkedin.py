import logging
import requests
from config import Config

logger = logging.getLogger(__name__)

LINKEDIN_API = "https://api.linkedin.com/v2"


def post_to_linkedin(text: str) -> dict:
    """
    Post a text update to LinkedIn using the UGC Posts API.
    Returns {"success": bool, "id": str}
    """
    if not Config.LINKEDIN_ACCESS_TOKEN or not Config.LINKEDIN_PERSON_URN:
        return {"success": False, "error": "LinkedIn credentials not configured"}

    headers = {
        "Authorization": f"Bearer {Config.LINKEDIN_ACCESS_TOKEN}",
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
    }

    payload = {
        "author": Config.LINKEDIN_PERSON_URN,
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": text},
                "shareMediaCategory": "NONE",
            }
        },
        "visibility": {
            "com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"
        },
    }

    try:
        response = requests.post(
            f"{LINKEDIN_API}/ugcPosts",
            headers=headers,
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
        post_id = response.headers.get("x-restli-id", "unknown")
        logger.info(f"LinkedIn: posted {post_id}")
        return {"success": True, "id": post_id}

    except requests.HTTPError as e:
        logger.error(f"LinkedIn post failed: {e} — {response.text}")
        return {"success": False, "error": str(e)}
    except Exception as e:
        logger.error(f"LinkedIn post failed: {e}")
        return {"success": False, "error": str(e)}
