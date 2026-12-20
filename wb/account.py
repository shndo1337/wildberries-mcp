"""Cart and favorites through the site's own pages in the signed-in browser."""
from playwright.sync_api import Error

from . import browser
from .browser import AccountError

ADD_TO_CART = "[data-testid='add-to-basket-button']"
FAVORITE = "[data-testid='add-to-favorites-button']"
OPTION_BUTTONS = "button[class*='sizesListButton']"
BASKET_URL = "https://www.wildberries.ru/lk/basket"
BASKET_PAGE = "[data-testid='basket-page']"
BASKET_ITEM = BASKET_PAGE + " [class*='listItemGood']"
FAVORITES_URL = "https://www.wildberries.ru/lk/favorites"
FAVORITES_PAGE = ".favorites-goods-page"
# The site sends a change to its servers between at once and about 12 seconds after the click.
SAVE_TIMEOUT_MS = 30_000

_PRODUCT = r"""() => ({
    name: (document.querySelector('meta[property="og:title"]') || {}).content || document.title,
    options: [...document.querySelectorAll("button[class*='sizesListButton']")].map(b => ({
        text: (b.innerText || "").replace(/\s+/g, " ").trim(), disabled: /sizeDisabled/.test(b.className) || !!b.disabled}))})"""
_CART_COUNT = r"""() => { const m = ((document.querySelector('[data-testid="basket-header"]') || {}).innerText || "").match(/(\d+)/); return m ? Number(m[1]) : 0; }"""
_BASKET_LOADED = r"""() => { const page = document.querySelector("[data-testid='basket-page']"); return !!page && (page.querySelector("[class*='listItemGood']") || /пусто/i.test(page.innerText)); }"""
_ITEMS = r"""() => [...document.querySelectorAll("[data-testid='basket-page'] [class*='listItemGood']")].map((item, index) => {
    const norm = s => (s || "").replace(/\s+/g, " ").trim();
    const parent = item.parentElement;
    const row = parent && parent.querySelectorAll("[class*='listItemGood']").length === 1 ? parent : item;
    const link = item.querySelector("a[class*='goodInfo']");
    const href = link ? link.getAttribute("href") || "" : "";
    return {index, article: Number((href.match(/\/catalog\/(\d+)\//) || [])[1]), chrt: Number((href.match(/[?&]size=(\d+)/) || [])[1]),
        name: norm((item.querySelector("[class*='goodInfoName']") || {}).innerText),
        option: norm((item.querySelector("span[class*='mo-typography_variant_body']:not([class*='accent']):not(:has(*))") || {}).innerText),
        quantity: Number((item.querySelector("input") || {}).value) || null,
        prices: [...norm(row.innerText).matchAll(/\d[\d\s]*₽/g)].map(m => m[0])}; })"""
_FAVORITES_LOADED = r"""() => !!document.querySelector(".favorites-goods-page") && (!!document.querySelector("[class*='goodsCardFavorites']") || /В избранном пока пусто/.test(document.body.innerText))"""
_FAVORITES = r"""() => [...document.querySelectorAll(".favorites-goods-page .product-card")].filter(c => !c.closest("[class*='recommendations']")).map(card => {
    const norm = s => (s || "").replace(/\s+/g, " ").trim();
    const link = card.querySelector("a[href*='/catalog/']");
    const texts = [...card.querySelectorAll("span[class*='mo-typography_variant_desc']")].map(e => norm(e.innerText)).filter(t => t && t !== "/");
    return {article: link ? Number((link.getAttribute("href").match(/\/catalog\/(\d+)\//) || [])[1]) : null, brand: texts[0] || "",
        name: texts[1] || "", price: norm((card.querySelector("[class*='mainPriceWrapper']") || {}).innerText)}; })"""
# Favorites are kept per option: the button shows the state of the option chosen at the moment.
_FAVORITE_STATE = r"""() => { const b = document.querySelector("[data-testid='add-to-favorites-button']"); return b ? b.getAttribute("data-added-to-favorites") === "true" : null; }"""


@browser.in_browser
def status() -> dict:
    if browser.login_window_open():
        return {"signed_in": False, "sign_in_window_open": True}
    with browser.session() as page:
        _open(page, browser.HOME_URL, browser.HEADER)
        return {"signed_in": browser.signed_out(page) is False, "cart_items": _cart_count(page)}


@browser.in_browser
def add_to_cart(article: int, size: str | None = None) -> dict:
    with browser.session() as page:
        info = _open_product(page, article)
        option = _pick_option(page, info["options"], size)
        _save(page, "cart-storage-api", ('"op_type":1', '"cod_1s":%d' % article), lambda: page.click(ADD_TO_CART))
        return {"article": article, "name": info["name"], "option": option, "cart_items": _cart_count(page)}


@browser.in_browser
def get_cart() -> dict:
    with browser.session() as page:
        items = _cart_items(page)
        return {"count": len(items), "items": items}


@browser.in_browser
def remove_from_cart(article: int, size: str | None = None) -> dict:
    with browser.session() as page:
        matches = [i for i in _cart_items(page) if i["article"] == article and (size is None or _same_option(i["option"], size))]
        if not matches:
            raise AccountError("article %d is not in the cart" % article)
        for item in reversed(matches):
            # The item's last icon button removes it; the ones before it are favorites and the like.
            button = page.locator(BASKET_ITEM).nth(item["index"]).locator("button.mo-button_view_ghost").last
            _save(page, "cart-storage-api", ('"op_type":3', '"chrt_id":%d' % item["chrt"]), lambda: button.click(timeout=10_000))
        return {"removed": [{k: i[k] for k in ("article", "name", "option")} for i in matches], "cart_items": len(_cart_items(page))}


