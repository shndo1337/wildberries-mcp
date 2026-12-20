# wildberries-mcp

An [MCP](https://modelcontextprotocol.io) server that turns Wildberries (the largest Russian marketplace) into a toolkit for LLM agents. It lets a model search products, inspect a product card, read its price history and reviews, and compare several products side by side — i.e. do **cross-product research**, which Wildberries' own built-in review AI (single-product only) does not do.

## Tools

| Tool | What it does |
|------|--------------|
| `search_products(query, limit)` | Search by keyword → article, name, brand, price, rating, review count |
| `get_product(article)` | Full card: name, brand, category, description, current price, rating |
| `get_price_history(article)` | Price points over time → reason about trends and real discounts |
| `get_reviews(article, limit)` | Aggregate rating, star distribution, review counts, sample review texts |
| `compare_products([articles])` | Side-by-side comparison of several products |
| `login()` | Opens a Wildberries sign-in window for the user (phone with SMS code, password or QR); the session stays on this computer |
| `get_account_status()` | Whether signed in, and how many items are in the cart |
| `add_to_cart(article, size)` | Add a product to the user's cart; `size` is required when the product has several options |
| `get_cart()` | The user's cart: article, option, quantity, prices |
| `remove_from_cart(article, size)` | Remove a product from the cart: all its options, or only the one given |
| `add_to_favorites(article, size)` | Save a product, or one of its options, to the user's favorites |
| `get_favorites()` | The user's favorites: article, brand, name, price |
| `remove_from_favorites(article, size)` | Remove a product from favorites: all saved options, or only the one given |

## Sign in for the account tools

The cart and favorites tools need a signed-in Wildberries session. Call `login`: a browser window opens on the computer running the server, the user signs in there, and the session is kept in a browser profile under the user's application-data folder (`wildberries-mcp/browser-profile`). Nothing is typed into the server, and orders are never placed.

These tools work through the site's own pages in a headless browser with that profile, so each takes a few seconds. They return only after the site has saved the change on its server; removing from the cart waits for the site's delayed save (up to about 12 seconds).

## How it works (the interesting part)

Wildberries has no public API for this, so the server talks to the same internal endpoints the website uses — which took some reverse-engineering, because they moved:

- **Product data** comes from the basket CDN: `basket-XX.wbbasket.ru/volA/partB/{article}/info/ru/card.json`. The `XX` host isn't fixed — it's derived from the article and the mapping changes as WB adds shards, so the client **probes and caches** the right host per volume instead of hardcoding a table.
- **Price history** lives next to it: `.../info/price-history.json`.
- **Reviews** are keyed by `imt_id` (not the article), so the client reads `imt_id` from the card, resolves the feedback host via `feedback-bt.wildberries.ru`, then fetches `feedbacks/v2/{imt_id}`.
- **Search** goes through the site's own endpoint, `www.wildberries.ru/__internal/u-search/.../v18/search` (the old `search.wb.ru` answers 403 to everyone). It sits behind an anti-bot check, so the server passes it once in headless Chromium (Playwright) and keeps the issued token for about 12 days; after that, search is plain HTTP. It is aggressively **rate-limited** (HTTP 429), so all requests share a session, keep a minimum interval, and retry with exponential backoff.

The older endpoints most public WB scrapers use (`card.wb.ru/cards/v1`, feedbacks-by-article) are dead as of 2026; this uses the current ones.

## Setup

```bash
git clone https://github.com/shndo1337/wildberries-mcp.git
cd wildberries-mcp

python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Linux/Mac

pip install -r requirements.txt
python -m playwright install chromium   # once: the browser that passes the anti-bot check
python server.py             # runs an MCP server over stdio
```

## Use it with Claude / any MCP client

Add to your MCP client config (e.g. Claude Desktop `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "wildberries": {
      "command": "python",
      "args": ["C:/path/to/wildberries-mcp/server.py"]
    }
  }
}
```

Then ask the agent things like *"Find wireless earbuds under 2000₽ with rating above 4.5 and compare the top 3 by reviews and price trend."*

## Example (`get_product`)

```json
{
  "article": 762015089,
  "name": "Наушники беспроводные A.Pods PRO 2 для iPhone и Android",
  "brand": "world of sound",
  "category": "Наушники беспроводные",
  "current_price_rub": 945.97,
  "rating": "4.6",
  "review_count": 125270
}
```

## Limitations

- Relies on Wildberries' internal endpoints — a change on their side can break tools; the code is structured so each source is isolated and easy to fix.
- Search is rate-limited by WB; heavy use needs the built-in backoff (already included) or proxies.
- No authentication / seller API — this is read-only public product data.
