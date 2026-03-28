import logging
import requests
from config import Config

logger = logging.getLogger(__name__)


def post_to_wordpress(title: str, content: str, meta_description: str = "") -> dict:
    """
    Publish a blog post to WordPress via the REST API.
    Uses Application Passwords for authentication.
    Returns {"success": bool, "id": int, "url": str}
    """
    if not all([Config.WORDPRESS_URL, Config.WORDPRESS_USERNAME, Config.WORDPRESS_APP_PASSWORD]):
        return {"success": False, "error": "WordPress credentials not configured"}

    api_url = f"{Config.WORDPRESS_URL}/wp-json/wp/v2/posts"

    # Convert markdown-ish content to simple HTML
    html_content = _markdown_to_html(content)

    payload = {
        "title": title,
        "content": html_content,
        "status": "publish",
        "categories": [Config.WORDPRESS_DEFAULT_CATEGORY],
        "format": "standard",
    }

    # Add Yoast SEO meta if available
    if meta_description:
        payload["meta"] = {"_yoast_wpseo_metadesc": meta_description}

    try:
        response = requests.post(
            api_url,
            auth=(Config.WORDPRESS_USERNAME, Config.WORDPRESS_APP_PASSWORD),
            json=payload,
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        post_id = data["id"]
        post_url = data["link"]

        logger.info(f"WordPress: published post '{title}' → {post_url}")
        return {"success": True, "id": post_id, "url": post_url}

    except requests.HTTPError as e:
        logger.error(f"WordPress post failed: {e} — {response.text[:200]}")
        return {"success": False, "error": str(e)}
    except Exception as e:
        logger.error(f"WordPress post failed: {e}")
        return {"success": False, "error": str(e)}


def _markdown_to_html(text: str) -> str:
    """
    Very lightweight markdown-to-HTML conversion for basic formatting.
    For full conversion, install `markdown` package: pip install markdown
    """
    try:
        import markdown
        return markdown.markdown(text, extensions=["nl2br", "tables"])
    except ImportError:
        pass

    import re
    # Headers
    text = re.sub(r"^### (.+)$", r"<h3>\1</h3>", text, flags=re.MULTILINE)
    text = re.sub(r"^## (.+)$", r"<h2>\1</h2>", text, flags=re.MULTILINE)
    text = re.sub(r"^# (.+)$", r"<h1>\1</h1>", text, flags=re.MULTILINE)
    # Bold & italic
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)
    # Bullet lists
    text = re.sub(r"^[-*] (.+)$", r"<li>\1</li>", text, flags=re.MULTILINE)
    # Links
    text = re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', text)
    # Paragraphs (double newline)
    paragraphs = text.split("\n\n")
    result = []
    for p in paragraphs:
        p = p.strip()
        if p and not p.startswith("<h") and not p.startswith("<li"):
            p = f"<p>{p}</p>"
        result.append(p)
    return "\n".join(result)
