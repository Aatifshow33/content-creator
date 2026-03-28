"""
Affiliate link manager.

Matches trending topics to relevant affiliate links based on keyword overlap.
Users configure their links via AFFILIATE_<CATEGORY>=<URL> in .env
"""

from config import Config

CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "tech": ["tech", "technology", "software", "app", "ai", "computer", "phone", "gadget", "device", "digital", "cyber", "robot", "automation", "coding", "programming"],
    "finance": ["finance", "money", "invest", "stock", "crypto", "bitcoin", "trading", "bank", "wealth", "income", "budget", "saving", "retirement", "dividend", "forex"],
    "health": ["health", "medical", "wellness", "doctor", "hospital", "mental", "anxiety", "depression", "diet", "nutrition", "vitamin", "supplement", "therapy", "disease"],
    "fitness": ["fitness", "workout", "gym", "exercise", "weight", "muscle", "running", "yoga", "sport", "athletic", "training", "cardio", "protein", "bodybuilding"],
    "business": ["business", "startup", "entrepreneur", "marketing", "sales", "brand", "company", "ecommerce", "amazon", "shopify", "dropship", "passive", "hustle"],
    "food": ["food", "recipe", "cook", "restaurant", "diet", "vegan", "keto", "meal", "kitchen", "baking", "healthy eating", "snack", "grocery"],
    "travel": ["travel", "vacation", "trip", "flight", "hotel", "destination", "tourism", "adventure", "cruise", "backpack", "explore", "road trip"],
    "fashion": ["fashion", "style", "clothing", "outfit", "wear", "shoes", "accessories", "beauty", "makeup", "skincare", "wardrobe", "trend"],
    "home": ["home", "house", "decor", "furniture", "interior", "garden", "diy", "renovation", "apartment", "cleaning", "organization", "kitchen"],
}


def find_affiliate_link(topic: str, keywords: list[str] | None = None) -> tuple[str, str]:
    """
    Returns (category, affiliate_url) for the best matching category.
    Falls back to amazon_default if no match found.
    """
    links = Config.get_affiliate_links()
    if not links:
        return ("default", "")

    all_text = (topic + " " + " ".join(keywords or [])).lower()

    best_category = None
    best_score = 0

    for category, kw_list in CATEGORY_KEYWORDS.items():
        score = sum(1 for kw in kw_list if kw in all_text)
        if score > best_score and category in links:
            best_score = score
            best_category = category

    if best_category and best_score > 0:
        return (best_category, links[best_category])

    # Fallback
    default_url = links.get("amazon_default", links.get("default", ""))
    return ("default", default_url)


def get_affiliate_disclosure() -> str:
    return (
        "*Disclosure: This post contains affiliate links. "
        "I may earn a commission at no extra cost to you.*"
    )
