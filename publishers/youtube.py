"""
Post YouTube Community posts via the YouTube Data API v3.
Community posts require a channel with 500+ subscribers.

Setup:
1. Go to Google Cloud Console → Create project → Enable YouTube Data API v3
2. Create OAuth 2.0 credentials (Desktop app)
3. Download JSON → save as youtube_credentials.json
4. Run `python publishers/youtube.py --auth` to generate the token on first use
"""

import logging
import os
import sys
from config import Config

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/youtube.force-ssl"]


def _get_authenticated_service():
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    import googleapiclient.discovery

    creds = None

    if os.path.exists(Config.YOUTUBE_TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(Config.YOUTUBE_TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(Config.YOUTUBE_CREDENTIALS_FILE):
                raise FileNotFoundError(
                    f"YouTube credentials file not found: {Config.YOUTUBE_CREDENTIALS_FILE}\n"
                    "Download it from Google Cloud Console → APIs & Services → Credentials"
                )
            flow = InstalledAppFlow.from_client_secrets_file(
                Config.YOUTUBE_CREDENTIALS_FILE, SCOPES
            )
            creds = flow.run_local_server(port=0)

        with open(Config.YOUTUBE_TOKEN_FILE, "w") as f:
            f.write(creds.to_json())

    return googleapiclient.discovery.build("youtube", "v3", credentials=creds)


def post_to_youtube(text: str) -> dict:
    """
    Post a YouTube Community post.
    Returns {"success": bool, "id": str}
    """
    if not os.path.exists(Config.YOUTUBE_CREDENTIALS_FILE) and \
       not os.path.exists(Config.YOUTUBE_TOKEN_FILE):
        return {"success": False, "error": "YouTube credentials not configured"}

    try:
        youtube = _get_authenticated_service()

        body = {
            "snippet": {
                "type": "textOriginalPost",
                "textOriginalPost": {"text": text},
            }
        }

        response = (
            youtube.communityPosts()
            .insert(part="snippet", body=body)
            .execute()
        )

        post_id = response.get("id", "unknown")
        logger.info(f"YouTube: posted community post {post_id}")
        return {"success": True, "id": post_id}

    except Exception as e:
        logger.error(f"YouTube community post failed: {e}")
        return {"success": False, "error": str(e)}


if __name__ == "__main__":
    if "--auth" in sys.argv:
        print("Authenticating with YouTube...")
        _get_authenticated_service()
        print(f"Token saved to {Config.YOUTUBE_TOKEN_FILE}")