@browser.in_browser
def add_to_favorites(article: int, size: str | None = None) -> dict:
    with browser.session() as page:
        info = _open_product(page, article)
        option = _pick_option(page, info["options"], size)
        _set_favorite(page, True)
        return {"article": article, "name": info["name"], "option": option, "in_favorites": True}


@browser.in_browser
def remove_from_favorites(article: int, size: str | None = None) -> dict:
    with browser.session() as page:
        info = _open_product(page, article)
        labels = _available(info["options"])
        if size is not None:
            labels = [o for o in labels if _same_option(o, size)]
            if not labels:
                raise AccountError("option %r is not offered for this product" % size)
        removed = []
        changed = False
        if not labels:
            changed = _set_favorite(page, False)
        for label in labels:
            _select_option(page, label)
            if _set_favorite(page, False):
                removed.append(label)
                changed = True
        return {"article": article, "name": info["name"], "removed_options": removed, "changed": changed, "in_favorites": False}


@browser.in_browser
def get_favorites() -> dict:
    with browser.session() as page:
        _open(page, FAVORITES_URL, FAVORITES_PAGE)
        try:
            page.wait_for_function(_FAVORITES_LOADED, timeout=20_000)
        except Error as error:
            raise AccountError("the favorites page did not load") from error
        items = page.evaluate(_FAVORITES)
        for _ in range(8):
            page.mouse.wheel(0, 6000)
            page.wait_for_timeout(1500)
            more = page.evaluate(_FAVORITES)
            if len(more) == len(items):
                break
            items = more
        return {"count": len(items), "items": items}


def _open(page, url: str, selector: str) -> None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_selector(selector, timeout=45_000)
        page.wait_for_timeout(1500)
    except Error as error:
        raise AccountError("the Wildberries page did not open (%s)" % str(error).splitlines()[0][:120]) from error


def _open_product(page, article: int) -> dict:
    _open(page, "https://www.wildberries.ru/catalog/%d/detail.aspx" % article, ADD_TO_CART)
    browser.require_signed_in(page)
    return page.evaluate(_PRODUCT)


def _save(page, url_part: str, post_parts: tuple, click) -> None:
    """Runs the click and returns once the site has stored the result on its server."""
    def is_save(response):
        data = response.request.post_data or ""
        return response.request.method == "POST" and url_part in response.url and all(p in data for p in post_parts)

    try:
        with page.expect_response(is_save, timeout=SAVE_TIMEOUT_MS) as saved:
            click()
        if not saved.value.ok:
            raise AccountError("Wildberries did not accept the change (HTTP %d)" % saved.value.status)
    except Error as error:
        raise AccountError("the site did not confirm the change on its server") from error


def _cart_count(page) -> int:
    return page.evaluate(_CART_COUNT)


def _cart_items(page) -> list[dict]:
    _open(page, BASKET_URL, BASKET_PAGE)
    browser.require_signed_in(page)
    try:
        page.wait_for_function(_BASKET_LOADED, timeout=20_000)
    except Error as error:
        raise AccountError("the cart did not load") from error
    return page.evaluate(_ITEMS)


def _available(options: list[dict]) -> list[str]:
    return list(dict.fromkeys(o["text"] for o in options if o["text"] and not o["disabled"]))


def _pick_option(page, options: list[dict], size: str | None) -> str | None:
    available = _available(options)
    if not available:
        return None
    if size is None:
        if len(available) > 1:
            raise AccountError("the product has several options (%s): pass the needed one as size" % ", ".join(available))
        chosen = available[0]
    else:
        chosen = next((o for o in available if _same_option(o, size)), "")
        if not chosen:
            raise AccountError("option %r is not offered for this product; available: %s" % (size, ", ".join(available)))
    _select_option(page, chosen)
    return chosen


def _select_option(page, label: str) -> None:
    buttons = page.locator(OPTION_BUTTONS)
    for i in range(buttons.count()):
        button = buttons.nth(i)
        if button.is_visible() and _norm(button.inner_text()) == _norm(label):
            button.click(timeout=10_000)
            page.wait_for_timeout(1200)
            return
    raise AccountError("could not select option %r" % label)


def _favorite_state(page) -> bool:
    state = page.evaluate(_FAVORITE_STATE)
    for _ in range(10):
        page.wait_for_timeout(600)
        again = page.evaluate(_FAVORITE_STATE)
        if again == state:
            return bool(state)
        state = again
    return bool(state)


def _set_favorite(page, wanted: bool) -> bool:
    """Brings the chosen option to the wanted state; True if something was changed."""
    if _favorite_state(page) == wanted:
        return False
    _save(page, "favs-syncer", (), lambda: page.locator(FAVORITE).first.click(timeout=10_000))
    if _favorite_state(page) != wanted:
        raise AccountError("the favorites state of the product did not change")
    return True


def _norm(text: str) -> str:
    return " ".join(text.replace("ё", "е").casefold().split())


def _same_option(label: str, wanted: str) -> bool:
    label, wanted = _norm(label), _norm(wanted)
    return wanted == label or wanted in label.split()
