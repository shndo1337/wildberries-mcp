"""Wildberries MCP server.

Exposes Wildberries marketplace research as MCP tools so an LLM/agent can
search products, inspect a product card, read its price history and reviews,
and compare several products side by side.

Run (stdio):  python server.py
"""
import logging

from mcp.server.fastmcp import FastMCP

from wb import WildberriesClient, WildberriesError
from wb import account, browser

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

mcp = FastMCP("wildberries")
client = WildberriesClient()


@mcp.tool()
def search_products(query: str, limit: int = 10) -> list[dict]:
    """Search Wildberries for products by keyword.

    Returns a list of products with article, name, brand, price, rating and
    review count — enough for an agent to pick candidates to compare.
    """
    return client.search(query, limit=limit)


@mcp.tool()
def get_product(article: int) -> dict:
    """Get a detailed card for one product by its Wildberries article number:
    name, brand, category, description, current price and aggregate rating.
    """
    card = client.get_card(article)
    imt_id = card.get("imt_id")

    price_history = client.get_price_history(article)
    current_price = price_history[-1]["price_rub"] if price_history else None

    rating, review_count = None, None
    if imt_id:
        try:
            fb = client.get_feedbacks(imt_id)
            rating = fb.get("valuation")
            review_count = fb.get("feedbackCount")
        except WildberriesError:
            pass

    return {
        "article": article,
        "imt_id": imt_id,
        "name": card.get("imt_name"),
        "brand": (card.get("selling") or {}).get("brand_name"),
        "category": card.get("subj_name"),
        "description": card.get("description"),
        "current_price_rub": current_price,
        "rating": rating,
        "review_count": review_count,
        "url": f"https://www.wildberries.ru/catalog/{article}/detail.aspx",
    }


@mcp.tool()
def get_price_history(article: int) -> list[dict]:
    """Get the price history of a product as a list of {date (unix), price_rub}
    points, so an agent can reason about price trends and discounts.
    """
    return client.get_price_history(article)


@mcp.tool()
def get_reviews(article: int, limit: int = 15) -> dict:
    """Get aggregate rating, star distribution and a sample of review texts for
    a product. Reviews are keyed internally by imt_id, resolved from the article.
    """
    card = client.get_card(article)
    imt_id = card.get("imt_id")
    if not imt_id:
        raise WildberriesError(f"No imt_id for article {article}")

    fb = client.get_feedbacks(imt_id)
    texts = [f.get("text") for f in (fb.get("feedbacks") or []) if f.get("text")]
    return {
        "article": article,
        "rating": fb.get("valuation"),
        "review_count": fb.get("feedbackCount"),
        "reviews_with_text": fb.get("feedbackCountWithText"),
        "reviews_with_photo": fb.get("feedbackCountWithPhoto"),
        "star_distribution_percent": fb.get("valuationDistributionPercent"),
        "sample_reviews": texts[:limit],
    }


@mcp.tool()
def compare_products(articles: list[int]) -> list[dict]:
    """Compare several products by article number side by side (name, brand,
    price, rating, review count) — the core of cross-product research.
    """
    result = []
    for article in articles:
        try:
            result.append(get_product(article))
        except WildberriesError as e:
            result.append({"article": article, "error": str(e)})
    return result


@mcp.tool()
def login() -> dict:
    """Open a Wildberries sign-in window on the user's computer (phone with SMS code, password or QR) and keep
    the session for the account tools. Returns at once: ask the user to sign in there, then check get_account_status.
    Needed once before add_to_cart, add_to_favorites and the other account tools. Orders are never placed.
    """
    return browser.start_login()


@mcp.tool()
def get_account_status() -> dict:
    """Whether Wildberries is signed in on this computer, and how many items are in the user's cart."""
    return account.status()


@mcp.tool()
def add_to_cart(article: int, size: str | None = None) -> dict:
    """Add a product to the user's Wildberries cart. `size` is the option label of the product page, e.g. "L 52"
    or "0,5 л"; leave it out only for a product with a single option. Returns the option added and the cart size.
    """
    return account.add_to_cart(article, size)


@mcp.tool()
def get_cart() -> dict:
    """What is in the user's Wildberries cart: article, name, option, prices and quantity of each item."""
    return account.get_cart()


@mcp.tool()
def remove_from_cart(article: int, size: str | None = None) -> dict:
    """Remove a product from the user's Wildberries cart: all its options, or only the one given as `size`."""
    return account.remove_from_cart(article, size)


@mcp.tool()
def add_to_favorites(article: int, size: str | None = None) -> dict:
    """Save a product to the user's Wildberries favorites. For a product with several options pass the needed one
    as `size` (e.g. "L 52"): favorites are kept per option.
    """
    return account.add_to_favorites(article, size)


@mcp.tool()
def remove_from_favorites(article: int, size: str | None = None) -> dict:
    """Remove a product from the user's Wildberries favorites: every saved option of it, or only the one given as `size`."""
    return account.remove_from_favorites(article, size)


@mcp.tool()
def get_favorites() -> dict:
    """Products in the user's Wildberries favorites: article, brand, name and price of each."""
    return account.get_favorites()


if __name__ == "__main__":
    mcp.run()
