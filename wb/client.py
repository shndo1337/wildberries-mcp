"""Client for Wildberries' public (unofficial) endpoints.

Everything here is reachable server-side with plain HTTP; the only catches are
aggressive rate-limiting, so requests share a session and back off on HTTP 429,
and the anti-bot check in front of search, which `antibot` passes once.
"""
import logging
import time

import requests

from . import antibot

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.wildberries.ru/__internal/u-search/exactmatch/ru/common/v18/search"
FEEDBACK_HOST_RESOLVER = "https://feedback-bt.wildberries.ru/feedback/api/v2/host"
DEST = "1259570991"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
}

# WildBerries spreads product files across numbered basket CDN hosts; the
# host for a given item is derived from its "vol", but the vol->host ranges
# change over time, so we probe and cache instead of hardcoding a table.
_BASKET_HOSTS = [f"basket-{i:02d}.wbbasket.ru" for i in range(1, 41)]


class WildberriesError(RuntimeError):
    pass


class WildberriesClient:
    def __init__(self, min_interval: float = 0.7, max_retries: int = 4):
        self._session = requests.Session()
        self._session.headers.update(_HEADERS)
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._last_request = 0.0
        self._basket_host_by_vol: dict[int, str] = {}  # vol -> basket host (ranges are stable per vol)

    # ---- low-level HTTP with polite throttling + 429 backoff ----
    def _get(self, url: str, params: dict | None = None, timeout: int = 20,
             headers: dict | None = None) -> requests.Response:
        for attempt in range(self._max_retries):
            elapsed = time.monotonic() - self._last_request
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)

            resp = self._session.get(url, params=params, timeout=timeout, headers=headers)
            self._last_request = time.monotonic()

            if resp.status_code == 429:
                wait = 2 ** attempt
                logger.warning("429 from %s, backing off %ss", url, wait)
                time.sleep(wait)
                continue
            return resp
        raise WildberriesError(f"Rate limited by Wildberries after {self._max_retries} retries: {url}")

    # ---- search ----
    def search(self, query: str, page: int = 1, limit: int = 15) -> list[dict]:
        params = {
            "ab_testing": "false", "appType": "1", "curr": "rub", "dest": DEST,
            "hide_vflags": "4294967296", "inheritFilters": "false", "lang": "ru", "locale": "ru",
            "page": page, "query": query, "resultset": "catalog",
            "sort": "popular", "spp": "30", "suppressSpellcheck": "false",
        }
        # 403/498 means the edge rejected the token: pass the check once more, then give up.
        for attempt in range(2):
            try:
                state = antibot.ensure(force=attempt > 0)
            except antibot.AntibotError as error:
                raise WildberriesError(str(error)) from error
            resp = self._get(SEARCH_URL, params=params, headers={
                "Cookie": f"{antibot.TOKEN_COOKIES[0]}={state['token']}",
                "deviceid": state["deviceid"],
            })
            if resp.status_code not in (403, 498):
                break
        if resp.status_code != 200:
            raise WildberriesError(f"Search failed: HTTP {resp.status_code}")
        data = resp.json()
        products = data.get("products") or data.get("data", {}).get("products", [])
        return [_summarize_search_item(p) for p in products[:limit]]

    # ---- basket CDN (product card + price history) ----
    def _basket_base(self, nm: int) -> str:
        vol, part = nm // 100000, nm // 1000
        host = self._resolve_basket_host(vol, part, nm)
        return f"https://{host}/vol{vol}/part{part}/{nm}/info"

    def _resolve_basket_host(self, vol: int, part: int, nm: int) -> str:
        if vol in self._basket_host_by_vol:
            return self._basket_host_by_vol[vol]
        probe = f"/vol{vol}/part{part}/{nm}/info/ru/card.json"
        for host in _BASKET_HOSTS:
            try:
                if self._session.head(f"https://{host}{probe}", timeout=8).status_code == 200:
                    self._basket_host_by_vol[vol] = host
                    return host
            except requests.RequestException:
                continue
        raise WildberriesError(f"No basket host serves article {nm}")

    def get_card(self, nm: int) -> dict:
        resp = self._get(f"{self._basket_base(nm)}/ru/card.json")
        if resp.status_code != 200:
            raise WildberriesError(f"Card not found for article {nm} (HTTP {resp.status_code})")
        return resp.json()

    def get_price_history(self, nm: int) -> list[dict]:
        resp = self._get(f"{self._basket_base(nm)}/price-history.json")
        if resp.status_code != 200:
            return []
        return [
            {"date": point["dt"], "price_rub": point["price"]["RUB"] / 100}
            for point in resp.json()
        ]

    # ---- feedbacks (keyed by imt_id, not article) ----
    def get_feedbacks(self, imt_id: int) -> dict:
        host = self._resolve_feedback_host(imt_id)
        resp = self._get(f"{host}/feedbacks/v2/{imt_id}")
        if resp.status_code != 200:
            raise WildberriesError(f"Feedbacks not found for imt {imt_id} (HTTP {resp.status_code})")
        return resp.json()

    def _resolve_feedback_host(self, imt_id: int) -> str:
        try:
            resp = self._get(FEEDBACK_HOST_RESOLVER, params={"imt": imt_id})
            if resp.status_code == 200:
                hosts = resp.json()
                if isinstance(hosts, list) and hosts:
                    return hosts[0].rstrip("/")
        except Exception as e:
            logger.warning("Feedback host resolver failed: %s", e)
        return "https://feedbacks1.wb.ru"


def _summarize_search_item(p: dict) -> dict:
    sizes = p.get("sizes") or [{}]
    price_kopecks = (sizes[0].get("price") or {}).get("product")
    return {
        "article": p.get("id"),
        "name": p.get("name"),
        "brand": p.get("brand"),
        "rating": p.get("reviewRating"),
        "review_count": p.get("feedbacks"),
        "price_rub": price_kopecks / 100 if price_kopecks else None,
        "url": f"https://www.wildberries.ru/catalog/{p.get('id')}/detail.aspx",
    }
