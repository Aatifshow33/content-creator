import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # OpenAI
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.4")
    CONTENT_VOICES = [
        v.strip()
        for v in os.getenv("CONTENT_VOICES", "analyst,explainer,urgent").split(",")
        if v.strip()
    ]
    TWITTER_FORMATS = [
        f.strip()
        for f in os.getenv("TWITTER_FORMATS", "single,source_link,thread").split(",")
        if f.strip()
    ]

    # Twitter
    TWITTER_API_KEY = os.getenv("TWITTER_API_KEY", "")
    TWITTER_API_SECRET = os.getenv("TWITTER_API_SECRET", "")
    TWITTER_ACCESS_TOKEN = os.getenv("TWITTER_ACCESS_TOKEN", "")
    TWITTER_ACCESS_TOKEN_SECRET = os.getenv("TWITTER_ACCESS_TOKEN_SECRET", "")
    TWITTER_BEARER_TOKEN = os.getenv("TWITTER_BEARER_TOKEN", "")

    # LinkedIn
    LINKEDIN_ACCESS_TOKEN = os.getenv("LINKEDIN_ACCESS_TOKEN", "")
    LINKEDIN_PERSON_URN = os.getenv("LINKEDIN_PERSON_URN", "")

    # WordPress
    WORDPRESS_URL = os.getenv("WORDPRESS_URL", "").rstrip("/")
    WORDPRESS_USERNAME = os.getenv("WORDPRESS_USERNAME", "")
    WORDPRESS_APP_PASSWORD = os.getenv("WORDPRESS_APP_PASSWORD", "")
    WORDPRESS_DEFAULT_CATEGORY = int(os.getenv("WORDPRESS_DEFAULT_CATEGORY", "1"))

    # Reddit
    REDDIT_CLIENT_ID = os.getenv("REDDIT_CLIENT_ID", "")
    REDDIT_CLIENT_SECRET = os.getenv("REDDIT_CLIENT_SECRET", "")
    REDDIT_USERNAME = os.getenv("REDDIT_USERNAME", "")
    REDDIT_PASSWORD = os.getenv("REDDIT_PASSWORD", "")
    REDDIT_USER_AGENT = os.getenv("REDDIT_USER_AGENT", "ContentAgent/1.0")
    REDDIT_SUBREDDITS = [
        s.strip()
        for s in os.getenv("REDDIT_SUBREDDITS", "blogging").split(",")
        if s.strip()
    ]

    # YouTube
    YOUTUBE_CREDENTIALS_FILE = os.getenv("YOUTUBE_CREDENTIALS_FILE", "youtube_credentials.json")
    YOUTUBE_TOKEN_FILE = os.getenv("YOUTUBE_TOKEN_FILE", "youtube_token.json")

    # Instagram
    INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN", "")
    INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID", "")
    INSTAGRAM_DEFAULT_IMAGE_URL = os.getenv("INSTAGRAM_DEFAULT_IMAGE_URL", "")

    # NewsAPI
    NEWS_API_KEY = os.getenv("NEWS_API_KEY", "")
    THE_NEWS_API_TOKEN = os.getenv("THE_NEWS_API_TOKEN", "")

    # Agent settings
    TOPICS_PER_RUN = int(os.getenv("TOPICS_PER_RUN", "3"))
    ENABLED_PLATFORMS = [
        p.strip()
        for p in os.getenv(
            "ENABLED_PLATFORMS", "twitter,linkedin,wordpress,reddit,youtube,instagram"
        ).split(",")
        if p.strip()
    ]
    SCHEDULE_HOURS = float(os.getenv("SCHEDULE_HOURS", "6"))
    BLOG_BASE_URL = os.getenv("BLOG_BASE_URL", "").rstrip("/")
    CONTENT_NICHE = os.getenv("CONTENT_NICHE", "")
    HEAT_THRESHOLD = float(os.getenv("HEAT_THRESHOLD", "30"))  # engagement score to consider "hot"

    # Affiliate links: load all AFFILIATE_* keys from .env
    @classmethod
    def get_affiliate_links(cls) -> dict[str, str]:
        links = {}
        for key, val in os.environ.items():
            if key.startswith("AFFILIATE_") and val:
                category = key.replace("AFFILIATE_", "").lower()
                links[category] = val
        return links

    @classmethod
    def is_platform_enabled(cls, platform: str) -> bool:
        return platform.lower() in [p.lower() for p in cls.ENABLED_PLATFORMS]
